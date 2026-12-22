"""Iteration 1 and 2: the server set up, the domain, and mailboxes made, renamed, switched off,
forwarded and deleted, against a real Stalwart."""

from __future__ import annotations

import imaplib
import plistlib
import smtplib
import ssl
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studioapps.inbox import backup, export, mailboxes
from studioapps.inbox.db import connect, transaction
from studioapps.inbox.server import MailServer
from studioapps.inbox.stalwart import admin as server_admin
from studioapps.inbox.worker import Worker

from .conftest import PORTS, Browser, deliver, folder_id, login, my_box, sign_in, wait_for_message

pytestmark = pytest.mark.stalwart

TLS = ssl.create_default_context()
TLS.check_hostname = False
TLS.verify_mode = ssl.CERT_NONE  # the test server's certificate is its own, self-made


def add_person(owner: Browser, name: str, address: str = "", role: str = "user") -> dict:
    body = {"name": name, "password": "a long enough password", "role": role}
    if address:
        body["address"] = address
    response = owner.post("/users", body)
    assert response.status_code == 201, response.text
    return response.json()


def test_mail_server_is_set_up_without_root_ports(mail_server: MailServer) -> None:
    listeners = server_admin._one(mail_server.admin(), "x:NetworkListener/get", {"ids": None})["list"]
    binds = {item["name"]: next(iter(item["bind"])) for item in listeners}
    assert binds == {
        "smtp": f"0.0.0.0:{PORTS.smtp}",
        "submission": f"0.0.0.0:{PORTS.submission}",
        "submissions": f"0.0.0.0:{PORTS.submissions}",
        "imaps": f"0.0.0.0:{PORTS.imaps}",
        "http": f"127.0.0.1:{PORTS.http}",
    }
    assert (mail_server.settings.stalwart_dir / ".inbox-start-settings").exists()
    status = mail_server.status()
    assert status["answering"] and status["running"] and status["queue"] == 0


def test_choosing_the_domain_makes_the_owners_mailbox(owner: Browser, domain: str) -> None:
    me = owner.get("/auth/me").json()
    assert me["mailbox"]["address"] == f"olive@{domain}"
    boxes = owner.get("/mail").json()["data"]
    assert [b["address"] for b in boxes] == [f"olive@{domain}"]
    roles = [f["role"] for f in boxes[0]["folders"]]
    assert roles[:2] == ["inbox", "drafts"] and "sent" in roles and "trash" in roles
    listed = owner.get("/mailboxes").json()["data"][0]
    assert sorted(listed["aliases"]) == [f"abuse@{domain}", f"postmaster@{domain}"]
    assert listed["quota_gb"] == 5
    # The domain can't change once addresses use it.
    assert owner.put("/settings/domain", {"domain": "other.test"}).status_code == 409


def test_addresses_are_first_names_with_a_fallback(owner: Browser, domain: str) -> None:
    hint = owner.get("/users/suggest-address?name=Mary-Jane%20Watson").json()
    assert {k: hint[k] for k in ("local_part", "domain", "clash")} == {
        "local_part": "maryjane",
        "domain": domain,
        "clash": "",
    }
    add_person(owner, "Sam Smith")
    hint = owner.get("/users/suggest-address?name=Sam%20Jones").json()
    assert hint["local_part"] == "sam.j" and hint["clash"] == "sam@ is someone else's address"
    second = add_person(owner, "Sam Jones")
    assert second["mailbox"]["address"] == f"sam.j@{domain}"
    assert second["email"] == f"sam.j@{domain}"  # signs in with the new address by default
    taken = owner.post(
        "/users", {"name": "Postie", "address": "postmaster", "password": "a long enough password"}
    )
    assert taken.status_code == 409


def test_mail_arrives_and_reads_safely(client: TestClient, owner: Browser, domain: str) -> None:
    box = my_box(owner)
    deliver(
        f"olive@{domain}",
        "Quote please",
        "plain part",
        html='<p onclick="steal()">Hi <img src="https://tracker.example/p.gif"><script>x()</script></p>',
    )
    item = wait_for_message(owner, box, "Quote please")
    assert not item["seen"] and item["from"][0]["email"] == "someone@outside-inbox-tests.net"
    message = owner.get(f"/mail/{box}/messages/{item['id']}").json()
    assert "script" not in message["html"] and "onclick" not in message["html"]
    assert "tracker.example" not in message["html"] and message["remote_held"]
    shown = owner.get(f"/mail/{box}/messages/{item['id']}?remote=1").json()
    assert "tracker.example" in shown["html"]
    again = wait_for_message(owner, box, "Quote please")
    assert again["seen"]
    # Star it, then mark unread.
    assert owner.post(
        f"/mail/{box}/messages/change", {"ids": [item["id"]], "flagged": True, "seen": False}
    ).is_success
    flagged = owner.get(f"/mail/{box}/messages?flagged=1").json()["data"]
    assert [m["id"] for m in flagged] == [item["id"]] and not flagged[0]["seen"]


