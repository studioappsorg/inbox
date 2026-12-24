"""/api/v1/mailboxes: every mailbox, shared mailboxes, aliases, quotas, leavers (owners).

Also /api/v1/exports: copies of whole mailboxes to download."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse
from pydantic import Field

from .. import export, mailboxes, own_addresses, removed
from ..db import transaction
from ..deps import AppSettings, Db, OwnerPrincipal
from ..errors import ProblemError, not_found
from ..schemas import Strict

router = APIRouter(prefix="/mailboxes", tags=["Mailboxes"])
exports_router = APIRouter(prefix="/exports", tags=["Mailboxes"])

Local = Annotated[str, Field(min_length=1, max_length=64)]


@router.get("", summary="Every mailbox, with how full it is")
def list_mailboxes(
    request: Request, conn: Db, _: OwnerPrincipal, offset: int = 0, limit: int = 50, kind: str = ""
) -> dict[str, Any]:
    server = request.app.state.mail
    used = mailboxes.usage(server, conn)
    where, args = ("WHERE kind = ?", [kind]) if kind in ("person", "shared") else ("", [])
    total = conn.execute(f"SELECT COUNT(*) FROM mailboxes {where}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM mailboxes {where} ORDER BY kind, local_part LIMIT ? OFFSET ?",
        [*args, max(1, min(limit, 200)), max(offset, 0)],
    ).fetchall()
    return {"data": [mailboxes.public(conn, r, used) for r in rows], "total": total}


@router.get("/removed", summary="Removed addresses that can't be used again yet")
def list_removed(request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    return {"data": removed.listed(conn, mailboxes.usage(request.app.state.mail, conn))}


class FreeIn(Strict):
    address: Annotated[str, Field(min_length=3, max_length=318)]
    confirm: Annotated[str, Field(max_length=318)] = ""
    """For a mailbox's own address, whose mail is deleted with it: the address, typed by the Owner."""


