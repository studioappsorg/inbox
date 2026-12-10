"""/api/v1/me: the signed-in person's own mail settings: signature, out-of-office, rules, and
phones (app passwords)."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from .. import devices, labels, mailboxes, sanitize, sieve
from ..db import now, transaction
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError
from ..repositories import settings as stored
from ..schemas import Strict
from ..stalwart.client import SIEVE, JmapError, MailServerDown, set_result

router = APIRouter(prefix="/me", tags=["My mail settings"])

_SIEVE_USING = ("urn:ietf:params:jmap:core", SIEVE, "urn:ietf:params:jmap:blob")
AWAY_KEY = "away"


def _mine(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = mailboxes.of_user(conn, user_id)
    if row is None or row["status"] != "active":
        raise ProblemError(404, "no-mailbox", "You don't have a mailbox yet", "Ask an owner to make you one.")
    return row


class Prefs(BaseModel):
    signature: str = Field(default="", max_length=3_000_000)
    """HTML: text, links and pictures (kept as data: in it, so they go out with each message)."""
    """HTML, added under new messages and replies."""
    out_of_office: sieve.OutOfOffice = Field(default_factory=sieve.OutOfOffice)
    rules: list[sieve.Rule] = Field(default_factory=list, max_length=100)


def _load(conn: sqlite3.Connection, mailbox_id: str) -> Prefs:
    row = conn.execute("SELECT * FROM mail_prefs WHERE mailbox_id = ?", (mailbox_id,)).fetchone()
    if row is None:
        return Prefs()
    data = json.loads(row["rules"] or "[]")
    if isinstance(data, list):  # rules only, before out-of-office was kept beside them
        data = {"rules": data}
    return Prefs.model_validate({"signature": row["signature"], **data})


@router.get("/prefs", summary="My signature, out-of-office and rules")
def get_prefs(conn: Db, person: UserPrincipal, settings: AppSettings) -> dict[str, Any]:
    row = _mine(conn, person.id)
    prefs = _load(conn, row["id"])
    return {
        **prefs.model_dump(mode="json"),
        "address": mailboxes.address_of(conn, row),
        "server": devices.server_settings(settings, mailboxes.address_of(conn, row)),
    }


def _install_script(request: Request, conn: sqlite3.Connection, row: sqlite3.Row, text: str) -> None:
    """The person's one active Sieve script, replaced (or removed when there's nothing to do)."""
    jmap = mailboxes.login(request.app.state.mail, conn, row)
    account = jmap.account_id
    scripts = jmap.one("SieveScript/get", {"accountId": account}, using=_SIEVE_USING)["list"]
    have = next((s for s in scripts if s["name"] == sieve.SCRIPT_NAME), None)
    if not text:
        if have:
            jmap.one("SieveScript/set", {"accountId": account, "destroy": [have["id"]]}, using=_SIEVE_USING)
        return
    blob = jmap.upload(account, text.encode(), "application/sieve")["blobId"]
    check = jmap.one("SieveScript/validate", {"accountId": account, "blobId": blob}, using=_SIEVE_USING)
    if check.get("error"):
        raise ProblemError(
            422, "bad-rules", "Those rules couldn't be used", str(check["error"].get("description", ""))
        )
    if have:
        answer = jmap.one(
            "SieveScript/set",
            {
                "accountId": account,
                "update": {have["id"]: {"blobId": blob}},
                "onSuccessActivateScript": have["id"],
            },
            using=_SIEVE_USING,
        )
        set_result(answer, have["id"], action="updated")
    else:
        answer = jmap.one(
            "SieveScript/set",
            {
                "accountId": account,
                "create": {"s": {"name": sieve.SCRIPT_NAME, "blobId": blob}},
                "onSuccessActivateScript": "#s",
            },
            using=_SIEVE_USING,
        )
        set_result(answer, "s")


@router.put("/prefs", summary="Save my signature, out-of-office and rules")
def put_prefs(
    body: Prefs, request: Request, conn: Db, person: UserPrincipal, settings: AppSettings
) -> dict[str, Any]:
    row = _mine(conn, person.id)
    before = _load(conn, row["id"])
    mine = {r["id"]: r["keyword"] for r in labels.of_box(conn, row["id"])}
    for rule in body.rules:
        if rule.action == "label" and rule.label not in mine:
            raise ProblemError(422, "no-label", "A rule's label isn't there any more", "Choose another.")
        if rule.action == "move" and not rule.folder.strip("/ "):
            raise ProblemError(422, "no-folder", "Choose a folder for each rule that moves mail", None)
    if (before.rules, before.out_of_office) != (body.rules, body.out_of_office):
        try:
            _install_script(request, conn, row, sieve.script(body.rules, body.out_of_office, mine))
        except (JmapError, MailServerDown) as exc:
            raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        conn.execute(
            "INSERT INTO mail_prefs (mailbox_id, signature, rules, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (mailbox_id) DO UPDATE SET signature = excluded.signature, rules = excluded.rules,"
            " updated_at = excluded.updated_at",
            (
                row["id"],
                sanitize.clean(body.signature, show_remote=True)[0] if body.signature.strip() else "",
                json.dumps({"rules": [r.model_dump(mode="json") for r in body.rules],
                            "out_of_office": body.out_of_office.model_dump(mode="json")}),
                now(),
            ),
        )  # fmt: skip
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