def test_sending_goes_through_the_provider(owner: Browser, relay, domain: str) -> None:
    box = my_box(owner)
    response = owner.post(
        f"/mail/{box}/send",
        {
            "to": [{"name": "Carol", "email": "carol@elsewhere-inbox-tests.net"}],
            "subject": "Your quote",
            "html": "<p>Here it is</p>",
        },
    )
    assert response.status_code == 200, response.text
    sent = relay.wait_for("Your quote")
    assert sent["to"] == ["carol@elsewhere-inbox-tests.net"] and sent["from"] == f"olive@{domain}"
    assert sent["login"]  # signed in to the provider with the relay's username and password
    item = wait_for_message(owner, box, "Your quote", folder=folder_id(owner, box, "sent"))
    assert item["seen"] and not item["draft"]


def test_mail_from_a_domain_without_sending_doesnt_go_straight_out(owner: Browser, sink, domain: str) -> None:
    """No relay: nothing is sent directly to other servers (design §2)."""
    box = my_box(owner)
    before = len(sink.messages)
    response = owner.post(
        f"/mail/{box}/send", {"to": [{"email": "zed@far-inbox-tests.net"}], "subject": "Nowhere"}
    )
    assert response.status_code == 200
    time.sleep(3)
    assert len(sink.messages) == before


def test_replies_thread_and_mark_answered(owner: Browser, relay, domain: str) -> None:
    box = my_box(owner)
    deliver(f"olive@{domain}", "Question", "Can you help?")
    original = wait_for_message(owner, box, "Question")
    response = owner.post(
        f"/mail/{box}/send",
        {"to": [{"email": "someone@outside-inbox-tests.net"}], "subject": "Re: Question", "html": "<p>Yes</p>",
         "in_reply_to": original["id"]},
    )  # fmt: skip
    assert response.status_code == 200, response.text
    sent = relay.wait_for("Re: Question")
    assert "In-Reply-To: <" in sent["data"]
    assert wait_for_message(owner, box, "Question")["answered"]


def test_drafts_and_attachments(owner: Browser, relay) -> None:
    box = my_box(owner)
    upload = owner.post(
        f"/mail/{box}/attachments", files={"file": ("price list.txt", b"Bread $5", "text/plain")}
    )
    assert upload.status_code == 200, upload.text
    attachment = upload.json()
    # As the web app sends an address typed without a name: name null.
    draft = owner.post(f"/mail/{box}/drafts", {"to": [{"name": None, "email": "a@b-inbox-tests.net"}], "subject": "Prices", "html": "<p>Attached</p>",
                                               "attachments": [attachment]})  # fmt: skip
    assert draft.status_code == 200, draft.text
    drafts = folder_id(owner, box, "drafts")
    assert wait_for_message(owner, box, "Prices", folder=drafts)["attachments"]
    sent = owner.post(f"/mail/{box}/send", {"to": [{"name": None, "email": "a@b-inbox-tests.net"}], "subject": "Prices", "html": "<p>Attached</p>",
                                            "attachments": [attachment], "draft_id": draft.json()["id"]})  # fmt: skip
    assert sent.status_code == 200, sent.text
    assert "Bread $5" in relay.wait_for("Prices")["data"] or "QnJlYWQgJDU" in relay.wait_for("Prices")["data"]
    time.sleep(1)
    assert owner.get(f"/mail/{box}/messages?folder={drafts}").json()["total"] == 0
    item = wait_for_message(owner, box, "Prices", folder=folder_id(owner, box, "sent"))
    message = owner.get(f"/mail/{box}/messages/{item['id']}").json()
    url = message["attachments"][0]["url"].removeprefix("https://inbox.example.test")
    assert owner.client.get(url).content == b"Bread $5"


