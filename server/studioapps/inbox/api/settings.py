"""/api/v1/settings: the domain, sending, mailbox defaults, DNS and the mail server (owners)."""

from __future__ import annotations

import os
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .. import branding, dns, domains, email_design, mailboxes, outbound
from ..db import transaction
from ..deps import AppSettings, Db, OwnerPrincipal, UserPrincipal
from ..errors import ProblemError
from ..repositories import settings as stored
from ..server import MailServer
from ..stalwart import admin as server_admin
from ..stalwart.client import JmapError, MailServerDown
from ..worker import attention

router = APIRouter(prefix="/settings", tags=["Settings"])


def server_ip() -> str:
    """This server's public address, as the installer found it (for the A record)."""
    return os.environ.get("INBOX_PUBLIC_IP", "").strip()


def _all(conn: Db, settings: AppSettings, request: Request) -> dict[str, Any]:
    mail: MailServer = request.app.state.mail
    return {
        "business": stored.get_group(conn, "business", stored.Business).model_dump(),
        "mail": {
            "domain": stored.get_group(conn, "mail", stored.MailDomain).domain,
            "from_hub": domains.primary_from_hub(conn),
        },
        "relay": stored.public("relay", stored.get_group(conn, "relay", stored.Relay)),
        "mailboxes": stored.get_group(conn, "mailboxes", stored.Mailboxes).model_dump(),
        "dns": stored.public("dns", stored.get_group(conn, "dns", stored.DnsProvider)),
        "server": {
            "hostname": settings.mail_hostname,
            "ip": server_ip(),
            "hub": settings.hub,
            "ports": {
                "smtp": settings.ports.public_smtp,
                "imaps": settings.ports.public_imaps,
                "submission": settings.ports.public_submission,
                "submissions": settings.ports.public_submissions,
            },
        },
        "attention": attention(conn),
        "mail_server": mail.status(),
        "branding": branding.current(conn, settings),
    }


@router.get("", summary="Every setting (secrets as set / not set)")
def get_settings(conn: Db, settings: AppSettings, request: Request, _: UserPrincipal) -> dict[str, Any]:
    return _all(conn, settings, request)


@router.put("/business", summary="The business's name")
def put_business(
    body: stored.Business, conn: Db, settings: AppSettings, request: Request, _: OwnerPrincipal
) -> dict[str, Any]:
    with transaction(conn):
        stored.put_group(conn, "business", body)
    return _all(conn, settings, request)


def _not_hub(settings: AppSettings) -> None:
    if settings.hub:
        raise ProblemError(
            409,
            "from-studiohub",
            "Set in StudioHub",
            "Change the logo and look in StudioHub's Business settings.",
        )


@router.put("/branding", summary="The look of Inbox's emails: accent, footer and business details")
def put_branding(
    body: branding.BrandingIn, conn: Db, settings: AppSettings, request: Request, _: OwnerPrincipal
) -> dict[str, Any]:
    _not_hub(settings)
    branding.ready(conn)
    with transaction(conn):
        branding.save(conn, body)
    return _all(conn, settings, request)


@router.post("/branding/logo", summary="Upload the logo for Inbox's emails (PNG, JPEG, GIF or WebP)")
async def put_logo(
    conn: Db,
    settings: AppSettings,
    request: Request,
    _: OwnerPrincipal,
    file: Annotated[UploadFile, File()],
    kind: Literal["light", "dark"] = "light",
) -> dict[str, Any]:
    """`kind=dark`: the one for dark backgrounds, shown on the sign-in page in dark mode."""
    _not_hub(settings)
    branding.ready(conn)
    data = await file.read(branding.LOGO_MAX + 1)
    try:
        with transaction(conn):
            branding.set_logo(conn, settings, data, kind)
    except branding.LogoProblem as exc:
        raise ProblemError(422, "bad-logo", str(exc), None) from exc
    return _all(conn, settings, request)


@router.delete("/branding/logo", summary="Take the logo away (emails show the business's name)")
def delete_logo(
    conn: Db,
    settings: AppSettings,
    request: Request,
    _: OwnerPrincipal,
    kind: Literal["light", "dark"] = "light",
) -> dict[str, Any]:
    _not_hub(settings)
    branding.ready(conn)
    with transaction(conn):
        branding.remove_logo(conn, kind)
    return _all(conn, settings, request)


