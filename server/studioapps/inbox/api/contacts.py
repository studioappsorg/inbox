"""/api/v1/contacts/{box}: a mailbox's address book (contacts.py), the person's own or a team's."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import contacts, mail, mailboxes
from ..deps import Db, UserPrincipal
from ..schemas import Strict
from ..server import NotReady
from ..stalwart.client import JmapError, MailServerDown

router = APIRouter(prefix="/contacts", tags=["Contacts"])

Name = Annotated[str, Field(max_length=200)]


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


@router.get("/{box}", summary="The contacts, by name; `q` finds them by name or address")
def list_contacts(
    box: str, request: Request, conn: Db, person: UserPrincipal, q: str = "", limit: int = contacts.MAX
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"data": _guard(lambda: contacts.listing(b, q[:200], limit))}


class ContactIn(Strict):
    name: Name = ""
    email: EmailStr


@router.post("/{box}", status_code=201, summary="Add a contact (a name and an address)")
def add_contact(
    box: str, body: ContactIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    result: dict[str, Any] = _guard(lambda: contacts.create(b, body.name, str(body.email)))
    return result


class ContactChange(Strict):
    name: Name | None = None
    email: EmailStr | None = None


@router.patch("/{box}/{contact_id}", summary="Change a contact's name or address")
def change_contact(
    box: str, contact_id: str, body: ContactChange, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    email = str(body.email) if body.email is not None else None
    result: dict[str, Any] = _guard(lambda: contacts.update(b, contact_id, body.name, email))
    return result


@router.delete("/{box}/{contact_id}", status_code=204, summary="Delete a contact")
def delete_contact(box: str, contact_id: str, request: Request, conn: Db, person: UserPrincipal) -> Response:
    b = _box(request, conn, person.id, box)
    _guard(lambda: contacts.delete(b, contact_id))
    return Response(status_code=204)


class Known(Strict):
    emails: list[Annotated[str, Field(max_length=320)]] = Field(default_factory=list, max_length=100)


@router.post("/{box}/known", summary="Which of these addresses are already contacts")
def known(box: str, body: Known, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _box(request, conn, person.id, box)
    return {"known": _guard(lambda: contacts.known(b, body.emails))}
