"""/api/v1/users: the people who sign in, each with a mailbox.

On its own install, owners add, change and remove people here, and each person gets a mailbox
as they're added. Behind StudioHub, people are added in the hub instead (its calls arrive in
hub.py); the Owner still chooses addresses and what happens to a leaver's mail, under Mailboxes.
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import accounts, addresses, domains, mailboxes, outbound, signin
from .. import own_addresses as own
from ..db import transaction
from ..deps import AppSettings, Db, OwnerPrincipal, UserPrincipal
from ..errors import ProblemError, not_found
from ..schemas import Strict, normalise_email

router = APIRouter(prefix="/users", tags=["People"])
Role = Literal["owner", "user"]


class UserCreate(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    address: Annotated[str, Field(max_length=64)] = ""
    """Before the @ of their new mailbox. Empty: the suggested one (firstname@)."""
    domain: Annotated[str, Field(max_length=253)] = ""
    """After the @: one of the business's domains (id or name). Empty: the primary."""
    email: EmailStr | None = None
    """What they sign in with. Empty: their new address."""
    invite: EmailStr | None = None
    """Send an invitation to this address, outside Inbox: they choose their own password from it,
    and it's kept as their recovery address. Without it, `password` is needed instead."""
    password: Annotated[str, Field(max_length=200)] = ""
    """A starting password to pass on to them; they can change it after signing in."""
    role: Role = "user"
    own_domains: Annotated[int, Field(ge=0, le=own.LIMIT_MAX)] = 0
    """How many domains of their own they may add (My settings > Addresses)."""
    own_addresses: Annotated[int, Field(ge=0, le=own.LIMIT_MAX)] = 0
    """How many addresses of their own they may add."""


class UserUpdate(Strict):
    role: Role | None = None
    name: Annotated[str, Field(min_length=1, max_length=200)] | None = None


def _owners(conn: sqlite3.Connection) -> int:
    count: int = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'owner' AND active = 1").fetchone()[0]
    return count


def _public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    found = accounts.public_user(row)
    found["invited"] = row["password_hash"] == signin.UNUSABLE_PASSWORD
    found["recovery_email"] = row["recovery_email"]
    found["two_step"] = signin.has_factor(conn, row["id"])
    mine = mailboxes.of_user(conn, row["id"])
    found["mailbox"] = (
        {"id": mine["id"], "address": mailboxes.address_of(conn, mine), "status": mine["status"]}
        if mine
        else None
    )
    return found


@router.get("", summary="List people")
def list_users(conn: Db, _: UserPrincipal) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM users WHERE active = 1 ORDER BY name, email").fetchall()
    return {"data": [_public(conn, r) for r in rows]}


@router.get("/suggest-address", summary="The address a new person would get")
def suggest_address(
    conn: Db, _: OwnerPrincipal, name: str = "", email: str = "", domain: str = ""
) -> dict[str, Any]:
    """firstname@, or firstname.lastinitial@ when that's taken (and why), on the domain asked
    for or the primary."""
    domain_id = domains.resolve(conn, domain) if domain or domains.default(conn) else ""
    found = addresses.suggest(conn, name, email, domain_id)
    return {
        "local_part": found.local,
        "domain": domains.name_of(conn, domain_id or None),
        "domain_id": domain_id,
        "clash": found.clash,
    }


def _hub_does(request: Request) -> None:
    if request.app.state.settings.hub:
        raise ProblemError(
            409, "managed-by-studiohub", "Managed in StudioHub", "Add, change and remove people in StudioHub."
        )


