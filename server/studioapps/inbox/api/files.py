"""/api/v1/files: the signed-in person's files, their teams' and folders shared with them
(design §5). Ids are `<space>.<id>`; a space's top level is `<space>.`."""

from __future__ import annotations

import mimetypes
from collections.abc import Iterator
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import Field

from .. import files, links, mail, mailboxes
from ..deps import Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict
from ..server import NotReady
from ..stalwart.client import JmapError, MailServerDown
from .calendar import viewer

router = APIRouter(prefix="/files", tags=["Files"])

# What's shown in the browser rather than downloaded: never anything that could run there.
SAFE_TO_SHOW = (
    "image/png",
    "image/jpeg",
    "image/gif",
    "image/webp",
    "application/pdf",
    "text/plain",
    "text/csv",
)


def _guard(work: Any) -> Any:
    try:
        return work()
    except files.Clash as clash:
        raise ProblemError(409, "already-there", f"{clash.name} is already there", clash.existing) from None
    except files.FilesProblem as exc:
        raise ProblemError(422, "files", str(exc), None) from None
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


def _box(request: Request, conn: Db, person_id: str) -> Any:
    return viewer(request, conn, person_id)


SHARED = links.SHARED_SPACE


def _check_space(v: Any, node_id: str, shared_ok: bool = False) -> None:
    """The space is one this person can open. Files > Shared with me only for reading."""
    space = files.split(node_id)[0]
    if space == SHARED:
        if shared_ok:
            return
        raise ProblemError(
            422, "files", "Files shared with you can be viewed and downloaded, not changed",
            "Download it, or ask whoever shared it.",
        )  # fmt: skip
    if space not in v.box.jmap.accounts():
        raise ProblemError(
            404, "not-found", "Not found", "That space isn't yours, or isn't shared with you any more."
        )


@router.get("/spaces", summary="My files, my teams' and those shared with me, and the storage used")
def spaces(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    found = _guard(lambda: files.spaces(v.box, v.names, v.teams))
    if links.granted(conn, v.box.mailbox_id):
        found.append({"id": SHARED, "name": "Shared with me", "kind": "shared", "can_write": False})
    return {
        "data": found,
        "storage": _guard(lambda: files.storage(v.box)),
        "max_upload": _limit(request),
    }


@router.get("/tree/{space}", summary="Every folder in a space")
def tree(space: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, space, shared_ok=True)
    if space == SHARED:
        return {"data": []}
    return {"data": _guard(lambda: files.tree(v.box, space))}


@router.get("/list/{folder_id}", summary="A folder's folders, then its files, a page at a time")
def listing(
    folder_id: str,
    request: Request,
    conn: Db,
    person: UserPrincipal,
    position: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    sort: Literal["name", "size", "modified"] = "name",
) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, folder_id, shared_ok=True)
    if files.split(folder_id)[0] == SHARED:
        mine = _guard(lambda: links.shared_with_me(conn, request.app.state.mail, v.box.mailbox_id))
        if sort == "size":
            mine.sort(key=lambda n: -(n.get("size") or 0))
        elif sort == "modified":
            mine.sort(key=lambda n: str(n.get("modified") or ""), reverse=True)
        else:
            mine.sort(key=lambda n: n["name"].lower())
        return {
            "path": [],
            "data": mine[position : position + limit],
            "total": len(mine),
            "position": position,
        }
    found: dict[str, Any] = _guard(lambda: files.listing(v.box, folder_id, position, limit, sort))
    _mark_links(conn, v, found["data"])
    return found


def _mark_links(conn: Any, v: Any, nodes: list[dict[str, Any]]) -> None:
    """Which of these anyone with the link can open, for the list's sharing mark."""
    with_link = links.linked(conn, v.box.mailbox_id)
    with_people = links.shared_files(conn, v.box.mailbox_id)
    for n in nodes:
        n["link"] = n["id"] in with_link
        n["shared"] = bool(n.get("shared")) or n["id"] in with_people


@router.get("/search/{space}", summary="Files and folders by name, anywhere in a space")
def search(
    space: str,
    request: Request,
    conn: Db,
    person: UserPrincipal,
    q: Annotated[str, Query(min_length=1, max_length=200)],
) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, space, shared_ok=True)
    if space == SHARED:
        words = q.lower().split()
        mine = _guard(lambda: links.shared_with_me(conn, request.app.state.mail, v.box.mailbox_id))
        return {"data": [n for n in mine if all(w in n["name"].lower() for w in words)]}
    return {"data": _guard(lambda: files.search(v.box, space, q))}


class FolderIn(Strict):
    parent: Annotated[str, Field(min_length=1, max_length=200)]
    name: Annotated[str, Field(min_length=1, max_length=255)]


