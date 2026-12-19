"""/s/<token>: a file or folder shared with anyone who has the link (links.py), opened without
signing in. A file: its name, size, a preview of a picture, and Download. A folder: what's in it,
with its folders to open and its files to download, and Download all as a zip.

Only what the link is for is reachable: every folder opened and file downloaded is checked to be
the shared one or inside it. The pages run no script.
"""

from __future__ import annotations

import html
import sqlite3
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from . import files, links
from .api.files import SAFE_TO_SHOW, _disposition
from .config import Settings
from .db import connect
from .server import NotReady
from .stalwart.client import JmapError, MailServerDown

router = APIRouter(include_in_schema=False)

HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
}
PAGE_POLICY = "; ".join(
    (
        "default-src 'none'",
        "img-src 'self'",
        "style-src 'unsafe-inline'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    )
)

STYLE = """
:root { color-scheme: light dark; --bg: #f6f4ee; --card: #fffdf8; --text: #1f2430; --muted: #687083;
  --line: #e4e0d6;
  --accent: #2f5d8a; --accent-text: #fff; --hover: #f0ede4; }
@media (prefers-color-scheme: dark) { :root { --bg: #0f1522; --card: #151c2c; --text: #e7eaf0;
  --muted: #9aa3b5;
  --line: #273148; --accent: #6b9fd6; --accent-text: #0f1522; --hover: #1c2538; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
.top { display: flex; align-items: center; gap: 8px; padding: 14px 24px; font-weight: 800;
  font-size: 17px; }
.top svg { width: 21px; height: 21px; fill: none; stroke: var(--accent); stroke-width: 2;
  stroke-linecap: round; stroke-linejoin: round; }
main { max-width: 900px; margin: 12px auto 40px; padding: 0 16px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 22px 24px; }
h1 { margin: 0; font-size: 21px; overflow-wrap: anywhere; }
.muted { color: var(--muted); }
.ic { width: 1.15em; height: 1.15em; vertical-align: -0.2em; fill: none; stroke: var(--accent);
  stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.head { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px;
  margin-bottom: 14px; }
.btn { display: inline-block; padding: 9px 18px; border-radius: 10px; background: var(--accent);
  color: var(--accent-text);
  font-weight: 700; text-decoration: none; white-space: nowrap; }
.btn:hover { filter: brightness(1.08); }
.crumbs { margin: 0 0 10px; font-size: 14px; }
.crumbs a, .name a { color: inherit; }
table { width: 100%; border-collapse: collapse; }
td { padding: 9px 6px; border-top: 1px solid var(--line); }
tr:hover td { background: var(--hover); }
.name { overflow-wrap: anywhere; }
.name a { text-decoration: none; }
.name a:hover { text-decoration: underline; }
.size { width: 100px; text-align: right; color: var(--muted); white-space: nowrap; }
.picture { display: block; max-width: 100%; max-height: 70vh; margin: 8px auto 0; border-radius: 8px; }
.empty { margin: 8px 0 0; }
.note { margin: 16px 0 0; font-size: 13px; }
"""

BRAND = (
    '<div class="top"><svg viewBox="0 0 24 24" aria-hidden="true">'
    '<rect x="2.5" y="5" width="19" height="14" rx="2.5"/><path d="m3.5 7 8.5 6.5L20.5 7"/></svg>Inbox</div>'
)


def _page(title: str, body: str, status: int = 200) -> HTMLResponse:
    page = (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{STYLE}</style></head>"
        f"<body>{BRAND}<main>{body}</main></body></html>"
    )
    return HTMLResponse(page, status_code=status, headers={**HEADERS, "Content-Security-Policy": PAGE_POLICY})


def _gone() -> HTMLResponse:
    return _page(
        "Link not available",
        '<div class="card"><h1>This link doesn\'t work any more</h1>'
        '<p class="muted">Whoever shared it may have turned the link off, or the file is no longer there. '
        "Ask them to send it again.</p></div>",
        404,
    )


def _down() -> HTMLResponse:
    return _page(
        "Try again soon",
        '<div class="card"><h1>Not available just now</h1><p class="muted">Try again in a minute.</p></div>',
        503,
    )


_ICONS = {
    "folder": '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2h-13'
    'a2 2 0 0 1-2-2z"/>',
    "picture": '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><circle cx="9" cy="9.5" r="1.7"/>'
    '<path d="m4 17.5 4.5-4.5 3.5 3.5 2.5-2.5 5.5 5"/>',
    "pdf": '<path d="M6 3.5h8.5l4.5 4.5v12.5H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z"/>'
    '<path d="M14 3.5V8.5h5M8.5 16.5v-4h1.5a1.3 1.3 0 0 1 0 2.6H8.5"/>',
    "file": '<path d="M6 3.5h8.5l4.5 4.5v12.5H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z"/><path d="M14 3.5V8.5h5"/>',
}
"""The same line icons as the app (web/src/icons.tsx), one colour: the page's accent."""


def _svg(name: str) -> str:
    return f'<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">{_ICONS[name]}</svg>'


def _icon(n: dict[str, Any]) -> str:
    if n["folder"]:
        return _svg("folder")
    t = str(n.get("type") or "")
    if t.startswith("image/"):
        return _svg("picture")
    if t == "application/pdf":
        return _svg("pdf")
    return _svg("file")


class _Open:
    """The link and the database, while a request uses them."""

    def __init__(self, request: Request, token: str) -> None:
        settings: Settings = request.app.state.settings
        self.conn: sqlite3.Connection = connect(settings.database_path)
        self.shared = links.resolve(self.conn, request.app.state.mail, token)

    def close(self) -> None:
        self.conn.close()


def _within(s: links.Shared, item: str) -> bool:
    return files.inside(s.box, s.space, item, s.item)


def _base(token: str) -> str:
    return f"/s/{quote(token)}"


@router.get("/s/{token}")
def shared_page(token: str, request: Request) -> Response:
    return _show(request, token, None)


@router.get("/s/{token}/f/{item}")
def shared_folder(token: str, item: str, request: Request) -> Response:
    return _show(request, token, item)


def _show(request: Request, token: str, item: str | None) -> Response:
    opened = _Open(request, token)
    try:
        s = opened.shared
        if s is None:
            return _gone()
        root = files.node(s.box, f"{s.space}.{s.item}")
        if item is None or item == s.item:
            return _show_root(token, s, root)
        if not _within(s, item):
            return _gone()
        here = files.node(s.box, f"{s.space}.{item}")
        if not here["folder"]:
            return _gone()
        return _folder(token, s, root, here)
    except files.FilesProblem:
        return _gone()
    except (JmapError, MailServerDown, NotReady):
        return _down()
    finally:
        opened.close()


def _show_root(token: str, s: links.Shared, root: dict[str, Any]) -> Response:
    if root["folder"]:
        return _folder(token, s, root, root)
    base = _base(token)
    item = root["id"].split(".", 1)[1]
    name = html.escape(root["name"])
    picture = str(root.get("type") or "").split(";")[0] in {
        "image/png",
        "image/jpeg",
        "image/gif",
        "image/webp",
    }
    body = (
        f'<div class="card"><div class="head"><div><h1>{_icon(root)} {name}</h1>'
        f'<div class="muted">{files.size_text_any(int(root.get("size") or 0))}'
        f" · shared by {html.escape(s.owner)}</div></div>"
        f'<a class="btn" href="{base}/d/{quote(item)}">Download</a></div>'
        + (f'<img class="picture" src="{base}/d/{quote(item)}?show=1" alt="{name}">' if picture else "")
        + "</div>"
    )
    return _page(root["name"], body)


def _folder(token: str, s: links.Shared, root: dict[str, Any], here: dict[str, Any]) -> Response:
    base = _base(token)
    here_item = here["id"].split(".", 1)[1]
    listed = files.listing(s.box, here["id"], 0, 2000, "name")
    trail = list(listed["path"])
    start = next((i for i, c in enumerate(trail) if c["id"] == root["id"]), 0)
    crumbs = []
    for c in trail[start:]:
        c_item = c["id"].split(".", 1)[1]
        link = base if c_item == s.item else f"{base}/f/{quote(c_item)}"
        crumbs.append(f'<a href="{link}">{html.escape(c["name"])}</a>')
    rows = []
    for n in listed["data"]:
        n_item = n["id"].split(".", 1)[1]
        target = f"{base}/f/{quote(n_item)}" if n["folder"] else f"{base}/d/{quote(n_item)}"
        size = "" if n["folder"] else files.size_text_any(int(n.get("size") or 0))
        rows.append(
            f'<tr><td class="name"><a href="{target}">{_icon(n)} {html.escape(n["name"])}</a></td>'
            f'<td class="size">{size}</td></tr>'
        )
    table = f"<table>{''.join(rows)}</table>" if rows else '<p class="muted empty">This folder is empty.</p>'
    zip_link = f"{base}/zip" + ("" if here_item == s.item else f"?folder={quote(here_item)}")
    body = (
        f'<div class="card"><div class="head"><div><h1>{_svg("folder")} {html.escape(here["name"])}</h1>'
        f'<div class="muted">Shared by {html.escape(s.owner)}</div></div>'
        f'<a class="btn" href="{zip_link}">Download all</a></div>'
        + (f'<p class="crumbs">{" &rsaquo; ".join(crumbs)}</p>' if len(crumbs) > 1 else "")
        + table
        + '<p class="note muted">Click a file to download it.</p></div>'
    )
    return _page(here["name"], body)


@router.get("/s/{token}/d/{item}")
def shared_download(token: str, item: str, request: Request, show: bool = False) -> Response:
    opened = _Open(request, token)
    try:
        s = opened.shared
        if s is None or not (item == s.item or _within(s, item)):
            return _gone()
        name, content_type, size, stream = files.open_file(s.box, f"{s.space}.{item}")
    except files.FilesProblem:
        return _gone()
    except (JmapError, MailServerDown, NotReady):
        return _down()
    finally:
        opened.close()
    inline = (
        show
        and content_type.split(";")[0].strip().lower() in SAFE_TO_SHOW
        and content_type.startswith("image/")
    )

    def pieces() -> Iterator[bytes]:
        try:
            while chunk := stream.read(256 * 1024):
                yield chunk
        finally:
            stream.close()

    return StreamingResponse(
        pieces(),
        media_type=content_type if inline else "application/octet-stream",
        headers={
            **HEADERS,
            **({"Content-Length": str(size)} if size else {}),
            "Content-Disposition": _disposition("inline" if inline else "attachment", name),
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; sandbox",
        },
    )


@router.get("/s/{token}/zip")
def shared_zip(token: str, request: Request, folder: str = "") -> Response:
    opened = _Open(request, token)
    try:
        s = opened.shared
        if s is None:
            return _gone()
        item = folder or s.item
        if item != s.item and not _within(s, item):
            return _gone()
        here = files.node(s.box, f"{s.space}.{item}")
        data = files.zip_of(s.box, [f"{s.space}.{item}"])
    except files.FilesProblem:
        return _gone()
    except (JmapError, MailServerDown, NotReady):
        return _down()
    finally:
        opened.close()
    return Response(
        data,
        media_type="application/zip",
        headers={**HEADERS, "Content-Disposition": _disposition("attachment", f"{here['name']}.zip")},
    )
