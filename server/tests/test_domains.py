"""More than one domain (docs/Domains-Design.md): addresses and aliases on any of them, sending
From an alias, a catch-all per domain, removing a domain, an existing install's domain becoming
its primary, and StudioHub's domain becoming the primary."""

from __future__ import annotations

import os
import sqlite3
import uuid
from pathlib import Path

import pytest

from studioapps.inbox import domains
from studioapps.inbox.db import connect, migrate
from studioapps.inbox.repositories import settings as stored

from .conftest import OWNER, Browser, Sink, deliver, my_box, wait_for_message


def _other() -> str:
    return f"extra{uuid.uuid4().hex[:8]}-{os.getpid()}-inbox-tests.net"


# ---------------------------------------------------------------------------- no mail server


def test_an_installs_domain_becomes_its_primary(tmp_path: Path) -> None:
    """Migration 005 on a database from before domains."""
    from studioapps.common.db import migrations

    path = tmp_path / "inbox.sqlite3"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    for number, _name, sql in migrations("studioapps.inbox.migrations"):
        if number < 5:
            conn.executescript(sql)
    conn.execute(
        "INSERT INTO settings VALUES ('mail', ?, 'x')",
        ('{"domain": "bakery.example.com", "server_domain_id": "b"}',),
    )
    conn.execute(
        "INSERT INTO mailboxes (id, kind, local_part, created_at, updated_at) VALUES ('mbx_1', 'person', 'sam', 'x', 'x')"
    )
    conn.execute("INSERT INTO aliases VALUES ('als_1', 'mbx_1', 'postmaster', 'x')")
    conn.commit()
    conn.close()

    conn = connect(path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for number, _name, sql in migrations("studioapps.inbox.migrations"):
            if number == 5:
                conn.executescript(sql)
        row = domains.default(conn)
        assert row is not None and row["name"] == "bakery.example.com" and row["server_id"] == "b"
        box = conn.execute("SELECT * FROM mailboxes").fetchone()
        alias = conn.execute("SELECT * FROM aliases").fetchone()
        assert box["domain_id"] == row["id"] and alias["domain_id"] == row["id"]
        # jane@ can now be on two domains, but not twice on one.
        conn.execute("INSERT INTO domains (id, name, created_at) VALUES ('dom_2', 'other.example.com', 'x')")
        conn.execute(
            "INSERT INTO mailboxes (id, kind, local_part, domain_id, created_at, updated_at)"
            " VALUES ('mbx_2', 'person', 'sam', 'dom_2', 'x', 'x')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO mailboxes (id, kind, local_part, domain_id, created_at, updated_at)"
                " VALUES ('mbx_3', 'person', 'sam', 'dom_2', 'x', 'x')"
            )
    finally:
        conn.close()


def test_the_hubs_domain_comes_from_its_business_settings() -> None:
    assert domains.domain_from_hub({"profile": {"domain": "Acme.com.au"}}) == "acme.com.au"
    assert domains.domain_from_hub({"sending": {"from_email": "hi@acme.com.au"}}) == "acme.com.au"
    assert domains.domain_from_hub({"profile": {"business_name": "Acme"}}) == ""
    assert domains.domain_from_hub({"profile": {"domain": "not a domain"}}) == ""


def test_a_fresh_database_has_no_domains(tmp_path: Path) -> None:
    from studioapps.inbox.config import Settings

    settings = Settings(data_dir=tmp_path, base_url="https://inbox.example.test")
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        assert domains.all_rows(conn) == [] and domains.default(conn) is None
        assert domains.choose_first(conn, "first.example.com")
        assert stored.get_group(conn, "mail", stored.MailDomain).domain == "first.example.com"
        assert domains.choose_first(conn, "second.example.com")  # unused: replaced
        assert domains.names(conn) == ["second.example.com"]
    finally:
        conn.close()


# ---------------------------------------------------------------------------- with the mail server


@pytest.mark.stalwart
def test_two_domains_aliases_from_and_catch_all(owner: Browser, relay: Sink, domain: str) -> None:
    other = _other()
    added = owner.post("/domains", {"name": other})
    assert added.status_code == 201, added.text
    other_id = added.json()["id"]
    listed = owner.get("/domains").json()
    assert [d["name"] for d in listed["data"]] == [domain, other]
    assert listed["data"][0]["default"] and not listed["primary_from_hub"]
    assert owner.post("/domains", {"name": other}).status_code == 409

    # The first owner has postmaster@ on the new domain too.
    box = my_box(owner)
    mine = owner.get(f"/mailboxes/{box}").json()
    assert f"postmaster@{other}" in mine["aliases"] and f"abuse@{other}" in mine["aliases"]

    # An alias on the other domain arrives in the same mailbox, and can be sent From.
    response = owner.post(f"/mailboxes/{box}/aliases", {"address": f"olive@{other}"})
    assert response.status_code == 200, response.text
    deliver(f"olive@{other}", "To the other domain")
    wait_for_message(owner, box, "To the other domain")
    boxes = owner.get("/mail").json()["data"]
    assert f"olive@{other}" in boxes[0]["addresses"]
    sent = owner.post(
        f"/mail/{box}/send",
        {
            "to": [{"email": "cust@cust-inbox-tests.net"}],
            "subject": "From the alias",
            "from_address": f"olive@{other}",
        },
    )
    assert sent.status_code == 200, sent.text
    got = relay.wait_for("From the alias")
    assert got["from"] == f"olive@{other}" and f"olive@{other}" in got["data"]
    refused = owner.post(
        f"/mail/{box}/send",
        {
            "to": [{"email": "cust@cust-inbox-tests.net"}],
            "subject": "Nope",
            "from_address": "boss@elsewhere-inbox-tests.net",
        },
    )
    assert refused.status_code == 422

    # The same local part on two domains is two addresses.
    sam = owner.post("/users", {"name": "Sam", "address": "sam", "password": "a long enough password"})
    assert sam.status_code == 201, sam.text
    sam2 = owner.post(
        "/users",
        {"name": "Sam Other", "address": "sam", "domain": other, "email": "sam2@login-inbox-tests.net",
         "password": "a long enough password"},
    )  # fmt: skip
    assert sam2.status_code == 201, sam2.text
    assert sam2.json()["mailbox"]["address"] == f"sam@{other}"

    # Catch-all: unknown addresses on the other domain reach the owner.
    caught = owner.put(f"/domains/{other_id}/catch-all", {"mailbox_id": box})
    assert caught.status_code == 200, caught.text
    assert caught.json()["catch_all"]["address"] == mine["address"]
    deliver(f"nobody-here@{other}", "To nobody in particular")
    wait_for_message(owner, box, "To nobody in particular")
    assert owner.put(f"/domains/{other_id}/catch-all", {"mailbox_id": None}).json()["catch_all"] is None

    # DNS for another domain: MX and SRV records, the same mail server.
    records = owner.get(f"/domains/{other_id}/dns-check").json()["records"]
    kinds = {(r["type"], r["name"]) for r in records}
    assert ("MX", other) in kinds and ("SRV", f"_autodiscover._tcp.{other}") in kinds
    assert all(r["value"] == "mail.example.test" for r in records if r["type"] == "MX")

    # It can't go while addresses use it; once they're gone, it can.
    busy = owner.delete(f"/domains/{other_id}")
    assert busy.status_code == 409 and "sam@" in busy.json()["detail"]
    assert owner.delete(f"/domains/{listed['data'][0]['id']}").status_code == 409  # the primary
    sam2_box = sam2.json()["mailbox"]["id"]
    assert owner.patch(f"/mailboxes/{sam2_box}", {"address": "sam.o", "domain": domain}).status_code == 200
    assert owner.delete(f"/mailboxes/{sam2_box}/aliases/sam@{other}").status_code == 200
    assert owner.delete(f"/mailboxes/{box}/aliases/olive@{other}").status_code == 200
    gone = owner.delete(f"/domains/{other_id}")
    assert gone.status_code == 204, gone.text
    assert [d["name"] for d in owner.get("/domains").json()["data"]] == [domain]
    assert not any(other in a for a in owner.get(f"/mailboxes/{box}").json()["aliases"])


@pytest.mark.stalwart
def test_making_another_domain_the_primary(owner: Browser, domain: str) -> None:
    other = _other()
    other_id = owner.post("/domains", {"name": other}).json()["id"]
    assert owner.post(f"/domains/{other_id}/primary").status_code == 200
    hint = owner.get("/users/suggest-address?name=Newbie").json()
    assert hint["domain"] == other
    made = owner.post("/users", {"name": "Newbie", "password": "a long enough password"})
    assert made.json()["mailbox"]["address"] == f"newbie@{other}"
    assert owner.get("/settings").json()["mail"]["domain"] == other
    # The first owner's mailbox stays where it was.
    assert owner.get(f"/mailboxes/{my_box(owner)}").json()["address"] == f"olive@{domain}"
    assert OWNER["name"]
