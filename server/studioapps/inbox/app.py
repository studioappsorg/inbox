"""Application factory."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from starlette.types import ASGIApp, Receive, Scope, Send
from studioapps.hub import GatewayOnly

from . import (
    __version__,
    dav,
    devices,
    errors,
    hub,
    links_page,
    passwords,
    passwords_mail,
    passwords_sso,
    public,
    web,
)
from .accounts import LoginThrottle
from .api import auth, mail, mailboxes, me, system, users
from .api import calendar as calendar_api
from .api import contacts as contacts_api
from .api import domains as domains_api
from .api import files as files_api
from .api import notes as notes_api
from .api import passwords_sso as passwords_sso_api
from .api import settings as settings_api
from .config import Settings
from .db import migrate
from .passwords_proxy import PasswordsProxy
from .server import MailServer
from .worker import Worker

log = logging.getLogger("inbox")

_OUTSIDE = hub.OUTSIDE_PATHS


class BasePath:
    """Behind StudioHub the app lives under a path (/inbox): it's the request's root_path. Anything
    outside it goes to the app's start, except the hub's own calls and the health check."""

    def __init__(self, app: ASGIApp, base: str) -> None:
        self.app = app
        self.base = base

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and self.base:
            path: str = scope["path"]
            if path.startswith(self.base + "/"):
                scope = {**scope, "root_path": self.base}
            elif scope["type"] == "http" and not path.startswith(_OUTSIDE):
                response = Response(status_code=307, headers={"Location": self.base + "/"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


LOOPBACK = frozenset({"127.0.0.1", "::1"})


class GatewayOrLocalSignIn(GatewayOnly):
    """Behind StudioHub only the hub's gateway may reach Inbox, except: Passwords' own vault, in
    this container, signing someone in (passwords_sso.py). It calls 127.0.0.1 with the account in
    the path, so those paths answer it, and nothing else, from here alone."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        peer = (scope.get("client") or ("", 0))[0]
        path: str = scope.get("path", "")
        if scope["type"] == "http" and peer in LOOPBACK and path.startswith(f"{passwords_sso.INTERNAL}/"):
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


def create_app(settings: Settings | None = None, server: MailServer | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    server = server or MailServer(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.hub:
            for name in settings.hub_accounts():
                hub.ensure_account(settings, name)
            threading.Thread(target=hub.report_started, args=(settings,), daemon=True).start()
        else:
            applied = migrate(settings)
            if applied:
                log.info("Applied migrations: %s", ", ".join(applied))
        # The mail server starts beside the web server; setting it up waits for it in a thread,
        # so Inbox answers (and shows "starting") straight away.
        threading.Thread(target=server.start, name="mail-server-start", daemon=True).start()
        stop = threading.Event()
        thread = None
        if settings.run_worker:
            runner: Worker | hub.Workers = (
                hub.Workers(settings, lambda s: Worker(s, server))
                if settings.hub
                else Worker(settings, server)
            )
            thread = threading.Thread(target=runner.run, args=(stop,), name="inbox-worker", daemon=True)
            thread.start()
        yield
        app.state.vaults.stop()
        passwords_mail.stop()
        stop.set()
        if thread is not None:
            thread.join(timeout=30)
        server.stop()

    app = FastAPI(
        title="Inbox API",
        version=__version__,
        summary="Mailboxes and webmail for small businesses.",
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.mail = server
    app.state.login_throttle = LoginThrottle()
    app.state.setup_links = devices.SetupLinks()
    app.state.vaults = passwords.VAULTS
    passwords_mail.use(server)
    errors.install(app)

    @app.middleware("http")
    async def protect(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """The app can't be put in someone else's frame (clickjacking); behind StudioHub only the
        hub's own pages may frame it."""
        response = await call_next(request)
        frame_options, ancestors = ("SAMEORIGIN", "'self'") if settings.hub else ("DENY", "'none'")
        response.headers.setdefault("X-Frame-Options", frame_options)
        response.headers.setdefault("Content-Security-Policy", f"frame-ancestors {ancestors}")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response

    v1 = APIRouter(prefix="/api/v1")
    for module in (
        system,
        auth,
        users,
        settings_api,
        domains_api,
        mailboxes,
        mail,
        me,
        calendar_api,
        files_api,
        notes_api,
        contacts_api,
        passwords_sso_api,
    ):
        v1.include_router(module.router)
    v1.include_router(mailboxes.exports_router)
    app.include_router(v1)
    app.include_router(public.router)
    app.include_router(links_page.router)
    app.include_router(dav.router)
    app.include_router(passwords_sso_api.internal)  # Passwords' vault signing people in
    if settings.hub:
        app.include_router(hub.studio_router(settings, hub.hub_keys(settings), server))
    app.include_router(web.router)  # last: it answers every other GET with the web app
    # /passwords/…: Vaultwarden (inside the hub's scope, so it's the right account's).
    app.add_middleware(PasswordsProxy, settings=settings, vaults=app.state.vaults)
    if settings.hub:
        app.add_middleware(hub.HubScope, settings=settings, server=server)
    if settings.base_path:
        app.add_middleware(BasePath, base=settings.base_path)
    if settings.hub:
        from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=list(settings.gateway_ips))
        app.add_middleware(
            GatewayOrLocalSignIn,
            name="Inbox",
            gateway_ips=settings.gateway_ips,
            problems=errors.problems,
            open_paths=["/api/v1/health"],
        )
    return app
