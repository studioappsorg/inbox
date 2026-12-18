"""WebDAV, CalDAV and CardDAV, passed through to the mail server (design §4 phones, §5 desktops).

Finder (Go > Connect to Server), Windows Explorer (Map network drive), phones' calendar apps and
file apps reach https://mail.<domain>/dav/…, which the server's Caddy (or StudioHub's) sends here
like the rest of mail.<domain>. Inbox passes each request on to the mail server unchanged: the
app password does the signing in there, as it does for IMAP. Nothing is kept here.

- /dav/file/<address>/ files; /dav/cal/<address>/ calendars; /dav/card/<address>/ address books.
- /.well-known/caldav and /.well-known/carddav point apps at them.
"""

from __future__ import annotations

import tempfile
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse, Response, StreamingResponse

from .config import Settings

router = APIRouter(include_in_schema=False)

METHODS = [
    "GET", "HEAD", "PUT", "DELETE", "OPTIONS", "PROPFIND", "PROPPATCH", "MKCOL", "COPY", "MOVE",
    "LOCK", "UNLOCK", "REPORT", "ACL", "MKCALENDAR", "POST",
]  # fmt: skip
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
    "transfer-encoding", "upgrade", "host", "content-length",
}  # fmt: skip
CHUNK = 256 * 1024
IN_MEMORY = 8 * 1024 * 1024


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def _settings(request: Request) -> Settings:
    found: Settings = request.app.state.settings
    return found


@router.api_route("/.well-known/caldav", methods=["GET", "HEAD", "PROPFIND", "OPTIONS"])
def well_known_caldav() -> Response:
    return RedirectResponse("/dav/cal/", status_code=301)


@router.api_route("/.well-known/carddav", methods=["GET", "HEAD", "PROPFIND", "OPTIONS"])
def well_known_carddav() -> Response:
    return RedirectResponse("/dav/card/", status_code=301)


@router.api_route("/dav", methods=METHODS)
@router.api_route("/dav/{rest:path}", methods=METHODS)
async def dav(request: Request, rest: str = "") -> Response:
    base = _settings(request).jmap_url.rstrip("/")
    target = f"{base}/dav/{rest}" + (f"?{request.url.query}" if request.url.query else "")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP}
    if "destination" in headers:  # COPY and MOVE name where to, as a full address
        dest = headers["destination"]
        at = dest.find("/dav/")
        if at >= 0:
            headers["destination"] = base + dest[at:]
    # Big uploads go to disk on the way through, not into memory.
    body = tempfile.SpooledTemporaryFile(max_size=IN_MEMORY)  # noqa: SIM115 (closed when sent)
    size = 0
    async for chunk in request.stream():
        body.write(chunk)
        size += len(chunk)
    body.seek(0)
    if size or request.method in ("PUT", "POST", "PROPFIND", "PROPPATCH", "REPORT", "LOCK", "MKCALENDAR"):
        headers["Content-Length"] = str(size)
    outgoing = urllib.request.Request(
        target, data=body if size else None, headers=headers, method=request.method
    )
    try:
        answer = _opener.open(outgoing, timeout=120)
    except urllib.error.HTTPError as err:
        answer = err
    except (urllib.error.URLError, OSError):
        body.close()
        return Response("The mail server isn't answering", status_code=502)
    body.close()
    passed = {k: v for k, v in answer.headers.items() if k.lower() not in HOP_BY_HOP}
    if "Location" in passed:
        loc = passed["Location"]
        if loc.startswith(base):
            passed["Location"] = loc[len(base) :]

    def stream() -> Iterator[bytes]:
        try:
            while chunk := answer.read(CHUNK):
                yield chunk
        finally:
            answer.close()

    if request.method == "HEAD":
        answer.close()
        return Response(status_code=answer.status, headers=passed)
    return StreamingResponse(stream(), status_code=answer.status, headers=passed)
