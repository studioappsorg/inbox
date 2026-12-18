"""/api/v1/calendar: the signed-in person's calendars and events (design §4): their own, their
teams' (shared mailboxes) and those shared with them. Times come and go in the person's own time
zone, which the web app gives as `tz` (e.g. Australia/Perth)."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import Field

from .. import calendar, mail, mailboxes
from ..deps import Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict
from ..server import NotReady
from ..stalwart.client import JmapError, MailServerDown

router = APIRouter(prefix="/calendar", tags=["Calendar"])

Tz = Annotated[str, Query(max_length=64)]
Status = Literal["accepted", "tentative", "declined"]


def _problem(exc: Exception) -> ProblemError:
    if isinstance(exc, ValueError):
        return ProblemError(422, "invalid", "That event doesn't add up", str(exc))
    if isinstance(exc, JmapError) and exc.kind == "notFound":
        return ProblemError(404, "not-found", "Not found", exc.description or "It isn't there any more.")
    if isinstance(exc, JmapError) and exc.kind == "forbidden":
        return ProblemError(403, "forbidden", "Not yours to change", exc.description)
    return mailboxes.problem_from(exc)


def _guard(work: Any) -> Any:
    try:
        return work()
    except (ValueError, JmapError, MailServerDown, NotReady) as exc:
        raise _problem(exc) from None


def _directory(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM mailboxes WHERE status = 'active' AND server_id IS NOT NULL"
        " ORDER BY kind, display_name"
    ).fetchall()


def viewer(request: Request, conn: sqlite3.Connection, person_id: str) -> calendar.Viewer:
    try:
        box = mail.boxes(request.app.state.mail, conn, person_id)[0]
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None
    rows = _directory(conn)
    names = {mailboxes.address_of(conn, r).lower(): r["display_name"] or r["local_part"] for r in rows}
    teams = frozenset(mailboxes.address_of(conn, r).lower() for r in rows if r["kind"] == "shared")
    mine = {box.address.lower()}
    domain = box.address.rsplit("@", 1)[-1]
    for alias in conn.execute("SELECT local_part FROM aliases WHERE mailbox_id = ?", (box.mailbox_id,)):
        mine.add(f"{alias['local_part']}@{domain}".lower())
    return calendar.Viewer(box=box, me=frozenset(mine), names=names, teams=teams)


# ---------------------------------------------------------------------------- calendars


@router.get("/calendars", summary="My calendars, my teams' and those shared with me")
def list_calendars(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    return {"data": _guard(lambda: calendar.calendars(v)), "colours": calendar.COLOURS}


@router.get("/people", summary="Everyone with a mailbox here, to invite or share with")
def people(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    return {
        "data": [
            {
                "email": mailboxes.address_of(conn, r).lower(),
                "name": r["display_name"] or r["local_part"],
                "team": r["kind"] == "shared",
            }
            for r in _directory(conn)
            if mailboxes.address_of(conn, r).lower() not in v.me
        ]
    }


class CalendarIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    colour: Annotated[str | None, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = None


class CalendarPatch(Strict):
    name: Annotated[str | None, Field(min_length=1, max_length=100)] = None
    colour: Annotated[str | None, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = None
    visible: bool | None = None


@router.post("/calendars", status_code=201, summary="Make a calendar")
def create_calendar(body: CalendarIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    return {"id": _guard(lambda: calendar.create_calendar(v, body.name, body.colour))}


@router.patch("/calendars/{calendar_id}", summary="Rename, recolour, show or hide a calendar")
def change_calendar(
    calendar_id: str, body: CalendarPatch, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.change_calendar(v, calendar_id, body.model_dump(exclude_none=True)))
    return {"ok": True}


@router.delete("/calendars/{calendar_id}", status_code=204, summary="Delete a calendar and its events")
def delete_calendar(calendar_id: str, request: Request, conn: Db, person: UserPrincipal) -> None:
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.delete_calendar(v, calendar_id))


class Sharing(Strict):
    people: dict[Annotated[str, Field(max_length=320)], Literal["see", "change"]] = Field(max_length=200)


@router.get("/calendars/{calendar_id}/sharing", summary="Who a calendar is shared with")
def get_sharing(calendar_id: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    return {"people": _guard(lambda: calendar.sharing(v, calendar_id))}


@router.put("/calendars/{calendar_id}/sharing", summary="Share a calendar: see it, or change it too")
def put_sharing(
    calendar_id: str, body: Sharing, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.share_calendar(v, calendar_id, body.people))
    return {"people": _guard(lambda: calendar.sharing(v, calendar_id))}


# ---------------------------------------------------------------------------- events


@router.get("/events", summary="Events between two days, repeats expanded")
def list_events(
    request: Request,
    conn: Db,
    person: UserPrincipal,
    start: date,
    end: date,
    tz: Tz = "UTC",
    calendars: Annotated[str, Query(max_length=4000)] = "",
) -> dict[str, Any]:
    if (end - start).days > 62 or end < start:
        raise ProblemError(422, "invalid", "Too long a stretch", "Ask for up to two months at a time.")
    v = viewer(request, conn, person.id)
    ids = [c for c in calendars.split(",") if c] or None
    return {"data": _guard(lambda: calendar.events(v, start, end, tz, ids))}


@router.get("/events/{event_id}", summary="One event or occurrence")
def get_event(
    event_id: str, request: Request, conn: Db, person: UserPrincipal, tz: Tz = "UTC"
) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    found: dict[str, Any] = _guard(lambda: calendar.get_event(v, event_id, tz))
    return found


@router.post("/events", status_code=201, summary="Make an event (and send its invitations)")
def create_event(body: calendar.EventIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    return {"id": _guard(lambda: calendar.create_event(v, body))}


class EventChange(Strict):
    event: calendar.EventIn
    scope: Literal["this", "all"] = "all"


@router.put("/events/{event_id}", summary="Change an event: this occurrence, or all of them")
def update_event(
    event_id: str, body: EventChange, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.update_event(v, event_id, body.event, body.scope))
    return {"ok": True}


class Move(Strict):
    start: datetime
    end: datetime
    tz: Annotated[str, Field(max_length=64)] = "UTC"


@router.post("/events/{event_id}/move", summary="Move an event or occurrence to a new time")
def move_event(
    event_id: str, body: Move, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    if body.end <= body.start:
        raise ProblemError(422, "invalid", "That event doesn't add up", "The end is before the start.")
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.move_event(v, event_id, body.start, body.end, body.tz))
    return {"ok": True}


@router.delete(
    "/events/{event_id}", status_code=204, summary="Delete an event: this occurrence, or all of them"
)
def delete_event(
    event_id: str, request: Request, conn: Db, person: UserPrincipal, scope: Literal["this", "all"] = "all"
) -> None:
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.delete_event(v, event_id, scope))


class Reply(Strict):
    status: Status


@router.post("/events/{event_id}/reply", summary="Answer an invitation")
def reply(event_id: str, body: Reply, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    _guard(lambda: calendar.reply(v, event_id, body.status))
    return {"ok": True}


# ---------------------------------------------------------------------------- free and busy


class FreeBusyIn(Strict):
    emails: list[Annotated[str, Field(max_length=320)]] = Field(max_length=20)
    start: date
    end: date
    tz: Annotated[str, Field(max_length=64)] = "UTC"


@router.post("/freebusy", summary="When people in the business are busy (times only)")
def freebusy(body: FreeBusyIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    """Each address → its busy times, or null for someone outside the business (unknown)."""
    if (body.end - body.start).days > 14 or body.end < body.start:
        raise ProblemError(422, "invalid", "Too long a stretch", "Ask for up to two weeks at a time.")
    viewer(request, conn, person.id)  # only people with a mailbox may ask
    tz = calendar.zone(body.tz)
    first = datetime.combine(body.start, datetime.min.time(), tz)
    last = datetime.combine(body.end + timedelta(days=1), datetime.min.time(), tz)
    rows = {mailboxes.address_of(conn, r).lower(): r for r in _directory(conn) if r["kind"] == "person"}
    out: dict[str, Any] = {}
    for email in body.emails:
        row = rows.get(email.lower())
        if row is None:
            out[email] = None
            continue
        try:
            jmap = mailboxes.login(request.app.state.mail, conn, row)
            login = mail.Box(row["id"], jmap, jmap.account_id, email, row["display_name"], False)
            out[email] = calendar.busy_times(login, first, last, tz)
        except (JmapError, MailServerDown, NotReady):
            out[email] = None
    return {"data": out}


# ---------------------------------------------------------------------------- invitations in mail


@router.get("/invitations/{box}/{message_id}", summary="The invitation in a message")
def get_invitation(
    box: str, message_id: str, request: Request, conn: Db, person: UserPrincipal, tz: Tz = "UTC"
) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    b = _guard(lambda: mail.box(request.app.state.mail, conn, person.id, box))
    return {"invitation": _guard(lambda: calendar.invitation(v, b, message_id, tz))}


@router.post("/invitations/{box}/{message_id}", summary="Answer the invitation in a message")
def answer_invitation(
    box: str, message_id: str, body: Reply, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    v = viewer(request, conn, person.id)
    b = _guard(lambda: mail.box(request.app.state.mail, conn, person.id, box))
    return {"event_id": _guard(lambda: calendar.answer_invitation(v, b, message_id, body.status))}