def test_junk_trash_and_empty(owner: Browser, domain: str) -> None:
    box = my_box(owner)
    deliver(f"olive@{domain}", "Cheap pills")
    item = wait_for_message(owner, box, "Cheap pills")
    assert owner.post(f"/mail/{box}/messages/change", {"ids": [item["id"]], "junk": True}).is_success
    junk = folder_id(owner, box, "junk")
    assert wait_for_message(owner, box, "Cheap pills", folder=junk)
    gone = owner.post(f"/mail/{box}/messages/change", {"ids": [item["id"]], "trash": True}).json()
    assert gone["deleted"] == [item["id"]], gone
    deliver(f"olive@{domain}", "Old news")
    old = wait_for_message(owner, box, "Old news")
    moved = owner.post(f"/mail/{box}/messages/change", {"ids": [old["id"]], "trash": True}).json()
    assert moved["moved"] == [old["id"]]
    trash = folder_id(owner, box, "trash")
    assert owner.post(f"/mail/{box}/folders/{trash}/empty").json()["deleted"] == 1


def test_folders(owner: Browser, domain: str) -> None:
    box = my_box(owner)
    made = owner.post(f"/mail/{box}/folders", {"name": "Suppliers"}).json()["id"]
    assert owner.patch(f"/mail/{box}/folders/{made}", {"name": "Bakers"}).is_success
    deliver(f"olive@{domain}", "Flour order")
    item = wait_for_message(owner, box, "Flour order")
    assert owner.post(f"/mail/{box}/messages/change", {"ids": [item["id"]], "move_to": made}).is_success
    assert owner.delete(f"/mail/{box}/folders/{made}").status_code == 409  # not empty
    assert wait_for_message(owner, box, "Flour order", folder=made)


def test_folders_inside_folders(owner: Browser, domain: str) -> None:
    box = my_box(owner)
    inbox = folder_id(owner, box, "inbox")
    response = owner.post(f"/mail/{box}/folders", {"name": "Archive", "parent_id": inbox})
    assert response.status_code == 201, response.text
    archive = response.json()["id"]
    deeper = owner.post(f"/mail/{box}/folders", {"name": "2026", "parent_id": archive}).json()["id"]
    tree = {f["id"]: f for f in owner.get(f"/mail/{box}/folders").json()["data"]}
    assert tree[archive]["path"] == "Inbox/Archive" and tree[archive]["depth"] == 1
    assert tree[archive]["label"] == "Inbox \u203a Archive" and tree[archive]["parent_id"] == inbox
    assert tree[deeper]["path"] == "Inbox/Archive/2026" and tree[deeper]["depth"] == 2
    order = list(tree)  # each folder straight after the one it's inside
    assert order.index(inbox) < order.index(archive) < order.index(deeper)
    # No "/" in a name; not inside itself or a folder inside it; not deleted while it has folders.
    assert owner.post(f"/mail/{box}/folders", {"name": "a/b"}).status_code == 422
    assert (
        owner.patch(f"/mail/{box}/folders/{archive}", {"name": "Archive", "parent_id": deeper}).status_code
        == 422
    )
    assert owner.delete(f"/mail/{box}/folders/{archive}").status_code == 409
    # Moved to the top level, then back; renaming alone leaves it where it is.
    assert owner.patch(f"/mail/{box}/folders/{deeper}", {"name": "2026", "parent_id": None}).is_success
    assert {f["id"]: f for f in owner.get(f"/mail/{box}/folders").json()["data"]}[deeper]["path"] == "2026"
    assert owner.patch(f"/mail/{box}/folders/{deeper}", {"name": "Old", "parent_id": archive}).is_success
    assert owner.patch(f"/mail/{box}/folders/{deeper}", {"name": "Older"}).is_success
    found = {f["id"]: f for f in owner.get(f"/mail/{box}/folders").json()["data"]}[deeper]
    assert found["path"] == "Inbox/Archive/Older"
    # A rule files mail into a folder inside another, by its path.
    prefs = {
        "signature": "",
        "rules": [{"field": "subject", "contains": "statement", "action": "move", "folder": "Inbox/Archive"}],
        "out_of_office": {"enabled": False},
    }
    assert owner.put("/me/prefs", prefs).is_success
    deliver(f"olive@{domain}", "Your statement for May")
    assert wait_for_message(owner, box, "Your statement for May", folder=archive)
    paths = [f["path"] for f in owner.get(f"/mail/{box}/folders").json()["data"]]
    assert paths.count("Inbox/Archive") == 1  # the rule found the folder; it didn't make another
    assert owner.put("/me/prefs", {**prefs, "rules": []}).is_success


