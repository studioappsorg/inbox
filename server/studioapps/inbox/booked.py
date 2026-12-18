"""Bookings and Inbox's calendars (design §6), behind StudioHub: questions Bookings asks Inbox
straight away, through the hub (`answers` in the manifest).

- `calendar.put`: an appointment or class someone takes goes on their calendar, in one called
  *From Bookings* (made when first needed). The same `ref` again changes it; nothing is added twice.
- `calendar.remove`: it's off (cancelled, or someone else takes it now).
- `calendar.busy`: when people are busy in their own calendars, so Bookings doesn't book over a
  dentist's appointment. *From Bookings* isn't counted (Bookings knows its own), nor anything
  marked free, declined or cancelled. Times only: never what or where.

A person is found by their mailbox's address, or by the email they sign in with (behind StudioHub
that's often a different one). Someone with no mailbox here is a 404 `no-mailbox`, which Bookings
takes as "nothing to do for them".

Inbox shows *From Bookings* read-only (calendar.py): changes are made in Bookings.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import calendar, mailboxes
from .calendar import CALENDARS, USING, Viewer
from .errors import ProblemError
from .mail import Box
from .server import MailServer, NotReady
from .stalwart.client import JmapError, MailServerDown

CALLERS = ["bookings"]
ANSWERS: list[dict[str, Any]] = [
    {"name": "calendar.put", "callers": CALLERS, "summary": "Put an appointment or class in a calendar"},
    {"name": "calendar.remove", "callers": CALLERS, "summary": "Take one off again"},
    {"name": "calendar.busy", "callers": CALLERS, "summary": "When people are busy in their own calendars"},
]  # fmt: skip

CALENDAR_NAME = calendar.BOOKINGS_CALENDAR
COLOUR = "#0f766e"
UID_SUFFIX = calendar.BOOKINGS_UID
REF = re.compile(r"^[A-Za-z0-9_.:-]{1,120}$")
LONGEST = timedelta(days=200)


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Put(_In):
    email: Annotated[str, Field(min_length=3, max_length=320)]
    ref: Annotated[str, Field(pattern=REF.pattern)]
    title: Annotated[str, Field(min_length=1, max_length=300)]
    start: datetime
    end: datetime
    location: Annotated[str, Field(max_length=300)] = ""
    notes: Annotated[str, Field(max_length=4000)] = ""


class Remove(_In):
    email: Annotated[str, Field(min_length=3, max_length=320)]
    ref: Annotated[str, Field(pattern=REF.pattern)]


class Who(_In):
    email: Annotated[str, Field(min_length=3, max_length=320)]
    tz: Annotated[str, Field(max_length=64)] = "UTC"


class Busy(_In):
    people: Annotated[list[Who], Field(max_length=50)]
    start: datetime
    end: datetime


def _utc(moment: datetime) -> datetime:
    return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC)


def _z(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _person(server: MailServer, conn: sqlite3.Connection, email: str) -> Viewer | None:
    """Their own mailbox, by its address or by the email they sign in with."""
    wanted = email.strip().lower()
    row = None
    for r in conn.execute("SELECT * FROM mailboxes WHERE kind = 'person' AND status = 'active'"):
        if mailboxes.address_of(conn, r).lower() == wanted:
            row = r
            break
    if row is None:
        user = conn.execute(
            "SELECT id FROM users WHERE lower(email) = ? AND active = 1", (wanted,)
        ).fetchone()
        found = mailboxes.of_user(conn, user["id"]) if user else None
        row = found if found is not None and found["status"] == "active" else None
    if row is None or not row["credential"]:
        return None
    jmap = mailboxes.login(server, conn, row)
    address = mailboxes.address_of(conn, row)
    box = Box(row["id"], jmap, jmap.account_id, address, row["display_name"], False)
    return Viewer(box=box, me=frozenset({address.lower()}), names={}, teams=frozenset())


def _no_mailbox(email: str) -> ProblemError:
    return ProblemError(404, "no-mailbox", f"{email} has no mailbox in Inbox", None)


def _calendar(v: Viewer, make: bool) -> str | None:
    """The person's *From Bookings* calendar's id (on the mail server), made if asked."""
    found = v.box.jmap.one("Calendar/get", {"accountId": v.box.account}, USING)["list"]
    for c in found:
        if c.get("name") == CALENDAR_NAME:
            return str(c["id"])
    if not make:
        return None
    answer = v.box.jmap.one(
        "Calendar/set",
        {
            "accountId": v.box.account,
            "create": {"b": {"name": CALENDAR_NAME, "color": COLOUR, "isVisible": True}},
        },
        USING,
    )
    return str(calendar._check(answer, "b")["id"])


def _find(v: Viewer, ref: str) -> str | None:
    got = v.box.jmap.one(
        "CalendarEvent/query", {"accountId": v.box.account, "filter": {"uid": f"{ref}{UID_SUFFIX}"}}, USING
    )
    ids = got.get("ids") or []
    return str(ids[0]) if ids else None


def put(server: MailServer, conn: sqlite3.Connection, q: Put) -> dict[str, Any]:
    v = _person(server, conn, q.email)
    if v is None:
        raise _no_mailbox(q.email)
    start, end = _utc(q.start), _utc(q.end)
    if end <= start:
        raise ProblemError(422, "invalid", "It ends before it starts", None)
    event: dict[str, Any] = {
        "title": q.title,
        "start": start.replace(tzinfo=None).isoformat(timespec="seconds"),
        "timeZone": "Etc/UTC",
        "duration": calendar.format_duration(end - start),
        "description": q.notes,
        "freeBusyStatus": "busy",
        "locations": {"l": {"@type": "Location", "name": q.location}} if q.location else None,
    }
    existing = _find(v, q.ref)
    if existing:
        answer = v.box.jmap.one(
            "CalendarEvent/set", {"accountId": v.box.account, "update": {existing: event}}, USING
        )
        calendar._check(answer, existing, "updated")
        return {"ok": True, "changed": True}
    cal = _calendar(v, make=True)
    made = {k: val for k, val in event.items() if val is not None}
    made.update({"calendarIds": {cal: True}, "uid": f"{q.ref}{UID_SUFFIX}"})
    answer = v.box.jmap.one("CalendarEvent/set", {"accountId": v.box.account, "create": {"e": made}}, USING)
    calendar._check(answer, "e")
    return {"ok": True, "changed": False}


def remove(server: MailServer, conn: sqlite3.Connection, q: Remove) -> dict[str, Any]:
    v = _person(server, conn, q.email)
    if v is None:
        return {"removed": False}
    existing = _find(v, q.ref)
    if not existing:
        return {"removed": False}
    v.box.jmap.one("CalendarEvent/set", {"accountId": v.box.account, "destroy": [existing]}, USING)
    return {"removed": True}


def busy_for(v: Viewer, start: datetime, end: datetime, tz: str) -> list[dict[str, str]]:
    """Their busy times between `start` and `end` (UTC), from their own calendars."""
    zone = calendar.zone(tz)
    own = [
        c["id"]
        for c in calendar.calendars(v)
        if calendar.split(c["id"])[0] == v.box.account and c["name"] != CALENDAR_NAME
    ]
    if not own:
        return []
    first: date = start.astimezone(zone).date()
    last: date = end.astimezone(zone).date()
    out = []
    for e in calendar.events(v, first, last, tz, own):
        if e.get("free") or e.get("my_status") == "declined" or e.get("cancelled"):
            continue
        a = datetime.fromisoformat(e["start"]).replace(tzinfo=zone)
        b = datetime.fromisoformat(e["end"]).replace(tzinfo=zone)
        if b <= start or a >= end:
            continue
        out.append({"start": _z(a), "end": _z(b)})
    return out


def busy(server: MailServer, conn: sqlite3.Connection, q: Busy) -> dict[str, Any]:
    start, end = _utc(q.start), _utc(q.end)
    if end <= start or end - start > LONGEST:
        raise ProblemError(422, "invalid", f"Ask for up to {LONGEST.days} days at a time", None)
    out: dict[str, Any] = {}
    for who in q.people:
        try:
            v = _person(server, conn, who.email)
            out[who.email] = None if v is None else busy_for(v, start, end, who.tz)
        except (JmapError, NotReady):
            out[who.email] = None
    return {"busy": out}


def answer(
    server: MailServer, conn: sqlite3.Connection, question: str, body: dict[str, Any], caller: str
) -> dict[str, Any]:
    if caller not in CALLERS:
        raise ProblemError(403, "not-allowed", "Only Bookings asks this", None)
    try:
        if question == "calendar.put":
            return put(server, conn, Put.model_validate(body))
        if question == "calendar.remove":
            return remove(server, conn, Remove.model_validate(body))
        if question == "calendar.busy":
            return busy(server, conn, Busy.model_validate(body))
    except ValidationError as exc:
        raise ProblemError(422, "invalid", "That question isn't right", str(exc)[:500]) from None
    except (JmapError, MailServerDown, NotReady) as exc:
        raise mailboxes.problem_from(exc) from None
    raise ProblemError(404, "not-found", f"Inbox doesn't answer {question}", None)


_ = CALENDARS  # the capability these need
