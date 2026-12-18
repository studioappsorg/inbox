"""Calendars: each person's own, kept by the mail server (JMAP for Calendars), read and changed
for them by Inbox (design: docs/Calendar-and-Files-Design.md §4).

Events go to the web app in the person's own time zone, as plain local date-times
("2026-12-21T10:00"), with `all_day` for events without a time. Repeating events come one
occurrence at a time, each with the id that changes *that one* (`id`) and the id that changes
*all of them* (`series_id`); a one-off event has the same id in both.

The mail server expands repeats itself. Its occurrences don't carry everything the series does
(whether it's all day, the repeat rule), so the series are read alongside and matched by uid.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator

from .mail import Box
from .stalwart.client import CORE, JmapError, set_result

CALENDARS = "urn:ietf:params:jmap:calendars"
PRINCIPALS = "urn:ietf:params:jmap:principals"
AVAILABILITY = "urn:ietf:params:jmap:principals:availability"
USING = (CORE, CALENDARS, PRINCIPALS, AVAILABILITY)

COLOURS = [
    "#4768da", "#2e8b57", "#d64541", "#f58220", "#8e44ad", "#1f8a8a",
    "#d6478f", "#a34d26", "#5d6b7e", "#e5a50a", "#2d9cdb", "#5b4fcf",
]  # fmt: skip
"""The colours a new calendar gets, in turn (the same twelve as StudioHub's Appearance)."""

WEEKDAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")


# ---------------------------------------------------------------------------- times


def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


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


# ---------------------------------------------------------------------------- calendars


def calendars(b: Box) -> list[dict[str, Any]]:
    found = b.jmap.one("Calendar/get", {"accountId": b.account}, USING)["list"]
    out = []
    for c in sorted(
        found, key=lambda c: (not c.get("isDefault"), c.get("sortOrder") or 0, c.get("name") or "")
    ):
        out.append(public_calendar(c))
    return out


def public_calendar(c: dict[str, Any]) -> dict[str, Any]:
    rights = c.get("myRights") or {}
    name = str(c.get("name") or "Calendar")
    if name.startswith("Stalwart Calendar"):  # the mail server's name for the first one
        name = "My calendar"
    return {
        "id": c["id"],
        "name": name,
        "colour": c.get("color") or COLOURS[0],
        "default": bool(c.get("isDefault")),
        "visible": c.get("isVisible", True) is not False,
        "can_write": bool(rights.get("mayWriteAll") or rights.get("mayWriteOwn")),
        "can_share": bool(rights.get("mayShare")),
        "can_delete": bool(rights.get("mayDelete")) and not c.get("isDefault"),
        "shared_with": sorted((c.get("shareWith") or {}).keys()),
    }


def _check(answer: dict[str, Any], key: str, action: str = "created") -> dict[str, Any]:
    return set_result(answer, key, action=action)


def create_calendar(b: Box, name: str, colour: str | None) -> str:
    existing = b.jmap.one("Calendar/get", {"accountId": b.account, "properties": ["id"]}, USING)["list"]
    answer = b.jmap.one(
        "Calendar/set",
        {
            "accountId": b.account,
            "create": {"c": {"name": name, "color": colour or COLOURS[len(existing) % 12]}},
        },
        USING,
    )
    return str(_check(answer, "c")["id"])


def change_calendar(b: Box, calendar_id: str, patch: dict[str, Any]) -> None:
    changes: dict[str, Any] = {}
    if "name" in patch:
        changes["name"] = patch["name"]
    if "colour" in patch:
        changes["color"] = patch["colour"]
    if "visible" in patch:
        changes["isVisible"] = bool(patch["visible"])
    if not changes:
        return
    answer = b.jmap.one("Calendar/set", {"accountId": b.account, "update": {calendar_id: changes}}, USING)
    _check(answer, calendar_id, "updated")


def delete_calendar(b: Box, calendar_id: str) -> None:
    answer = b.jmap.one(
        "Calendar/set",
        {"accountId": b.account, "destroy": [calendar_id], "onDestroyRemoveEvents": True},
        USING,
    )
    if calendar_id not in (answer.get("destroyed") or []):
        failed = (answer.get("notDestroyed") or {}).get(calendar_id) or {}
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


class EventIn(BaseModel):
    calendar_id: str = Field(min_length=1, max_length=100)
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

    @field_validator("reminders")
    @classmethod
    def _reminders(cls, value: list[int]) -> list[int]:
        if any(m < 0 or m > 40320 for m in value):
            raise ValueError("A reminder can be up to four weeks before")
        return sorted(set(value))


def _jscalendar(e: EventIn) -> dict[str, Any]:
    start = e.start.replace(tzinfo=None, second=0, microsecond=0)
    end = e.end.replace(tzinfo=None, second=0, microsecond=0)
    if e.all_day:
        start = start.replace(hour=0, minute=0)
        end = end.replace(hour=0, minute=0)
        if end <= start:
            end = start + timedelta(days=1)
    elif end <= start:
        raise ValueError("The end is before the start")
    event: dict[str, Any] = {
        "@type": "Event",
        "title": e.title.strip() or "(no title)",
        "start": start.isoformat(timespec="seconds"),
        "duration": format_duration(end - start),
        "calendarIds": {e.calendar_id: True},
        "description": e.notes,
        "locations": {"l1": {"@type": "Location", "name": e.location.strip()}}
        if e.location.strip()
        else None,
        "virtualLocations": {"v1": {"@type": "VirtualLocation", "uri": e.video.strip()}}
        if e.video.strip()
        else None,
        "alerts": {
            f"r{i}": {
                "@type": "Alert",
                "trigger": {
                    "@type": "OffsetTrigger",
                    "offset": "-" + format_duration(timedelta(minutes=m)) if m else "PT0S",
                },
                "action": "email",
            }
            for i, m in enumerate(e.reminders)
        }
        or None,
        "recurrenceRule": _rule(e.repeat) if e.repeat else None,
    }
    if e.all_day:
        event["showWithoutTime"] = True
        event["timeZone"] = None
    else:
        zone(e.time_zone)  # an unknown zone falls back to UTC rather than failing
        event["showWithoutTime"] = False
        event["timeZone"] = e.time_zone if _known(e.time_zone) else "UTC"
    return event


def _known(name: str) -> bool:
    try:
        ZoneInfo(name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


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
    "participants", "status", "freeBusyStatus",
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


def shape(e: dict[str, Any], series: dict[str, Any] | None, viewer: ZoneInfo) -> dict[str, Any]:
    """An occurrence (or a one-off event) as the web app shows it, in the viewer's time zone."""
    master = series or e
    all_day = bool(master.get("showWithoutTime") or e.get("showWithoutTime"))
    start = _local(str(e.get("start")))
    length = parse_duration(str(e.get("duration") or master.get("duration") or "PT0S"))
    own_zone = e.get("timeZone") or master.get("timeZone")
    if all_day:
        shown_start, shown_end = start, start + max(length, timedelta(days=1))
    else:
        tz = zone(own_zone)
        at = start.replace(tzinfo=tz).astimezone(viewer)
        shown_start, shown_end = at.replace(tzinfo=None), (at + length).replace(tzinfo=None)
    repeating = bool(master.get("recurrenceRule")) or bool(e.get("recurrenceId"))
    return {
        "id": e["id"],
        "series_id": master["id"],
        "uid": e.get("uid"),
        "repeating": repeating,
        "calendar_id": next(iter((e.get("calendarIds") or master.get("calendarIds") or {}).keys()), None),
        "title": e.get("title") or master.get("title") or "(no title)",
        "start": _show(shown_start),
        "end": _show(shown_end),
        "all_day": all_day,
        "time_zone": None if all_day else (own_zone or "UTC"),
        "location": _place(e) or _place(master),
        "video": _video(e) or _video(master),
        "notes": str(
            e.get("description") if e.get("description") is not None else master.get("description") or ""
        ),
        "repeat": _repeat_out(master.get("recurrenceRule")),
        "reminders": _reminders(e if e.get("alerts") is not None else master),
    }


def events(
    b: Box, first: date, last: date, viewer_zone: str, calendar_ids: list[str] | None = None
) -> list[dict[str, Any]]:
    """Every occurrence from the start of `first` to the end of `last`, in the viewer's zone."""
    viewer = zone(viewer_zone)
    after = datetime.combine(first, datetime.min.time(), viewer).astimezone(UTC) - timedelta(days=1)
    before = datetime.combine(last + timedelta(days=1), datetime.min.time(), viewer).astimezone(
        UTC
    ) + timedelta(days=1)
    window: dict[str, Any] = {
        "after": after.strftime("%Y-%m-%dT%H:%M:%S"),
        "before": before.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    answers = b.jmap.call(
        [
            (
                "CalendarEvent/query",
                {"accountId": b.account, "filter": window, "expandRecurrences": True, "timeZone": "Etc/UTC"},
                "o",
            ),
            (
                "CalendarEvent/get",
                {
                    "accountId": b.account,
                    "#ids": {"resultOf": "o", "name": "CalendarEvent/query", "path": "/ids"},
                    "properties": _PROPERTIES,
                },
                "og",
            ),
            ("CalendarEvent/query", {"accountId": b.account, "filter": window}, "s"),
            (
                "CalendarEvent/get",
                {
                    "accountId": b.account,
                    "#ids": {"resultOf": "s", "name": "CalendarEvent/query", "path": "/ids"},
                    "properties": _PROPERTIES,
                },
                "sg",
            ),
        ],
        USING,
    )
    occurrences = answers[1][1].get("list") or []
    series = {e.get("uid"): e for e in answers[3][1].get("list") or []}
    out = []
    start_of, end_of = (
        _show(datetime.combine(first, datetime.min.time())),
        _show(datetime.combine(last + timedelta(days=1), datetime.min.time())),
    )
    wanted = set(calendar_ids or [])
    for e in occurrences:
        shown = shape(e, series.get(e.get("uid")), viewer)
        if wanted and shown["calendar_id"] not in wanted:
            continue
        if shown["end"] <= start_of or shown["start"] >= end_of:
            continue
        if not shown["repeating"]:
            shown["id"] = shown["series_id"]
        out.append(shown)
    out.sort(key=lambda e: (not e["all_day"], e["start"], e["title"]))
    return out


def get_event(b: Box, event_id: str, viewer_zone: str) -> dict[str, Any]:
    found = b.jmap.one(
        "CalendarEvent/get", {"accountId": b.account, "ids": [event_id], "properties": _PROPERTIES}, USING
    )["list"]
    if not found:
        raise JmapError("notFound", "That event isn't there any more")
    e = found[0]
    series = e
    if e.get("recurrenceId"):
        ids = b.jmap.one(
            "CalendarEvent/query", {"accountId": b.account, "filter": {"uid": e.get("uid")}}, USING
        )["ids"]
        masters = b.jmap.one(
            "CalendarEvent/get", {"accountId": b.account, "ids": ids[:1], "properties": _PROPERTIES}, USING
        )["list"]
        series = masters[0] if masters else e
    return shape(e, series, zone(viewer_zone))


def create_event(b: Box, e: EventIn) -> str:
    answer = b.jmap.one(
        "CalendarEvent/set", {"accountId": b.account, "create": {"e": _strip(_jscalendar(e))}}, USING
    )
    return str(_check(answer, "e")["id"])


def _strip(event: dict[str, Any]) -> dict[str, Any]:
    """Nothing set to null on creation (the server would refuse some)."""
    return {k: v for k, v in event.items() if v is not None}


def update_event(
    b: Box, event_id: str, e: EventIn, scope: Literal["this", "all"], original_start: str | None = None
) -> None:
    """Change one occurrence (`event_id` is its id) or the whole series.

    For the whole series from one of its occurrences, the occurrence's change of start (if any)
    moves the series by the same amount, so "move this weekly meeting an hour later, all of them"
    does what it says."""
    patch = _jscalendar(e)
    target = event_id
    if scope == "this":
        # Only what one occurrence may have of its own; its calendar, zone and repeat are the series'.
        patch = {
            k: patch[k]
            for k in ("title", "start", "duration", "description", "locations", "virtualLocations", "alerts")
        }
    else:
        found = b.jmap.one(
            "CalendarEvent/get",
            {"accountId": b.account, "ids": [event_id], "properties": ["id", "uid", "recurrenceId", "start"]},
            USING,
        )["list"]
        if found and found[0].get("recurrenceId"):
            ids = b.jmap.one(
                "CalendarEvent/query", {"accountId": b.account, "filter": {"uid": found[0]["uid"]}}, USING
            )["ids"]
            masters = b.jmap.one(
                "CalendarEvent/get",
                {"accountId": b.account, "ids": ids[:1], "properties": ["id", "start"]},
                USING,
            )["list"]
            if masters:
                target = masters[0]["id"]
                if not e.all_day:
                    moved = _local(patch["start"]) - _local(str(found[0]["start"]))
                    patch["start"] = (_local(str(masters[0]["start"])) + moved).isoformat(timespec="seconds")
                else:
                    patch["start"] = str(masters[0]["start"])
    answer = b.jmap.one("CalendarEvent/set", {"accountId": b.account, "update": {target: patch}}, USING)
    _check(answer, target, "updated")


def move_event(b: Box, event_id: str, start: datetime, end: datetime, viewer_zone: str) -> None:
    """Drag-and-drop: one event or occurrence to a new time, given in the viewer's zone."""
    found = b.jmap.one(
        "CalendarEvent/get",
        {"accountId": b.account, "ids": [event_id], "properties": ["id", "timeZone", "showWithoutTime"]},
        USING,
    )["list"]
    if not found:
        raise JmapError("notFound", "That event isn't there any more")
    e = found[0]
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
    answer = b.jmap.one("CalendarEvent/set", {"accountId": b.account, "update": {event_id: patch}}, USING)
    _check(answer, event_id, "updated")


def delete_event(b: Box, event_id: str, scope: Literal["this", "all"]) -> None:
    target = event_id
    if scope == "all":
        found = b.jmap.one(
            "CalendarEvent/get",
            {"accountId": b.account, "ids": [event_id], "properties": ["uid", "recurrenceId"]},
            USING,
        )["list"]
        if found and found[0].get("recurrenceId"):
            ids = b.jmap.one(
                "CalendarEvent/query", {"accountId": b.account, "filter": {"uid": found[0]["uid"]}}, USING
            )["ids"]
            if ids:
                target = ids[0]
    answer = b.jmap.one("CalendarEvent/set", {"accountId": b.account, "destroy": [target]}, USING)
    if target not in (answer.get("destroyed") or []):
        failed = (answer.get("notDestroyed") or {}).get(target) or {}
        raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")), 0, failed)
