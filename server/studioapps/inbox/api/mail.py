"""/api/v1/mail: the signed-in person's mail, in their own mailbox and the shared ones they
belong to. `{box}` is a mailbox id (mbx_…) from GET /mail."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import time
import urllib.request
from collections.abc import Iterator
from typing import Annotated, Any
from urllib.parse import quote as urlquote

from fastapi import APIRouter, File, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import EmailStr, Field

from .. import branding, compose, files, labels, mail, mailboxes, secretbox, sender_names
from ..config import Settings
from ..db import transaction
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict
from ..server import NotReady
from ..stalwart.client import JmapError, MailServerDown

router = APIRouter(prefix="/mail", tags=["Mail"])
pictures_router = APIRouter(include_in_schema=False)


def _box(request: Request, conn: Db, person_id: str, box_id: str) -> mail.Box:
    try:
        return mail.box(request.app.state.mail, conn, person_id, box_id)
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


def _guard(work: Any) -> Any:
    try:
        return work()
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


@router.get("", summary="My mailboxes and their folders")
def my_mailboxes(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    def work() -> dict[str, Any]:
        found = mail.boxes(request.app.state.mail, conn, person.id)
        return {
            "data": [
                {
                    "id": b.mailbox_id,
                    "address": b.address,
                    "addresses": [b.address, *b.aliases],
                    "name": b.name,
                    "sender_names": sender_names.all_names(conn, b, person.name),
                    "shared": b.shared,
                    "folders": mail.folders(b),
                    "labels": [labels.public(r) for r in labels.of_box(conn, b.mailbox_id)],
                }
                for b in found
            ]
        }

    result: dict[str, Any] = _guard(work)
    return result


@router.get("/{box}/folders", summary="A mailbox's folders, with unread counts")
def folders(box: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"data": _guard(lambda: mail.folders(b))}


class FolderIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    parent_id: str | None = None
    """The folder it's inside; none for the top level."""


@router.post("/{box}/folders", status_code=201, summary="Make a folder")
def create_folder(
    box: str, body: FolderIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"id": _guard(lambda: mail.create_folder(b, body.name, body.parent_id))}


