"""Owner > Email designs (email_design.py, api/email_designs.py): each email's wording, changed,
previewed, tested and put back; who the emails are from; and the emails sent from them."""

from __future__ import annotations

import email
import time
from email import policy
from typing import Any

from fastapi.testclient import TestClient

from studioapps.inbox import email_design

from .conftest import Browser, Sink, sign_in


def _text(message: dict[str, Any]) -> str:
    parsed = email.message_from_string(message["data"], policy=policy.default)
    part = parsed.get_body(preferencelist=("plain",))
    assert part is not None
    return str(part.get_content())


def test_the_list(owner: Browser) -> None:
    found = owner.get("/email/templates").json()["data"]
    assert [t["key"] for t in found] == list(email_design.TEMPLATES)
    invite = next(t for t in found if t["key"] == "invite")
    assert invite["required"] == ["link"] and not invite["customised"]


def test_change_preview_and_reset(owner: Browser, relay: Sink) -> None:
    draft = {
        "subject": "Welcome aboard, {name}",
        "body": "Hi {name},\n\nYour address is **{address}**.\n\n[[Start here|{link}]]",
    }
    shown = owner.post("/email/templates/invite/preview", draft)
    assert shown.status_code == 200, shown.text
    p = shown.json()
    assert p["subject"] == "Welcome aboard, Ruby Walsh"
    assert "<strong>ruby@example.com</strong>" in p["html"] and "Start here" in p["html"]
    assert "Start here: https://" in p["text"] and p["html_dark"] != p["html"]

    # Every email it's for still needs its link, and only its own placeholders.
    bad = owner.post("/email/templates/invite/preview", {"subject": "Hi {colour}", "body": "No link"})
    assert bad.status_code == 422 and "{colour}" in bad.json()["detail"] and "{link}" in bad.json()["detail"]
    assert (
        owner.put("/email/templates/invite", {"subject": "x", "body": "<b>no</b> {link}"}).status_code == 422
    )
    assert owner.put("/email/templates/nothing", draft).status_code == 404

    saved = owner.put("/email/templates/invite", draft)
    assert saved.status_code == 200 and saved.json()["customised"]

    # The next invitation goes out in those words.
    made = owner.post(
        "/users", {"name": "Tia Moana", "address": "tia", "invite": "tia@outside-inbox-tests.net"}
    )
    assert made.status_code == 201, made.text
    sent = relay.wait_for("Welcome aboard, Tia Moana")
    words = _text(sent)
    assert "Your address is tia@" in words and "Start here: http" in words

    back = owner.delete("/email/templates/invite")
    assert back.status_code == 200 and not back.json()["customised"]
    assert back.json()["subject"] == email_design.TEMPLATES["invite"].subject


def test_values_are_only_words() -> None:
    b = email_design.Brand("Acme", "#c8f31d", "", ("Acme Pty Ltd",), "https://acme.example")
    out = email_design.render_parts(
        "Hi {name}",
        "Hello {name}\n\n[[Go|{link}]]",
        {"name": "<b>[[x|https://evil]]</b>", "link": "javascript:x"},
        b,
    )
    assert "<b>" not in out.html and 'https://evil"' not in out.html
    assert 'href="javascript' not in out.html  # an unsafe link is no button


def test_who_it_is_from(owner: Browser, relay: Sink) -> None:
    look = owner.get("/email/look").json()
    assert look["sender_name"] == "" and not look["from_hub"]
    assert owner.put("/email/look", {"sender_name": "Acme Mail", "reply_to": "nope"}).status_code == 422
    saved = owner.put("/email/look", {"sender_name": "Acme Mail", "reply_to": "help@acme.example"})
    assert saved.status_code == 200 and saved.json()["reply_to"] == "help@acme.example"
    owner.post("/users", {"name": "Sol Reyes", "address": "sol", "invite": "sol@outside-inbox-tests.net"})
    sent = relay.wait_for("Your new email address at Acme Mail")
    assert "From: Acme Mail <postmaster@" in sent["data"] and "Reply-To: help@acme.example" in sent["data"]


def test_a_test_goes_to_your_own_inbox(owner: Browser) -> None:
    draft = email_design.TEMPLATES["mailbox_full"]
    done = owner.post("/email/templates/mailbox_full/test", {"subject": draft.subject, "body": draft.body})
    assert done.status_code == 200, done.text
    assert "@" in done.json()["to"]


def test_sending_test(owner: Browser, relay: Sink) -> None:
    sent = owner.post("/settings/sending/test", {"to": "check@outside-inbox-tests.net"})
    assert sent.status_code == 200, sent.text
    assert "check@outside-inbox-tests.net" in relay.wait_for("A test from Inbox")["to"]


def test_only_owners(client: TestClient, owner: Browser, domain: str) -> None:
    owner.post("/users", {"name": "Sam", "address": "sam", "password": "a long enough password"})
    sam = sign_in(client, f"sam@{domain}", "a long enough password")
    assert sam.get("/email/templates").status_code == 403


def test_the_logo_travels_in_the_email(client: TestClient, owner: Browser, relay: Sink) -> None:
    """Mail apps hold back pictures fetched from elsewhere; the logo is in the email itself."""
    from .test_signin import PNG

    uploaded = client.post(
        "/api/v1/settings/branding/logo",
        files={"file": ("logo.png", PNG, "image/png")},
        headers={"X-CSRF-Token": owner.csrf},
    )
    assert uploaded.status_code == 200, uploaded.text
    owner.post("/users", {"name": "Kai Lee", "address": "kai", "invite": "kai@outside-inbox-tests.net"})
    for _ in range(100):
        sent = next((m for m in reversed(relay.messages) if "kai@outside-inbox-tests.net" in m["to"]), None)
        if sent:
            break
        time.sleep(0.2)
    assert sent, "The invitation never went"
    parsed = email.message_from_string(sent["data"], policy=policy.default)
    page = parsed.get_body(preferencelist=("html",))
    assert page is not None
    assert 'src="cid:logo.' in str(page.get_content())
    pictures = [p for p in parsed.walk() if p.get_content_type() == "image/png"]
    assert pictures and pictures[0]["Content-ID"].startswith("<logo.")
    assert pictures[0].get_payload(decode=True) == PNG


def test_only_a_dark_logo_sits_on_a_dark_band() -> None:
    b = email_design.Brand(
        "Acme", "#1f3a5f", "", (), "https://acme.example", logo_dark="https://x/p/logo/d.png"
    )
    out = email_design.render_parts("Hi", "Hello", {}, b)
    assert 'src="https://x/p/logo/d.png"' in out.html and "background:#1f2330" in out.html
