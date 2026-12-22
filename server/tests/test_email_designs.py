"""Owner > Email designs (email_design.py, api/email_designs.py): each email's wording, changed,
previewed, tested and put back; who the emails are from; and the emails sent from them."""

from __future__ import annotations

import dataclasses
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
    assert look["logos"] == {"light": None, "dark": None}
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
    assert owner.get("/email/look").json()["logos"]["light"] is True


def test_only_a_dark_logo_sits_on_a_dark_band() -> None:
    b = email_design.Brand(
        "Acme", "#1f3a5f", "", (), "https://acme.example", logo_dark="https://x/p/logo/d.png"
    )
    out = email_design.render_parts("Hi", "Hello", {}, b)
    assert 'src="https://x/p/logo/d.png"' in out.html and "background:#1f2330" in out.html


def test_light_and_dark_in_one_email_each_with_its_logo() -> None:
    b = email_design.Brand(
        "Acme", "#c8f31d", "cid:light@inbox", (), "https://acme.example", logo_dark="cid:dark@inbox"
    )
    out = email_design.render_parts("Hi", "Hello", {}, b, both=True)
    assert "prefers-color-scheme: dark" in out.html and 'content="light dark"' in out.html
    assert "border-color:#c8f31d " in out.html  # the accent line along the top stays in dark
    light = out.html.index('class="sa-light"')
    dark = out.html.index('class="sa-dark"')
    assert out.html.index('src="cid:light@inbox"') > light and out.html.index('src="cid:dark@inbox"') > dark
    # Only a logo for light backgrounds: in dark, it sits on a light band.
    only = email_design.render_parts(
        "Hi", "Hello", {}, email_design.Brand("A", "#123456", "cid:l@x", (), "u"), both=True
    )
    dark_part = only.html[only.html.index('class="sa-dark"') :]
    assert 'src="cid:l@x"' in dark_part and "background:#ffffff" in dark_part


def test_studiohubs_logo_is_fetched_once_and_carried(settings: Any, monkeypatch: Any) -> None:
    from studioapps.inbox import branding
    from studioapps.inbox.db import connect, migrate

    from .test_signin import PNG

    hub = dataclasses.replace(settings, hub=True, hub_url="http://hub.internal:8090")
    asked: list[str] = []

    def fetch(s: Any, url: str) -> bytes:
        asked.append(url)
        return PNG

    monkeypatch.setattr(email_design, "_fetch_hub_logo", fetch)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        url = "https://acme.studio.example/_hub/brand/acme/logo_light-0123456789ab.png"
        picture = email_design._logo_picture(conn, hub, url)
        again = email_design._logo_picture(conn, hub, url)
        assert picture and again and picture.data == PNG and picture.mime == "image/png"
        assert len(asked) == 1 and branding.logo_file(conn, "hub-logo_light-0123456789ab.png")
        assert "_" not in picture.cid
    finally:
        conn.close()


def test_an_svg_logo_is_drawn_as_a_png(settings: Any, monkeypatch: Any) -> None:
    from studioapps.inbox.db import connect, migrate

    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="50"><rect width="200" height="50" fill="#c8f31d"/></svg>'
    hub = dataclasses.replace(settings, hub=True, hub_url="http://hub.internal:8090")
    monkeypatch.setattr(email_design, "_fetch_hub_logo", lambda s, url: svg)
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    migrate(settings)
    conn = connect(settings.database_path)
    try:
        picture = email_design._logo_picture(
            conn, hub, "https://a.example/_hub/brand/acme/logo_dark-0123456789ab.svg"
        )
        assert picture and picture.mime == "image/png" and picture.data.startswith(b"\x89PNG")
    finally:
        conn.close()


