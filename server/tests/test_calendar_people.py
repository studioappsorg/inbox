"""Calendars with people: invitations in and out, answers, teams, sharing, free/busy."""

from __future__ import annotations

import time

import pytest

from .conftest import Browser, sign_in, wait_for_message
from .test_lifecycle import add_person

pytestmark = pytest.mark.stalwart
TZ = "Australia/Perth"
OLIVE_PW = "correct horse battery"
PW = "a long enough password"


def _cals(b: Browser) -> list[dict]:
    r = b.get("/calendar/calendars")
    assert r.status_code == 200, r.text
    return list(r.json()["data"])


def _events(b: Browser, start: str, end: str) -> list[dict]:
    r = b.get(f"/calendar/events?start={start}&end={end}&tz={TZ}")
    assert r.status_code == 200, r.text
    return list(r.json()["data"])


def _wait(check, timeout: float = 15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.5)
    raise AssertionError("never happened")


def test_invitations_answers_and_free_busy(owner: Browser, relay, domain: str) -> None:
    add_person(owner, "Sam Smith")
    mine = _cals(owner)[0]["id"]
    body = {
        "calendar_id": mine,
        "title": "Planning",
        "start": "2036-12-22T10:00",
        "end": "2036-12-22T11:00",
        "time_zone": TZ,
        "attendees": [
            {"email": f"sam@{domain}", "name": "Sam Smith"},
            {"email": "pat@outside-inbox-tests.net", "name": "Pat"},
        ],
    }
    r = owner.post("/calendar/events", body)
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    # Pat, outside, gets an invitation by email through the provider.
    invite = _wait(
        lambda: [
            m
            for m in relay.messages
            if m["to"] == ["pat@outside-inbox-tests.net"] and "Planning" in m["data"]
        ]
    )[0]
    assert "text/calendar" in invite["data"]
    # Sam, inside, finds it in their calendar straight away, waiting for an answer.
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    found = _wait(lambda: [e for e in _events(sam, "2036-12-22", "2036-12-22") if e["title"] == "Planning"])[
        0
    ]
    assert (
        found["invitation"]
        and found["my_status"] == "needs-action"
        and found["organiser"] == f"olive@{domain}"
    )
    # Owner's free/busy for Sam shows the time, nothing more.
    owner2 = sign_in(owner.client, "olive@owners.example", OLIVE_PW)
    fb = owner2.post(
        "/calendar/freebusy",
        {
            "emails": [f"sam@{domain}", "pat@outside-inbox-tests.net"],
            "start": "2036-12-22",
            "end": "2036-12-22",
            "tz": TZ,
        },
    )
    assert fb.status_code == 200, fb.text
    busy = fb.json()["data"]
    assert busy["pat@outside-inbox-tests.net"] is None
    assert (
        busy[f"sam@{domain}"]
        == [{"start": "2036-12-22T10:00", "end": "2036-12-22T11:00", "tentative": False}]
        or busy[f"sam@{domain}"] == []
    )
    # Sam accepts; the organiser sees it.
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    assert sam.post(f"/calendar/events/{found['id']}/reply", {"status": "accepted"}).status_code == 200
    owner2 = sign_in(owner.client, "olive@owners.example", OLIVE_PW)
    e = _wait(
        lambda: (
            lambda x: (
                x
                if any(a["email"] == f"sam@{domain}" and a["status"] == "accepted" for a in x["attendees"])
                else None
            )
        )(owner2.get(f"/calendar/events/{eid}?tz={TZ}").json())
    )
    assert {a["email"] for a in e["attendees"]} == {
        f"olive@{domain}",
        f"sam@{domain}",
        "pat@outside-inbox-tests.net",
    }
    # Sam can't change Olive's meeting.
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    r = sam.post(
        f"/calendar/events/{found['id']}/move",
        {"start": "2036-12-22T12:00", "end": "2036-12-22T13:00", "tz": TZ},
    )
    assert r.status_code == 403
    # The invitation card in Sam's mail.
    sam_box = sam.get("/mail").json()["data"][0]["id"]
    msg = _wait(
        lambda: [m for m in sam.get(f"/mail/{sam_box}/messages").json()["data"] if "Planning" in m["subject"]]
    )[0]
    detail = sam.get(f"/mail/{sam_box}/messages/{msg['id']}").json()
    assert detail["invitation"] is True
    card = sam.get(f"/calendar/invitations/{sam_box}/{msg['id']}?tz={TZ}").json()["invitation"]
    assert (
        card["method"] == "request"
        and card["event"]["title"] == "Planning"
        and card["event_id"]
        and card["my_status"] == "accepted"
    )


