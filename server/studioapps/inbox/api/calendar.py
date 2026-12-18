"""/api/v1/calendar: the signed-in person's calendars and events (design §4). Times come and go
in the person's own time zone, which the web app gives as `tz` (e.g. Australia/Perth)."""

from __future__ import annotations

from datetime import date, datetime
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


def _mine(request: Request, conn: Db, person_id: str) -> mail.Box:
    try:
        return mail.boxes(request.app.state.mail, conn, person_id)[0]
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


def _guard(work: Any) -> Any:
    try:
        return work()
    except ValueError as exc:
        raise ProblemError(422, "invalid", "That event doesn't add up", str(exc)) from None
    except JmapError as exc:
        if exc.kind == "notFound":
            raise ProblemError(
                404, "not-found", "Not found", exc.description or "It isn't there any more."
            ) from None
        raise mailboxes.problem_from(exc) from None
    except (MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None


@router.get("/calendars", summary="My calendars")
def list_calendars(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _mine(request, conn, person.id)
    return {"data": _guard(lambda: calendar.calendars(b)), "colours": calendar.COLOURS}


class CalendarIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    colour: Annotated[str | None, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = None


class CalendarPatch(Strict):
    name: Annotated[str | None, Field(min_length=1, max_length=100)] = None
    colour: Annotated[str | None, Field(pattern=r"^#[0-9a-fA-F]{6}$")] = None
    visible: bool | None = None


@router.post("/calendars", status_code=201, summary="Make a calendar")
def create_calendar(body: CalendarIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _mine(request, conn, person.id)
    return {"id": _guard(lambda: calendar.create_calendar(b, body.name, body.colour))}


@router.patch("/calendars/{calendar_id}", summary="Rename, recolour, show or hide a calendar")
def change_calendar(
    calendar_id: str, body: CalendarPatch, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _mine(request, conn, person.id)
    _guard(lambda: calendar.change_calendar(b, calendar_id, body.model_dump(exclude_none=True)))
    return {"ok": True}


@router.delete("/calendars/{calendar_id}", status_code=204, summary="Delete a calendar and its events")
def delete_calendar(calendar_id: str, request: Request, conn: Db, person: UserPrincipal) -> None:
    b = _mine(request, conn, person.id)
    _guard(lambda: calendar.delete_calendar(b, calendar_id))


@router.get("/events", summary="Events between two days, repeats expanded")
def list_events(
    request: Request,
    conn: Db,
    person: UserPrincipal,
    start: date,
    end: date,
    tz: Tz = "UTC",
    calendars: Annotated[str, Query(max_length=2000)] = "",
) -> dict[str, Any]:
    if (end - start).days > 62 or end < start:
        raise ProblemError(422, "invalid", "Too long a stretch", "Ask for up to two months at a time.")
    b = _mine(request, conn, person.id)
    ids = [c for c in calendars.split(",") if c] or None
    return {"data": _guard(lambda: calendar.events(b, start, end, tz, ids))}


@router.get("/events/{event_id}", summary="One event or occurrence")
def get_event(
    event_id: str, request: Request, conn: Db, person: UserPrincipal, tz: Tz = "UTC"
) -> dict[str, Any]:
    b = _mine(request, conn, person.id)
    found: dict[str, Any] = _guard(lambda: calendar.get_event(b, event_id, tz))
    return found


@router.post("/events", status_code=201, summary="Make an event")
def create_event(body: calendar.EventIn, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    b = _mine(request, conn, person.id)
    return {"id": _guard(lambda: calendar.create_event(b, body))}


class EventChange(Strict):
    event: calendar.EventIn
    scope: Literal["this", "all"] = "all"


@router.put("/events/{event_id}", summary="Change an event: this occurrence, or all of them")
def update_event(
    event_id: str, body: EventChange, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    b = _mine(request, conn, person.id)
    _guard(lambda: calendar.update_event(b, event_id, body.event, body.scope))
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
    b = _mine(request, conn, person.id)
    _guard(lambda: calendar.move_event(b, event_id, body.start, body.end, body.tz))
    return {"ok": True}


@router.delete(
    "/events/{event_id}", status_code=204, summary="Delete an event: this occurrence, or all of them"
)
def delete_event(
    event_id: str, request: Request, conn: Db, person: UserPrincipal, scope: Literal["this", "all"] = "all"
) -> None:
    b = _mine(request, conn, person.id)
    _guard(lambda: calendar.delete_event(b, event_id, scope))
