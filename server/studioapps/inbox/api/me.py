"""/api/v1/me: the signed-in person's own mail settings: signature, out-of-office, rules, and
phones (app passwords)."""

from __future__ import annotations

import sqlite3
import time
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import Field

from .. import devices, domains, mailboxes, own_addresses, rules, signatures
from ..db import now, transaction
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError
from ..repositories import settings as stored
from ..schemas import Strict
from ..stalwart.client import JmapError, MailServerDown

router = APIRouter(prefix="/me", tags=["My mail settings"])


def _mine(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = mailboxes.of_user(conn, user_id)
    if row is None or row["status"] != "active":
        raise ProblemError(404, "no-mailbox", "You don't have a mailbox yet", "Ask an owner to make you one.")
    return row


@router.get("/prefs", summary="My signature, out-of-office, rules and forwarding")
def get_prefs(conn: Db, person: UserPrincipal, settings: AppSettings) -> dict[str, Any]:
    row = _mine(conn, person.id)
    prefs = rules.load(conn, row["id"])
    return {
        **prefs.model_dump(mode="json"),
        "signatures": signatures.chosen(conn, row["id"]),
        "address": mailboxes.address_of(conn, row),
        "server": devices.server_settings(settings, mailboxes.address_of(conn, row)),
    }


@router.put("/prefs", summary="Save my signature, out-of-office, rules and forwarding")
def put_prefs(
    body: rules.Prefs, request: Request, conn: Db, person: UserPrincipal, settings: AppSettings
) -> dict[str, Any]:
    row = _mine(conn, person.id)
    before = rules.load(conn, row["id"])
    if "forwarding" not in body.model_fields_set:
        body.forwarding = before.forwarding
    rules.check(conn, row, body, before)
    if rules.dump(before) != rules.dump(body):
        try:
            rules.install(request.app.state.mail, conn, row, body)
        except (JmapError, MailServerDown) as exc:
            raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        conn.execute(
            "INSERT INTO mail_prefs (mailbox_id, signature, rules, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (mailbox_id) DO UPDATE SET signature = excluded.signature, rules = excluded.rules,"
            " updated_at = excluded.updated_at",
            (row["id"], signatures.cleaned(body.signature), rules.dump(body), now()),
        )
        if rules.targets(before) != rules.targets(body):
            to = ", ".join(rules.targets(body)) or "nobody"
            stored.event(
                conn, "forwarding.changed", f"{mailboxes.address_of(conn, row)} now forwards to {to}"
            )
    return get_prefs(conn, person, settings)


class SignatureIn(Strict):
    address: Annotated[str, Field(min_length=3, max_length=318)]
    signature: Annotated[str, Field(max_length=3_000_000)] | None
    """HTML. Empty: no signature on mail from this address. null: back to the usual one."""


@router.put("/signatures", summary="My signature for one of the addresses I send from")
def put_signature(
    body: SignatureIn, request: Request, conn: Db, person: UserPrincipal, settings: AppSettings
) -> dict[str, Any]:
    from .. import mail

    try:
        boxes = mail.boxes(request.app.state.mail, conn, person.id)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    address = body.address.strip().lower()
    if address not in {a.lower() for b in boxes for a in (b.address, *b.aliases)}:
        raise ProblemError(422, "not-yours", "That isn't an address you send from", None)
    with transaction(conn):
        signatures.set_for(conn, boxes[0].mailbox_id, address, body.signature)
    return get_prefs(conn, person, settings)


# ---------------------------------------------------------------------------- phones


@router.get("/devices", summary="My phones and mail apps")
def list_devices(conn: Db, person: UserPrincipal) -> dict[str, Any]:
    row = _mine(conn, person.id)
    return {"data": devices.listed(conn, row["id"])}


class DeviceIn(Strict):
    label: Annotated[str, Field(min_length=1, max_length=100)]
    kind: str = "other"


@router.post("/devices", status_code=201, summary="Add a phone (makes its app password)")
def add_device(
    body: DeviceIn, request: Request, conn: Db, person: UserPrincipal, settings: AppSettings
) -> dict[str, Any]:
    """The answer holds the password once, and a link (with its QR code) that opens the settings
    on the phone, or downloads the iPhone profile. The link works for 15 minutes."""
    row = _mine(conn, person.id)
    made = devices.create(request.app.state.mail, conn, row, body.label, body.kind)
    address = mailboxes.address_of(conn, row)
    business = stored.get_group(conn, "business", stored.Business).name
    token = request.app.state.setup_links.add(
        devices.Setup(address, person.name, made["password"], time.time() + devices.SETUP_LIFETIME, business)
    )
    link = f"{settings.public_url}/p/{token}"
    return {
        **made,
        "address": address,
        "server": devices.server_settings(settings, address),
        "setup_url": link,
        "profile_url": f"{link}/profile.mobileconfig",
        "qr_svg": devices.qr_svg(link),
    }


@router.delete("/devices/{device_id}", status_code=204, summary="Remove a phone (its password stops working)")
def remove_device(device_id: str, request: Request, conn: Db, person: UserPrincipal) -> Response:
    row = _mine(conn, person.id)
    devices.revoke(request.app.state.mail, conn, row, device_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------- only I can read my mail


def _own_box(request: Request, conn: sqlite3.Connection, user_id: str) -> Any:
    from .. import mail

    try:
        return mail.boxes(request.app.state.mail, conn, user_id)[0]
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None


class TurnOn(Strict):
    public_key: Annotated[str, Field(min_length=100, max_length=100_000)]
    locked_private_key: Annotated[str, Field(min_length=100, max_length=200_000)]


class NewPassphrase(Strict):
    locked_private_key: Annotated[str, Field(min_length=100, max_length=200_000)]


@router.get("/privacy", summary="Only I can read my mail: on or off, and the mail already there")
def privacy_status(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    from .. import privacy

    return privacy.status(conn, _own_box(request, conn, person.id))


@router.post("/privacy", summary="Turn it on, with the key made in the browser")
def privacy_on(body: TurnOn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    from .. import privacy

    b = _own_box(request, conn, person.id)
    try:
        found = privacy.turn_on(conn, b, body.public_key, body.locked_private_key)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        stored.event(conn, "privacy.on", f"{b.address} turned on only-I-can-read-my-mail")
    return found


@router.delete("/privacy", summary="Turn it off (mail already encrypted stays so)")
def privacy_off(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    from .. import privacy

    b = _own_box(request, conn, person.id)
    try:
        found = privacy.turn_off(conn, b)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        stored.event(conn, "privacy.off", f"{b.address} turned off only-I-can-read-my-mail")
    return found


@router.get("/privacy/key", summary="My private key, locked with my passphrase (to unlock in the browser)")
def privacy_key(request: Request, conn: Db, person: UserPrincipal) -> Response:
    from .. import privacy

    b = _own_box(request, conn, person.id)
    found = privacy.row(conn, b.mailbox_id)
    if found is None:
        raise ProblemError(404, "no-key", "There's no key yet", None)
    return Response(
        found["locked_private_key"],
        media_type="application/pgp-keys",
        headers={"Cache-Control": "no-store", "Content-Disposition": 'inline; filename="my-mail-key.asc"'},
    )


@router.put("/privacy/key", summary="The same key, locked with a new passphrase")
def privacy_passphrase(
    body: NewPassphrase, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    from .. import privacy

    b = _own_box(request, conn, person.id)
    privacy.change_passphrase(conn, b, body.locked_private_key)
    with transaction(conn):
        stored.event(conn, "privacy.passphrase", f"{b.address} changed their mail passphrase")
    return privacy.status(conn, b)


@router.post("/privacy/existing", summary="Encrypt the mail already in my mailbox (in the background)")
def privacy_existing(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    from .. import privacy

    b = _own_box(request, conn, person.id)
    try:
        return privacy.start_existing(conn, b)
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None


# ---------------------------------------------------------------------------- my own addresses


class OwnAddressIn(Strict):
    address: Annotated[str, Field(min_length=1, max_length=318)]
    """`olive`, or a whole address (olive@cakes.com)."""
    domain: Annotated[str, Field(max_length=253)] = ""
    """For an address without @: its domain. Empty: the business's primary."""


class OwnDomainIn(Strict):
    name: Annotated[str, Field(min_length=3, max_length=253)]


@router.get("/addresses", summary="My addresses and domains, and how many more I can add")
def my_addresses(conn: Db, person: UserPrincipal) -> dict[str, Any]:
    return own_addresses.summary(conn, person.id)


@router.post("/addresses", status_code=201, summary="Add an address to my mailbox")
def add_my_address(body: OwnAddressIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    own_addresses.add_address(request.app.state.mail, conn, person.id, body.address, body.domain or None)
    return own_addresses.summary(conn, person.id)


@router.put("/addresses/{address}", summary="Change an address I added")
def change_my_address(
    address: str, body: OwnAddressIn, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    own_addresses.change_address(
        request.app.state.mail, conn, person.id, address, body.address, body.domain or None
    )
    return own_addresses.summary(conn, person.id)


@router.delete("/addresses/{address}", summary="Remove an address I added")
def remove_my_address(address: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    own_addresses.remove_address(request.app.state.mail, conn, person.id, address)
    return own_addresses.summary(conn, person.id)


@router.post("/domains", status_code=201, summary="Add a domain of my own")
def add_my_domain(body: OwnDomainIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    domain_id = own_addresses.add_domain(request.app.state.mail, conn, person.id, body.name)
    return {
        **own_addresses.summary(conn, person.id),
        "domain": domains.public(conn, domains.get(conn, domain_id)),
    }


@router.delete("/domains/{domain_id}", summary="Remove a domain of mine (once no address uses it)")
def remove_my_domain(domain_id: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    own_addresses.remove_domain(request.app.state.mail, conn, person.id, domain_id)
    return own_addresses.summary(conn, person.id)
