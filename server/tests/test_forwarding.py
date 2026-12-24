"""Forwarding (all mail, or what a rule picks), and removed addresses freed to be used again."""

from __future__ import annotations

import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.inbox import addresses, mailboxes, removed, rules, sieve
from studioapps.inbox.db import connect, transaction
from studioapps.inbox.server import MailServer
from studioapps.inbox.stalwart import admin as server_admin

from .conftest import OWNER, Browser, Sink, deliver, folder_id, my_box, sign_in, wait_for_message
from .test_lifecycle import add_person

PASSWORD = "a long enough password"
OUT = "me@home-inbox-tests.net"
NO_AWAY = {"enabled": False}


def prefs(rules: list[dict[str, Any]] | None = None, **forwarding: Any) -> dict[str, Any]:
    found: dict[str, Any] = {"signature": "", "rules": rules or [], "out_of_office": NO_AWAY}
    if forwarding:
        found["forwarding"] = {"enabled": True, **forwarding}
    return found


def headers(message: dict[str, Any]) -> list[str]:
    return str(message["data"]).split("\n\n")[0].replace("\r", "").splitlines()


def copies(sink: Sink, subject: str) -> list[dict[str, Any]]:
    return [m for m in sink.messages if f"Subject: {subject}" in m["data"]]


def as_owner(client: TestClient) -> Browser:
    return sign_in(client, OWNER["email"], OWNER["password"])


def test_forwarding_comes_after_every_rule() -> None:
    chosen = [
        sieve.Rule(field="subject", contains="invoice", action="forward", to="Books@Out.net"),
        sieve.Rule(field="from", contains="boss", action="forward", to="all@out.net"),
        sieve.Rule(field="from", contains="bank", action="move", folder="Bank"),
    ]
    everything = sieve.Forwarding(enabled=True, to="all@out.net", keep=False)
    made = {"me": "olive@shop.net", "outside": {"all@out.net", "books@out.net"}}
    text = sieve.script(chosen, sieve.OutOfOffice(), {}, everything, **made)  # type: ignore[arg-type]
    assert "stop;" not in text  # a rule's stop can't skip the forwarding
    assert text.index("fileinto") < text.index('deleteheader "From"') < text.index("redirect")
    assert 'redirect "all@out.net";' in text and text.count("all@out.net") == 1  # not twice
    assert 'if string :is "${to1}" "1" { redirect :copy "books@out.net"; }' in text
    off = sieve.script(chosen, sieve.OutOfOffice(), {}, everything, forward=False)
    assert "redirect" not in off and "stop;" in off and "fileinto" in off
    # To the business's own addresses, mail goes as it came.
    own = sieve.script([], sieve.OutOfOffice(), {}, everything, me="olive@shop.net")
    assert 'redirect "all@out.net";' in own and "deleteheader" not in own


@pytest.mark.stalwart
def test_all_mail_is_forwarded(owner: Browser, relay: Sink, domain: str) -> None:
    box, me = my_box(owner), f"olive@{domain}"
    saved = owner.put("/me/prefs", prefs(to=OUT))
    assert saved.status_code == 200, saved.text
    assert saved.json()["forwarding"] == {"enabled": True, "to": OUT, "keep": True}
    deliver(me, "All one", sender="Joe Client <joe@client-inbox-tests.net>")
    sent = relay.wait_for("All one")
    assert sent["to"] == [OUT] and sent["from"] == me
    # From the business's own domain (all a provider will send), showing who wrote it.
    assert f'From: "Joe Client (joe@client-inbox-tests.net)" <{me}>' in headers(sent)
    assert "Reply-To: joe@client-inbox-tests.net" in headers(sent)
    kept = wait_for_message(owner, box, "All one")
    assert kept["from"][0]["email"] == "joe@client-inbox-tests.net"  # the copy here is as it came
    # A name that isn't plain letters: the address alone, never a broken header.
    deliver(me, "All two", sender="Zoë Ünal <zoe@client-inbox-tests.net>")
    assert f'From: "zoe@client-inbox-tests.net" <{me}>' in headers(relay.wait_for("All two"))
    # Saving something else leaves it on; the Owner sees it on the mailbox.
    assert owner.put("/me/prefs", prefs()).json()["forwarding"]["enabled"]
    listed = owner.get("/mailboxes").json()["data"][0]
    assert listed["forwards"] == [{"to": OUT, "all": True}]
    # Mail it has forwarded before doesn't go round again.
    import smtplib

    from .conftest import PORTS

    looped = (
        f"From: a@b-inbox-tests.net\r\nTo: {me}\r\nSubject: Round again\r\nX-Inbox-Forwarded: {me}\r\n\r\nx"
    )
    returned = f"From: a@b-inbox-tests.net\r\nTo: {me}\r\nSubject: Returned mail\r\n\r\nx"
    with smtplib.SMTP("127.0.0.1", PORTS.smtp, timeout=20) as smtp:
        smtp.sendmail("a@b-inbox-tests.net", [me], looped)
        smtp.sendmail("", [me], returned)
    assert wait_for_message(owner, box, "Round again") and wait_for_message(owner, box, "Returned mail")
    # Without a copy here; then off: nothing more leaves.
    assert owner.put("/me/prefs", prefs(to=OUT, keep=False)).is_success
    deliver(me, "All three")
    relay.wait_for("All three")
    assert owner.put("/me/prefs", {**prefs(), "forwarding": {"enabled": False}}).is_success
    deliver(me, "All four")
    assert wait_for_message(owner, box, "All four")
    time.sleep(3)
    subjects = [m["subject"] for m in owner.get(f"/mail/{box}/messages").json()["data"]]
    assert "All three" not in subjects
    for subject in ("All four", "Round again", "Returned mail"):
        assert copies(relay, subject) == [], subject