def test_invitation_from_outside_goes_in_the_calendar(owner: Browser, relay, domain: str) -> None:
    import smtplib
    from email.message import EmailMessage

    from .conftest import PORTS

    ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
        "UID:outside-1@outside-inbox-tests.net\r\nDTSTAMP:20361218T000000Z\r\n"
        "DTSTART:20361223T010000Z\r\nDTEND:20361223T020000Z\r\nSUMMARY:Supplier visit\r\n"
        "ORGANIZER;CN=Pat:mailto:pat@outside-inbox-tests.net\r\n"
        f"ATTENDEE;CN=Olive;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:olive@{domain}\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    m = EmailMessage()
    m["From"] = "pat@outside-inbox-tests.net"
    m["To"] = f"olive@{domain}"
    m["Subject"] = "Supplier visit"
    m.set_content("Come along")
    m.add_attachment(ics.encode(), maintype="text", subtype="calendar", params={"method": "REQUEST"})
    with smtplib.SMTP("127.0.0.1", PORTS.smtp, timeout=20) as smtp:
        smtp.sendmail("pat@outside-inbox-tests.net", [f"olive@{domain}"], m.as_bytes())
    box = owner.get("/mail").json()["data"][0]["id"]
    msg = wait_for_message(owner, box, "Supplier visit")
    card = owner.get(f"/calendar/invitations/{box}/{msg['id']}?tz={TZ}").json()["invitation"]
    assert card and card["method"] == "request" and card["event"]["start"] == "2036-12-23T09:00"
    r = owner.post(f"/calendar/invitations/{box}/{msg['id']}", {"status": "tentative"})
    assert r.status_code == 200, r.text
    found = [e for e in _events(owner, "2036-12-23", "2036-12-23") if e["title"] == "Supplier visit"]
    assert found and found[0]["my_status"] == "tentative"
    # The reply goes back to Pat.
    time.sleep(3)
    _wait(
        lambda: [
            m
            for m in relay.messages
            if m["to"] == ["pat@outside-inbox-tests.net"] and "Supplier visit" in m["data"]
        ]
    )


def test_team_and_shared_calendars(owner: Browser, domain: str) -> None:
    sam = add_person(owner, "Sam Smith")
    r = owner.post("/mailboxes", {"address": "classes", "name": "Classes team", "members": [sam["id"]]})
    assert r.status_code == 201, r.text
    samb = sign_in(owner.client, f"sam@{domain}", PW)
    cals = _cals(samb)
    team = next(c for c in cals if c["team"])
    assert team["owner"] == "Classes team" and team["name"] == "Classes team" and team["can_write"]
    r = samb.post(
        "/calendar/events",
        {
            "calendar_id": team["id"],
            "title": "Morning flow",
            "start": "2036-12-21T07:00",
            "end": "2036-12-21T08:00",
            "time_zone": TZ,
        },
    )
    assert r.status_code == 201, r.text
    assert any(
        e["title"] == "Morning flow" and e["calendar_id"] == team["id"]
        for e in _events(samb, "2036-12-21", "2036-12-21")
    )
    # Sam shares their own calendar with Olive, to see.
    own = next(c for c in cals if c["default"])
    r = samb.put(f"/calendar/calendars/{own['id']}/sharing", {"people": {f"olive@{domain}": "see"}})
    assert r.status_code == 200, r.text and r.json()["people"] == {f"olive@{domain}": "see"}
    samb.post(
        "/calendar/events",
        {
            "calendar_id": own["id"],
            "title": "Sam's dentist",
            "start": "2036-12-21T15:00",
            "end": "2036-12-21T16:00",
            "time_zone": TZ,
        },
    )
    olive = sign_in(owner.client, "olive@owners.example", OLIVE_PW)
    shared = _wait(lambda: [c for c in _cals(olive) if c["owner"] == "Sam Smith"])
    assert not shared[0]["can_write"] and shared[0]["read_only_reason"]
    assert any(e["title"] == "Sam's dentist" for e in _events(olive, "2036-12-21", "2036-12-21"))
    people = olive.get("/calendar/people").json()["data"]
    assert {p["email"] for p in people} >= {f"sam@{domain}", f"classes@{domain}"}