@router.put("/domain", summary="The email domain")
def put_domain(
    body: stored.MailDomain, conn: Db, settings: AppSettings, request: Request, person: OwnerPrincipal
) -> dict[str, Any]:
    """The primary domain, chosen at set-up, before the first mailbox: addresses are made with
    it. It can't change here once mailboxes use it (add another in Settings > Domains and make it
    the primary instead), nor under StudioHub when the hub's Business settings name it."""
    if not body.domain:
        raise ProblemError(422, "no-domain", "Enter your domain", "Like yourbakery.com.au")
    if domains.primary_from_hub(conn) and body.domain != domains.name_of(conn, None):
        raise ProblemError(
            409, "from-studiohub", "Set in StudioHub", "The primary domain is StudioHub's. Change it there."
        )
    server: MailServer = request.app.state.mail
    if domains.choose_first(conn, body.domain):
        with transaction(conn):
            stored.event(conn, "domain.set", f"Email domain set to {body.domain}")
    try:
        server.domain_for(conn)
        server.apply_routing()
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    # The owner who chose it gets the first mailbox, so there's something to open straight away;
    # behind StudioHub, so does everyone the hub has already given Inbox to.
    if mailboxes.of_user(conn, person.id) is None:
        mailboxes.create_person(server, conn, person.id)
    if settings.hub:
        from ..hub import make_missing

        make_missing(server, conn)
    return _all(conn, settings, request)


class RelayIn(stored.Relay):
    keep_password: bool = True
    """Leave the saved password as it is when `password` is empty."""


@router.put("/sending", summary="The sending provider's SMTP server")
def put_sending(
    body: RelayIn, conn: Db, settings: AppSettings, request: Request, _: OwnerPrincipal
) -> dict[str, Any]:
    current = stored.get_group(conn, "relay", stored.Relay)
    if current.from_hub:
        raise ProblemError(
            409, "from-studiohub", "Set in StudioHub", "Change sending in StudioHub's Business settings."
        )
    password = body.password or (current.password if body.keep_password else "")
    relay = stored.Relay(
        host=body.host.strip(),
        port=body.port,
        security=body.security,
        username=body.username.strip(),
        password=password,
    )
    with transaction(conn):
        stored.put_group(conn, "relay", relay)
        stored.event(conn, "sending.set", f"Sending through {relay.host or 'nothing'}")
    try:
        request.app.state.mail.apply_relay(conn)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    return _all(conn, settings, request)


class SendingTest(BaseModel):
    to: str = Field(min_length=3, max_length=320)