def test_labels(owner: Browser, domain: str) -> None:
    box = my_box(owner)
    response = owner.post(f"/mail/{box}/labels", {"name": "Clients", "colour": "green"})
    assert response.status_code == 201, response.text
    clients = response.json()
    urgent = owner.post(f"/mail/{box}/labels", {"name": "Urgent", "colour": "red"}).json()
    assert owner.post(f"/mail/{box}/labels", {"name": "clients"}).status_code == 409
    assert owner.post(f"/mail/{box}/labels", {"name": "Odd", "colour": "beige"}).status_code == 422
    listed = owner.get("/mail").json()["data"][0]["labels"]
    assert [x["name"] for x in listed] == ["Clients", "Urgent"]

    deliver(f"olive@{domain}", "Quote for Acme")
    deliver(f"olive@{domain}", "Lunch on Friday")
    acme = wait_for_message(owner, box, "Quote for Acme")
    assert acme["labels"] == []
    change = {"ids": [acme["id"]], "add_labels": [clients["id"], urgent["id"]]}
    assert owner.post(f"/mail/{box}/messages/change", change).is_success
    # Search on a label: alone, and with words. The label goes with the message when it moves.
    tagged = owner.get(f"/mail/{box}/messages?label={clients['id']}").json()
    assert [m["subject"] for m in tagged["data"]] == ["Quote for Acme"]
    assert set(tagged["data"][0]["labels"]) == {clients["id"], urgent["id"]}
    assert owner.get(f"/mail/{box}/messages?label={clients['id']}&q=Lunch").json()["data"] == []
    archive = owner.post(f"/mail/{box}/folders", {"name": "Done"}).json()["id"]
    assert owner.post(f"/mail/{box}/messages/change", {"ids": [acme["id"]], "move_to": archive}).is_success
    moved = owner.get(f"/mail/{box}/messages/{acme['id']}").json()
    assert moved["folders"] == [archive] and set(moved["labels"]) == {clients["id"], urgent["id"]}
    # Off again; renamed; deleted (the message stays, without it).
    off = {"ids": [acme["id"]], "remove_labels": [urgent["id"]]}
    assert owner.post(f"/mail/{box}/messages/change", off).is_success
    assert owner.get(f"/mail/{box}/messages?label={urgent['id']}").json()["data"] == []
    renamed = owner.patch(f"/mail/{box}/labels/{clients['id']}", {"name": "Customers", "colour": "teal"})
    assert renamed.json() == {"id": clients["id"], "name": "Customers", "colour": "teal"}
    assert owner.delete(f"/mail/{box}/labels/{clients['id']}").status_code == 204
    assert owner.get(f"/mail/{box}/messages/{acme['id']}").json()["labels"] == []
    assert owner.get(f"/mail/{box}/messages?label={clients['id']}").status_code == 404
    # Someone else's label can't be used.
    assert (
        owner.post(f"/mail/{box}/messages/change", {"ids": [acme["id"]], "add_labels": ["lbl_x"]}).status_code
        == 404
    )

    # A rule can label mail as it arrives.
    prefs = {
        "signature": "",
        "rules": [
            {"field": "subject", "contains": "Order", "action": "label", "label": urgent["id"], "stop": False}
        ],
        "out_of_office": {"enabled": False},
    }
    response = owner.put("/me/prefs", prefs)
    assert response.status_code == 200, response.text
    deliver(f"olive@{domain}", "Order 77")
    order = wait_for_message(owner, box, "Order 77")
    assert order["labels"] == [urgent["id"]]
    bad = {**prefs, "rules": [{**prefs["rules"][0], "label": "lbl_gone"}]}
    assert owner.put("/me/prefs", bad).status_code == 422
    assert owner.put("/me/prefs", {**prefs, "rules": []}).is_success


def test_renaming_keeps_the_old_address(owner: Browser, domain: str) -> None:
    person = add_person(owner, "Tim Baker")
    mailbox_id = person["mailbox"]["id"]
    response = owner.patch(f"/mailboxes/{mailbox_id}", {"address": "timothy"})
    assert response.status_code == 200, response.text
    assert response.json()["address"] == f"timothy@{domain}"
    assert response.json()["aliases"] == [f"tim@{domain}"]
    tim = sign_in(owner.client, f"tim@{domain}", "a long enough password")
    deliver(f"tim@{domain}", "To the old address")
    assert wait_for_message(tim, my_box(tim), "To the old address")


