"""Calendars and events, against the real mail server."""

from __future__ import annotations

import pytest

from .conftest import Browser

pytestmark = pytest.mark.stalwart
TZ = "Australia/Perth"


def _default(owner: Browser) -> str:
    cals = owner.get("/calendar/calendars").json()["data"]
    assert cals[0]["default"] and cals[0]["name"] == "My calendar"
    return str(cals[0]["id"])


def _events(owner: Browser, start: str, end: str) -> list[dict]:
    r = owner.get(f"/calendar/events?start={start}&end={end}&tz={TZ}")
    assert r.status_code == 200, r.text
    return list(r.json()["data"])


def test_calendars(owner: Browser) -> None:
    _default(owner)
    made = owner.post("/calendar/calendars", {"name": "Classes"})
    assert made.status_code == 201, made.text
    cid = made.json()["id"]
    assert (
        owner.patch(f"/calendar/calendars/{cid}", {"name": "Yoga classes", "colour": "#2e8b57"}).status_code
        == 200
    )
    cal = next(c for c in owner.get("/calendar/calendars").json()["data"] if c["id"] == cid)
    assert cal["name"] == "Yoga classes" and cal["colour"] == "#2e8b57" and cal["can_delete"]
    assert owner.delete(f"/calendar/calendars/{cid}").status_code == 204
    assert all(c["id"] != cid for c in owner.get("/calendar/calendars").json()["data"])


def test_events_one_off_all_day_and_moves(owner: Browser) -> None:
    cid = _default(owner)
    r = owner.post(
        "/calendar/events",
        {
            "calendar_id": cid,
            "title": "Dentist",
            "start": "2026-12-22T09:30",
            "end": "2026-12-22T10:15",
            "time_zone": TZ,
            "location": "Main St",
            "notes": "Bring card",
            "reminders": [15],
        },
    )
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    owner.post(
        "/calendar/events",
        {
            "calendar_id": cid,
            "title": "Christmas",
            "start": "2026-12-25T00:00",
            "end": "2026-12-26T00:00",
            "all_day": True,
        },
    )
    found = _events(owner, "2026-12-21", "2026-12-27")
    dentist = next(e for e in found if e["title"] == "Dentist")
    assert (dentist["start"], dentist["end"], dentist["location"], dentist["reminders"]) == (
        "2026-12-22T09:30",
        "2026-12-22T10:15",
        "Main St",
        [15],
    )
    assert dentist["id"] == dentist["series_id"] == eid and not dentist["repeating"]
    xmas = next(e for e in found if e["title"] == "Christmas")
    assert xmas["all_day"] and xmas["start"] == "2026-12-25T00:00"
    # Seen from Sydney, three hours later.
    r = owner.get("/calendar/events?start=2026-12-22&end=2026-12-22&tz=Australia/Sydney").json()["data"]
    assert next(e for e in r if e["title"] == "Dentist")["start"] == "2026-12-22T12:30"
    # Dragged to the next day.
    assert (
        owner.post(
            f"/calendar/events/{eid}/move", {"start": "2026-12-23T14:00", "end": "2026-12-23T15:00", "tz": TZ}
        ).status_code
        == 200
    )
    moved = owner.get(f"/calendar/events/{eid}?tz={TZ}").json()
    assert (moved["start"], moved["end"]) == ("2026-12-23T14:00", "2026-12-23T15:00")
    assert owner.delete(f"/calendar/events/{eid}").status_code == 204
    assert all(e["title"] != "Dentist" for e in _events(owner, "2026-12-21", "2026-12-27"))


def test_repeating_events_this_one_or_all(owner: Browser) -> None:
    cid = _default(owner)
    body = {
        "calendar_id": cid,
        "title": "Team meeting",
        "start": "2026-12-21T10:00",
        "end": "2026-12-21T11:00",
        "time_zone": TZ,
        "repeat": {"frequency": "weekly", "days": ["mo"], "count": 4},
    }
    assert owner.post("/calendar/events", body).status_code == 201
    found = [e for e in _events(owner, "2026-12-21", "2027-01-31") if e["title"] == "Team meeting"]
    assert [e["start"][:10] for e in found] == ["2026-12-21", "2026-12-28", "2027-01-04", "2027-01-11"]
    assert all(e["repeating"] and e["repeat"]["frequency"] == "weekly" for e in found)
    second = found[1]
    # This one: a new title, an hour later.
    change = {**body, "title": "Team meeting (moved)", "start": "2026-12-28T11:00", "end": "2026-12-28T12:00"}
    r = owner.put(f"/calendar/events/{second['id']}", {"event": change, "scope": "this"})
    assert r.status_code == 200, r.text
    found = [e for e in _events(owner, "2026-12-21", "2027-01-31") if e["title"].startswith("Team meeting")]
    assert [(e["start"], e["title"]) for e in found][1] == ("2026-12-28T11:00", "Team meeting (moved)")
    # Delete just the third.
    assert owner.delete(f"/calendar/events/{found[2]['id']}?scope=this").status_code == 204
    found = [e for e in _events(owner, "2026-12-21", "2027-01-31") if e["title"].startswith("Team meeting")]
    assert [e["start"][:10] for e in found] == ["2026-12-21", "2026-12-28", "2027-01-11"]
    # All of them, from the first: half an hour later.
    change = {**body, "start": "2026-12-21T10:30", "end": "2026-12-21T11:30"}
    assert (
        owner.put(f"/calendar/events/{found[0]['id']}", {"event": change, "scope": "all"}).status_code == 200
    )
    found = [e for e in _events(owner, "2026-12-21", "2027-01-31") if e["title"] == "Team meeting"]
    assert found[0]["start"] == "2026-12-21T10:30"
    # And all of them gone.
    assert owner.delete(f"/calendar/events/{found[0]['id']}?scope=all").status_code == 204
    assert not [
        e for e in _events(owner, "2026-12-21", "2027-01-31") if e["title"].startswith("Team meeting")
    ]


def test_bad_events_are_refused(owner: Browser) -> None:
    cid = _default(owner)
    r = owner.post(
        "/calendar/events",
        {
            "calendar_id": cid,
            "title": "x",
            "start": "2026-12-22T10:00",
            "end": "2026-12-22T09:00",
            "time_zone": TZ,
        },
    )
    assert r.status_code == 422
    assert owner.get("/calendar/events?start=2026-01-01&end=2026-06-01").status_code == 422
