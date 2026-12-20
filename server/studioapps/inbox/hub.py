"""Running behind StudioHub (STUDIO_HUB=on).

StudioHub signs people in, says which apps they may open and with what role, and sends every
request for Inbox through its gateway (the shared Caddy) at STUDIO_BASE_PATH, /inbox. Here Inbox,
as Forms and the other apps do:

- believes the gateway's X-Studio-* headers only from STUDIO_GATEWAY_IPS;
- keeps each hub account in its own folder, `<data>/<account>/inbox/`, made when first needed;
- knows people by the hub's id, and gives each a server-side session per account;
- leaves signing in, passwords and adding or removing people to the hub;
- answers the hub's own calls at /_studio/..., checking its signed token.

And, Inbox's own part: **a person the hub gives Inbox to gets a mailbox** (design: "an account
for each user will be created when the owner adds a new person"), at firstname@ the account's
domain once the Owner has chosen it; until then, as soon as it's chosen. A person whose access is
taken away has their mailbox switched off, with the mail kept; the Owner then chooses, under
Mailboxes, whether to forward it and delete it (design §5).

The mail server is one for the install, serving every account's domain (design §9).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import sqlite3
import threading
from collections.abc import Awaitable, Callable, MutableMapping
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from typing import Annotated, Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Header, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from studioapps.hub import HubKeys, studio_path
from studioapps.hub import get_json as _get_json
from studioapps.hub import report_started as _report_started
from studioapps.settings import SettingsStore

from . import __version__, accounts, booked, domains, invite_options, mailboxes, own_addresses
from .config import ACCOUNT_NAME, APP_FOLDER, CURRENT_ACCOUNT, Settings, account
from .db import connect, migrate, now, transaction
from .errors import ProblemError, problems
from .ids import new_id
from .repositories import settings as stored
from .server import MailServer
from .stalwart.client import JmapError, MailServerDown

log = logging.getLogger("inbox")

SLUG = APP_FOLDER
ROLES = [{"id": "owner", "name": "Owner"}, {"id": "user", "name": "User"}]

MANIFEST: dict[str, Any] = {
    "slug": SLUG,
    "name": "Inbox",
    "version": __version__,
    "contract": 2,
    "roles": ROLES,
    # It loads the Demo module's sample business (demo.py).
    "demo": {"format": 1},
    "default_role": "user",
    "port": 8080,
    # A phone's set-up page (the QR code) opens without signing in; its link is random and short-lived.
    # /s/: files shared with "anyone with the link" (links.py); the link is random, off when turned off.
    # /passwords/: Vaultwarden, with the Bitwarden apps' own sign-in (passwords_proxy.py).
    "public_paths": ["/p/", "/s/", "/passwords/"],
    # Sending comes from the hub's Business settings, so mail is set up in one place.
    "uses_settings": ["profile", "sending", "branding"],
    "stats": [
        {"id": "mailboxes", "label": "Mailboxes", "format": "number", "link": f"/{SLUG}/settings/mailboxes"},
        {
            "id": "leaving",
            "label": "Leavers' mailboxes forwarding",
            "format": "number",
            "link": f"/{SLUG}/settings/mailboxes",
        },
    ],
    "attention": True,
    "search": False,
    # The Add someone box asks for the mailbox address and limits (invite_options.py).
    "invite_options": True,
    "events": [],
    "actions": [],
    # Bookings putting appointments on people's calendars and reading when they're busy (booked.py).
    "answers": booked.ANSWERS,
    # What StudioHub needs to publish for this app (see docs/StudioHub-changes.md).
    "mail_ports": {"smtp": 2525, "submission": 5587, "submissions": 4465, "imaps": 9993},
}

ACCOUNT_ID = re.compile(r"^acc_[A-Za-z0-9]{1,36}$")
NO_LOCAL_PASSWORD = "!studiohub"
SESSION_KEY = "hub_session_key"
HUB_ACCOUNT_ID = "hub_account_id"

ASGIApp = Callable[[MutableMapping[str, Any], Any, Any], Awaitable[None]]


def _role(value: str) -> str:
    return "owner" if value == "owner" else "user"


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------- accounts


_ready: set[tuple[str, str]] = set()
_ready_lock = threading.Lock()


def ensure_account(settings: Settings, name: str, account_id: str = "", display_name: str = "") -> None:
    done = (str(settings.data_dir), name)
    if done in _ready and not display_name:
        return
    if not ACCOUNT_NAME.match(name):
        raise ProblemError(404, "no-account", "No such account", None)
    with _ready_lock:
        if done in _ready and not display_name:
            return
        with account(name):
            applied = migrate(settings)
            if applied:
                log.info("Account %s: applied migrations %s", name, ", ".join(applied))
            conn = connect(settings.database_path)
            try:
                with transaction(conn):
                    if account_id and stored.get_value(conn, HUB_ACCOUNT_ID) != account_id:
                        stored.put_value(conn, HUB_ACCOUNT_ID, account_id)
                    business = stored.get_group(conn, "business", stored.Business)
                    if not business.name or (display_name and business.name == name):
                        stored.put_group(conn, "business", stored.Business(name=display_name or name))
                SettingsStore(conn).create()
            finally:
                conn.close()
        _ready.add(done)


def _open(settings: Settings, name: str) -> sqlite3.Connection:
    ensure_account(settings, name)
    with account(name):
        conn: sqlite3.Connection = connect(settings.database_path)
        return conn


# ---------------------------------------------------------------------------- people


def upsert_user(conn: sqlite3.Connection, hub_id: str, email: str, name: str, role: str) -> tuple[str, bool]:
    """Call inside a transaction. (their id, whether they're new here)."""
    email = email.strip().lower()
    row = conn.execute("SELECT * FROM users WHERE hub_user_id = ?", (hub_id,)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if row is None:
        user_id = new_id("user")
        conn.execute(
            "INSERT INTO users (id, email, name, role, password_hash, created_at, hub_user_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, email, name, role, NO_LOCAL_PASSWORD, now(), hub_id),
        )
        return user_id, True
    user_id = str(row["id"])
    wanted = (hub_id, email, name or row["name"], role, 1)
    if (row["hub_user_id"], row["email"], row["name"], row["role"], row["active"]) != wanted:
        clash = conn.execute("SELECT 1 FROM users WHERE email = ? AND id != ?", (email, user_id)).fetchone()
        conn.execute(
            "UPDATE users SET hub_user_id = ?, email = ?, name = ?, role = ?, active = 1 WHERE id = ?",
            (hub_id, row["email"] if clash else email, wanted[2], role, user_id),
        )
    return user_id, not row["active"]


def switch_off(conn: sqlite3.Connection, user_id: str) -> None:
    conn.execute("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def give_mailbox(server: MailServer, conn: sqlite3.Connection, user_id: str, hub_id: str = "") -> None:
    """Their mailbox, made (or switched back on). Quietly waits when the account's domain isn't
    chosen yet: choosing it makes everyone's (api/settings.put_domain → make_missing). Someone
    invited with an address chosen in the hub gets that one, and the limits chosen with it."""
    mine = mailboxes.of_user(conn, user_id)
    try:
        if mine is None:
            if stored.get_group(conn, "mail", stored.MailDomain).domain:
                with transaction(conn):
                    held = invite_options.claim(conn, hub_id) if hub_id else None
                made = None
                if held is not None and held["local_part"]:
                    try:
                        made = mailboxes.create_person(
                            server, conn, user_id, held["local_part"], held["domain_id"]
                        )
                    except ProblemError as exc:  # taken since, or the domain's gone: the usual one
                        log.warning(
                            "Couldn't use the address chosen for %s: %s", user_id, exc.detail or exc.title
                        )
                if made is None:
                    made = mailboxes.create_person(server, conn, user_id)
                if held is not None:
                    with transaction(conn):
                        own_addresses.set_limits(
                            conn, made, own_domains=held["own_domains_max"],
                            own_addresses=held["own_addresses_max"],
                        )  # fmt: skip
        elif mine["status"] == "disabled":
            mailboxes.enable(server, conn, mine["id"])
    except ProblemError as exc:
        log.warning("No mailbox yet for %s: %s", user_id, exc.detail or exc.title)


def take_mailbox(server: MailServer, conn: sqlite3.Connection, user_id: str) -> None:
    mine = mailboxes.of_user(conn, user_id)
    if mine is not None:
        try:
            mailboxes.disable(server, conn, mine["id"])
        except ProblemError as exc:
            log.warning("Couldn't switch off %s: %s", mine["local_part"], exc.detail or exc.title)


def make_missing(server: MailServer, conn: sqlite3.Connection) -> int:
    """Everyone with Inbox who has no mailbox yet gets one (after the domain is chosen)."""
    made = 0
    for row in conn.execute(
        "SELECT u.id FROM users u LEFT JOIN mailboxes m ON m.user_id = u.id AND m.kind = 'person'"
        " WHERE u.active = 1 AND m.id IS NULL ORDER BY u.role = 'owner' DESC, u.created_at"
    ).fetchall():
        try:
            mailboxes.create_person(server, conn, row["id"])
            made += 1
        except ProblemError as exc:
            log.warning("No mailbox made for %s: %s", row["id"], exc.detail or exc.title)
    return made


def _token(conn: sqlite3.Connection, name: str, hub_id: str) -> str | None:
    key = stored.get_value(conn, SESSION_KEY)
    if not key:
        return None
    return "hub." + hmac.new(bytes.fromhex(key), f"{name}:{hub_id}".encode(), hashlib.sha256).hexdigest()


def _settled_token(
    conn: sqlite3.Connection, name: str, hub_id: str, who: tuple[str, str, str], csrf: str
) -> str | None:
    token = _token(conn, name, hub_id)
    if token is None:
        return None
    row = conn.execute(
        "SELECT email, name, role, active FROM users WHERE hub_user_id = ?", (hub_id,)
    ).fetchone()
    email, person, role = who
    if (
        row is None
        or (row["email"], row["role"], row["active"]) != (email, role, 1)
        or (person and row["name"] != person)
    ):
        return None
    session = conn.execute(
        "SELECT csrf_token, expires_at FROM sessions WHERE token_hash = ?", (accounts.token_hash(token),)
    ).fetchone()
    if session is None or session["csrf_token"] != csrf:
        return None
    if datetime.fromisoformat(session["expires_at"]) < datetime.now(UTC) + timedelta(days=1):
        return None
    return token


def session_for(settings: Settings, server: MailServer, name: str, headers: dict[str, str]) -> str | None:
    hub_id = headers.get("x-studio-user", "")
    if not hub_id:
        return None
    email = headers.get("x-studio-email", "").strip().lower()
    person = unquote(headers.get("x-studio-name", ""))
    role = _role(headers.get("x-studio-role", "user"))
    csrf = headers.get("x-studio-csrf", "") or secrets.token_urlsafe(24)
    conn = _open(settings, name)
    try:
        settled = _settled_token(conn, name, hub_id, (email, person, role), csrf)
        if settled:
            return settled
        with transaction(conn):
            user_id, new = upsert_user(conn, hub_id, email, person, role)
            if not stored.get_value(conn, SESSION_KEY):
                stored.put_value(conn, SESSION_KEY, secrets.token_hex(32))
            token = _token(conn, name, hub_id)
            assert token is not None
            hashed = accounts.token_hash(token)
            moment = datetime.now(UTC)
            row = conn.execute("SELECT csrf_token FROM sessions WHERE token_hash = ?", (hashed,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at,"
                    " last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        hashed,
                        user_id,
                        csrf,
                        _iso(moment),
                        _iso(moment + accounts.SESSION_LIFETIME),
                        _iso(moment),
                    ),
                )
                conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_iso(moment), user_id))
            else:
                conn.execute(
                    "UPDATE sessions SET user_id = ?, csrf_token = ?, expires_at = ? WHERE token_hash = ?",
                    (user_id, csrf, _iso(moment + accounts.SESSION_LIFETIME), hashed),
                )
        if new or mailboxes.of_user(conn, user_id) is None:
            with account(name):
                give_mailbox(server, conn, user_id)
    finally:
        conn.close()
    return token


# ---------------------------------------------------------------------------- the gateway

_HUB_DOES = [
    (frozenset({"POST", "PUT", "DELETE"}), re.compile(r"^/api/v1/auth/(setup|login|logout|password)$")),
    (frozenset({"POST", "PATCH", "PUT", "DELETE"}), re.compile(r"^/api/v1/users(/.*)?$")),
]


def hub_does(method: str, path: str) -> bool:
    return any(method in methods and pattern.match(path) for methods, pattern in _HUB_DOES)


def _strip_sign_in_cookies(raw: str) -> str:
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:
        return ""
    return "; ".join(f"{k}={m.coded_value}" for k, m in jar.items() if k != accounts.SESSION_COOKIE)


OUTSIDE_PATHS = (
    "/api/v1/health",
    "/_studio",
    "/_passwords_sso/",  # Passwords' own vault, from inside the container (passwords_sso.py)
    "/.well-known/",
    "/mail/config-v1.1.xml",
    "/autodiscover/",
    "/Autodiscover/",
    "/dav/",
)
"""Reached without the base path: the hub's calls, the health check, and what the hub's Caddy sends
from mail.<domain>, autoconfig.<domain> and autodiscover.<domain> (Let's Encrypt, mail apps, and
WebDAV/CalDAV for desktops and phones),
which come with no account: those answer from the address asked about. Passwords' sign-in
calls name their account in the path."""


class HubScope:
    """Inside the base path: every request is for the account the gateway names, as the person
    it names, if any."""

    def __init__(self, app: ASGIApp, settings: Settings, server: MailServer) -> None:
        self.app = app
        self.settings = settings
        self.server = server

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        root: str = scope.get("root_path", "")
        if root and path.startswith(root + "/"):
            path = path[len(root) :]
        if studio_path(path) or path == "/api/v1/health":
            return await self.app(scope, receive, send)
        if not root and path.startswith(OUTSIDE_PATHS):
            return await self.app(scope, receive, send)
        if hub_does(scope.get("method", "GET"), path):
            await problems.send(
                send, 409, "managed-by-studiohub", "Managed in StudioHub",
                "Signing in, passwords and people are looked after in StudioHub.",
            )  # fmt: skip
            return None
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        name = headers.get("x-studio-account", "")
        account_id = headers.get("x-studio-account-id", "")
        if not ACCOUNT_NAME.match(name) or not ACCOUNT_ID.match(account_id):
            await problems.send(send, 404, "no-account", "No account", "Open Inbox from StudioHub.")
            return None
        await run_in_threadpool(ensure_account, self.settings, name, account_id)
        token = None
        if not headers.get("authorization"):
            token = await run_in_threadpool(session_for, self.settings, self.server, name, headers)
        cookies = _strip_sign_in_cookies(headers.get("cookie", ""))
        if token:
            ours = f"{accounts.SESSION_COOKIE}={token}"
            cookies = f"{cookies}; {ours}" if cookies else ours
        raw = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"cookie"]
        if cookies:
            raw.append((b"cookie", cookies.encode("latin-1")))
        reset = CURRENT_ACCOUNT.set(name)
        try:
            await self.app(dict(scope, headers=raw), receive, send)
        finally:
            CURRENT_ACCOUNT.reset(reset)
        return None