@router.post("/removed/free", summary="Free a removed address, to use it again")
def free_removed(body: FreeIn, request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    removed.free(request.app.state.mail, conn, body.address, body.confirm)
    return {"data": removed.listed(conn, mailboxes.usage(request.app.state.mail, conn))}


@router.get("/{mailbox_id}", summary="One mailbox")
def get_mailbox(mailbox_id: str, request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    row = mailboxes.get(conn, mailbox_id)
    return mailboxes.public(conn, row, mailboxes.usage(request.app.state.mail, conn))


Domain = Annotated[str, Field(max_length=253)]


class SharedCreate(Strict):
    address: Local
    domain: Domain = ""
    """One of the business's domains (id or name). Empty: the primary."""
    name: Annotated[str, Field(max_length=200)] = ""
    members: list[str] = Field(default_factory=list, max_length=500)


@router.post("", status_code=201, summary="Add a shared mailbox (info@, accounts@)")
def create_shared(body: SharedCreate, request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    mailbox_id = mailboxes.create_shared(
        request.app.state.mail,
        conn,
        body.address,
        body.name or body.address,
        body.members,
        body.domain or None,
    )
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


class MailboxUpdate(Strict):
    address: Local | None = None
    """A new address (before the @). The old one keeps working as an alias."""
    domain: Domain | None = None
    """With `address`: a new domain for it too (id or name)."""
    name: Annotated[str, Field(max_length=200)] | None = None
    quota_gb: Annotated[float, Field(ge=0.5, le=1000)] | None = None
    members: list[str] | None = Field(default=None, max_length=500)
    own_domains_max: Annotated[int, Field(ge=0, le=own_addresses.LIMIT_MAX)] | None = None
    """How many domains of their own the mailbox's person can add (My settings → Addresses)."""
    own_addresses_max: Annotated[int, Field(ge=0, le=own_addresses.LIMIT_MAX)] | None = None
    """How many more addresses they can add for it themselves."""


@router.patch("/{mailbox_id}", summary="Change an address, name, size, members or what its person can add")
def update_mailbox(
    mailbox_id: str, body: MailboxUpdate, request: Request, conn: Db, _: OwnerPrincipal
) -> dict[str, Any]:
    server = request.app.state.mail
    mailboxes.get(conn, mailbox_id)
    if body.address is not None:
        mailboxes.rename(server, conn, mailbox_id, body.address, body.domain or None)
    if body.name is not None:
        mailboxes.set_name(conn, server, mailbox_id, body.name)
    if body.quota_gb is not None:
        mailboxes.set_quota(server, conn, mailbox_id, body.quota_gb)
    if body.members is not None:
        mailboxes.set_members(server, conn, mailbox_id, body.members)
    if body.own_domains_max is not None or body.own_addresses_max is not None:
        row = mailboxes.get(conn, mailbox_id)
        if row["kind"] != "person":
            raise ProblemError(422, "not-a-person", "Only a person's mailbox has these", None)
        with transaction(conn):
            own_addresses.set_limits(
                conn,
                mailbox_id,
                own_domains=row["own_domains_max"] if body.own_domains_max is None else body.own_domains_max,
                own_addresses=row["own_addresses_max"]
                if body.own_addresses_max is None
                else body.own_addresses_max,
            )
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id), mailboxes.usage(server, conn))


class AliasIn(Strict):
    address: Annotated[str, Field(min_length=1, max_length=318)]
    """`sales`, or a whole address on one of the business's domains (sales@other.com)."""
    domain: Domain = ""
    """For an address without @: its domain (id or name). Empty: the primary."""


@router.post("/{mailbox_id}/aliases", summary="Another address that arrives here")
def add_alias(
    mailbox_id: str, body: AliasIn, request: Request, conn: Db, _: OwnerPrincipal
) -> dict[str, Any]:
    mailboxes.add_alias(request.app.state.mail, conn, mailbox_id, body.address, body.domain or None)
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


@router.delete(
    "/{mailbox_id}/aliases/{address}", summary="Stop an alias (sales@other.com, or sales on the primary)"
)
def remove_alias(
    mailbox_id: str, address: str, request: Request, conn: Db, _: OwnerPrincipal
) -> dict[str, Any]:
    mailboxes.remove_alias(request.app.state.mail, conn, mailbox_id, address)
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


@router.post("/{mailbox_id}/disable", summary="Switch off (mail kept, phones stop)")
def disable(mailbox_id: str, request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    mailboxes.disable(request.app.state.mail, conn, mailbox_id)
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


@router.post("/{mailbox_id}/enable", summary="Switch back on (stops any forwarding)")
def enable(mailbox_id: str, request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    mailboxes.enable(request.app.state.mail, conn, mailbox_id)
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


class ForwardIn(Strict):
    forward_to: str | None = None
    days: Annotated[int, Field(ge=1, le=3650)] | None = None


@router.post("/{mailbox_id}/forwarding", summary="Forward, then delete (someone who has left)")
def forwarding(
    mailbox_id: str, body: ForwardIn, request: Request, conn: Db, _: OwnerPrincipal
) -> dict[str, Any]:
    mailboxes.start_forwarding(request.app.state.mail, conn, mailbox_id, body.forward_to, body.days)
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


class ExtendIn(Strict):
    days: Annotated[int, Field(ge=1, le=3650)] = 30


@router.post("/{mailbox_id}/extend", summary="Keep a leaver's mailbox longer")
def extend(mailbox_id: str, body: ExtendIn, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    mailboxes.extend(conn, mailbox_id, body.days)
    return mailboxes.public(conn, mailboxes.get(conn, mailbox_id))


class DeleteIn(Strict):
    confirm: str
    """The mailbox's address, typed by the Owner."""


@router.post("/{mailbox_id}/delete", status_code=204, summary="Delete now, with all its mail")
def delete_now(mailbox_id: str, body: DeleteIn, request: Request, conn: Db, _: OwnerPrincipal) -> Response:
    row = mailboxes.get(conn, mailbox_id)
    if row["kind"] == "person" and row["status"] == "active":
        raise ProblemError(
            409, "in-use", "Someone uses this mailbox", "Remove the person first, or switch it off."
        )
    if body.confirm.strip().lower() not in (row["local_part"], mailboxes.address_of(conn, row)):
        raise ProblemError(422, "not-confirmed", "Type the address to confirm", None)
    mailboxes.delete(request.app.state.mail, conn, mailbox_id)
    return Response(status_code=204)


@router.post("/{mailbox_id}/export", status_code=202, summary="Make a copy to download (.zip of .mbox)")
def request_export(mailbox_id: str, request: Request, conn: Db, person: OwnerPrincipal) -> dict[str, Any]:
    export_id = export.request(conn, mailbox_id, person.id)
    row = conn.execute("SELECT * FROM exports WHERE id = ?", (export_id,)).fetchone()
    return export.public(row, request.app.state.settings.public_url)


@exports_router.get("", summary="Copies being made, and ready")
def list_exports(request: Request, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM exports ORDER BY created_at DESC LIMIT 50").fetchall()
    base = request.app.state.settings.public_url
    return {"data": [export.public(r, base) for r in rows]}


@exports_router.get("/{export_id}/download", summary="Download a copy")
def download_export(export_id: str, conn: Db, settings: AppSettings, _: OwnerPrincipal) -> FileResponse:
    row = conn.execute("SELECT * FROM exports WHERE id = ? AND status = 'done'", (export_id,)).fetchone()
    if row is None or not row["file"] or not Path(row["file"]).is_file():
        raise not_found("Export", export_id)
    path = Path(row["file"]).resolve()
    if not path.is_relative_to(settings.exports_dir.resolve()):
        raise not_found("Export", export_id)
    name = row["address"].replace("@", "-at-") + ".zip"
    return FileResponse(path, media_type="application/zip", filename=name)