def test_pictures_in_a_message_show_in_the_readers_frame(client: TestClient, owner: Browser) -> None:
    """The reader's sandboxed frame sends no sign-in cookie: pictures inside a message come by
    a signed link, which shows only pictures and only as signed."""
    import re

    from .conftest import my_box, wait_for_message
    from .test_signin import PNG

    client.post(
        "/api/v1/settings/branding/logo",
        files={"file": ("logo.png", PNG, "image/png")},
        headers={"X-CSRF-Token": owner.csrf},
    )
    draft = email_design.TEMPLATES["mailbox_full"]
    assert (
        owner.post(
            "/email/templates/mailbox_full/test", {"subject": draft.subject, "body": draft.body}
        ).status_code
        == 200
    )
    box = my_box(owner)
    item = wait_for_message(owner, box, "Your mailbox is 85% full")
    read = owner.get(f"/mail/{box}/messages/{item['id']}").json()
    links = re.findall(r'src="([^"]+/p/pictures/[^"]+)"', read["html"])
    assert links, read["html"][:500]
    path = links[0].split("://", 1)[1].split("/", 1)[1].replace("&amp;", "&")
    client.cookies.clear()
    shown = client.get("/" + path)
    assert shown.status_code == 200 and shown.headers["content-type"] == "image/png" and shown.content == PNG
    assert not [a for a in read["attachments"] if not a["inline"]]  # the logo isn't an attachment
    tampered = re.sub(r"/([0-9a-f]{32})\?", "/" + "0" * 32 + "?", path)
    assert client.get("/" + tampered).status_code == 404


def test_always_dark(client: TestClient, owner: Browser, relay: Sink) -> None:
    """Owner > Email designs > Always send in dark: only the dark version goes, with its logo."""
    from .test_signin import PNG

    for query in ("", "?kind=dark"):
        assert (
            client.post(
                f"/api/v1/settings/branding/logo{query}",
                files={"file": ("logo.png", PNG, "image/png")},
                headers={"X-CSRF-Token": owner.csrf},
            ).status_code
            == 200
        )
    assert owner.get("/email/look").json()["always_dark"] is False
    saved = owner.put("/email/look", {"sender_name": "", "reply_to": "", "always_dark": True})
    assert saved.status_code == 200 and saved.json()["always_dark"] is True
    assert owner.get("/settings").json()["branding"]["emails_dark"] is True
    draft = email_design.TEMPLATES["invite"]
    shown = owner.post("/email/templates/invite/preview", {"subject": draft.subject, "body": draft.body})
    assert shown.json()["always_dark"] is True

    owner.post("/users", {"name": "Dee Park", "address": "dee", "invite": "dee@outside-inbox-tests.net"})
    owner.post("/settings/sending/test", {"to": "darktest@outside-inbox-tests.net"})
    for to in ("dee@outside-inbox-tests.net", "darktest@outside-inbox-tests.net"):
        for _ in range(100):
            sent = next((m for m in reversed(relay.messages) if to in m["to"]), None)
            if sent:
                break
            time.sleep(0.2)
        assert sent, f"Nothing went to {to}"
        parsed = email.message_from_string(sent["data"], policy=policy.default)
        page = parsed.get_body(preferencelist=("html",))
        assert page is not None
        html = str(page.get_content())
        assert 'content="dark"' in html and "prefers-color-scheme" not in html
        assert email_design.PALETTES["dark"]["card"] in html and "#ffffff" not in html.split("<body")[1][:900]
        pictures = [p for p in parsed.walk() if p.get_content_type() == "image/png"]
        assert len(pictures) == 1 and pictures[0]["Content-ID"].startswith("<logo.logo-dark")


def test_logos_older_emails_link_to(client: TestClient, owner: Browser) -> None:
    """Inbox's emails before 0.40 linked to the logo: shown without asking, and when the logo has
    been changed since, the one now."""
    from .conftest import deliver, my_box, wait_for_message
    from .test_signin import PNG

    client.post(
        "/api/v1/settings/branding/logo",
        files={"file": ("logo.png", PNG, "image/png")},
        headers={"X-CSRF-Token": owner.csrf},
    )
    now = owner.get("/email/look").json()["logo"]
    me = owner.get("/mail").json()["data"][0]["address"]
    old = "https://inbox.example.test/p/logo/logo-000000000000.png"
    deliver(me, "Old notice", html=f'<p><img src="{old}" alt="Acme"></p>')
    box = my_box(owner)
    read = owner.get(f"/mail/{box}/messages/{wait_for_message(owner, box, 'Old notice')['id']}").json()
    assert f'src="{now}"' in read["html"] and read["remote_held"] is False
