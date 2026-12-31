"""Serves the built web app (`web/dist`) from the same server as the API.

Any path that isn't an API or public address and isn't a file in
the build gets `index.html`, so the app's own routes (/mail, /settings, …)
work on reload and from bookmarks.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .config import Settings

router = APIRouter(include_in_schema=False)
_RESERVED = ("api/", "p/", ".well-known/", "autodiscover/", "Autodiscover/", "_studio/")

_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Inbox</title>
<p style="font:16px system-ui;margin:3em">The Inbox API is running, but the web app hasn't been built.
Run <code>npm run build</code> in <code>web/</code>, or use the Docker image.</p>"""


_index_cache: dict[tuple[str, float, str, bool], tuple[str, str]] = {}

_INLINE = re.compile(r"<script>(.*?)</script>", re.S)


def policy(inline_scripts: list[str], hub: bool) -> str:
    """The Content Security Policy for the web app's page. Scripts only from Inbox's own address
    (and the few inline ones in the page itself, by their hash), so if anything ever slipped
    a script into a page it wouldn't run: My Vault, unlocked, lives in this page's memory.

    Pictures may come from anywhere over HTTPS, for the remote pictures in an email someone asks
    to see (shown in a frame that runs no scripts at all, which keeps this page's policy). Styles
    may be inline, as emails' are. The page may read back what it made itself (blob:, the files in a
    draft or note it has decrypted). WebAssembly for My Vault's passphrase (Argon2id)."""
    hashes = " ".join(
        f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in inline_scripts
    )
    ancestors = "'self'" if hub else "'none'"  # behind StudioHub, only the hub's own pages frame it
    return "; ".join(
        [
            "default-src 'self'",
            f"script-src 'self' 'wasm-unsafe-eval' {hashes}".strip(),
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob: https:",
            "font-src 'self' data: https:",
            "media-src 'self' data: blob:",
            "frame-src 'self' blob:",
            "worker-src 'self' blob:",
            "connect-src 'self' blob:",
            "object-src 'none'",
            "base-uri 'self'",
            "form-action 'self'",
            f"frame-ancestors {ancestors}",
        ]
    )


def _index(settings: Settings) -> tuple[str, str]:
    """index.html told where the app lives. Behind StudioHub it also says so, and loads the
    hub's bar (switching apps, signing out), served by the hub at /_hub/bar.js."""
    path = settings.web_dir / "index.html"
    key = (str(path), path.stat().st_mtime, settings.base_path, settings.hub)
    if key not in _index_cache:
        base = settings.base_path
        tag = (
            f'<base href="{base}/"><script>window.__BASE__={json.dumps(base)};'
            f"window.__VERSION__={json.dumps(__version__)}</script>"
        )
        if settings.hub:
            tag += '<script>window.__HUB__=true</script><script src="/_hub/bar.js" defer></script>'
        else:
            # Each person's look (Appearance, the top bar's palette button), before anything is drawn: behind
            # StudioHub the bar brings the hub's own copy of the same script.
            tag += '<script src="look.js"></script>'
            # Added to a phone's home screen, or installed on a computer, it opens as an app of its own
            # (behind StudioHub, the hub is what people open).
            tag += (
                '<link rel="manifest" href="manifest.webmanifest">'
                '<link rel="apple-touch-icon" href="apple-touch-icon.png">'
            )
        page = path.read_text(encoding="utf-8").replace("<head>", "<head>" + tag, 1)
        # Each version asks for its own script and styles, so a copy kept anywhere on the way (a proxy,
        # the browser) can't put an old one in a new page.
        for name in ('src="app.js"', 'href="styles.css"'):
            page = page.replace(name, f'{name[:-1]}?v={__version__}"')
        _index_cache.clear()
        _index_cache[key] = (page, policy(_INLINE.findall(page), settings.hub))
    return _index_cache[key]


@router.get("/{path:path}")
def web_app(path: str, request: Request) -> Response:
    if path.startswith(_RESERVED):
        raise StarletteHTTPException(404)  # answered as problem JSON like any other API 404
    settings: Settings = request.app.state.settings
    root = settings.web_dir
    index = root / "index.html"
    if not index.is_file():
        return HTMLResponse(_NOT_BUILT)

    candidate = (root / path).resolve()
    if path and candidate.is_file() and candidate.is_relative_to(root.resolve()):
        return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
    if path.startswith("chunks/"):
        raise StarletteHTTPException(404)  # a part of another version: not the page, as if it were one
    page, csp = _index(settings)
    return HTMLResponse(page, headers={"Cache-Control": "no-cache", "Content-Security-Policy": csp})