def test_shared_mailboxes(owner: Browser, relay, domain: str) -> None:
    sam = add_person(owner, "Sam Smith")
    response = owner.post("/mailboxes", {"address": "info", "name": "Info", "members": [sam["id"]]})
    assert response.status_code == 201, response.text
    shared = response.json()
    assert shared["kind"] == "shared" and [m["name"] for m in shared["members"]] == ["Sam Smith"]
    deliver(f"info@{domain}", "Opening hours?")
    samb = sign_in(owner.client, f"sam@{domain}", "a long enough password")
    boxes = {b["address"]: b for b in samb.get("/mail").json()["data"]}
    assert set(boxes) == {f"sam@{domain}", f"info@{domain}"} and boxes[f"info@{domain}"]["shared"]
    info = boxes[f"info@{domain}"]["id"]
    assert wait_for_message(samb, info, "Opening hours?")
    response = samb.post(
        f"/mail/{info}/send", {"to": [{"email": "asker@out-inbox-tests.net"}], "subject": "Hours"}
    )
    assert response.status_code == 200, response.text
    assert relay.wait_for("Hours")["from"] == f"info@{domain}"
    # Taken off it, Sam no longer sees it.
    owner = sign_in(owner.client, "olive@owners.example", "correct horse battery")
    assert owner.patch(f"/mailboxes/{shared['id']}", {"members": []}).is_success
    samb = sign_in(owner.client, f"sam@{domain}", "a long enough password")
    assert [b["address"] for b in samb.get("/mail").json()["data"]] == [f"sam@{domain}"]


def test_aliases_and_quota(owner: Browser, domain: str) -> None:
    person = add_person(owner, "Ann Lee")
    mailbox_id = person["mailbox"]["id"]
    assert owner.post(f"/mailboxes/{mailbox_id}/aliases", {"address": "sales"}).json()["aliases"] == [
        f"sales@{domain}"
    ]
    assert owner.post(f"/mailboxes/{mailbox_id}/aliases", {"address": "sales"}).status_code == 409
    ann = sign_in(owner.client, f"ann@{domain}", "a long enough password")
    deliver(f"sales@{domain}", "Bulk order")
    assert wait_for_message(ann, my_box(ann), "Bulk order")
    owner = sign_in(owner.client, "olive@owners.example", "correct horse battery")
    response = owner.patch(f"/mailboxes/{mailbox_id}", {"quota_gb": 10})
    assert response.json()["quota_gb"] == 10
    assert owner.delete(f"/mailboxes/{mailbox_id}/aliases/sales").json()["aliases"] == []


def test_phones_get_their_own_passwords(owner: Browser, domain: str) -> None:
    response = owner.post("/me/devices", {"label": "Olive's iPhone", "kind": "iphone"})
    assert response.status_code == 201, response.text
    device = response.json()
    assert (
        device["password"] and device["qr_svg"].startswith("<?xml") and device["setup_url"].count("/p/") == 1
    )
    imap = imaplib.IMAP4_SSL("127.0.0.1", PORTS.imaps, ssl_context=TLS)
    assert imap.login(f"olive@{domain}", device["password"])[0] == "OK"
    imap.logout()
    with smtplib.SMTP("127.0.0.1", PORTS.submission, timeout=20) as smtp:
        smtp.starttls(context=TLS)
        smtp.login(f"olive@{domain}", device["password"])
    # The set-up link: the page, then the iPhone profile (no sign-in needed; it expires).
    path = device["setup_url"].removeprefix("https://inbox.example.test")
    page = owner.client.get(path)
    assert page.status_code == 200 and device["password"] in page.text
    profile = owner.client.get(path + "/profile.mobileconfig")
    assert profile.headers["content-type"] == "application/x-apple-aspen-config"
    kinds = {p["PayloadType"]: p for p in plistlib.loads(profile.content)["PayloadContent"]}
    caldav = kinds["com.apple.caldav.account"]
    assert caldav["CalDAVUsername"] == f"olive@{domain}" and caldav["CalDAVPassword"] == device["password"]
    assert caldav["CalDAVPrincipalURL"].endswith(f"/dav/pal/olive%40{domain}/")
    carddav = kinds["com.apple.carddav.account"]
    assert (
        carddav["CardDAVUsername"] == f"olive@{domain}" and carddav["CardDAVPassword"] == device["password"]
    )
    assert "/dav/cal/" in page.text
    # Removing it stops that password.
    assert owner.delete(f"/me/devices/{device['id']}").status_code == 204
    with pytest.raises(imaplib.IMAP4.error):
        imaplib.IMAP4_SSL("127.0.0.1", PORTS.imaps, ssl_context=TLS).login(
            f"olive@{domain}", device["password"]
        )


