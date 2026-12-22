"""Pages and files reached without signing in.

- /p/<token>: what a phone's QR code opens (settings to copy, the iPhone profile). The token is
  random, works 15 minutes, and lives only in memory.
- /mail/config-v1.1.xml and /.well-known/autoconfig/…: Thunderbird-style autoconfig.
- /autodiscover/autodiscover.xml: Outlook's autodiscover.
- /.well-known/acme-challenge/…: Let's Encrypt checking the mail server's certificate request,
  passed to Stalwart, which answers it.

The server's Caddy sends mail.<domain>, autoconfig.<domain> and autodiscover.<domain> here.
"""

from __future__ import annotations

import re
import urllib.error
import urllib.request

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from . import devices
from .config import Settings
from .db import connect
from .repositories import settings as stored

router = APIRouter(include_in_schema=False)

_NOT_FOUND = HTMLResponse(
    "<!doctype html><meta charset=utf-8><title>Expired</title><p style='font:16px system-ui;margin:2em'>"
    "This set-up link has expired. Make a new one in Inbox: Settings &gt; Phones.</p>",
    status_code=404,
)


def _links(request: Request) -> devices.SetupLinks:
    links: devices.SetupLinks = request.app.state.setup_links
    return links


@router.get("/p/logo/{name}")
def logo(name: str, request: Request) -> Response:
    """The logo in Inbox's emails (Settings > Branding): fetched by mail apps, without signing in."""
    from . import branding

    settings: Settings = request.app.state.settings
    if settings.hub or not re.fullmatch(r"logo(-dark)?-[0-9a-f]{12}\.(png|jpg|gif|webp)", name):
        return Response(status_code=404)
    conn = connect(settings.database_path)
    try:
        found = branding.logo_file(conn, name)
    finally:
        conn.close()
    if found is None:
        return Response(status_code=404)
    return Response(
        bytes(found["data"]),
        media_type=found["type"],
        headers={"Cache-Control": "public, max-age=31536000, immutable", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/p/{token}")
def phone_page(token: str, request: Request) -> Response:
    setup = _links(request).get(token)
    if setup is None:
        return _NOT_FOUND
    settings: Settings = request.app.state.settings
    page = devices.phone_page(settings, setup, f"{settings.public_url}/p/{token}/profile.mobileconfig")
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/p/{token}/profile.mobileconfig")
def profile(token: str, request: Request) -> Response:
    setup = _links(request).get(token)
    if setup is None:
        return _NOT_FOUND
    settings: Settings = request.app.state.settings
    data = devices.mobileconfig(settings, setup.address, setup.name, setup.password, setup.business)
    return Response(
        data,
        media_type="application/x-apple-aspen-config",
        headers={
            "Content-Disposition": f'attachment; filename="{setup.address}.mobileconfig"',
            "Cache-Control": "no-store",
        },
    )


def _domain(request: Request) -> str:
    settings: Settings = request.app.state.settings
    if settings.hub:  # one domain per account: the account's, from the address asked about
        given = request.query_params.get("emailaddress", "")
        return given.partition("@")[2].lower() or settings.mail_hostname.partition(".")[2]
    given = request.query_params.get("emailaddress", "").partition("@")[2].lower()
    conn = connect(settings.database_path)
    try:
        if given and conn.execute("SELECT 1 FROM domains WHERE name = ?", (given,)).fetchone():
            return given  # one of the other domains (docs/Domains-Design.md)
        return (
            stored.get_group(conn, "mail", stored.MailDomain).domain
            or settings.mail_hostname.partition(".")[2]
        )
    finally:
        conn.close()


@router.get("/mail/config-v1.1.xml")
@router.get("/.well-known/autoconfig/mail/config-v1.1.xml")
def autoconfig(request: Request) -> Response:
    settings: Settings = request.app.state.settings
    return Response(devices.thunderbird_autoconfig(settings, _domain(request)), media_type="application/xml")


@router.post("/autodiscover/autodiscover.xml")
@router.post("/Autodiscover/Autodiscover.xml")
async def autodiscover(request: Request) -> Response:
    settings: Settings = request.app.state.settings
    body = (await request.body())[:20_000].decode(errors="replace")
    found = re.search(r"<EMailAddress>\s*([^<\s]+@[^<\s]+)\s*</EMailAddress>", body, re.I)
    address = found.group(1) if found else ""
    return Response(devices.outlook_autodiscover(settings, address), media_type="application/xml")


@router.get("/.well-known/acme-challenge/{token}")
def acme_challenge(token: str, request: Request) -> Response:
    """Let's Encrypt asking for proof: Stalwart made the request, so it has the answer."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", token):
        return Response(status_code=404)
    settings: Settings = request.app.state.settings
    try:
        with urllib.request.urlopen(  # our own mail server, on 127.0.0.1
            f"{settings.jmap_url}/.well-known/acme-challenge/{token}", timeout=10
        ) as answer:
            return Response(answer.read(4096), media_type="text/plain")
    except urllib.error.HTTPError as exc:
        return Response(status_code=exc.code)
    except OSError:
        return Response(status_code=503)
