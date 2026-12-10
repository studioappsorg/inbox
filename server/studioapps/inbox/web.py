"""Serves the built web app (`web/dist`) from the same server as the API.

Any path that isn't an API or public address and isn't a file in
the build gets `index.html`, so the app's own routes (/mail, /settings, …)
work on reload and from bookmarks.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import Settings

router = APIRouter(include_in_schema=False)
_RESERVED = ("api/", "p/", ".well-known/", "autodiscover/", "Autodiscover/", "_studio/")

_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>Inbox</title>
<p style="font:16px system-ui;margin:3em">The Inbox API is running, but the web app hasn't been built.
Run <code>npm run build</code> in <code>web/</code>, or use the Docker image.</p>"""


_index_cache: dict[tuple[str, float, str, bool], str] = {}


def _index(settings: Settings) -> str:
    """index.html told where the app lives. Behind StudioHub it also says so, and loads the
    hub's bar (switching apps, signing out), served by the hub at /_hub/bar.js."""
    path = settings.web_dir / "index.html"
    key = (str(path), path.stat().st_mtime, settings.base_path, settings.hub)
    if key not in _index_cache:
        base = settings.base_path
        tag = f'<base href="{base}/"><script>window.__BASE__={json.dumps(base)}</script>'
        if settings.hub:
            tag += '<script>window.__HUB__=true</script><script src="/_hub/bar.js" defer></script>'
        _index_cache.clear()
        _index_cache[key] = path.read_text(encoding="utf-8").replace("<head>", "<head>" + tag, 1)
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
    return HTMLResponse(_index(settings), headers={"Cache-Control": "no-cache"})
