"""The Demo module's sample business (demo.py): Swan River Yoga's mailboxes and two months of mail,
on a real Stalwart.

`tests/demo/inbox-demo.json` is Demo's document for Inbox, made with
`studio-demo build --app inbox --now 2026-12-12T07:30:00Z` (studioappsorg/demo). Make it again
when the format or the sample business changes."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from .conftest import Sink
from .test_hub import BASE, IDS, _fresh, app, behind, person, signed

__all__ = ["_fresh", "app", "behind"]
pytestmark = pytest.mark.stalwart

DOC: dict[str, Any] = json.loads((Path(__file__).parent / "demo" / "inbox-demo.json").read_text())
STUDIO = "/_studio/accounts/acme"
PRIYA = person(user="usr_priya", role="user", email="user@swanriveryoga.example")


def body(domain: str, **changes: Any) -> dict[str, Any]:
    records = {**DOC["records"], "domain": domain}
    return {**DOC, "records": records, "business": {"name": "Swan River Yoga"},
            "people": {"priya": "usr_priya", "jordan": "usr_jordan"}, "refs": {}, "replace": False, **changes}  # fmt: skip


def boxes(app: TestClient, who: dict[str, str]) -> dict[str, dict[str, Any]]:
    return {b["address"].split("@")[0]: b for b in app.get(f"{BASE}/mail", headers=who).json()["data"]}


def listed(app: TestClient, who: dict[str, str], box: dict[str, Any], role: str) -> list[dict[str, Any]]:
    folder = next(f["id"] for f in box["folders"] if f["role"] == role)
    answer = app.get(f"{BASE}/mail/{box['id']}/messages?folder={folder}&limit=100", headers=who)
    assert answer.status_code == 200, answer.text
    found: list[dict[str, Any]] = answer.json()["data"]
    return found


def test_the_mailboxes_and_their_mail(app: TestClient, sink: Sink) -> None:
    domain = f"yoga-{time.monotonic_ns()}-hub-tests.net"
    assert (
        app.post(f"{STUDIO}/provision", json={"account_id": IDS["acme"]}, headers=signed()).status_code == 200
    )
    assert app.get("/_studio/manifest").json()["demo"] == {"format": 1}
    assert app.get(f"{BASE}/auth/me", headers=person()).status_code == 200  # Ada, the owner, has opened Inbox
    assert app.get(f"{STUDIO}/demo", headers=signed()).json() == {"empty": True, "format": 1}

    r = app.post(f"{STUDIO}/demo/load", json=body(domain), headers=signed())
    assert r.status_code == 200, r.text
    result = r.json()
    messages = DOC["records"]["messages"]
    records = DOC["records"]
    assert result["counts"] == {
        "mailboxes": 3, "messages": len(messages), "events": len(records["events"]), "files": len(records["files"]),
    } and result["warnings"] == []  # fmt: skip
    assert app.get(f"{STUDIO}/demo", headers=signed()).json()["empty"] is False

    # Ada (an owner) has her own mailbox and hello@, with its threads in Inbox, Sent and Junk.
    mine = boxes(app, person())
    assert set(mine) == {"ada", "hello"} and mine["hello"]["shared"]
    hello = [m for m in messages if m["mailbox"] == "hello"]
    inbox = listed(app, person(), mine["hello"], "inbox")
    assert len(inbox) == sum(1 for m in hello if m["folder"] == "inbox")
    assert len(listed(app, person(), mine["hello"], "sent")) == sum(1 for m in hello if m["folder"] == "sent")
    assert len(listed(app, person(), mine["hello"], "junk")) == 1
    coastline = [
        m for m in inbox + listed(app, person(), mine["hello"], "sent") if "Workplace yoga" in m["subject"]
    ]
    assert len(coastline) == 6 and len({m["thread_id"] for m in coastline}) == 1  # one conversation
    assert any(m["flagged"] and not m["seen"] for m in inbox)  # the waiting-list question, still to answer
    assert any(m["answered"] for m in inbox)

    # Priya has her own mailbox, with the instructors' mail, and hello@ too; Jordan only his.
    hers = boxes(app, PRIYA)
    assert set(hers) == {"priya", "hello"}
    priya_inbox = listed(app, PRIYA, hers["priya"], "inbox")
    assert {"Away next Wednesday", "Summer timetable"} <= {
        m["subject"].removeprefix("Re: ") for m in priya_inbox
    }
    jordan = person(user="usr_jordan", role="user", email="accounts@swanriveryoga.example")
    assert set(boxes(app, jordan)) == {"jordan"}

    # The team meeting is in hello@'s calendar, every Monday; Priya's physio is in hers.
    team_start = next(e for e in records["events"] if e["title"] == "Team meeting")["start"][:10]
    week = app.get(
        f"{BASE}/calendar/events?start={team_start}&end={team_start}&tz=Australia/Perth", headers=PRIYA
    )
    assert any(e["title"] == "Team meeting" and e["repeating"] for e in week.json()["data"]), week.text
    physio = next(e for e in records["events"] if e["title"] == "Physio")["start"][:10]
    theirs = app.get(f"{BASE}/calendar/events?start={physio}&end={physio}&tz=Australia/Perth", headers=PRIYA)
    assert "Physio" in [e["title"] for e in theirs.json()["data"]]
    # hello@'s files: the timetable and the pose sheets, in folders.
    spaces = app.get(f"{BASE}/files/spaces", headers=PRIYA).json()["data"]
    team = next(sp for sp in spaces if sp["kind"] == "team")
    top = [n["name"] for n in app.get(f"{BASE}/files/list/{team['id']}.", headers=PRIYA).json()["data"]]
    assert {"Timetable", "Pose sheets", "Policies", "Marketing"} <= set(top)

    # Nothing was sent.
    time.sleep(0.5)
    # Nothing from the demo went out (the sink is shared by every test, so only its domain counts).
    assert [m for m in sink.messages if domain in str(m["from"])] == []


def test_only_into_an_empty_account_unless_replacing(app: TestClient) -> None:
    domain = f"yoga-{time.monotonic_ns()}-hub-tests.net"
    app.post(f"{STUDIO}/provision", json={"account_id": IDS["acme"]}, headers=signed())
    app.get(f"{BASE}/auth/me", headers=person())
    assert app.post(f"{STUDIO}/demo/load", json=body(domain), headers=signed()).status_code == 200
    assert app.post(f"{STUDIO}/demo/load", json=body(domain), headers=signed()).status_code == 409
    again = app.post(f"{STUDIO}/demo/load", json=body(domain, replace=True), headers=signed())
    assert again.status_code == 200, again.text
    hello = boxes(app, person())["hello"]
    expected = sum(
        1 for m in DOC["records"]["messages"] if m["mailbox"] == "hello" and m["folder"] == "inbox"
    )
    assert len(listed(app, person(), hello, "inbox")) == expected  # replaced, not doubled
    assert app.post(f"{STUDIO}/demo/load", json=body(domain)).status_code == 401
    assert (
        app.post(
            f"{STUDIO}/demo/load", json=body(domain, format=2, replace=True), headers=signed()
        ).status_code
        == 422
    )


def test_a_reserved_domain_goes_under_the_servers_own_address(app: TestClient) -> None:
    """The mail server refuses names like swanriveryoga.example, so the sample's goes under this
    server's address instead; and a load that failed on one isn't stuck with it."""
    label = f"yoga{time.monotonic_ns()}"
    app.post(f"{STUDIO}/provision", json={"account_id": IDS["acme"]}, headers=signed())
    app.get(f"{BASE}/auth/me", headers=person())
    r = app.post(f"{STUDIO}/demo/load", json=body(f"{label}.example"), headers=signed())
    assert r.status_code == 200, r.text
    expected = f"{label}.acme.getstudioapps-hub-tests.net"
    assert set(boxes(app, person())) == {"ada", "hello"}
    addresses = {b["address"] for b in app.get(f"{BASE}/mail", headers=person()).json()["data"]}
    assert addresses == {f"ada@{expected}", f"hello@{expected}"}