def test_rules_and_out_of_office(owner: Browser, domain: str) -> None:
    box = my_box(owner)
    prefs = {
        "signature": "<p>Olive, Owner</p>",
        "rules": [{"field": "subject", "contains": "invoice", "action": "move", "folder": "Invoices"}],
        "out_of_office": {"enabled": True, "subject": "Away", "message": "Back Monday.\n.\nThanks"},
    }
    response = owner.put("/me/prefs", prefs)
    assert response.status_code == 200, response.text
    assert response.json()["rules"][0]["folder"] == "Invoices"
    deliver(f"olive@{domain}", "Your invoice 42")
    folders = {f["name"]: f["id"] for f in owner.get(f"/mail/{box}/folders").json()["data"]}
    deadline = time.monotonic() + 15
    while "Invoices" not in folders and time.monotonic() < deadline:
        time.sleep(0.5)
        folders = {f["name"]: f["id"] for f in owner.get(f"/mail/{box}/folders").json()["data"]}
    assert wait_for_message(owner, box, "Your invoice 42", folder=folders["Invoices"])
    assert owner.put("/me/prefs", {**prefs, "rules": [], "out_of_office": {"enabled": False}}).is_success


def test_switching_off_keeps_mail_and_stops_phones(owner: Browser, domain: str) -> None:
    person = add_person(owner, "Dee Dee")
    dee = sign_in(owner.client, f"dee@{domain}", "a long enough password")
    phone = dee.post("/me/devices", {"label": "Dee's phone"}).json()
    owner = sign_in(owner.client, "olive@owners.example", "correct horse battery")
    response = owner.post(f"/mailboxes/{person['mailbox']['id']}/disable")
    assert response.json()["status"] == "disabled" and response.json()["devices"] == 0
    with pytest.raises(imaplib.IMAP4.error):
        imaplib.IMAP4_SSL("127.0.0.1", PORTS.imaps, ssl_context=TLS).login(f"dee@{domain}", phone["password"])
    deliver(f"dee@{domain}", "Still arrives")  # accepted, kept
    assert owner.post(f"/mailboxes/{person['mailbox']['id']}/enable").json()["status"] == "active"


def test_a_leaver_is_forwarded_then_deleted(
    client: TestClient, owner: Browser, domain: str, settings, server: MailServer
) -> None:
    person = add_person(owner, "Lee Ver")
    mine = owner.get("/auth/me").json()["mailbox"]["id"]
    deliver(f"lee@{domain}", "Before leaving")
    lee = sign_in(client, f"lee@{domain}", "a long enough password")
    assert wait_for_message(lee, my_box(lee), "Before leaving")
    owner = sign_in(client, "olive@owners.example", "correct horse battery")
    response = owner.post(f"/users/{person['id']}/remove", {"forward_to": mine})
    assert response.status_code == 204, response.text
    listed = owner.get(f"/mailboxes/{person['mailbox']['id']}").json()
    assert listed["status"] == "forwarding" and listed["forward_to"] == f"olive@{domain}"
    assert listed["delete_after"][:10] == (datetime.now(UTC) + timedelta(days=90)).date().isoformat()
    # They can't sign in, and their new mail reaches the owner.
    assert login(client, f"lee@{domain}", "a long enough password").status_code == 401
    owner = sign_in(client, "olive@owners.example", "correct horse battery")
    deliver(f"lee@{domain}", "After leaving", sender="customer@client-inbox-tests.net")
    assert wait_for_message(owner, my_box(owner), "After leaving")

    # An export, before it goes.
    made = owner.post(f"/mailboxes/{person['mailbox']['id']}/export").json()
    conn = connect(settings.database_path)
    try:
        assert export.run_due(server, conn, settings.exports_dir) == 1
        done = owner.get("/exports").json()["data"][0]
        assert done["id"] == made["id"] and done["status"] == "done", done
        archive = owner.client.get(done["download"].removeprefix("https://inbox.example.test"))
        path = Path(settings.data_dir) / "check.zip"
        path.write_bytes(archive.content)
        with zipfile.ZipFile(path) as z:
            inbox = z.read("Inbox.mbox").decode()
        assert "Subject: Before leaving" in inbox and inbox.startswith("From ")

        # A week before: the owner is reminded in their Inbox. On the day: deleted.
        worker = Worker(settings, server)
        row = mailboxes.get(conn, person["mailbox"]["id"])
        soon = datetime.fromisoformat(row["delete_after"]) - timedelta(days=3)
        assert worker.forwarding(conn, soon) == 1
        assert wait_for_message(
            owner, my_box(owner), f"lee@{domain} will be deleted on {row['delete_after'][:10]}"
        )
        assert (
            worker.forwarding(conn, datetime.fromisoformat(row["delete_after"]) + timedelta(minutes=1)) == 1
        )
        assert conn.execute("SELECT 1 FROM mailboxes WHERE id = ?", (row["id"],)).fetchone() is None
        assert server_admin.get_account(server.admin(), row["server_id"]) is None
    finally:
        conn.close()
    # The address is free again.
    assert owner.get("/users/suggest-address?name=Lee%20Other").json()["local_part"] == "lee"