@pytest.mark.stalwart
def test_rules_forward_what_they_pick(owner: Browser, relay: Sink, domain: str) -> None:
    box, me = my_box(owner), f"olive@{domain}"
    chosen = [
        {"field": "subject", "contains": "receipt", "action": "star", "stop": False},
        {"field": "subject", "contains": "receipt", "action": "forward", "to": OUT, "stop": False},
        {"field": "from", "contains": "client", "action": "forward", "to": "books@home-inbox-tests.net",
         "stop": False},
        {"field": "subject", "contains": "receipt", "action": "move", "folder": "Receipts"},
        {"field": "subject", "contains": "receipt", "action": "forward", "to": "never@home-inbox-tests.net"},
    ]  # fmt: skip
    saved = owner.put("/me/prefs", prefs(chosen))
    assert saved.status_code == 200, saved.text
    deliver(me, "Rule receipt", sender="joe@client-inbox-tests.net")
    deliver(me, "Rule lunch")
    assert wait_for_message(owner, box, "Rule lunch")
    relay.wait_for("Rule receipt")
    time.sleep(3)
    assert sorted(m["to"][0] for m in copies(relay, "Rule receipt")) == [f"books@{OUT.split('@')[1]}", OUT]
    assert copies(relay, "Rule lunch") == []
    folders = {f["name"]: f["id"] for f in owner.get(f"/mail/{box}/folders").json()["data"]}
    filed = wait_for_message(owner, box, "Rule receipt", folder=folders["Receipts"])
    assert filed["flagged"] and filed["from"][0]["email"] == "joe@client-inbox-tests.net"
    assert (
        owner.get(f"/mail/{box}/messages?folder={folder_id(owner, box, 'inbox')}&q=receipt").json()["data"]
        == []
    )


@pytest.mark.stalwart
def test_junk_isnt_forwarded(owner: Browser, relay: Sink, server: MailServer, domain: str) -> None:
    box, me = my_box(owner), f"olive@{domain}"
    assert owner.put("/me/prefs", prefs(to=OUT)).is_success
    jmap = server.admin()

    def spam_filter(on: bool, score: float) -> None:
        want = {"enable": on, "scoreSpam": score}
        server_admin._one(jmap, "x:SpamSettings/set", {"update": {"singleton": want}})
        server_admin.reload(jmap)

    spam_filter(True, -1.0)  # everything's junk
    try:
        deliver(me, "Junk offer")
        assert wait_for_message(owner, box, "Junk offer", folder=folder_id(owner, box, "junk"))
        time.sleep(2)
        assert copies(relay, "Junk offer") == []
    finally:
        spam_filter(False, 5.0)


@pytest.mark.stalwart
def test_forwarding_needs_a_usable_address(owner: Browser, domain: str) -> None:
    add_person(owner, "Sam Smith")
    for to, status in (("", 422), ("not an address", 422), (f"Olive@{domain}", 422), (OUT, 409)):
        response = owner.put("/me/prefs", prefs(to=to))  # OUT: sending isn't set up yet
        assert response.status_code == status, (to, response.text)
        rule = {"contains": "x", "action": "forward", "to": to}
        assert owner.put("/me/prefs", prefs([rule])).status_code == status, to
    many = [{"contains": "x", "action": "forward", "to": f"p{n}@{domain}"} for n in range(6)]
    assert owner.put("/me/prefs", prefs(many)).status_code == 422
    # To someone else here it works without sending, and arrives as it came.
    assert owner.put("/me/prefs", prefs(to=f"sam@{domain}")).is_success
    deliver(f"olive@{domain}", "Over to Sam", sender="joe@client-inbox-tests.net")
    sam = sign_in(owner.client, f"sam@{domain}", PASSWORD)
    arrived = wait_for_message(sam, my_box(sam), "Over to Sam")
    assert arrived["from"][0]["email"] == "joe@client-inbox-tests.net"


@pytest.mark.stalwart
def test_a_mailbox_switched_off_stops_forwarding(
    client: TestClient, owner: Browser, relay: Sink, domain: str
) -> None:
    person = add_person(owner, "Dee Dee")
    box = person["mailbox"]["id"]
    dee = sign_in(client, f"dee@{domain}", PASSWORD)
    assert dee.put("/me/prefs", prefs(to=OUT)).is_success
    owner = as_owner(client)
    assert owner.post(f"/mailboxes/{box}/disable").json()["forwards"] == []
    deliver(f"dee@{domain}", "While off")
    assert owner.post(f"/mailboxes/{box}/enable").json()["forwards"] == [{"to": OUT, "all": True}]
    # A new address: what's forwarded is From it.
    assert owner.patch(f"/mailboxes/{box}", {"address": "deedee"}).is_success
    deliver(f"dee@{domain}", "Back on")
    assert relay.wait_for("Back on")["from"] == f"deedee@{domain}"
    assert copies(relay, "While off") == []