@router.post("", status_code=201, summary="Add a person (and their mailbox), or invite them")
def add_user(
    body: UserCreate, request: Request, conn: Db, settings: AppSettings, _: OwnerPrincipal
) -> dict[str, Any]:
    """With `invite`, they get an email with a link to choose their own password (shown here too,
    as `invite_url`, to pass on if the email can't go: Settings > Sending isn't set up)."""
    _hub_does(request)
    server = request.app.state.mail
    if domains.default(conn) is None:
        raise ProblemError(409, "no-domain", "Choose your email domain first", "Settings > Domains.")
    domain_id = domains.resolve(conn, body.domain or None)
    at = domains.name_of(conn, domain_id)
    local = body.address.strip().lower() or addresses.suggest(conn, body.name, "", domain_id).local
    problem = addresses.problem(local)
    if problem:
        raise ProblemError(422, "bad-address", "That address can't be used", problem)
    clash = addresses.taken(conn, local, domain_id)
    if clash:
        raise ProblemError(409, "address-taken", "That address is taken", f"{local}@{at} is {clash}.")
    email = normalise_email(str(body.email) if body.email else f"{local}@{at}")
    invite = normalise_email(str(body.invite)) if body.invite else ""
    if invite and signin.is_ours(conn, invite):
        raise ProblemError(
            422, "invite-inside", "Use an address outside Inbox",
            "The invitation goes to an address they can read now, before their new one works.",
        )  # fmt: skip
    if not invite:
        problem = accounts.password_problem(body.password, email)
        if problem:
            raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    try:
        with transaction(conn):
            accounts.release_email(conn, email)
            user_id = accounts.create_user(
                conn, email=email, name=body.name, password=body.password or "-", role=body.role
            )
            if invite:
                conn.execute(
                    "UPDATE users SET password_hash = ?, recovery_email = ? WHERE id = ?",
                    (signin.UNUSABLE_PASSWORD, invite, user_id),
                )
    except sqlite3.IntegrityError:
        raise ProblemError(409, "email-exists", "Already here", f"{email} can already sign in.") from None
    try:
        mailbox_id = mailboxes.create_person(server, conn, user_id, local, domain_id)
    except ProblemError:
        with transaction(conn):  # no half-made person: try again once the mail server is happy
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        raise
    if body.own_domains or body.own_addresses:
        with transaction(conn):
            own.set_limits(conn, mailbox_id, own_domains=body.own_domains, own_addresses=body.own_addresses)
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    found = _public(conn, row)
    if invite:
        found["invite_url"] = signin.send_invitation(settings, conn, user_id, invite, f"{local}@{at}")
        found["invite_sent"] = outbound.can_send(settings, conn)
    return found


@router.post("/{user_id}/invite", summary="Send someone's invitation again (a new link)")
def resend_invite(
    user_id: str, request: Request, conn: Db, settings: AppSettings, _: OwnerPrincipal
) -> dict[str, Any]:
    _hub_does(request)
    row = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone()
    if row is None:
        raise not_found("Person", user_id)
    if row["password_hash"] != signin.UNUSABLE_PASSWORD or not row["recovery_email"]:
        raise ProblemError(409, "not-invited", "They've already chosen a password", None)
    mine = mailboxes.of_user(conn, user_id)
    address = mailboxes.address_of(conn, mine) if mine else row["email"]
    url = signin.send_invitation(settings, conn, user_id, row["recovery_email"], address)
    return {"invite_url": url, "invite_sent": outbound.can_send(settings, conn)}


@router.post("/{user_id}/clear-two-step", status_code=204, summary="Turn off someone's two-step sign-in")
def clear_two_step(user_id: str, request: Request, conn: Db, _: OwnerPrincipal) -> None:
    """For someone who's lost their phone and their recovery codes: they sign in with just their
    password again, and can set it up anew."""
    _hub_does(request)
    if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
        raise not_found("Person", user_id)
    with transaction(conn):
        signin.clear(conn, user_id)


@router.patch("/{user_id}", summary="Change someone's role or name")
def update_user(
    user_id: str, body: UserUpdate, request: Request, conn: Db, _: OwnerPrincipal
) -> dict[str, Any]:
    _hub_does(request)
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise not_found("Person", user_id)
    if body.role and row["role"] == "owner" and body.role != "owner" and _owners(conn) == 1:
        raise ProblemError(409, "last-owner", "Keep one owner", "Make someone else an owner first.")
    with transaction(conn):
        if body.role:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (body.role, user_id))
        if body.name:
            conn.execute("UPDATE users SET name = ? WHERE id = ?", (body.name, user_id))
    mine = mailboxes.of_user(conn, user_id)
    if body.name and mine is not None:
        mailboxes.set_name(conn, request.app.state.mail, mine["id"], body.name)
    return _public(conn, conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())


class Removal(Strict):
    forward_to: str | None = None
    """The mailbox their new mail goes to for 90 days (design §5). Empty: nobody."""


@router.post("/{user_id}/remove", status_code=204, summary="Remove a person")
def remove_user(
    user_id: str, body: Removal, request: Request, conn: Db, person: OwnerPrincipal, settings: AppSettings
) -> Response:
    """They can't sign in any more. Their mail is forwarded for 90 days, then their mailbox goes
    (export it first under Mailboxes if it's needed). You can't remove yourself."""
    _hub_does(request)
    if user_id == person.id:
        raise ProblemError(
            409, "cant-remove-self", "Can't remove yourself", "Ask another owner to remove you."
        )
    row = conn.execute("SELECT * FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone()
    if row is None:
        raise not_found("Person", user_id)
    if row["role"] == "owner" and _owners(conn) == 1:
        raise ProblemError(409, "last-owner", "Keep one owner", None)
    mine = mailboxes.of_user(conn, user_id)
    if mine is not None:
        mailboxes.start_forwarding(request.app.state.mail, conn, mine["id"], body.forward_to)
    with transaction(conn):
        conn.execute("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM shared_members WHERE user_id = ?", (user_id,))
    return Response(status_code=204)
