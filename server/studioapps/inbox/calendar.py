"""Calendars: each person's own, their teams', and those others share with them, all kept by the
mail server (JMAP for Calendars) and read and changed for them by Inbox (design:
docs/Calendar-and-Files-Design.md §4).

**Whose calendars.** A person's login sees several of the mail server's accounts: their own; the
shared mailboxes they belong to (Inbox's teams: info@, classes@ …, each of which has a calendar
of its own, kept up to date with its members by the mail server); and people who've shared a
calendar with them. So a calendar's id, and an event's, is `<account>.<id>`.

**Times.** Events go to the web app in the person's own time zone, as plain local date-times
("2026-12-21T10:00"), with `all_day` for events without a time. Repeating events come one
occurrence at a time, each with the id that changes *that one* (`id`) and the id that changes
*all of them* (`series_id`); a one-off event has the same id in both. The mail server expands
repeats itself, but its occurrences don't carry everything the series does (whether it's all
day, the repeat rule), so the series are read alongside and matched by uid.

**People.** An event with attendees is organised by whoever made it (or by the team, in a team's
calendar). Saving it sends the invitations, and later the changes, and a cancellation when it's
deleted: people in the business find it in their calendar at once; others get an invitation by
email, through the business's provider. Answering one sends the reply the same way.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

from . import mailboxes
from .mail import Box, boxes
from .server import MailServer
from .stalwart.client import CORE, MAIL, JmapError, set_result

CALENDARS = "urn:ietf:params:jmap:calendars"
PRINCIPALS = "urn:ietf:params:jmap:principals"
AVAILABILITY = "urn:ietf:params:jmap:principals:availability"
USING = (CORE, CALENDARS, PRINCIPALS, AVAILABILITY, MAIL)

COLOURS = [
    "#4768da", "#2e8b57", "#d64541", "#f58220", "#8e44ad", "#1f8a8a",
    "#d6478f", "#a34d26", "#5d6b7e", "#e5a50a", "#2d9cdb", "#5b4fcf",
]  # fmt: skip
"""The colours a new calendar gets, in turn (the same twelve as StudioHub's Appearance)."""

BOOKINGS_CALENDAR = "From Bookings"
"""The calendar Bookings keeps for each person (booked.py): read-only here."""
BOOKINGS_UID = "@bookings"
"""The end of the uid of every event Bookings put there."""
WEEKDAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")

READ = {"mayReadFreeBusy": True, "mayReadItems": True}
WRITE = {**READ, "mayWriteAll": True, "mayWriteOwn": True, "mayUpdatePrivate": True, "mayRSVP": True}


# ---------------------------------------------------------------------------- times


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def _known(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


_DURATION = re.compile(r"^(-)?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def parse_duration(text: str | None) -> timedelta:
    m = _DURATION.match(text or "")
    if not m:
        return timedelta(0)
    sign, w, d, h, mi, s = m.groups()
    total = timedelta(
        weeks=int(w or 0), days=int(d or 0), hours=int(h or 0), minutes=int(mi or 0), seconds=int(s or 0)
    )
    return -total if sign else total


def format_duration(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    if seconds <= 0:
        return "PT0S"
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    out = "P" + (f"{days}D" if days else "")
    if hours or minutes or secs:
        out += (
            "T"
            + (f"{hours}H" if hours else "")
            + (f"{minutes}M" if minutes else "")
            + (f"{secs}S" if secs else "")
        )
    return out if out != "P" else "PT0S"


def _local(text: str) -> datetime:
    return datetime.fromisoformat(text[:19])


def _show(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


# ---------------------------------------------------------------------------- ids and accounts


def split(public_id: str) -> tuple[str, str]:
    """`<account>.<id>` → (account, id)."""
    account, _, item = public_id.partition(".")
    if not item:
        raise JmapError("notFound", "That isn't there any more")
    return account, item


def join(account: str, item: str) -> str:
    return f"{account}.{item}"


@dataclass(frozen=True, slots=True)
class Viewer:
    """Who's looking: their mailbox, the addresses that are theirs, and the business's mailboxes
    (to say whose a shared calendar is)."""

    box: Box
    me: frozenset[str]
    """Their own addresses, lower case: an attendee with one of these is them."""
    names: dict[str, str]
    """Address (lower case) → the person's or team's name, for every mailbox in the business."""
    teams: frozenset[str]
    """The addresses (lower case) of the shared mailboxes: Inbox's teams."""


def directory(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Every mailbox in the business, people's and shared."""
    return conn.execute(
        "SELECT * FROM mailboxes WHERE status = 'active' AND server_id IS NOT NULL"
        " ORDER BY kind, display_name"
    ).fetchall()


def viewer_for(server: MailServer, conn: sqlite3.Connection, person_id: str) -> Viewer:
    box = boxes(server, conn, person_id)[0]
    rows = directory(conn)
    names = {mailboxes.address_of(conn, r).lower(): r["display_name"] or r["local_part"] for r in rows}
    teams = frozenset(mailboxes.address_of(conn, r).lower() for r in rows if r["kind"] == "shared")
    mine = {box.address.lower()}
    domain = box.address.rsplit("@", 1)[-1]
    for alias in conn.execute("SELECT local_part FROM aliases WHERE mailbox_id = ?", (box.mailbox_id,)):
        mine.add(f"{alias['local_part']}@{domain}".lower())
    return Viewer(box=box, me=frozenset(mine), names=names, teams=teams)


def _accounts(v: Viewer) -> list[tuple[str, str]]:
    """Every account the person's login may open calendars in: (account id, its address)."""
    found = []
    for account_id, info in v.box.jmap.accounts().items():
        if CALENDARS in (info.get("accountCapabilities") or {}):
            found.append((account_id, str(info.get("name") or "").lower()))
    own = v.box.account
    return sorted(found, key=lambda a: (a[0] != own, a[1] not in v.teams, a[1]))


def _calendar_out(v: Viewer, account: str, address: str, c: dict[str, Any]) -> dict[str, Any]:
    rights = c.get("myRights") or {}
    own = account == v.box.account
    name = str(c.get("name") or "Calendar")
    owner_name = None if own else v.names.get(address, address)
    if name.startswith("Stalwart Calendar"):  # the mail server's name for an account's first one
        name = "My calendar" if own else (owner_name or "Calendar")
    can_write = bool(rights.get("mayWriteAll") or rights.get("mayWriteOwn"))
    bookings = own and name == BOOKINGS_CALENDAR
    if bookings:
        can_write = False
    return {
        "id": join(account, c["id"]),
        "name": name,
        "colour": c.get("color") or (COLOURS[0] if own else COLOURS[(sum(map(ord, address)) % 11) + 1]),
        "default": bool(c.get("isDefault")) and own,
        "visible": c.get("isVisible", True) is not False,
        "can_write": can_write,
        "can_share": bool(rights.get("mayShare")) and own,
        "can_delete": bool(rights.get("mayDelete")) and own and not c.get("isDefault") and not bookings,
        "from_bookings": bookings,
        "owner": owner_name,
        "team": not own and address in v.teams,
        "read_only_reason": None
        if can_write
        else "Bookings keeps this calendar: change these in Bookings."
        if bookings
        else f"{owner_name or 'Its owner'} shares this calendar for you to see, not change.",
    }


# ---------------------------------------------------------------------------- calendars


def calendars(v: Viewer) -> list[dict[str, Any]]:
    accounts = _accounts(v)
    calls = [("Calendar/get", {"accountId": a}, f"c{i}") for i, (a, _) in enumerate(accounts)]
    answers = v.box.jmap.call(calls, USING, raw=True) if calls else []
    out: list[dict[str, Any]] = []
    for (account, address), (name, args, _tag) in zip(accounts, answers, strict=False):
        if name == "error":
            continue
        listed = sorted(
            args.get("list") or [],
            key=lambda c: (not c.get("isDefault"), c.get("sortOrder") or 0, c.get("name") or ""),
        )
        out.extend(_calendar_out(v, account, address, c) for c in listed)
    return out


def _check(answer: dict[str, Any], key: str, action: str = "created") -> dict[str, Any]:
    return set_result(answer, key, action=action)


def create_calendar(v: Viewer, name: str, colour: str | None) -> str:
    b = v.box
    existing = b.jmap.one("Calendar/get", {"accountId": b.account, "properties": ["id"]}, USING)["list"]
    answer = b.jmap.one(
        "Calendar/set",
        {
            "accountId": b.account,
            "create": {"c": {"name": name, "color": colour or COLOURS[len(existing) % 12]}},
        },
        USING,
    )
    return join(b.account, str(_check(answer, "c")["id"]))


def change_calendar(v: Viewer, calendar_id: str, patch: dict[str, Any]) -> None:
    account, item = split(calendar_id)
    changes: dict[str, Any] = {}
    if "name" in patch:
        changes["name"] = patch["name"]
    if "colour" in patch:
        changes["color"] = patch["colour"]
    if "visible" in patch:
        changes["isVisible"] = bool(patch["visible"])
    if not changes:
        return
    answer = v.box.jmap.one("Calendar/set", {"accountId": account, "update": {item: changes}}, USING)
    _check(answer, item, "updated")


def share_calendar(v: Viewer, calendar_id: str, people: dict[str, Literal["see", "change"]]) -> None:
    """Who else sees it (`see`) or may change it too (`change`), by their address. Anyone left out
    no longer sees it."""
    account, item = split(calendar_id)
    if account != v.box.account:
        raise JmapError("forbidden", "Only its owner can share a calendar")
    found = v.box.jmap.one("Principal/get", {"accountId": account}, USING)["list"]
    by_address = {str(p.get("email") or "").lower(): p["id"] for p in found}
    share: dict[str, Any] = {}
    for address, level in people.items():
        principal = by_address.get(address.lower())
        if principal is None:
            raise JmapError("notFound", f"{address} doesn't have a mailbox here")
        if principal != account:
            share[principal] = WRITE if level == "change" else READ
    answer = v.box.jmap.one(
        "Calendar/set", {"accountId": account, "update": {item: {"shareWith": share}}}, USING
    )
    _check(answer, item, "updated")


def sharing(v: Viewer, calendar_id: str) -> dict[str, str]:
    """Address → "see" or "change", for the people a calendar is shared with."""
    account, item = split(calendar_id)
    got = v.box.jmap.call(
        [
            ("Calendar/get", {"accountId": account, "ids": [item], "properties": ["shareWith"]}, "c"),
            ("Principal/get", {"accountId": account}, "p"),
        ],
        USING,
    )
    shared = ((got[0][1].get("list") or [{}])[0] or {}).get("shareWith") or {}
    emails = {p["id"]: str(p.get("email") or "").lower() for p in got[1][1].get("list") or []}
    return {
        emails[p]: "change" if (rights or {}).get("mayWriteAll") else "see"
        for p, rights in shared.items()
        if p in emails
    }


def delete_calendar(v: Viewer, calendar_id: str) -> None:
    account, item = split(calendar_id)
    answer = v.box.jmap.one(
        "Calendar/set", {"accountId": account, "destroy": [item], "onDestroyRemoveEvents": True}, USING
    )
    if item not in (answer.get("destroyed") or []):
        failed = (answer.get("notDestroyed") or {}).get(item) or {}
        raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")), 0, failed)


# ---------------------------------------------------------------------------- events in


class Repeat(BaseModel):
    frequency: Literal["daily", "weekly", "monthly", "yearly"]
    interval: int = Field(default=1, ge=1, le=99)
    days: list[str] = Field(default_factory=list, max_length=7)
    """For weekly: which days ("mo" … "su"); none means the event's own day."""
    until: date | None = None
    count: int | None = Field(default=None, ge=1, le=999)

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[str]) -> list[str]:
        bad = [d for d in value if d not in WEEKDAYS]
        if bad:
            raise ValueError(f"Not a day of the week: {', '.join(bad)}")
        return sorted(set(value), key=WEEKDAYS.index)


class Person(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    name: str = Field(default="", max_length=200)


class EventIn(BaseModel):
    calendar_id: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=500)
    start: datetime
    """Local to `time_zone` (or the date, for an all-day event)."""
    end: datetime
    all_day: bool = False
    time_zone: str = Field(default="UTC", max_length=64)
    location: str = Field(default="", max_length=500)
    video: str = Field(default="", max_length=2000)
    notes: str = Field(default="", max_length=20_000)
    repeat: Repeat | None = None
    reminders: list[int] = Field(default_factory=list, max_length=5)
    """Minutes before the start (0: at the start)."""
    attendees: list[Person] = Field(default_factory=list, max_length=19)
    """Everyone else invited; the person making it organises it. The mail server allows 20 in all."""

    @field_validator("reminders")
    @classmethod
    def _reminders(cls, value: list[int]) -> list[int]:
        if any(m < 0 or m > 40320 for m in value):
            raise ValueError("A reminder can be up to four weeks before")
        return sorted(set(value))


def _times(e: EventIn) -> tuple[datetime, datetime]:
    start = e.start.replace(tzinfo=None, second=0, microsecond=0)
    end = e.end.replace(tzinfo=None, second=0, microsecond=0)
    if e.all_day:
        start = start.replace(hour=0, minute=0)
        end = end.replace(hour=0, minute=0)
        if end <= start:
            end = start + timedelta(days=1)
    elif end <= start:
        raise ValueError("The end is before the start")
    return start, end


def _alert(minutes: int) -> dict[str, Any]:
    offset = ("-" + format_duration(timedelta(minutes=minutes))) if minutes else "PT0S"
    return {"@type": "Alert", "trigger": {"@type": "OffsetTrigger", "offset": offset}, "action": "email"}


def _jscalendar(e: EventIn, calendar: str) -> dict[str, Any]:
    start, end = _times(e)
    location = e.location.strip()
    video = e.video.strip()
    event: dict[str, Any] = {
        "@type": "Event",
        "title": e.title.strip() or "(no title)",
        "start": start.isoformat(timespec="seconds"),
        "duration": format_duration(end - start),
        "calendarIds": {calendar: True},
        "description": e.notes,
        "locations": {"l1": {"@type": "Location", "name": location}} if location else None,
        "virtualLocations": {"v1": {"@type": "VirtualLocation", "uri": video}} if video else None,
        "alerts": {f"r{i}": _alert(m) for i, m in enumerate(e.reminders)} or None,
        "recurrenceRule": _rule(e.repeat) if e.repeat else None,
    }
    if e.all_day:
        event["showWithoutTime"] = True
        event["timeZone"] = None
    else:
        event["showWithoutTime"] = False
        event["timeZone"] = e.time_zone if _known(e.time_zone) else "UTC"
    return event


def _address(p: dict[str, Any]) -> str:
    return str(p.get("calendarAddress") or p.get("email") or "").lower().removeprefix("mailto:")


def _participants(
    attendees: list[Person], organiser: str, organiser_name: str, before: dict[str, Any] | None = None
) -> dict[str, Any]:
    """The organiser and the attendees, keeping the answers already given by anyone still invited."""
    answered = {_address(p): p for p in (before or {}).values() if isinstance(p, dict)}
    out: dict[str, Any] = {
        "p0": {
            "@type": "Participant",
            "name": organiser_name,
            "calendarAddress": f"mailto:{organiser}",
            "roles": {"owner": True, "attendee": True},
            "participationStatus": "accepted",
        }
    }
    seen = {organiser.lower()}
    for i, person in enumerate(attendees, start=1):
        address = person.email.strip().lower()
        if address in seen:
            continue
        seen.add(address)
        old = answered.get(address) or {}
        out[f"p{i}"] = {
            "@type": "Participant",
            "name": person.name.strip() or old.get("name") or "",
            "calendarAddress": f"mailto:{address}",
            "roles": {"attendee": True},
            "participationStatus": old.get("participationStatus") or "needs-action",
            "expectReply": True,
        }
    return out


def _rule(r: Repeat) -> dict[str, Any]:
    rule: dict[str, Any] = {"@type": "RecurrenceRule", "frequency": r.frequency}
    if r.interval > 1:
        rule["interval"] = r.interval
    if r.frequency == "weekly" and r.days:
        rule["byDay"] = [{"@type": "NDay", "day": d} for d in r.days]
    if r.until:
        rule["until"] = f"{r.until.isoformat()}T23:59:59"
    elif r.count:
        rule["count"] = r.count
    return rule


def _repeat_out(rule: dict[str, Any] | None) -> dict[str, Any] | None:
    if not rule:
        return None
    until = rule.get("until")
    return {
        "frequency": rule.get("frequency", "weekly"),
        "interval": rule.get("interval") or 1,
        "days": [d.get("day") for d in rule.get("byDay") or [] if isinstance(d, dict)],
        "until": str(until)[:10] if until else None,
        "count": rule.get("count"),
    }


# ---------------------------------------------------------------------------- events out

_PROPERTIES = [
    "id", "uid", "calendarIds", "title", "start", "duration", "timeZone", "showWithoutTime",
    "recurrenceId", "recurrenceRule", "locations", "virtualLocations", "description", "alerts",
    "participants", "organizerCalendarAddress", "replyTo", "freeBusyStatus", "status",
]  # fmt: skip


def _place(e: dict[str, Any]) -> str:
    for loc in (e.get("locations") or {}).values():
        if isinstance(loc, dict) and loc.get("name"):
            return str(loc["name"])
    return ""


def _video(e: dict[str, Any]) -> str:
    for loc in (e.get("virtualLocations") or {}).values():
        if isinstance(loc, dict) and loc.get("uri"):
            return str(loc["uri"])
    return ""


def _reminders(e: dict[str, Any]) -> list[int]:
    out = []
    for alert in (e.get("alerts") or {}).values():
        trigger = (alert or {}).get("trigger") or {}
        if trigger.get("@type", "OffsetTrigger") == "OffsetTrigger":
            out.append(int(-parse_duration(trigger.get("offset")).total_seconds() // 60))
    return sorted(m for m in out if m >= 0)


def _organiser(e: dict[str, Any]) -> str:
    found = str(e.get("organizerCalendarAddress") or "").lower().removeprefix("mailto:")
    if found:
        return found
    for p in (e.get("participants") or {}).values():
        if isinstance(p, dict) and (p.get("roles") or {}).get("owner"):
            return _address(p)
    return str((e.get("replyTo") or {}).get("imip") or "").lower().removeprefix("mailto:")


def shape(
    e: dict[str, Any], series: dict[str, Any] | None, viewer: ZoneInfo, account: str, me: frozenset[str]
) -> dict[str, Any]:
    """An occurrence (or a one-off event) as the web app shows it, in the viewer's time zone."""
    master = series or e
    all_day = bool(master.get("showWithoutTime") or e.get("showWithoutTime"))
    start = _local(str(e.get("start")))
    length = parse_duration(str(e.get("duration") or master.get("duration") or "PT0S"))
    own_zone = e.get("timeZone") or master.get("timeZone")
    if all_day:
        shown_start, shown_end = start, start + max(length, timedelta(days=1))
    else:
        at = start.replace(tzinfo=zone(own_zone)).astimezone(viewer)
        shown_start, shown_end = at.replace(tzinfo=None), (at + length).replace(tzinfo=None)
    repeating = bool(master.get("recurrenceRule")) or bool(e.get("recurrenceId"))
    people = e.get("participants") if e.get("participants") is not None else master.get("participants")
    organiser = _organiser(e) or _organiser(master)
    attendees = []
    my_status = None
    for p in (people or {}).values():
        if not isinstance(p, dict):
            continue
        address = _address(p)
        status = str(p.get("participationStatus") or "needs-action")
        mine = address in me
        if mine and address != organiser:
            my_status = status
        attendees.append(
            {
                "email": address,
                "name": p.get("name") or "",
                "status": status,
                "organiser": address == organiser,
                "me": mine,
            }
        )
    attendees.sort(key=lambda a: (not a["organiser"], a["name"] or a["email"]))
    calendar = next(iter((e.get("calendarIds") or master.get("calendarIds") or {}).keys()), None)
    notes = e.get("description") if e.get("description") is not None else master.get("description")
    return {
        "id": join(account, e["id"]),
        "series_id": join(account, master["id"]),
        "uid": e.get("uid"),
        "repeating": repeating,
        "calendar_id": join(account, calendar) if calendar else None,
        "title": e.get("title") or master.get("title") or "(no title)",
        "start": _show(shown_start),
        "end": _show(shown_end),
        "all_day": all_day,
        "time_zone": None if all_day else (own_zone or "UTC"),
        "location": _place(e) or _place(master),
        "video": _video(e) or _video(master),
        "notes": str(notes or ""),
        "repeat": _repeat_out(master.get("recurrenceRule")),
        "reminders": _reminders(e if e.get("alerts") is not None else master),
        "attendees": attendees if any(not a["organiser"] for a in attendees) else [],
        "organiser": organiser or None,
        "invitation": my_status is not None,
        "my_status": my_status,
        "free": (e.get("freeBusyStatus") or master.get("freeBusyStatus")) == "free",
        "cancelled": (e.get("status") or master.get("status")) == "cancelled",
        "from_bookings": str(e.get("uid") or master.get("uid") or "").endswith(BOOKINGS_UID),
    }


def _window(first: date, last: date, viewer: ZoneInfo) -> dict[str, Any]:
    after = datetime.combine(first, datetime.min.time(), viewer).astimezone(UTC) - timedelta(days=1)
    before = datetime.combine(last + timedelta(days=1), datetime.min.time(), viewer).astimezone(
        UTC
    ) + timedelta(days=1)
    return {"after": after.strftime("%Y-%m-%dT%H:%M:%S"), "before": before.strftime("%Y-%m-%dT%H:%M:%S")}


def events(
    v: Viewer, first: date, last: date, viewer_zone: str, calendar_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    """Every occurrence from the start of `first` to the end of `last`, in the viewer's zone, in
    the calendars asked for (all of them if none)."""
    viewer = zone(viewer_zone)
    window = _window(first, last, viewer)
    wanted = set(calendar_ids or [])
    accounts = sorted({split(c)[0] for c in wanted}) if wanted else [a for a, _ in _accounts(v)]
    start_of = _show(datetime.combine(first, datetime.min.time()))
    end_of = _show(datetime.combine(last + timedelta(days=1), datetime.min.time()))
    out = []
    for account in accounts:
        ids = {"name": "CalendarEvent/query", "path": "/ids"}
        try:
            answers = v.box.jmap.call(
                [
                    (
                        "CalendarEvent/query",
                        {
                            "accountId": account,
                            "filter": window,
                            "expandRecurrences": True,
                            "timeZone": "Etc/UTC",
                        },
                        "o",
                    ),
                    (
                        "CalendarEvent/get",
                        {"accountId": account, "#ids": {"resultOf": "o", **ids}, "properties": _PROPERTIES},
                        "og",
                    ),
                    ("CalendarEvent/query", {"accountId": account, "filter": window}, "s"),
                    (
                        "CalendarEvent/get",
                        {"accountId": account, "#ids": {"resultOf": "s", **ids}, "properties": _PROPERTIES},
                        "sg",
                    ),
                ],
                USING,
            )
        except JmapError:
            continue  # a calendar no longer shared: the others still show
        series = {e.get("uid"): e for e in answers[3][1].get("list") or []}
        for e in answers[1][1].get("list") or []:
            shown = shape(e, series.get(e.get("uid")), viewer, account, v.me)
            if wanted and shown["calendar_id"] not in wanted:
                continue
            if shown["end"] <= start_of or shown["start"] >= end_of:
                continue
            if not shown["repeating"]:
                shown["id"] = shown["series_id"]
            out.append(shown)
    out.sort(key=lambda e: (not e["all_day"], e["start"], e["title"]))
    return out


def _series_of(v: Viewer, account: str, uid: str) -> dict[str, Any] | None:
    ids = v.box.jmap.one("CalendarEvent/query", {"accountId": account, "filter": {"uid": uid}}, USING)["ids"]
    if not ids:
        return None
    found = v.box.jmap.one(
        "CalendarEvent/get", {"accountId": account, "ids": ids[:1], "properties": _PROPERTIES}, USING
    )["list"]
    return dict(found[0]) if found else None


def _get(v: Viewer, account: str, item: str, properties: list[str] | None = None) -> dict[str, Any]:
    found = v.box.jmap.one(
        "CalendarEvent/get",
        {"accountId": account, "ids": [item], "properties": properties or _PROPERTIES},
        USING,
    )["list"]
    if not found:
        raise JmapError("notFound", "That event isn't there any more")
    return dict(found[0])


def get_event(v: Viewer, event_id: str, viewer_zone: str) -> dict[str, Any]:
    account, item = split(event_id)
    e = _get(v, account, item)
    series = _series_of(v, account, str(e.get("uid"))) if e.get("recurrenceId") else e
    return shape(e, series or e, zone(viewer_zone), account, v.me)


def _organiser_for(v: Viewer, account: str) -> tuple[str, str]:
    """Who organises an event made in this account's calendar: the person, or the team (whose
    replies then come to the team's mailbox)."""
    info = v.box.jmap.accounts().get(account) or {}
    address = str(info.get("name") or "").lower()
    if account == v.box.account or not address:
        address = v.box.address.lower()
    return address, v.names.get(address, v.box.name)


def _not_bookings(v: Viewer, account: str, item: str) -> None:
    """Bookings' events change in Bookings, not here."""
    if str(_get(v, account, item, ["id", "uid"]).get("uid") or "").endswith(BOOKINGS_UID):
        raise JmapError("forbidden", "This came from Bookings: change it there.")


def create_event(v: Viewer, e: EventIn) -> str:
    account, calendar = split(e.calendar_id)
    found = v.box.jmap.one(
        "Calendar/get", {"accountId": account, "ids": [calendar], "properties": ["name"]}, USING
    )
    if account == v.box.account and any(c.get("name") == BOOKINGS_CALENDAR for c in found.get("list") or []):
        raise JmapError("forbidden", "Bookings keeps that calendar: add to another one.")
    event = {k: val for k, val in _jscalendar(e, calendar).items() if val is not None}
    args: dict[str, Any] = {"accountId": account, "create": {"e": event}}
    if e.attendees:
        organiser, name = _organiser_for(v, account)
        event["participants"] = _participants(e.attendees, organiser, name)
        event["replyTo"] = {"imip": f"mailto:{organiser}"}
        args["sendSchedulingMessages"] = True
    answer = v.box.jmap.one("CalendarEvent/set", args, USING)
    return join(account, str(_check(answer, "e")["id"]))


def update_event(v: Viewer, event_id: str, e: EventIn, scope: Literal["this", "all"]) -> None:
    """Change one occurrence (`event_id` is its id) or the whole series.

    For the whole series from one of its occurrences, the occurrence's change of start (if any)
    moves the series by the same amount, so "move this weekly meeting an hour later, all of them"
    does what it says."""
    account, item = split(event_id)
    _not_bookings(v, account, item)
    _, calendar = split(e.calendar_id)
    patch = _jscalendar(e, calendar)
    current = _get(v, account, item)
    theirs = _organiser(current)
    organiser, name = _organiser_for(v, account)
    if current.get("participants") and theirs and theirs not in v.me and theirs != organiser:
        raise JmapError(
            "forbidden", "Only the person who sent the invitation can change it. Answer it instead."
        )
    target = item
    if scope == "this":
        # Only what one occurrence may have of its own; its calendar, zone and repeat are the series'.
        keep = ("title", "start", "duration", "description", "locations", "virtualLocations", "alerts")
        patch = {k: patch[k] for k in keep}
    elif current.get("recurrenceId"):
        master = _series_of(v, account, str(current.get("uid")))
        if master:
            target = master["id"]
            if not e.all_day:
                moved = _local(patch["start"]) - _local(str(current["start"]))
                patch["start"] = (_local(str(master["start"])) + moved).isoformat(timespec="seconds")
            else:
                patch["start"] = str(master["start"])
            current = master
    before = current.get("participants") or {}
    if scope == "all" and (e.attendees or before):
        patch["participants"] = _participants(e.attendees, organiser, name, before) if e.attendees else None
        patch["replyTo"] = {"imip": f"mailto:{organiser}"} if e.attendees else None
    args: dict[str, Any] = {"accountId": account, "update": {target: patch}}
    if before or e.attendees:
        args["sendSchedulingMessages"] = True
    answer = v.box.jmap.one("CalendarEvent/set", args, USING)
    _check(answer, target, "updated")


def move_event(v: Viewer, event_id: str, start: datetime, end: datetime, viewer_zone: str) -> None:
    """Drag-and-drop: one event or occurrence to a new time, given in the viewer's zone."""
    account, item = split(event_id)
    _not_bookings(v, account, item)
    e = _get(
        v,
        account,
        item,
        ["id", "timeZone", "showWithoutTime", "participants", "organizerCalendarAddress", "replyTo"],
    )
    theirs = _organiser(e)
    if e.get("participants") and theirs and theirs not in v.me and theirs != _organiser_for(v, account)[0]:
        raise JmapError("forbidden", "Only the person who sent the invitation can move it.")
    if e.get("showWithoutTime"):
        new_start, length = start.replace(hour=0, minute=0), max(end - start, timedelta(days=1))
    else:
        own = zone(e.get("timeZone"))
        new_start = start.replace(tzinfo=zone(viewer_zone)).astimezone(own).replace(tzinfo=None)
        length = end - start
    patch = {
        "start": new_start.replace(second=0, microsecond=0).isoformat(timespec="seconds"),
        "duration": format_duration(length),
    }
    args: dict[str, Any] = {"accountId": account, "update": {item: patch}}
    if e.get("participants"):
        args["sendSchedulingMessages"] = True
    answer = v.box.jmap.one("CalendarEvent/set", args, USING)
    _check(answer, item, "updated")


def delete_event(v: Viewer, event_id: str, scope: Literal["this", "all"]) -> None:
    """Deleting an invitation someone else sent declines it first, so they know; deleting one you
    sent tells everyone it's off."""
    account, item = split(event_id)
    _not_bookings(v, account, item)
    props = ["id", "uid", "recurrenceId", "participants", "organizerCalendarAddress", "replyTo"]
    found = _get(v, account, item, props)
    target = item
    if scope == "all" and found.get("recurrenceId"):
        master = _series_of(v, account, str(found["uid"]))
        if master:
            target = master["id"]
    args: dict[str, Any] = {"accountId": account, "destroy": [target]}
    if found.get("participants"):
        organiser = _organiser(found)
        if organiser and organiser not in v.me and organiser != _organiser_for(v, account)[0]:
            with contextlib.suppress(JmapError):  # deleting still goes ahead
                _reply(v, account, target, "declined")
        args["sendSchedulingMessages"] = True
    answer = v.box.jmap.one("CalendarEvent/set", args, USING)
    if target not in (answer.get("destroyed") or []):
        failed = (answer.get("notDestroyed") or {}).get(target) or {}
        raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")), 0, failed)


def _ics_time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _ics_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _send_reply_email(v: Viewer, e: dict[str, Any], me_address: str, status: str) -> None:
    """The answer to someone outside, by email (iTIP REPLY, RFC 5546), through the provider like
    all of Inbox's mail. The mail server answers people inside the business itself."""
    from email.message import EmailMessage
    from email.policy import SMTP
    from email.utils import formatdate, make_msgid

    from .compose import identity
    from .mail import folder_by_role

    organiser = _organiser(e)
    start = _local(str(e.get("start")))
    length = parse_duration(str(e.get("duration") or "PT1H"))
    if e.get("showWithoutTime"):
        when = [
            f"DTSTART;VALUE=DATE:{start:%Y%m%d}",
            f"DTEND;VALUE=DATE:{(start + max(length, timedelta(days=1))):%Y%m%d}",
        ]
    else:
        at = start.replace(tzinfo=zone(e.get("timeZone")))
        when = [f"DTSTART:{_ics_time(at)}", f"DTEND:{_ics_time(at + length)}"]
    word = {"accepted": "ACCEPTED", "tentative": "TENTATIVE", "declined": "DECLINED"}.get(
        status, "NEEDS-ACTION"
    )
    name = v.names.get(me_address, v.box.name)
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Studio Apps//Inbox//EN", "METHOD:REPLY", "BEGIN:VEVENT",
        f"UID:{e.get('uid')}", f"DTSTAMP:{_ics_time(datetime.now(UTC))}",
        f"SEQUENCE:{int(e.get('sequence') or 0)}",
        *when, f"SUMMARY:{_ics_text(str(e.get('title') or ''))}", f"ORGANIZER:mailto:{organiser}",
        f"ATTENDEE;PARTSTAT={word};CN={_ics_text(name)}:mailto:{me_address}",
        "END:VEVENT", "END:VCALENDAR",
    ]  # fmt: skip
    verb = {"accepted": "Accepted", "tentative": "Maybe", "declined": "Declined"}.get(status, "Answer")
    message = EmailMessage()
    message["From"] = f"{name} <{me_address}>"
    message["To"] = organiser
    message["Subject"] = f"{verb}: {e.get('title') or 'your invitation'}"
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid(domain=me_address.rsplit("@", 1)[-1])
    message.set_content(f"{name} has answered: {verb.lower()}.")
    message.add_attachment(
        "\r\n".join(lines).encode(),
        maintype="text",
        subtype="calendar",
        params={"method": "REPLY"},
        filename="reply.ics",
    )
    b = v.box
    blob = b.jmap.upload(b.account, message.as_bytes(policy=SMTP), "message/rfc822")["blobId"]
    sent = folder_by_role(b, "sent")
    imported = b.jmap.one(
        "Email/import",
        {
            "accountId": b.account,
            "emails": {"r": {"blobId": blob, "mailboxIds": {sent: True}, "keywords": {"$seen": True}}},
        },
    )
    email_id = _check(imported, "r")["id"]
    answer = b.jmap.one(
        "EmailSubmission/set",
        {"accountId": b.account, "create": {"s": {"identityId": identity(b, name), "emailId": email_id}}},
        ("urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail", "urn:ietf:params:jmap:submission"),
    )
    _check(answer, "s")


def _reply(v: Viewer, account: str, item: str, status: str) -> None:
    e = _get(v, account, item, [*_PROPERTIES, "sequence"])
    key = next(
        (k for k, p in (e.get("participants") or {}).items() if isinstance(p, dict) and _address(p) in v.me),
        None,
    )
    if key is None:
        raise JmapError("notFound", "You aren't on this invitation")
    answer = v.box.jmap.one(
        "CalendarEvent/set",
        {
            "accountId": account,
            "update": {item: {f"participants/{key}/participationStatus": status}},
            "sendSchedulingMessages": True,
        },
        USING,
    )
    _check(answer, item, "updated")
    organiser = _organiser(e)
    if organiser and organiser not in v.names and account == v.box.account:
        me_address = _address(e["participants"][key])
        _send_reply_email(v, e, me_address, status)


def reply(v: Viewer, event_id: str, status: Literal["accepted", "tentative", "declined"]) -> None:
    """Answer an invitation: the organiser hears at once, by email if they're outside."""
    account, item = split(event_id)
    _reply(v, account, item, status)


# ---------------------------------------------------------------------------- invitations in mail


def _calendar_blob(b: Box, message_id: str) -> str | None:
    got = b.jmap.one(
        "Email/get", {"accountId": b.account, "ids": [message_id], "properties": ["attachments"]}, USING
    )
    if not got["list"]:
        raise JmapError("notFound", "Message not found")
    for a in got["list"][0].get("attachments") or []:
        if str(a.get("type") or "").lower() in ("text/calendar", "application/ics"):
            return str(a["blobId"])
    return None


def _parsed(b: Box, blob: str) -> dict[str, Any] | None:
    parsed = b.jmap.one("CalendarEvent/parse", {"accountId": b.account, "blobIds": [blob]}, USING)
    found = next(iter((parsed.get("parsed") or {}).values()), None) or []
    return dict(found[0]) if found else None


def invitation(v: Viewer, b: Box, message_id: str, viewer_zone: str) -> dict[str, Any] | None:
    """The invitation (or reply, or cancellation) in a message, and where it stands in the calendar."""
    blob = _calendar_blob(b, message_id)
    e = _parsed(b, blob) if blob else None
    if not e:
        return None
    method = str(e.get("method") or "request").lower()
    uid = str(e.get("uid") or "")
    mine = _series_of(v, v.box.account, uid) if uid else None
    shown = shape(mine or {**e, "id": "parsed"}, None, zone(viewer_zone), v.box.account, v.me)
    return {
        "method": method,
        "event": shown,
        "event_id": join(v.box.account, mine["id"]) if mine else None,
        "my_status": shown["my_status"],
    }


def answer_invitation(
    v: Viewer, b: Box, message_id: str, status: Literal["accepted", "tentative", "declined"]
) -> str:
    """Answer the invitation in a message: put it in the calendar first if it isn't already
    (invitations from outside arrive only by email), then reply."""
    blob = _calendar_blob(b, message_id)
    e = _parsed(b, blob) if blob else None
    if not e or str(e.get("method") or "request").lower() != "request":
        raise JmapError("notFound", "There's no invitation to answer in this message")
    mine = _series_of(v, v.box.account, str(e.get("uid") or ""))
    if mine:
        _reply(v, v.box.account, mine["id"], status)
        return join(v.box.account, mine["id"])
    for key in ("method", "id", "isDraft", "isOrigin"):
        e.pop(key, None)
    calendars_now = v.box.jmap.one(
        "Calendar/get", {"accountId": v.box.account, "properties": ["isDefault"]}, USING
    )["list"]
    default = next((c["id"] for c in calendars_now if c.get("isDefault")), None)
    if default is None:
        raise JmapError("notFound", "You have no calendar to put it in")
    e["calendarIds"] = {default: True}
    answer = v.box.jmap.one("CalendarEvent/set", {"accountId": v.box.account, "create": {"e": e}}, USING)
    made = str(_check(answer, "e")["id"])
    _reply(v, v.box.account, made, status)
    return join(v.box.account, made)


# ---------------------------------------------------------------------------- free and busy


def busy_times(login: Box, first: datetime, last: datetime, viewer: ZoneInfo) -> list[dict[str, Any]]:
    """When someone is busy, as their own login sees it (on the mail server each person sees only
    their own busy times, so Inbox asks as each). Only the times: never what or where."""
    got = login.jmap.one(
        "Principal/getAvailability",
        {
            "accountId": login.account,
            "id": login.account,
            "utcStart": first.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "utcEnd": last.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        USING,
    )
    out = []
    for slot in got.get("list") or []:
        if str(slot.get("busyStatus") or "confirmed") == "free":
            continue
        s = datetime.fromisoformat(str(slot["utcStart"]).replace("Z", "+00:00")).astimezone(viewer)
        e = datetime.fromisoformat(str(slot["utcEnd"]).replace("Z", "+00:00")).astimezone(viewer)
        out.append(
            {
                "start": _show(s.replace(tzinfo=None)),
                "end": _show(e.replace(tzinfo=None)),
                "tentative": slot.get("busyStatus") == "tentative",
            }
        )
    return out