@router.post("/sending/test", summary="Send a test email through the sending settings")
def sending_test(body: SendingTest, conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    to = body.to.strip()
    if "@" not in to or " " in to:
        raise ProblemError(422, "bad-address", "That address doesn't look right", None)
    if not outbound.can_send(settings, conn):
        raise ProblemError(409, "no-sending", "Sending isn't set up yet", "Save the SMTP server first.")
    sent = email_design.send_words(
        settings, conn, to, "A test from Inbox",
        "This is a test of your sending settings. It arrived, so they work.",
    )  # fmt: skip
    if not sent:
        raise ProblemError(
            502, "not-sent", "The test couldn't be sent", "Check the server, port, username and password."
        )
    return {"to": to}


@router.put("/mailboxes", summary="Mailbox defaults")
def put_mailboxes(
    body: stored.Mailboxes, conn: Db, settings: AppSettings, request: Request, _: OwnerPrincipal
) -> dict[str, Any]:
    with transaction(conn):
        stored.put_group(conn, "mailboxes", body)
    return _all(conn, settings, request)


class DnsIn(stored.DnsProvider):
    keep_token: bool = True


@router.put("/dns", summary="The DNS provider (Cloudflare)")
def put_dns(
    body: DnsIn, conn: Db, settings: AppSettings, request: Request, _: OwnerPrincipal
) -> dict[str, Any]:
    current = stored.get_group(conn, "dns", stored.DnsProvider)
    token = body.cloudflare_token.strip() or (current.cloudflare_token if body.keep_token else "")
    with transaction(conn):
        stored.put_group(conn, "dns", stored.DnsProvider(cloudflare_token=token))
    return _all(conn, settings, request)


@router.get("/dns-check", summary="Are the DNS records right?")
def dns_check(conn: Db, settings: AppSettings, _: UserPrincipal) -> dict[str, Any]:
    mail = stored.get_group(conn, "mail", stored.MailDomain)
    if not mail.domain:
        raise ProblemError(409, "no-domain", "Choose your email domain first", None)
    records = dns.check(settings, mail.domain, server_ip())
    return {"records": records, "ok": all(r["ok"] for r in records if not r.get("advice_only"))}


@router.post("/dns-apply", summary="Add the DNS records through Cloudflare")
def dns_apply(conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    mail = stored.get_group(conn, "mail", stored.MailDomain)
    provider = stored.get_group(conn, "dns", stored.DnsProvider)
    if not mail.domain or not provider.configured:
        raise ProblemError(409, "no-dns-provider", "Add a Cloudflare token first", None)
    try:
        done = dns.cloudflare_apply(provider.cloudflare_token, settings, mail.domain, server_ip())
    except dns.DnsApiError as exc:
        raise ProblemError(502, "dns-provider", "Cloudflare refused that", str(exc)) from None
    with transaction(conn):
        stored.event(conn, "dns.applied", "; ".join(done) or "DNS records already right")
    return {"done": done}


@router.post("/certificate", summary="Get the mail server's certificate from Let's Encrypt")
def certificate(conn: Db, settings: AppSettings, request: Request, _: OwnerPrincipal) -> dict[str, Any]:
    """Once mail.<domain> points here. Phones check it on 993 and 587."""
    server: MailServer = request.app.state.mail
    try:
        _domain, domain_id = server.domain_for(conn)
        server_admin.ensure_certificate(settings, server.admin(), domain_id)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        stored.event(conn, "certificate.requested", f"Certificate requested for {settings.mail_hostname}")
    return {"requested": True, "hostname": settings.mail_hostname}


@router.get("/activity", summary="What's happened (mailboxes made, renamed, deleted)")
def activity(conn: Db, _: OwnerPrincipal, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    limit = max(1, min(limit, 200))
    total = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    rows = conn.execute(
        "SELECT kind, text, created_at FROM events ORDER BY id DESC LIMIT ? OFFSET ?", (limit, max(offset, 0))
    ).fetchall()
    return {"data": [dict(r) for r in rows], "total": total}


# ---------------------------------------------------------------------------- backups' recovery key


def _standalone(settings: AppSettings) -> None:
    if settings.hub:
        raise ProblemError(
            404, "not-found", "Not here", "Behind StudioHub, backups are StudioHub's: see its Backups."
        )


@router.get("/backups", summary="The backups' recovery key: still to keep, or kept")
def backups_view(settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    from .. import sealed

    _standalone(settings)
    return {"recovery": sealed.recovery(settings)}


@router.get("/recovery-key", summary="Download the recovery key (until it's kept)")
def recovery_key(conn: Db, settings: AppSettings, _: OwnerPrincipal) -> Response:
    from .. import sealed

    _standalone(settings)
    text = sealed.recovery_text(settings)
    if text is None:
        raise ProblemError(
            410, "kept", "Already kept", "Inbox no longer has it. Make a new one if it's been lost."
        )
    with transaction(conn):
        stored.event(conn, "backups.recovery_key", "The backups' recovery key was downloaded")
    return Response(
        text,
        media_type="text/plain",
        headers={
            "Content-Disposition": 'attachment; filename="inbox-recovery-key.txt"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/recovery-key/kept", summary="I've kept the recovery key: Inbox forgets it")
def recovery_kept(conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    from .. import sealed

    _standalone(settings)
    sealed.recovery_kept(settings)
    with transaction(conn):
        stored.event(conn, "backups.recovery_key", "The recovery key is kept; Inbox forgot it")
    return {"recovery": sealed.recovery(settings)}


@router.post("/recovery-key/new", summary="A new recovery key, for backups from now on")
def recovery_new(conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    from .. import sealed

    _standalone(settings)
    sealed.recovery_replace(settings)
    with transaction(conn):
        stored.event(conn, "backups.recovery_key", "A new recovery key was made")
    return {"recovery": sealed.recovery(settings)}


# ---------------------------------------------------------------------------- the biggest file


class FileLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_file_mb: Annotated[int, Field(ge=1, le=5000)]


def _file_limit_view(request: Request, settings: AppSettings) -> dict[str, Any]:
    jmap = request.app.state.mail.admin()
    try:
        size = server_admin.upload_limit(jmap)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    hosted = "{account}" in settings.base_url
    return {
        "max_file_mb": size // 1_000_000,
        "can_change": not hosted,
        "why_not": "The mail server is shared by every business here, so its limit is set for all of them."
        if hosted
        else None,
        "min_mb": server_admin.UPLOAD_MIN // 1_000_000,
        "max_mb": server_admin.UPLOAD_MAX // 1_000_000,
    }


@router.get("/files", summary="The biggest file that can be uploaded")
def file_limit(request: Request, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    return _file_limit_view(request, settings)


@router.put("/files", summary="Change the biggest file that can be uploaded")
def set_file_limit(
    body: FileLimit, request: Request, conn: Db, settings: AppSettings, _: OwnerPrincipal
) -> dict[str, Any]:
    """One limit for the whole server: Files, Save to Files, and Finder or Explorer (WebDAV)."""
    if "{account}" in settings.base_url:
        raise ProblemError(403, "shared-server", "This is set for everyone on this hosting", None)
    jmap = request.app.state.mail.admin()
    try:
        server_admin.set_upload_limit(jmap, body.max_file_mb * 1_000_000)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        stored.event(
            conn, "settings.files", f"The biggest file that can be uploaded is now {body.max_file_mb} MB"
        )
    return _file_limit_view(request, settings)