@router.post("/folders", status_code=201, summary="Make a folder")
def create_folder(body: FolderIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, body.parent)
    return {"id": _guard(lambda: files.create_folder(v.box, body.parent, body.name))}


@router.post("/upload", status_code=201, summary="Upload a file into a folder")
async def upload(
    request: Request,
    conn: Db,
    person: UserPrincipal,
    file: Annotated[UploadFile, File()],
    folder: Annotated[str, Form(max_length=200)],
    path: Annotated[str, Form(max_length=2000)] = "",
    on_clash: Annotated[Literal["ask", "replace", "keep"], Form()] = "ask",
) -> dict[str, Any]:
    """`path` is where it was inside a folder that was dropped ("Photos/2026/a.jpg"): its
    folders are made inside `folder` as needed."""
    v = _box(request, conn, person.id)
    _check_space(v, folder)
    limit = _limit(request)
    # The file waits on disk (not in memory), and goes to the mail server a piece at a time.
    size = file.size if file.size is not None else file.file.seek(0, 2)
    file.file.seek(0)
    if size > limit:
        raise ProblemError(
            413, "too-big", f"{file.filename} is too big", f"One file can be up to {files.size_text(limit)}."
        )
    parts = [p for p in path.replace("\\", "/").split("/") if p and p not in (".", "..")]
    name = parts.pop() if parts else (file.filename or "file")
    content_type = file.content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"

    def work() -> dict[str, Any]:
        target = files.ensure_folders(v.box, folder, parts) if parts else folder
        return files.upload(v.box, target, name, file.file, content_type, on_clash, size=size, limit=limit)

    found: dict[str, Any] = _guard(work)
    return found


class Rename(Strict):
    name: Annotated[str, Field(min_length=1, max_length=255)]


@router.patch("/nodes/{node_id}", summary="Rename a file or folder")
def rename(node_id: str, body: Rename, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, node_id)
    _guard(lambda: files.rename(v.box, node_id, body.name))
    return {"ok": True}


class Many(Strict):
    ids: list[Annotated[str, Field(max_length=200)]] = Field(min_length=1, max_length=500)


class MoveIn(Many):
    to: Annotated[str, Field(min_length=1, max_length=200)]


@router.post("/move", summary="Move files and folders into another folder")
def move(body: MoveIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, body.to)
    return {"moved": _guard(lambda: files.move(v.box, body.ids, body.to))}


@router.post("/delete", summary="Delete files, and folders with everything in them")
def delete(body: Many, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    for node_id in body.ids:
        _check_space(v, node_id)
    deleted = _guard(lambda: files.delete(v.box, body.ids))
    for node_id in body.ids:  # their links, and who they were shared with, go too
        links.forget(conn, v.box.mailbox_id, node_id)
    return {"deleted": deleted}


def _disposition(kind: str, name: str) -> str:
    plain = name.encode("ascii", "replace").decode().replace('"', "'")
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"


def _limit(request: Request) -> int:
    """The biggest file, as the owner last set it (people's own sessions can lag a few minutes)."""
    from ..stalwart import admin as server_admin

    return int(_guard(lambda: server_admin.upload_limit(request.app.state.mail.admin())))


def _open(request: Request, conn: Any, v: Any, node_id: str) -> tuple[str, str, int, Any]:
    """A file's name, type, size and contents; one shared with the person, as whoever shared it."""
    space, item = files.split(node_id)
    if space != SHARED:
        return files.open_file(v.box, node_id)
    s = links.open_grant(conn, request.app.state.mail, v.box.mailbox_id, item or "")
    if s is None:
        raise files.FilesProblem("That isn't shared with you any more")
    return files.open_file(s.box, f"{s.space}.{s.item}")


@router.get("/download/{node_id}", summary="A file's contents")
def download(node_id: str, request: Request, conn: Db, person: UserPrincipal, show: bool = False) -> Response:
    """`show=1` opens pictures, PDFs and plain text in the browser (for the preview); anything
    else, and anything that could run in a browser, always downloads."""
    v = _box(request, conn, person.id)
    _check_space(v, node_id, shared_ok=True)
    name, content_type, size, stream = _guard(lambda: _open(request, conn, v, node_id))
    inline = show and content_type.split(";")[0].strip().lower() in SAFE_TO_SHOW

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
            **({"Content-Length": str(size)} if size else {}),
            "Content-Disposition": _disposition("inline" if inline else "attachment", name),
            # Nothing in it may run; a PDF is shown by the browser's own viewer, which the sandbox would stop.
            "Content-Security-Policy": "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'"
            + ("" if inline and content_type.startswith("application/pdf") else "; sandbox"),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/zip", summary="Files and folders in one zip")
def download_zip(
    request: Request,
    conn: Db,
    person: UserPrincipal,
    ids: Annotated[str, Query(min_length=1, max_length=20_000)],
) -> Response:
    v = _box(request, conn, person.id)
    chosen = [i for i in ids.split(",") if i]
    for node_id in chosen:
        _check_space(v, node_id, shared_ok=True)
    if any(files.split(i)[0] == SHARED for i in chosen):
        data = _guard(lambda: _zip_shared(request, conn, v, chosen))
    else:
        data = _guard(lambda: files.zip_of(v.box, chosen))
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": _disposition("attachment", "Files.zip"),
            "Cache-Control": "private, no-store",
        },
    )