# ---------------------------------------------------------------------------- background work


class Workers:
    def __init__(self, settings: Settings, make: Callable[[Settings], Any]) -> None:
        self.settings = settings
        self.make = make
        self.workers: dict[str, Any] = {}

    def tick(self) -> int:
        ran = 0
        for name in self.settings.hub_accounts():
            with account(name):
                try:
                    worker = self.workers.get(name)
                    if worker is None:
                        worker = self.workers[name] = self.make(self.settings)
                    ran += int(worker.tick())
                except Exception:
                    log.exception("Background work failed for account %s", name)
        return ran

    def run(self, stop: threading.Event, idle_seconds: float = 5.0) -> None:
        log.info("Worker started (every StudioHub account)")
        while not stop.is_set():
            self.tick()
            stop.wait(idle_seconds)
        log.info("Worker stopped")


# ---------------------------------------------------------------------------- the hub's calls


def hub_keys(settings: Settings) -> HubKeys:
    return HubKeys(settings.hub_url, SLUG, lambda url: _get_json(url))


def report_started(settings: Settings) -> None:
    _report_started(SLUG, __version__, settings.hub_url, settings.app_credential)


class UserDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: Annotated[str, Field(min_length=1, max_length=100)]
    userName: Annotated[str, Field(min_length=3, max_length=320)]
    name: dict[str, str] = Field(default_factory=dict)
    active: bool = True
    role: str = "user"
    options: dict[str, Any] = Field(default_factory=dict, alias="urn:studioapps:options")
    """What the Owner chose in the hub's Add someone box (invite_options.py). Held here already."""


