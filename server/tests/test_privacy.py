"""Only I can read my mail (privacy.py): new mail, sent copies, drafts and the mail already there
are stored encrypted with the person's own key; only their private key opens them."""

from __future__ import annotations

import email
import time
import warnings

import pytest
from pysequoia import Tsk, decrypt

from .conftest import Browser, deliver, folder_id, my_box, sign_in, wait_for_message
from .test_lifecycle import add_person

pytestmark = pytest.mark.stalwart
PW = "a long enough password"


def _keys(address: str) -> tuple[Tsk, str, str]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tsk = Tsk.generate(f"Me <{address}>")
    return tsk, str(tsk.extract_certificate()), str(tsk)


def _open(b: Browser, message: dict, tsk: Tsk) -> email.message.Message:
    """What the browser does: fetch the encrypted part, decrypt it with the private key."""
    armored = b.client.get(message["encrypted"]["url"]).content
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        plain = decrypt(decryptor=tsk.decryptor(), bytes=armored)
    return email.message_from_bytes(plain.bytes)


def test_only_i_can_read_my_mail(owner: Browser, relay, domain: str) -> None:
    add_person(owner, "Sam Smith")
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    box = my_box(sam)
    address = f"sam@{domain}"
    deliver(address, "Before it was on", body="old news")
    wait_for_message(sam, box, "Before it was on")
    assert sam.get("/me/privacy").json() == {"on": False, "has_key": False}
    tsk, public, private = _keys(address)
    # Keys are checked: a private key isn't a public one, and the pair must match.
    other_private = _keys(address)[2]
    assert sam.post("/me/privacy", {"public_key": private, "locked_private_key": private}).status_code == 422
    assert (
        sam.post("/me/privacy", {"public_key": public, "locked_private_key": other_private}).status_code
        == 422
    )
    r = sam.post("/me/privacy", {"public_key": public, "locked_private_key": private})
    assert r.status_code == 200, r.text
    assert r.json()["on"] is True and r.json()["existing"]["state"] == "not-started"
    assert sam.client.get("/api/v1/me/privacy/key").text.strip() == private.strip()

    # New mail is stored encrypted by the mail server: only the key opens it.
    deliver(address, "After it was on", body="the secret word is pomegranate")
    found = wait_for_message(sam, box, "After it was on")
    assert found["preview"] == ""
    shown = sam.get(f"/mail/{box}/messages/{found['id']}").json()
    assert shown["encrypted"]["url"] and shown["html"] == "" and shown["subject"] == "After it was on"
    assert b"pomegranate" not in sam.client.get(shown["encrypted"]["url"]).content
    inner = _open(sam, shown, tsk)
    assert "pomegranate" in inner.get_payload()

    # What Inbox stores itself is encrypted too: a draft, and the copy of what's sent.
    draft = sam.post(f"/mail/{box}/drafts", {"to": [{"email": "a@b-inbox-tests.net"}], "subject": "Plans",
                                              "html": "<p>the plan is apples</p>"}).json()["id"]  # fmt: skip
    opened = sam.get(f"/mail/{box}/messages/{draft}?keep_unread=1").json()
    assert opened["encrypted"] and "apples" in _open(sam, opened, tsk).as_string()
    sent = sam.post(f"/mail/{box}/send", {"to": [{"email": "a@b-inbox-tests.net"}], "subject": "Out it goes",
                                           "html": "<p>bananas for everyone</p>"})  # fmt: skip
    assert sent.status_code == 200, sent.text
    assert "bananas" in relay.wait_for("Out it goes")["data"]  # what goes out is readable to them
    copy = sam.get(f"/mail/{box}/messages/{sent.json()['id']}?keep_unread=1").json()
    assert copy["encrypted"] and folder_id(sam, box, "sent") in copy["folders"]
    assert "bananas" in _open(sam, copy, tsk).as_string()

    # The mail already there, when asked.
    old = next(
        m for m in sam.get(f"/mail/{box}/messages").json()["data"] if m["subject"] == "Before it was on"
    )
    assert sam.get(f"/mail/{box}/messages/{old['id']}").json().get("encrypted") is None
    started = sam.post("/me/privacy/existing").json()["existing"]
    assert started["state"] == "running" and started["total"] >= 1
    from studioapps.inbox.worker import Worker

    app = owner.client.app
    worker = Worker(app.state.settings, app.state.mail)
    deadline = time.monotonic() + 30
    while sam.get("/me/privacy").json()["existing"]["state"] != "done" and time.monotonic() < deadline:
        worker.tick(force=True)
    status = sam.get("/me/privacy").json()["existing"]
    assert status["state"] == "done" and status["done"] >= 1
    again = next(
        m for m in sam.get(f"/mail/{box}/messages").json()["data"] if m["subject"] == "Before it was on"
    )
    shown = sam.get(f"/mail/{box}/messages/{again['id']}").json()
    assert shown["encrypted"] and "old news" in _open(sam, shown, tsk).get_payload()

    # Turned off: new mail is readable again; what's encrypted stays so, and the key is kept.
    assert sam.delete("/me/privacy").json()["on"] is False
    deliver(address, "After it was off", body="plain again")
    off = wait_for_message(sam, box, "After it was off")
    assert "plain again" in sam.get(f"/mail/{box}/messages/{off['id']}").json()["html"]
    assert sam.client.get("/api/v1/me/privacy/key").status_code == 200
    # Back on, only with the same key.
    assert (
        sam.post(
            "/me/privacy", {"public_key": _keys(address)[1], "locked_private_key": other_private}
        ).status_code
        == 422
    )
    assert sam.post("/me/privacy", {"public_key": public, "locked_private_key": private}).json()["on"] is True
    # A new passphrase is the same key locked again; another key isn't.
    assert sam.put("/me/privacy/key", {"locked_private_key": private}).status_code == 200
    assert sam.put("/me/privacy/key", {"locked_private_key": other_private}).status_code == 422
