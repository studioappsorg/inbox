"""Contacts (docs/Contacts-Design.md): a mailbox's address book in the mail server, added by hand
or from a message, found by name or address, and a team's own for everyone in it."""

from __future__ import annotations

import pytest

from .conftest import Browser, my_box, sign_in

pytestmark = pytest.mark.stalwart


def test_contacts_added_found_changed_and_deleted(owner: Browser) -> None:
    box = my_box(owner)
    assert owner.get(f"/contacts/{box}").json()["data"] == []
    ada = owner.post(f"/contacts/{box}", {"name": "Ada Lovelace", "email": "ada@engines-inbox-tests.net"})
    assert ada.status_code == 201, ada.text
    owner.post(f"/contacts/{box}", {"name": "", "email": "zed@far-inbox-tests.net"})
    owner.post(f"/contacts/{box}", {"name": "Charles Babbage", "email": "charles@engines-inbox-tests.net"})
    listed = owner.get(f"/contacts/{box}").json()["data"]
    assert [c["name"] or c["email"] for c in listed] == [
        "Ada Lovelace",
        "Charles Babbage",
        "zed@far-inbox-tests.net",
    ]
    found = owner.get(f"/contacts/{box}?q=babb").json()["data"]
    assert [c["email"] for c in found] == ["charles@engines-inbox-tests.net"]

    # The same address twice is refused, case and all.
    again = owner.post(f"/contacts/{box}", {"name": "Ada", "email": "ADA@engines-inbox-tests.net"})
    assert again.status_code == 409

    # Which addresses of a message are already contacts (exactly: da@ isn't ada@).
    known = owner.post(
        f"/contacts/{box}/known",
        {"emails": ["Ada@engines-inbox-tests.net", "da@engines-inbox-tests.net", "new@x-inbox-tests.net"]},
    ).json()["known"]
    assert known == ["ada@engines-inbox-tests.net"]

    contact_id = ada.json()["id"]
    changed = owner.patch(
        f"/contacts/{box}/{contact_id}", {"name": "Ada King", "email": "ada.king@engines-inbox-tests.net"}
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["name"] == "Ada King" and changed.json()["emails"] == [
        "ada.king@engines-inbox-tests.net"
    ]
    clash = owner.patch(f"/contacts/{box}/{contact_id}", {"email": "charles@engines-inbox-tests.net"})
    assert clash.status_code == 409
    assert owner.delete(f"/contacts/{box}/{contact_id}").status_code == 204
    assert owner.delete(f"/contacts/{box}/{contact_id}").status_code == 404
    assert len(owner.get(f"/contacts/{box}").json()["data"]) == 2


def test_a_teams_contacts_are_everyones_in_it(owner: Browser, domain: str) -> None:
    sam = owner.post("/users", {"name": "Sam Smith", "password": "a long enough password"}).json()
    info = owner.post("/mailboxes", {"address": "info", "name": "Info", "members": [sam["id"]]}).json()
    sam_browser = sign_in(owner.client, f"sam@{domain}", "a long enough password")
    team = next(b["id"] for b in sam_browser.get("/mail").json()["data"] if b["shared"])
    assert team == info["id"]
    made = sam_browser.post(
        f"/contacts/{team}", {"name": "Supplier", "email": "orders@supplier-inbox-tests.net"}
    )
    assert made.status_code == 201, made.text
    listed = sam_browser.get(f"/contacts/{team}").json()["data"]
    assert [c["email"] for c in listed] == ["orders@supplier-inbox-tests.net"]
    own = my_box(sam_browser)
    assert sam_browser.get(f"/contacts/{own}").json()["data"] == []