def test_mailbox_fullness_warnings(owner: Browser, settings, server: MailServer, domain: str) -> None:
    box = my_box(owner)
    mine = owner.get("/auth/me").json()["mailbox"]["id"]
    deliver(f"olive@{domain}", "Bulky", "x" * 20000)
    wait_for_message(owner, box, "Bulky")
    conn = connect(settings.database_path)
    try:
        with transaction(conn):  # a tiny quota, so it's "full"
            conn.execute("UPDATE mailboxes SET quota_gb = 0.00002 WHERE id = ?", (mine,))
        assert Worker(settings, server).fullness(conn) == 1
        assert Worker(settings, server).fullness(conn) == 0  # once per level
    finally:
        conn.close()
    deadline = time.monotonic() + 15
    subjects: list[str] = []
    while time.monotonic() < deadline and not any(s.startswith("Your mailbox is") for s in subjects):
        subjects = [m["subject"] for m in owner.get(f"/mail/{box}/messages").json()["data"]]
        time.sleep(0.5)
    assert any(s.startswith("Your mailbox is") and s.endswith("% full") for s in subjects), subjects
    notice = next(
        m
        for m in owner.get(f"/mail/{box}/messages").json()["data"]
        if m["subject"].startswith("Your mailbox is")
    )
    shown = owner.get(f"/mail/{box}/messages/{notice['id']}").json()
    assert "border-top:4px solid" in (shown.get("html") or ""), shown.keys()  # in the business's look


def test_backup_stops_the_mail_server_briefly(mail_server: MailServer, tmp_path: Path) -> None:
    import tarfile

    from studioapps.inbox import sealed

    settings = mail_server.settings
    path, stopped = backup.make(settings, mail_server)
    assert stopped < 30 and mail_server.process.running()
    # It's encrypted: nothing in it can be read without a key.
    assert path.name.endswith(".tar.gz.age") and oct(path.stat().st_mode)[-3:] == "600"
    with pytest.raises(tarfile.ReadError):
        tarfile.open(path).close()
    # This server opens it with its own backup key; the recovery key opens it anywhere.
    for key in (None, tmp_path / "recovery-key.txt"):
        if key is not None:
            key.write_text(sealed.recovery_text(settings) or "")
        plain = sealed.open_file(settings, path, key)
        with tarfile.open(plain) as archive:
            names = archive.getnames()
        plain.unlink()
        assert (
            "stalwart" in names and any(n.startswith("stalwart/data") for n in names) and "secrets" in names
        )
        assert not any(n.startswith("backup-keys") for n in names)
    other = tmp_path / "other.txt"
    other.write_text("AGE-SECRET-KEY-1WSVXC7ZTF2R0LS2ZRSEZU59LPGMGR66ZYPX5JVR55TL0MSRWUCFSY6LDG2\n")
    with pytest.raises(sealed.SealedError):
        sealed.open_file(settings, path, other)
    assert mail_server.status()["answering"]


def test_the_backups_recovery_key(owner: Browser) -> None:
    shown = owner.get("/settings/backups").json()["recovery"]
    assert shown["waiting"] and shown["public"].startswith("age1")
    got = owner.client.get("/api/v1/settings/recovery-key")
    assert got.status_code == 200 and shown["public"] in got.text and "AGE-SECRET-KEY-" in got.text
    assert owner.post("/settings/recovery-key/kept").json()["recovery"]["waiting"] is False
    assert owner.client.get("/api/v1/settings/recovery-key").status_code == 410
    fresh = owner.post("/settings/recovery-key/new").json()["recovery"]
    assert fresh["waiting"] and fresh["public"] != shown["public"]


