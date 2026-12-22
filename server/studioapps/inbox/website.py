"""The root domain's website, when Inbox is on a subdomain of it (`Settings.site_hosts`):
inbox.wickedmail.email for the mail, wickedmail.email for the business's site.

Inbox answers for the root domain (www. goes on to it) from the `website` folder in its data
folder: the owner puts their own site there, as plain files. Until they do, three simple pages in
the business's look stand in: the home page (with a link to sign in to webmail), and the Terms and
Privacy policy pages the sign-in page links to, each saying it's still to be written.

Only the website is served on these names: nothing of the app (its API, the web app, phone set-up).
The installer adds the names to the shared Caddy, which gets their certificate.
"""

from __future__ import annotations

import html
import mimetypes
from pathlib import Path
from urllib.parse import urlsplit

from starlette.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send
from studioapps.settings import SettingsStore

from . import emaillook
from .config import Settings
from .db import connect
from .repositories import settings as stored

README = """This folder is the website at {site}.

Put your own site here as plain files: index.html for the home page, with its pictures and styles
beside it. A page called terms.html (or terms/index.html) is shown at {site}/terms, and so on.

Until there's an index.html, a simple page in your business's look is shown, with a link to sign
in to your webmail. The Terms and Privacy policy links on the sign-in page go to {site}/terms and
{site}/privacy unless you set other addresses in Inbox: Settings > Branding.
"""

_PLACEHOLDER_STYLE = """
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:flex;flex-direction:column;
font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;color:#e8e8ef;
background:radial-gradient(ellipse at 50% 35%,{glow} 0%,#121019 60%) #121019}
header{padding:28px 36px}header a{color:inherit;text-decoration:none;font-weight:700;font-size:20px;
display:inline-flex;align-items:center;gap:10px}header img{max-height:36px}
main{flex:1;display:grid;place-items:center;padding:24px}
.card{max-width:560px;width:100%;padding:44px;background:#1c1a24;border:1px solid #2e2b3a;border-radius:20px}
h1{margin:0 0 12px;font-size:30px}p{margin:0 0 16px;color:#b9b6c6}
.button{display:inline-block;margin-top:8px;padding:12px 26px;border-radius:10px;font-weight:600;
text-decoration:none;background:{accent};color:{ink}}
footer{padding:24px;text-align:center;font-size:14px;color:#8e8a9e}footer a{color:{link};margin:0 8px}
"""


def _glow(accent: str) -> str:
    try:
        r, g, b = (int(accent[i : i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        r, g, b = 70, 60, 140
    return f"rgba({r},{g},{b},.28)"


class Website:
    """The outermost layer when there are site names: those requests never reach the app."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.root = settings.site_hosts[0]
        self.hosts = set(settings.site_hosts)
        folder = settings.website_dir
        if not folder.exists():
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "README.txt").write_text(README.format(site=settings.site_url), encoding="utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            host = _host(scope)
            # The business's logo is served on these names too, so the site needn't fetch it from Inbox's.
            if host in self.hosts and not (host == self.root and scope["path"].startswith("/p/logo/")):
                await self.respond(scope, host)(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def respond(self, scope: Scope, host: str) -> Response:
        path: str = scope["path"]
        if host != self.root:  # www. and any others: on to the one address
            query = scope.get("query_string", b"").decode()
            return RedirectResponse(f"https://{self.root}{path}" + (f"?{query}" if query else ""), 301)
        if scope["method"] not in ("GET", "HEAD"):
            return Response("Not allowed", status_code=405, headers={"Allow": "GET, HEAD"})
        found = self.file(path)
        if found is not None:
            kind = mimetypes.guess_type(found.name)[0] or "application/octet-stream"
            return FileResponse(found, media_type=kind, headers={"X-Content-Type-Options": "nosniff"})
        page = path.strip("/")
        if page in ("", "terms", "privacy"):
            return self.placeholder(page)
        return self.placeholder("missing")

    def file(self, path: str) -> Path | None:
        """The owner's file for this path: as it is, or page.html, or page/index.html."""
        base = self.settings.website_dir.resolve()
        name = path.lstrip("/")
        for candidate in (name, f"{name}.html", f"{name}/index.html" if name else "index.html"):
            if not candidate or candidate.endswith("/"):
                continue
            target = (base / candidate).resolve()
            if target.is_relative_to(base) and target.is_file() and target.name != "README.txt":
                return target
        return None

    def placeholder(self, page: str) -> HTMLResponse:
        conn = connect(self.settings.database_path)
        try:
            look = emaillook.look(conn)
            domain = stored.get_group(conn, "mail", stored.MailDomain).domain or self.root
            store = SettingsStore(conn)
            store.create()
            # A dark page: the logo made for dark backgrounds, or none (the name instead).
            dark_logo = str(store.get("branding").logo_dark)
        finally:
            conn.close()
        name = html.escape(look.name or self.root)
        postmaster = f"postmaster@{html.escape(domain)}"
        webmail = html.escape(self.settings.public_url, quote=True)
        if page == "":
            title, body = (
                name,
                (
                    f"<h1>{name}</h1><p>Email at @{html.escape(domain)}.</p>"
                    f'<a class="button" href="{webmail}">Sign in to webmail</a>'
                ),
            )
        elif page in ("terms", "privacy"):
            what = "Terms of service" if page == "terms" else "Privacy policy"
            title, body = (
                what,
                (
                    f"<h1>{what}</h1><p>{name} hasn't published its {what.lower()} here yet.</p>"
                    f'<p>Questions? Email <a style="color:inherit"'
                    f' href="mailto:{postmaster}">{postmaster}</a>.</p>'
                ),
            )
        else:
            title, body = "Not found", "<h1>Not found</h1><p>There's no page at this address.</p>"
        logo = (
            f'<img src="{html.escape(urlsplit(dark_logo).path, quote=True)}" alt="{name}">'
            if dark_logo and not dark_logo.lower().endswith(".svg")
            else f"<span>{name}</span>"
        )
        light = emaillook.ink(look.accent) != "#ffffff"
        style = (
            _PLACEHOLDER_STYLE.replace("{glow}", _glow(look.accent))
            .replace("{accent}", look.accent)
            .replace("{ink}", emaillook.ink(look.accent))
            .replace("{link}", look.accent if light else "#c9c3ff")
        )
        page_html = (
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>'
            f"<style>{style}</style></head><body>"
            f'<header><a href="/">{logo}</a></header>'
            f'<main><div class="card">{body}</div></main>'
            f'<footer><a href="/terms">Terms</a><a href="/privacy">Privacy policy</a>'
            f'<a href="{webmail}">Webmail</a></footer></body></html>'
        )
        return HTMLResponse(
            page_html,
            status_code=404 if page == "missing" else 200,
            headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline';"
                " img-src 'self' https: data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-cache",
            },
        )


def _host(scope: Scope) -> str:
    for key, value in scope.get("headers", []):
        if key == b"host":
            host = str(value.decode("latin-1")).lower()
            return host.rsplit(":", 1)[0] if not host.startswith("[") else host
    return ""