@router.patch("/{box}/folders/{folder_id}", summary="Rename a folder, or move it inside another")
def rename_folder(
    box: str, folder_id: str, body: FolderIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    """Sending `parent_id` (null for the top level) moves it too; leaving it out only renames."""
    b = _box(request, conn, person.id, box)
    move = "parent_id" in body.model_fields_set
    _guard(lambda: mail.change_folder(b, folder_id, body.name, parent_id=body.parent_id, move=move))
    return {"id": folder_id}


@router.delete("/{box}/folders/{folder_id}", status_code=204, summary="Delete an empty folder")
def delete_folder(box: str, folder_id: str, request: Request, conn: Db, person: UserPrincipal) -> Response:
    b = _box(request, conn, person.id, box)
    _guard(lambda: mail.delete_folder(b, folder_id))
    return Response(status_code=204)


@router.post("/{box}/folders/{folder_id}/empty", summary="Empty Deleted or Junk")
def empty(box: str, folder_id: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"deleted": _guard(lambda: mail.empty_folder(b, folder_id))}


@router.get("/{box}/messages", summary="A page of a folder, or a search")
def messages(
    box: str,
    request: Request,
    conn: Db,
    person: UserPrincipal,
    folder: str = "",
    q: Annotated[str, Query(max_length=200)] = "",
    unread: bool = False,
    flagged: bool = False,
    attachments: bool = False,
    after: Annotated[str, Query(pattern=r"^(\d{4}-\d{2}-\d{2})?$")] = "",
    before: Annotated[str, Query(pattern=r"^(\d{4}-\d{2}-\d{2})?$")] = "",
    label: str = "",
    offset: Annotated[int, Query(ge=0, le=10_000_000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> dict[str, Any]:
    """Newest first, `limit` at a time from `offset`. Searching looks in every folder unless one
    is named. `label` (a label id) keeps to the messages with that label."""
    b = _box(request, conn, person.id, box)
    keyword = labels.keywords(conn, b.mailbox_id, [label])[0] if label else ""
    filter_ = mail.search_filter(folder or None, q, unread, flagged, attachments, after, before, keyword)
    filter_ = _guard(lambda: mail.without_notes(b, filter_, folder or None))
    found: dict[str, Any] = _guard(lambda: mail.page(b, filter_, offset, limit))
    known = _known_labels(conn, b)
    for item in found["data"]:
        _label_ids(known, item)
    return found


def _known_labels(conn: Db, b: mail.Box) -> dict[str, str]:
    return {r["keyword"]: r["id"] for r in labels.of_box(conn, b.mailbox_id)}


def _label_ids(known: dict[str, str], item: dict[str, Any]) -> dict[str, Any]:
    """A message's label keywords, as the ids of this mailbox's labels (deleted ones left out)."""
    item["labels"] = [known[k] for k in item.get("labels") or [] if k in known]
    return item


@router.get("/{box}/messages/{message_id}", summary="Read a message")
def read(
    box: str, message_id: str, request: Request, conn: Db, person: UserPrincipal, settings: AppSettings,
    remote: bool = False, keep_unread: bool = False,
) -> dict[str, Any]:  # fmt: skip
    """Marks it read unless keep_unread. `remote=1` shows pictures from other servers."""
    b = _box(request, conn, person.id, box)
    key = _picture_key(settings)

    def picture_url(blob: str, name: str) -> str:
        return picture_link(key, settings.public_url, person.id, box, message_id, blob, name)

    found: dict[str, Any] = _guard(
        lambda: mail.read(
            b,
            message_id,
            base=settings.public_url,
            show_remote=remote,
            mark_seen=not keep_unread,
            picture_url=picture_url,
            own_picture=lambda url: branding.own_logo(conn, settings, url),
        )
    )
    return _label_ids(_known_labels(conn, b), found)


@router.get("/{box}/messages/{message_id}/headers", summary="A message's full headers")
def message_headers(
    box: str, message_id: str, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, str]:
    """As they arrived, top to bottom: the way it came, and what the servers on it said."""
    b = _box(request, conn, person.id, box)
    return {"headers": _guard(lambda: mail.headers(b, message_id))}


@router.get("/{box}/messages/{message_id}/blobs/{blob_id}", summary="An attachment")
def attachment(
    box: str, message_id: str, blob_id: str, request: Request, conn: Db, person: UserPrincipal,
    name: str = "attachment", inline: bool = False,
) -> Response:  # fmt: skip
    b = _box(request, conn, person.id, box)
    data: bytes = _guard(lambda: mail.blob(b, blob_id, name))
    safe = "".join(c for c in name if c.isprintable() and c not in '"\\/')[:200] or "attachment"
    kind = "application/octet-stream"
    if inline:  # pictures inside a message: only these types, so nothing else can be shown as a page
        media = {
            "png": "image/png",
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "gif": "image/gif",
            "webp": "image/webp",
        }
        kind = media.get(safe.rsplit(".", 1)[-1].lower(), kind)
    disposition = "inline" if inline else "attachment"
    return Response(
        data,
        media_type=kind,
        headers={
            "Content-Disposition": f'{disposition}; filename="{safe}"',
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=3600",
        },
    )


PICTURE_LIFETIME = 6 * 3600
PICTURE_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}


def _picture_key(settings: Settings) -> bytes:
    """Kept, not made at each start, so pictures in a message left open survive an update."""
    return secretbox.read_or_make(settings.secrets_dir / "pictures.key")


def _picture_mac(key: bytes, person: str, box: str, message: str, blob: str, expires: int) -> str:
    text = f"picture|{person}|{box}|{message}|{blob}|{expires}"
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()[:32]


def picture_link(key: bytes, base: str, person: str, box: str, message: str, blob: str, name: str) -> str:
    """A picture inside a message, for the reader's frame: signed for this person and a few hours,
    because a sandboxed frame doesn't send the sign-in cookie. Under /p/, which StudioHub's gateway
    lets through without signing in (hub.py's public_paths)."""
    expires = (int(time.time()) // 3600 + 1) * 3600 + PICTURE_LIFETIME  # the same for an hour: cacheable
    mac = _picture_mac(key, person, box, message, blob, expires)
    parts = "/".join(urlquote(p, safe="") for p in (person, box, message, blob))
    return f"{base}/p/pictures/{parts}/{expires}/{mac}?name={urlquote(name)}"


@pictures_router.get("/p/pictures/{person}/{box}/{message_id}/{blob_id}/{expires}/{mac}")
def picture(
    person: str, box: str, message_id: str, blob_id: str, expires: int, mac: str,
    request: Request, conn: Db, settings: AppSettings, name: str = "picture.png",
) -> Response:  # fmt: skip
    """A picture inside a message, by its signed link (picture_link): only pictures, never a page."""
    key = _picture_key(settings)
    good = hmac.compare_digest(_picture_mac(key, person, box, message_id, blob_id, expires), mac)
    kind = PICTURE_TYPES.get(name.rsplit(".", 1)[-1].lower())
    if not good or expires < time.time() or kind is None:
        raise ProblemError(404, "not-found", "Not found", None)
    user = conn.execute("SELECT active FROM users WHERE id = ?", (person,)).fetchone()
    if user is None or not user["active"]:
        raise ProblemError(404, "not-found", "Not found", None)
    b = _box(request, conn, person, box)
    data: bytes = _guard(lambda: mail.blob(b, blob_id, name))
    return Response(
        data,
        media_type=kind,
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, max-age=3600",
            "Cross-Origin-Resource-Policy": "cross-origin",  # the reader's frame has no origin of its own
        },
    )


class Change(Strict):
    ids: list[str] = Field(min_length=1, max_length=500)
    seen: bool | None = None
    flagged: bool | None = None
    move_to: str | None = None
    """A folder id."""
    junk: bool | None = None
    """True: it's junk (to Junk, and the filter learns). False: not junk (back to Inbox)."""
    trash: bool = False
    """To Deleted; things already in Deleted or Junk are deleted for good."""
    add_labels: list[str] = Field(default_factory=list, max_length=100)
    """Label ids to put on them."""
    remove_labels: list[str] = Field(default_factory=list, max_length=100)
    """Label ids to take off them."""


@router.post("/{box}/messages/change", summary="Mark, star, move, junk or delete messages")
def change(box: str, body: Change, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    add = labels.keywords(conn, b.mailbox_id, body.add_labels)
    remove = labels.keywords(conn, b.mailbox_id, body.remove_labels)

    def work() -> dict[str, Any]:
        if body.trash:
            return mail.trash(b, body.ids)
        if body.junk is not None:
            return {"changed": mail.junk(b, body.ids, body.junk)}
        return {
            "changed": mail.change(
                b,
                body.ids,
                seen=body.seen,
                flagged=body.flagged,
                move_to=body.move_to,
                add_keywords=add,
                remove_keywords=remove,
            )
        }

    result: dict[str, Any] = _guard(work)
    return result


# ---------------------------------------------------------------------------- labels


class LabelIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    colour: str = "blue"
    """One of grey, red, orange, yellow, green, teal, blue, purple, pink."""


@router.get("/{box}/labels", summary="A mailbox's labels")
def list_labels(box: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"data": [labels.public(r) for r in labels.of_box(conn, b.mailbox_id)]}


@router.post("/{box}/labels", status_code=201, summary="Make a label")
def create_label(
    box: str, body: LabelIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    with transaction(conn):
        return labels.create(conn, b.mailbox_id, body.name, body.colour)


@router.patch("/{box}/labels/{label_id}", summary="Rename a label or change its colour")
def update_label(
    box: str, label_id: str, body: LabelIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    with transaction(conn):
        return labels.update(conn, b.mailbox_id, label_id, body.name, body.colour)


@router.delete("/{box}/labels/{label_id}", status_code=204, summary="Delete a label (messages are kept)")
def delete_label(box: str, label_id: str, request: Request, conn: Db, person: UserPrincipal) -> Response:
    """Takes it off every message that has it, then removes it. The messages stay where they are."""
    b = _box(request, conn, person.id, box)
    row = labels.get(conn, b.mailbox_id, label_id)
    _guard(lambda: mail.drop_keyword(b, row["keyword"]))
    with transaction(conn):
        conn.execute("DELETE FROM labels WHERE id = ?", (label_id,))
    return Response(status_code=204)


# ---------------------------------------------------------------------------- writing


def _sender_name(conn: Db, b: mail.Box, person_name: str, draft: compose.Draft) -> str:
    """The name on the message: the one chosen for the address it's From, or the usual one."""
    return sender_names.name_for(conn, b, compose.sender(b, draft), person_name)


class SenderNameIn(Strict):
    address: EmailStr
    name: Annotated[str, Field(max_length=sender_names.MAX_NAME)]
    """Empty: back to the usual name (the person's own, or the shared mailbox's)."""


@router.put("/{box}/sender-names", summary="The name people see on mail from one of a mailbox's addresses")
def set_sender_name(
    box: str, body: SenderNameIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    if b.shared and not person.owner:
        raise ProblemError(
            403, "owner-only", "Only an Owner can change this", "An Owner sets a shared mailbox's names."
        )
    address = compose.sender(b, compose.Draft(from_address=body.address))  # one of the mailbox's, or 422
    with transaction(conn):
        sender_names.set_name(conn, b.mailbox_id, address, body.name)
    return {"sender_names": sender_names.all_names(conn, b, person.name)}


@router.post("/{box}/drafts", summary="Save a draft")
def save_draft(
    box: str, body: compose.Draft, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    from .. import privacy

    with compose.one_at_a_time(body.writing_id or body.send_id):
        if gone := _guard(lambda: compose.sent_before(b, body)):
            return {"id": gone, "sent": True}  # it went after all: a draft of it would only confuse
        # Only I can read my mail: drafts are stored encrypted too (their id changes).
        seal = None
        if not b.shared and privacy.encrypting(conn, b.mailbox_id):
            seal = lambda saved: privacy.reseal_if_on(conn, b, saved)  # noqa: E731
        saved = _guard(lambda: compose.save_draft(b, body, _sender_name(conn, b, person.name, body), seal))
    return {"id": saved, "sent": False}


@router.post("/{box}/send", summary="Send a message")
def send(box: str, body: compose.Draft, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    from .. import privacy

    with compose.one_at_a_time(body.writing_id or body.send_id):
        if body.send_again and (gone := _guard(lambda: compose.sent_before(b, body))):
            return {"id": gone, "sent": True, "before": True}
        result: dict[str, Any] = _guard(
            lambda: compose.send(b, body, _sender_name(conn, b, person.name, body))
        )
        # Only I can read my mail: the copy in Sent is stored encrypted. It's been queued already, so
        # what goes out is unchanged; a failure here leaves the copy readable rather than lose it.
        with contextlib.suppress(JmapError, MailServerDown):
            result["id"] = privacy.reseal_if_on(conn, b, result.get("id"))
    return {**result, "before": False}


@router.post("/{box}/attachments", summary="Upload an attachment (then send its blob_id)")
async def upload(
    box: str, request: Request, conn: Db, person: UserPrincipal, file: Annotated[UploadFile, File()]
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    data = await file.read(compose.MAX_ATTACHMENT_BYTES + 1)
    result: dict[str, Any] = _guard(
        lambda: compose.upload(
            b, data, file.content_type or "application/octet-stream", file.filename or "attachment"
        )
    )
    return result


class FromFiles(Strict):
    ids: list[str] = Field(min_length=1, max_length=20)


@router.post("/{box}/attachments/from-files", summary="Attach files from Files (then send their blob_ids)")
def attach_from_files(
    box: str, body: FromFiles, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    reachable = _guard(lambda: b.jmap.accounts())
    out = []
    for node_id in body.ids:
        if files.split(node_id)[0] not in reachable:
            raise ProblemError(
                404, "not-found", "Not found", "That file isn't yours, or isn't shared with you."
            )
        try:
            name, kind, data = _guard(lambda node_id=node_id: files.download(b, node_id))
        except files.FilesProblem as exc:
            raise ProblemError(422, "files", str(exc), None) from None
        out.append(_guard(lambda name=name, kind=kind, data=data: compose.upload(b, data, kind, name)))
    return {"data": out}


# ---------------------------------------------------------------------------- live updates


@router.get("/{box}/events", summary="New mail as it arrives (server-sent events)")
def events(box: str, request: Request, conn: Db, person: UserPrincipal) -> StreamingResponse:
    """Passes on the mail server's change notices for this mailbox, so the list updates without
    reloading. The client falls back to asking every 30 seconds when this isn't available."""
    b = _box(request, conn, person.id, box)
    url = f"{b.jmap.base_url}/jmap/eventsource/?types=Email,Mailbox&closeafter=no&ping=25"
    upstream = urllib.request.Request(
        url, headers={"Authorization": b.jmap.login.header, "Accept": "text/event-stream"}
    )
    try:
        response = urllib.request.urlopen(upstream, timeout=60)  # our own mail server
    except OSError as exc:
        raise ProblemError(503, "no-events", "Live updates aren't available", str(exc)) from None

    def stream() -> Iterator[bytes]:
        try:
            while True:
                line = response.readline()
                if not line:
                    return
                yield line
        except OSError:
            return
        finally:
            response.close()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