# A 1-pixel PNG, as the editor sends a picture pasted or added: in the text, as data:.
PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def test_pictures_in_the_text_go_inline(owner: Browser, relay) -> None:
    box = my_box(owner)
    html = f'<p>Our logo:</p><p><a href="https://acme.example"><img src="data:image/png;base64,{PIXEL}" style="width:120px"></a></p>'
    draft = owner.post(f"/mail/{box}/drafts", {"to": [{"name": None, "email": "a@b-inbox-tests.net"}], "subject": "Logo", "html": html})  # fmt: skip
    assert draft.status_code == 200, draft.text
    # Opened again, the draft's picture comes from Inbox; saved and sent, it's the same picture.
    shown = owner.get(f"/mail/{box}/messages/{draft.json()['id']}").json()
    assert "/p/pictures/" in shown["html"] and "data:" not in shown["html"]
    sent = owner.post(f"/mail/{box}/send", {"to": [{"email": "a@b-inbox-tests.net"}], "subject": "Logo",
                                            "html": shown["html"], "draft_id": draft.json()["id"]})  # fmt: skip
    assert sent.status_code == 200, sent.text
    data = relay.wait_for("Logo")["data"]
    assert "multipart/related" in data and "Content-ID: <" in data
    assert 'src="cid:' in data.replace("=\r\n", "").replace("3D", "") and "data:image" not in data
    assert "https://acme.example" in data.replace("=\r\n", "")

    big = "A" * (11 * 1024 * 1024 // 3 * 4)
    refused = owner.post(
        f"/mail/{box}/drafts", {"subject": "Big", "html": f'<img src="data:image/png;base64,{big}">'}
    )
    assert refused.status_code == 413 and "10 MB" in refused.text


def test_signature_keeps_pictures_and_links_and_nothing_else(owner: Browser) -> None:
    signature = (
        f'<p><a href="https://acme.example"><img src="data:image/png;base64,{PIXEL}" style="width:120px"></a></p>'
        '<p>Olive · <a href="https://acme.example">acme.example</a></p><script>alert(1)</script>'
        '<p onclick="alert(1)"><a href="javascript:alert(1)">x</a></p>'
    )
    prefs = {"signature": signature, "rules": [], "out_of_office": {"enabled": False}}
    assert owner.put("/me/prefs", prefs).is_success
    saved = owner.get("/me/prefs").json()["signature"]
    assert f"data:image/png;base64,{PIXEL}" in saved and 'href="https://acme.example"' in saved
    assert "<script" not in saved and "onclick" not in saved and "javascript:" not in saved


def test_a_signature_for_each_address(owner: Browser, domain: str) -> None:
    box = owner.get("/mail").json()["data"][0]
    me = box["address"]
    usual = {"signature": "<p>Olive</p>", "rules": [], "out_of_office": {"enabled": False}}
    assert owner.put("/me/prefs", usual).json()["signatures"] == {}
    own = owner.put("/me/signatures", {"address": me.upper(), "signature": "<p>Sales<script>x</script></p>"})
    assert own.status_code == 200, own.text
    assert own.json()["signatures"] == {me: "<p>Sales</p>"} and own.json()["signature"] == "<p>Olive</p>"
    # Saving the usual one leaves it alone; empty is "none here"; null goes back to the usual one.
    assert owner.put("/me/prefs", usual).json()["signatures"] == {me: "<p>Sales</p>"}
    assert owner.put("/me/signatures", {"address": me, "signature": ""}).json()["signatures"] == {me: ""}
    assert owner.put("/me/signatures", {"address": me, "signature": None}).json()["signatures"] == {}
    other = owner.put("/me/signatures", {"address": f"someone@{domain}", "signature": "x"})
    assert other.status_code == 422


def test_full_headers(owner: Browser) -> None:
    box = owner.get("/mail").json()["data"][0]
    deliver(box["address"], "Look at my headers")
    found = wait_for_message(owner, box["id"], "Look at my headers")
    shown = owner.get(f"/mail/{box['id']}/messages/{found['id']}/headers").json()["headers"]
    assert "Subject: Look at my headers" in shown and "Received: from" in shown and "\r" not in shown
    assert shown.index("Received:") < shown.index("Subject:")
    assert "Hello" not in shown  # only the headers
