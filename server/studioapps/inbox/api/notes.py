"""/api/v1/notes/{box}: notes in a mailbox (notes.py), the person's own or a team's."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import Field

from .. import mail, mailboxes, notes, privacy
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict
from ..server import NotReady
from ..stalwart.client import JmapError, MailServerDown

router = APIRouter(prefix="/notes", tags=["Notes"])


def _box(request: Request, conn: Db, person_id: str, box_id: str) -> mail.Box:
    try:
        return mail.box(request.app.state.mail, conn, person_id, box_id)
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


def _guard(work: Any) -> Any:
    try:
        return work()
    except notes.NotesProblem as exc:
        raise ProblemError(422, "notes", str(exc), None) from None
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


@router.get("/{box}/folders", summary="The Notes folder and the folders inside it")
def folders(box: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"data": _guard(lambda: notes.folders(b))}


class FolderIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    parent: Annotated[str | None, Field(max_length=100)] = None


@router.post("/{box}/folders", status_code=201, summary="Make a notes folder")
def create_folder(
    box: str, body: FolderIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"id": _guard(lambda: notes.create_folder(b, body.name, body.parent))}


class Rename(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]


@router.patch("/{box}/folders/{folder_id}", summary="Rename a notes folder")
def rename_folder(
    box: str, folder_id: str, body: Rename, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    _guard(lambda: notes.rename_folder(b, folder_id, body.name))
    return {"ok": True}


@router.delete(
    "/{box}/folders/{folder_id}", summary="Delete a notes folder (its notes go to Recently deleted)"
)
def delete_folder(
    box: str, folder_id: str, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    _guard(lambda: notes.delete_folder(b, folder_id))
    return {"ok": True}


@router.get("/{box}", summary="Notes in a folder, in all folders, a search, or Recently deleted")
def listing(
    box: str,
    request: Request,
    conn: Db,
    person: UserPrincipal,
    folder: Annotated[str, Query(max_length=100)] = "",
    q: Annotated[str, Query(max_length=200)] = "",
    deleted: bool = False,
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"data": _guard(lambda: notes.listing(b, folder or None, q, deleted))}


@router.get("/{box}/{note_id}", summary="One note")
def read(
    box: str, note_id: str, request: Request, conn: Db, person: UserPrincipal, settings: AppSettings
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    found: dict[str, Any] = _guard(lambda: notes.read(b, note_id, settings.public_url))
    return found


class AttachedIn(Strict):
    blob_id: Annotated[str, Field(min_length=1, max_length=200)]
    name: Annotated[str, Field(min_length=1, max_length=255)]
    type: Annotated[str, Field(max_length=200)] = "application/octet-stream"


class NoteIn(Strict):
    html: Annotated[str, Field(max_length=4_000_000)]
    uuid: Annotated[str | None, Field(max_length=64)] = None
    folder: Annotated[str | None, Field(max_length=100)] = None
    pinned: bool = False
    replaces: Annotated[str | None, Field(max_length=100)] = None
    """The copy the editor opened: saving replaces it."""
    attachments: list[AttachedIn] = Field(default_factory=list, max_length=50)
    locked: bool = False
    """The words are in an attachment the browser encrypted (locked-note.asc); `html` only says so."""


@router.put("/{box}", summary="Save a note (new, or a new version of one, by its uuid)")
def save(box: str, body: NoteIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    attached = [notes.Attached(a.blob_id, a.name, a.type) for a in body.attachments]

    def work() -> dict[str, Any]:
        made = notes.save(
            b, body.html, note_uuid=body.uuid, folder=body.folder, pinned=body.pinned, replaces=body.replaces,
            attachments=attached, locked=body.locked,
        )  # fmt: skip
        # Only I can read my mail: encrypted like everything else the mailbox keeps.
        note_id = privacy.reseal_if_on(conn, b, made["id"]) or made["id"]
        return notes.summary_of(b, note_id)

    found: dict[str, Any] = _guard(work)
    return found


class Many(Strict):
    ids: list[Annotated[str, Field(max_length=100)]] = Field(min_length=1, max_length=500)


class MoveIn(Many):
    folder: Annotated[str, Field(min_length=1, max_length=100)]


@router.post("/{box}/move", summary="Move notes to another folder")
def move(box: str, body: MoveIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"moved": _guard(lambda: notes.move(b, body.ids, body.folder))}


class PinIn(Strict):
    pinned: bool


@router.post("/{box}/{note_id}/pin", summary="Pin a note to the top of its folder, or not")
def pin(
    box: str, note_id: str, body: PinIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    _guard(lambda: notes.pin(b, note_id, body.pinned))
    return {"ok": True}


@router.post("/{box}/delete", summary="To Recently deleted; from there, gone for good")
def delete(box: str, body: Many, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    found: dict[str, Any] = _guard(lambda: notes.delete(b, body.ids))
    return found


@router.post("/{box}/restore", summary="Back from Recently deleted")
def restore(box: str, body: Many, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"restored": _guard(lambda: notes.restore(b, body.ids))}