@pytest.mark.stalwart
def test_a_removed_address_can_be_freed_and_used_again(
    client: TestClient, owner: Browser, domain: str, settings: Any, server: MailServer
) -> None:
    mine = owner.get("/auth/me").json()["mailbox"]["id"]
    sam = add_person(owner, "Sam Smith")
    lee = add_person(owner, "Lee Ver")
    sam_box, lee_box = sam["mailbox"]["id"], lee["mailbox"]["id"]
    assert owner.post(f"/mailboxes/{sam_box}/aliases", {"address": "sales"}).is_success
    assert owner.get("/mailboxes/removed").json()["data"] == []
    deliver(f"sam@{domain}", "For the old Sam")
    old = sign_in(client, f"sam@{domain}", PASSWORD)
    assert wait_for_message(old, my_box(old), "For the old Sam")
    owner = as_owner(client)
    assert owner.post(f"/users/{lee['id']}/remove", {"forward_to": sam_box}).status_code == 204
    assert owner.post(f"/users/{sam['id']}/remove", {"forward_to": mine}).status_code == 204
    listed = owner.get("/mailboxes/removed").json()["data"]
    assert [(x["address"], x["kind"]) for x in listed] == [
        (f"lee@{domain}", "mailbox"), (f"sam@{domain}", "mailbox"), (f"sales@{domain}", "alias"),
    ]  # fmt: skip
    again = {"name": "Sam New", "address": "sam", "password": PASSWORD}
    refused = owner.post("/users", again)
    assert refused.status_code == 409 and "Removed addresses" in refused.text

    # Only owners.
    add_person(owner, "Una User")
    una = sign_in(client, f"una@{domain}", PASSWORD)
    assert una.get("/mailboxes/removed").status_code == 403
    free = {"address": f"sam@{domain}", "confirm": f"sam@{domain}"}
    assert una.post("/mailboxes/removed/free", free).status_code == 403

    # One of its other addresses goes on its own; its own one takes the mail with it, once typed.
    owner = as_owner(client)
    left = owner.post("/mailboxes/removed/free", {"address": f"sales@{domain}"})
    assert left.status_code == 200, left.text
    assert [x["address"] for x in left.json()["data"]] == [f"lee@{domain}", f"sam@{domain}"]
    assert owner.post(f"/mailboxes/{mine}/aliases", {"address": "sales"}).is_success
    assert owner.post("/mailboxes/removed/free", {"address": f"sam@{domain}"}).status_code == 422
    assert owner.post("/mailboxes/removed/free", {**free, "address": f"una@{domain}"}).status_code == 404
    assert owner.post("/mailboxes/removed/free", free).is_success

    # Someone new has it, with an empty mailbox, and gets its mail; Lee's no longer comes there.
    made = owner.post("/users", again)
    assert made.status_code == 201, made.text
    assert made.json()["mailbox"]["address"] == f"sam@{domain}" and made.json()["id"] != sam["id"]
    deliver(f"lee@{domain}", "For Lee")
    deliver(f"sam@{domain}", "For the new Sam")
    new = sign_in(client, f"sam@{domain}", PASSWORD)
    assert wait_for_message(new, my_box(new), "For the new Sam")
    time.sleep(2)
    subjects = [m["subject"] for m in new.get(f"/mail/{my_box(new)}/messages").json()["data"]]
    assert subjects == ["For the new Sam"]
    conn = connect(settings.database_path)
    try:
        assert mailboxes.get(conn, lee_box)["forward_to"] is None
        assert rules.forwards(conn, mine) == []
    finally:
        conn.close()


@pytest.mark.stalwart
def test_an_address_kept_for_an_invitation_can_be_freed(
    owner: Browser, domain: str, settings: Any, server: MailServer
) -> None:
    conn = connect(settings.database_path)
    try:
        domain_id = conn.execute("SELECT id FROM domains").fetchone()["id"]
        with transaction(conn):
            conn.execute(
                "INSERT INTO held_addresses (hub_user_id, local_part, domain_id, own_domains_max, held_until,"
                " created_at) VALUES ('u1', 'pat', ?, 2, '2999-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')",
                (domain_id,),
            )
        assert addresses.taken(conn, "pat", domain_id)
        assert [x["kind"] for x in removed.listed(conn)] == ["invited"]
        removed.free(server, conn, f"pat@{domain}")
        assert addresses.taken(conn, "pat", domain_id) is None and removed.listed(conn) == []
        left = conn.execute("SELECT * FROM held_addresses").fetchone()
        assert left["local_part"] == "" and left["own_domains_max"] == 2  # the rest of what was chosen
    finally:
        conn.close()