class InviteCheck(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: Annotated[str, Field(min_length=1, max_length=100)]
    values: dict[str, Any] = Field(default_factory=dict)


class Provision(BaseModel):
    model_config = ConfigDict(extra="ignore")
    account_id: Annotated[str, Field(min_length=5, max_length=40)]
    name: Annotated[str, Field(max_length=200)] = ""


class Revoke(BaseModel):
    model_config = ConfigDict(extra="ignore")
    user_id: str = ""


class SettingsDocument(BaseModel):
    """What the hub sends of its Business settings (PUT /_studio/accounts/{a}/settings)."""

    model_config = ConfigDict(extra="ignore")
    version: int = 0
    settings: dict[str, Any] = Field(default_factory=dict)


def relay_from_hub(sending: dict[str, Any]) -> stored.Relay | None:
    """The hub's sending section as Inbox's relay, when it's an SMTP server with its password.
    (The hub sends passwords only to the apps allowed them; see docs/StudioHub-changes.md.)"""
    smtp = sending.get("smtp") or {}
    if sending.get("method") != "smtp" or not smtp.get("host") or not smtp.get("password"):
        return None
    return stored.Relay(
        host=str(smtp["host"]),
        port=int(smtp.get("port") or 587),
        security={"tls": "tls", "none": "none"}.get(str(smtp.get("security")), "starttls"),  # type: ignore[arg-type]
        username=str(smtp.get("username") or ""),
        password=str(smtp["password"]),
        from_hub=True,
    )


def studio_router(settings: Settings, keys: HubKeys, server: MailServer) -> APIRouter:
    router = APIRouter(prefix="/_studio", include_in_schema=False)

    def hub_call(authorization: Annotated[str | None, Header()] = None) -> dict[str, Any]:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise ProblemError(401, "bad-token", "StudioHub's signed token is missing", None)
        return keys.verify(token)

    signed = [Depends(hub_call)]

    @router.get("/manifest")
    def manifest() -> dict[str, Any]:
        return MANIFEST

    @router.get("/health")
    def health() -> dict[str, Any]:
        status = server.status()
        return {
            "status": "ok" if status.get("answering") else "degraded",
            "version": __version__,
            "mail_server": status,
        }

    @router.post("/accounts/{name}/provision", dependencies=signed)
    def provision(name: str, body: Provision) -> dict[str, Any]:
        if not ACCOUNT_ID.match(body.account_id):
            raise ProblemError(422, "bad-account", "Not an account id", None)
        ensure_account(settings, name, body.account_id, body.name.strip())
        return {"account": name, "provisioned": True}

    @router.post("/accounts/{name}/deprovision", status_code=204, dependencies=signed)
    def deprovision(name: str) -> Response:
        # Mail keeps arriving and is kept until the account itself is deleted.
        return Response(status_code=204)

    @router.put("/accounts/{name}/users/{user_id}", dependencies=signed)
    def put_user(name: str, user_id: str, body: UserDocument) -> dict[str, Any]:
        conn = _open(settings, name)
        try:
            with account(name):
                with transaction(conn):
                    local_id, _new = upsert_user(
                        conn, user_id, body.userName, body.name.get("formatted", ""), _role(body.role)
                    )
                    if not body.active:
                        switch_off(conn, local_id)
                if body.active:
                    give_mailbox(server, conn, local_id, user_id)
                else:
                    take_mailbox(server, conn, local_id)
        finally:
            conn.close()
        return {"id": local_id}

    @router.delete("/accounts/{name}/users/{user_id}", status_code=204, dependencies=signed)
    def delete_user(name: str, user_id: str) -> Response:
        """They no longer have Inbox: their mailbox is switched off and its mail kept, until the
        Owner chooses (Mailboxes) to forward it and delete it."""
        conn = _open(settings, name)
        try:
            with account(name):
                row = conn.execute(
                    "SELECT id FROM users WHERE hub_user_id = ? AND active = 1", (user_id,)
                ).fetchone()
                if row is not None:
                    with transaction(conn):
                        switch_off(conn, row["id"])
                    take_mailbox(server, conn, row["id"])
        finally:
            conn.close()
        return Response(status_code=204)

    @router.post("/accounts/{name}/sessions/revoke", status_code=204, dependencies=signed)
    def revoke(name: str, body: Revoke | None = None) -> Response:
        if body and body.user_id:
            conn = _open(settings, name)
            try:
                with transaction(conn):
                    conn.execute(
                        "DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE hub_user_id = ?)",
                        (body.user_id,),
                    )
            finally:
                conn.close()
        return Response(status_code=204)

    @router.post("/accounts/{name}/sync", dependencies=signed)
    def sync(name: str) -> dict[str, Any]:
        if not settings.hub_url or not settings.app_credential:
            raise ProblemError(409, "no-hub", "STUDIO_HUB_URL and STUDIO_APP_CREDENTIAL aren't set", None)
        listed = _get_json(
            f"{settings.hub_url}/_hub/api/apps/{SLUG}/accounts/{quote(name)}/users", settings.app_credential
        )
        found = [UserDocument.model_validate(u) for u in listed.get("users", [])]
        conn = _open(settings, name)
        try:
            with account(name):
                with transaction(conn):
                    keep = {
                        upsert_user(conn, p.id, p.userName, p.name.get("formatted", ""), _role(p.role))[0]
                        for p in found
                        if p.active
                    }
                    gone = [
                        r["id"]
                        for r in conn.execute(
                            "SELECT id FROM users WHERE hub_user_id IS NOT NULL AND active = 1"
                        )
                        if r["id"] not in keep
                    ]
                    for user_id in gone:
                        switch_off(conn, user_id)
                for user_id in keep:
                    give_mailbox(server, conn, user_id)
                for user_id in gone:
                    take_mailbox(server, conn, user_id)
        finally:
            conn.close()
        return {"users": len(keep)}

    @router.get("/accounts/{name}/settings", dependencies=signed)
    def get_shared_settings(name: str) -> dict[str, Any]:
        conn = _open(settings, name)
        try:
            store = SettingsStore(conn)
            store.create()
            return {"settings": {s: store.get(s).model_dump(mode="json") for s in MANIFEST["uses_settings"]}}
        finally:
            conn.close()

    @router.put("/accounts/{name}/settings", dependencies=signed)
    def put_shared_settings(name: str, body: SettingsDocument) -> dict[str, Any]:
        """The hub's Business settings: the business name, and sending, which becomes the
        account's relay (shown locked in Inbox, "Change in StudioHub")."""
        conn = _open(settings, name)
        try:
            with account(name):
                store = SettingsStore(conn)
                store.create()
                with transaction(conn):
                    store.apply_from_hub(body.settings, version=body.version)
                    profile = body.settings.get("profile") or {}
                    if profile.get("business_name"):
                        stored.put_group(
                            conn, "business", stored.Business(name=str(profile["business_name"]))
                        )
                    relay = relay_from_hub(body.settings.get("sending") or {})
                    current = stored.get_group(conn, "relay", stored.Relay)
                    changed = relay is not None and relay != current
                    if changed and relay is not None:
                        stored.put_group(conn, "relay", relay)
                if changed:
                    server.apply_relay(conn)
                # The primary domain is the hub's (docs/Domains-Design.md §4).
                hub_domain = domains.domain_from_hub(body.settings)
                if hub_domain:
                    try:
                        domains.set_from_hub(server, conn, hub_domain)
                        make_missing(server, conn)
                    except ProblemError as exc:
                        log.warning(
                            "Couldn't use StudioHub's domain %s: %s", hub_domain, exc.detail or exc.title
                        )
        finally:
            conn.close()
        return {"version": body.version}

    # The Demo module's sample business (demo.py; StudioHub README "Demo accounts").

    @router.get("/accounts/{name}/demo", dependencies=signed)
    def demo_status(name: str) -> dict[str, Any]:
        from . import demo

        conn = _open(settings, name)
        try:
            with account(name):
                return {"empty": demo.is_empty(server, conn), "format": demo.FORMAT}
        except (JmapError, MailServerDown) as exc:
            raise mailboxes.problem_from(exc) from None
        finally:
            conn.close()

    @router.post("/accounts/{name}/demo/load", dependencies=signed)
    def demo_load(name: str, body: dict[str, Any]) -> dict[str, Any]:
        """Sets up the sample mailboxes and places their mail. Without `replace` the account must be empty."""
        from . import demo

        conn = _open(settings, name)
        try:
            with account(name):
                if body.get("replace"):
                    demo.clear(server, conn)
                elif not demo.is_empty(server, conn):
                    raise ProblemError(409, "not-empty", "This account already has mail", None)
                try:
                    return demo.load(server, conn, body)
                except (demo.DemoError, KeyError, TypeError, ValueError) as exc:
                    raise ProblemError(422, "bad-demo", "The sample data isn't valid", str(exc)) from exc
                except (JmapError, MailServerDown) as exc:
                    raise mailboxes.problem_from(exc) from None
        finally:
            conn.close()

    @router.post("/accounts/{name}/answers/{question}")
    def answer(
        name: str,
        question: str,
        body: dict[str, Any],
        claims: dict[str, Any] = Depends(hub_call),  # noqa: B008  (a closure: Annotated can't name it)
    ) -> dict[str, Any]:
        """Another app asking, through the hub (booked.py). `from` names it."""
        conn = _open(settings, name)
        try:
            with account(name):
                return booked.answer(server, conn, question, body, str(claims.get("from") or ""))
        finally:
            conn.close()

    @router.get("/accounts/{name}/invite-options", dependencies=signed)
    def invite_fields(name: str, person: str = "", email: str = "") -> dict[str, Any]:
        """The fields the hub's Add someone box shows for Inbox."""
        conn = _open(settings, name)
        try:
            return {"fields": invite_options.fields(conn, person[:200], email[:320])}
        finally:
            conn.close()

    @router.post("/accounts/{name}/invite-options/check", dependencies=signed)
    def invite_check(name: str, body: InviteCheck) -> dict[str, Any]:
        """Problems with what was chosen, or the address held for the person being invited."""
        conn = _open(settings, name)
        try:
            with account(name):
                return invite_options.check(conn, body.user_id, body.values)
        finally:
            conn.close()

    @router.get("/accounts/{name}/stats", dependencies=signed)
    def stats(name: str) -> dict[str, Any]:
        conn = _open(settings, name)
        try:
            count = conn.execute("SELECT COUNT(*) FROM mailboxes WHERE status = 'active'").fetchone()[0]
            leaving = conn.execute("SELECT COUNT(*) FROM mailboxes WHERE status = 'forwarding'").fetchone()[0]
        finally:
            conn.close()
        return {"stats": {"mailboxes": count, "leaving": leaving}}

    @router.get("/accounts/{name}/attention", dependencies=signed)
    def attention(name: str, user: str = "") -> dict[str, Any]:
        from .worker import attention as needs

        conn = _open(settings, name)
        try:
            items = needs(conn)
        finally:
            conn.close()
        return {"items": [{**i, "link": f"{settings.base_path}{i['link']}", "count": 1} for i in items]}

    @router.get("/accounts/{name}/local-users", dependencies=signed)
    def local_users(name: str) -> dict[str, Any]:
        conn = _open(settings, name)
        try:
            rows = conn.execute(
                "SELECT id, email, name, role FROM users"
                " WHERE active = 1 AND hub_user_id IS NULL AND password_hash != ? ORDER BY created_at",
                (NO_LOCAL_PASSWORD,),
            ).fetchall()
        finally:
            conn.close()
        return {
            "data": [{"id": r["id"], "email": r["email"], "name": r["name"], "role": r["role"]} for r in rows]
        }

    @router.delete("/accounts/{name}/local-users/{local_id}", status_code=204, dependencies=signed)
    def delete_local(name: str, local_id: str) -> Response:
        conn = _open(settings, name)
        try:
            with transaction(conn):
                changed = conn.execute(
                    "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash != ?",
                    (NO_LOCAL_PASSWORD, local_id, NO_LOCAL_PASSWORD),
                ).rowcount
                if changed:
                    conn.execute("DELETE FROM sessions WHERE user_id = ?", (local_id,))
        finally:
            conn.close()
        return Response(status_code=204 if changed else 404)

    return router