def _zip_shared(request: Request, conn: Any, v: Any, chosen: list[str]) -> bytes:
    """Files shared with the person, in one zip (they're single files, never folders)."""
    import io
    import zipfile

    out = io.BytesIO()
    total = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for node_id in chosen:
            if files.split(node_id)[0] != SHARED:
                raise files.FilesProblem("Download from one space at a time")
            name, _, size, stream = _open(request, conn, v, node_id)
            total += size
            if total > files.MAX_ZIP_BYTES:
                raise files.FilesProblem("That's more than 1 GB: download fewer at a time")
            try:
                z.writestr(name, stream.read())
            finally:
                stream.close()
    return out.getvalue()


class Sharing(Strict):
    people: dict[str, Literal["see", "change"]] = Field(max_length=200)


def _shared(request: Request, conn: Any, v: Any, node_id: str) -> dict[str, Any]:
    """Who it's shared with, and its link. A folder is shared by the mail server; a single file,
    which the mail server doesn't share, by Inbox (links.py)."""
    token = links.token_of(conn, v.box.mailbox_id, node_id)
    node: dict[str, Any] = _guard(lambda: files.node(v.box, node_id))
    people = (
        _guard(lambda: files.sharing(v.box, node_id)) if node["folder"]
        else links.file_people(conn, v.box.mailbox_id, node_id)
    )  # fmt: skip
    return {
        "node": node,
        "people": people,
        "link": links.url(request.app.state.settings, token) if token else None,
        "mine": files.split(node_id)[0] == v.box.account,
    }


def _own(v: Any, node_id: str) -> None:
    """Only the owner of a file or folder shares it: it's in their own files."""
    _check_space(v, node_id)
    if files.split(node_id)[0] != v.box.account:
        raise ProblemError(403, "not-yours", "Only its owner can share it", None)


@router.get("/nodes/{node_id}/sharing", summary="Who a file or folder is shared with, and its link")
def get_sharing(node_id: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, node_id)
    return _shared(request, conn, v, node_id)


@router.put("/nodes/{node_id}/sharing", summary="Share a file or folder with people: see, or change too")
def put_sharing(
    node_id: str, body: Sharing, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _own(v, node_id)
    node: dict[str, Any] = _guard(lambda: files.node(v.box, node_id))
    if node["folder"]:
        _guard(lambda: files.share(v.box, node_id, body.people))
    else:
        if any(level != "see" for level in body.people.values()):
            raise ProblemError(
                422, "files", "A file is shared to view and download",
                "To let people change things, put them in a folder and share the folder.",
            )  # fmt: skip
        try:
            links.share_file(conn, v.box.mailbox_id, node_id, list(body.people))
        except LookupError as exc:
            raise ProblemError(422, "files", str(exc).strip("'\""), None) from None
    return _shared(request, conn, v, node_id)


class LinkIn(Strict):
    on: bool


@router.put("/nodes/{node_id}/link", summary="Anyone with the link can see and download it, or not")
def put_link(node_id: str, body: LinkIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _own(v, node_id)
    _guard(lambda: files.node(v.box, node_id))  # it's there
    if body.on:
        links.turn_on(conn, v.box.mailbox_id, node_id, person.id)
    else:
        links.turn_off(conn, v.box.mailbox_id, node_id)
    return _shared(request, conn, v, node_id)


class FromMail(Strict):
    box: str = Field(min_length=1, max_length=100)
    blob_id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=255)
    type: str = Field(default="application/octet-stream", max_length=200)
    folder: str = Field(min_length=1, max_length=200)
    on_clash: Literal["ask", "replace", "keep"] = "ask"


@router.post("/from-mail", status_code=201, summary="Save an email's attachment to Files")
def from_mail(body: FromMail, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = _box(request, conn, person.id)
    _check_space(v, body.folder)
    try:
        source = mail.box(request.app.state.mail, conn, person.id, body.box)
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None
    saved: dict[str, Any] = _guard(
        lambda: files.save_from_mail(
            v.box, source, body.blob_id, body.name, body.type, body.folder, body.on_clash
        )
    )
    return saved
