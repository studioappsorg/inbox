"""/api/v1/me/push: notifications on the person's own devices (push.py, watch.py): new mail and
calendar reminders. Only for Inbox on its own, not behind StudioHub."""

from __future__ import annotations

import json
import sqlite3
from hashlib import sha256
from typing import Annotated, Any
from zoneinfo import available_timezones

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import Field

from .. import mailboxes, privacy, push, secretbox, watch
from ..accounts import SESSION_COOKIE, token_hash
from ..config import Settings
from ..db import now, transaction
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError, not_found
from ..ids import new_id
from ..schemas import Strict

router = APIRouter(prefix="/me/push", tags=["Notifications"])

MOST_DEVICES = 20


def _alone(settings: Settings) -> None:
    if settings.hub:
        raise ProblemError(409, "behind-studiohub", "Notifications aren't available behind StudioHub yet")


def _changed(request: Request, person_id: str) -> None:
    if notifier := getattr(request.app.state, "notifier", None):
        notifier.changed(person_id)


def _shared(conn: sqlite3.Connection, person_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT m.* FROM shared_members s JOIN mailboxes m ON m.id = s.mailbox_id"
        " WHERE s.user_id = ? AND m.kind = 'shared' AND m.status = 'active' ORDER BY m.local_part",
        (person_id,),
    ).fetchall()
    return [{"id": r["id"], "address": mailboxes.address_of(conn, r)} for r in rows]


def _view(settings: Settings, conn: sqlite3.Connection, person_id: str) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM push_devices WHERE user_id = ? ORDER BY created_at", (person_id,)
    ).fetchall()
    own = mailboxes.of_user(conn, person_id)
    return {
        "key": push.public_key(settings),
        "encrypted": own is not None and privacy.encrypting(conn, own["id"]) is not None,
        "shared": _shared(conn, person_id),
        "devices": [
            {
                "id": r["id"],
                "device": r["endpoint_hash"],
                "label": r["label"],
                "mail": bool(r["mail"]),
                "calendar": bool(r["calendar"]),
                "private": bool(r["private"]),
                "shared": json.loads(r["shared"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ],
    }


@router.get("", summary="My devices with notifications on, and the key to subscribe with")
def status(settings: AppSettings, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(settings)
    return _view(settings, conn, person.id)


class DeviceIn(Strict):
    endpoint: Annotated[str, Field(max_length=2000)]
    p256dh: Annotated[str, Field(max_length=200)]
    auth: Annotated[str, Field(max_length=100)]
    label: Annotated[str, Field(min_length=1, max_length=100)]
    time_zone: Annotated[str, Field(max_length=64)] = "UTC"
    mail: bool = True
    calendar: bool = True
    private: bool = False
    shared: Annotated[list[str], Field(default_factory=list, max_length=200)]


@router.put("", summary="Turn notifications on for this device, or change what it's told")
def put_device(
    body: DeviceIn,
    request: Request,
    settings: AppSettings,
    conn: Db,
    person: UserPrincipal,
    ib_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> dict[str, Any]:
    """The browser calls this again each time Inbox opens, so a new push address, time zone or
    sign-in is kept up with."""
    _alone(settings)
    own = mailboxes.of_user(conn, person.id)
    if own is None or own["status"] != "active" or not ib_session:
        raise ProblemError(409, "no-mailbox", "You don't have a mailbox yet", "Ask an owner to make you one.")
    sub = push.Subscription(body.endpoint, body.p256dh, body.auth)
    if why := push.problem(sub):
        raise ProblemError(422, "not-a-push-service", "This browser can't get notifications", why)
    time_zone = body.time_zone if body.time_zone in available_timezones() else "UTC"
    allowed = {s["id"] for s in _shared(conn, person.id)}
    device = sha256(body.endpoint.encode()).hexdigest()
    sealed = secretbox.seal(
        settings.secrets_dir, json.dumps({"endpoint": sub.endpoint, "p256dh": sub.p256dh, "auth": sub.auth})
    )
    with transaction(conn):
        # Someone else was signed in here before: it's this person's now.
        conn.execute("DELETE FROM push_devices WHERE endpoint_hash = ? AND user_id != ?", (device, person.id))
        count = conn.execute(
            "SELECT COUNT(*) FROM push_devices WHERE user_id = ? AND endpoint_hash != ?", (person.id, device)
        ).fetchone()[0]
        if count >= MOST_DEVICES:
            raise ProblemError(
                409, "too-many", f"That's {MOST_DEVICES} devices already", "Remove one you don't use."
            )
        conn.execute(
            "INSERT INTO push_devices (id, session_hash, user_id, endpoint_hash, sealed, label, time_zone,"
            " mail, calendar, private, shared, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (endpoint_hash) DO UPDATE SET session_hash = excluded.session_hash,"
            " sealed = excluded.sealed, label = excluded.label, time_zone = excluded.time_zone,"
            " mail = excluded.mail, calendar = excluded.calendar, private = excluded.private,"
            " shared = excluded.shared, updated_at = excluded.updated_at",
            (
                new_id("push"),
                token_hash(ib_session),
                person.id,
                device,
                sealed,
                body.label,
                time_zone,
                int(body.mail),
                int(body.calendar),
                int(body.private),
                json.dumps(sorted(set(body.shared) & allowed)),
                now(),
                now(),
            ),
        )
    _changed(request, person.id)
    return _view(settings, conn, person.id)


@router.delete("/{device_id}", summary="Turn notifications off for a device")
def remove(
    device_id: str, request: Request, settings: AppSettings, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    with transaction(conn):
        gone = conn.execute(
            "DELETE FROM push_devices WHERE id = ? AND user_id = ?", (device_id, person.id)
        ).rowcount
    if not gone:
        raise not_found("Device", device_id)
    _changed(request, person.id)
    return _view(settings, conn, person.id)


@router.post("/{device_id}/test", status_code=204, summary="Send a test notification to a device")
def test(device_id: str, settings: AppSettings, conn: Db, person: UserPrincipal) -> Response:
    device = next((d for d in watch.devices(settings, conn, person.id) if d.id == device_id), None)
    if device is None:
        raise not_found("Device", device_id)
    body = push.message("Notifications are on", "This is what one looks like.", f"{settings.public_url}/mail")
    try:
        push.send(settings, device.sub, body, waits=(1.0,))
    except push.Gone:
        with transaction(conn):
            conn.execute("DELETE FROM push_devices WHERE id = ?", (device_id,))
        raise ProblemError(
            410, "device-gone", "That device has stopped taking notifications", "Turn them on again there."
        ) from None
    except push.NotSent as exc:
        raise ProblemError(502, "push-refused", "The notification couldn't be sent", str(exc)) from None
    return Response(status_code=204)
