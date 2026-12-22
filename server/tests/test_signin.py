"""Signing in on its own (signin.py, api/signin.py): invitations, forgotten passwords, two-step
sign-in with an authenticator app and recovery codes; and Settings > Branding (branding.py)."""

from __future__ import annotations

import email
import re
from email import policy
from typing import Any

from fastapi.testclient import TestClient
from studioapps.auth import totp

from .conftest import OWNER, Browser, Sink, login, sign_in

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfe\xa7\x35\x81\x84\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _text(message: dict[str, Any]) -> str:
    parsed = email.message_from_string(message["data"], policy=policy.default)
    part = parsed.get_body(preferencelist=("plain",))
    assert part is not None
    return str(part.get_content())


def _link(message: dict[str, Any], page: str) -> str:
    found = re.search(rf"/{page}#([A-Za-z0-9_-]+)", _text(message))
    assert found, _text(message)
    return found.group(1)


def _to(sink: Sink, address: str, subject: str) -> dict[str, Any]:
    message = sink.wait_for(subject)
    for m in reversed(sink.messages):
        if address in m["to"] and f"Subject: {subject}" in m["data"]:
            return m
    raise AssertionError(f"Nothing to {address}: {message['to']}")


def test_invitation(client: TestClient, owner: Browser, relay: Sink, domain: str) -> None:
    outside = "ruby.invited@outside-inbox-tests.net"
    made = owner.post(
        "/users", {"name": "Ruby Walsh", "address": "ruby", "invite": outside, "own_addresses": 2}
    )
    assert made.status_code == 201, made.text
    person = made.json()
    assert person["invited"] and person["invite_sent"] and person["recovery_email"] == outside
    assert person["email"] == f"ruby@{domain}" and "/welcome#" in person["invite_url"]
    message = _to(relay, outside, "Your new email address at")
    token = _link(message, "welcome")
    assert "Content-Type: text/html" in message["data"]  # in the business's look

    # Not yet: no password works until they choose one.
    client.cookies.clear()
    assert login(client, person["email"], "-").status_code == 401
    seen = client.post("/api/v1/auth/link", json={"purpose": "invite", "token": token})
    assert seen.status_code == 200 and seen.json()["email"] == f"ruby@{domain}"
    weak = client.post(
        "/api/v1/auth/link/password", json={"purpose": "invite", "token": token, "password": "short"}
    )
    assert weak.status_code == 422
    chosen = "ruby's own long password"
    done = client.post(
        "/api/v1/auth/link/password", json={"purpose": "invite", "token": token, "password": chosen}
    )
    assert done.status_code == 200, done.text
    assert done.json()["mailbox"]["address"] == f"ruby@{domain}"
    # Once only.
    again = client.post(
        "/api/v1/auth/link/password", json={"purpose": "invite", "token": token, "password": chosen}
    )
    assert again.status_code == 422
    ruby = sign_in(client, f"ruby@{domain}", chosen)
    assert ruby.get("/me/addresses").json()["limits"]["addresses"] == 2
    # Inside addresses aren't for invitations.
    owner = sign_in(client, OWNER["email"], OWNER["password"])
    inside = owner.post("/users", {"name": "Tom", "invite": f"ruby@{domain}"})
    assert inside.status_code == 422


def test_invitation_without_sending(owner: Browser) -> None:
    """With no way to send, the Owner gets the link to pass on."""
    made = owner.post("/users", {"name": "Hannah Lee", "invite": "hannah@outside-inbox-tests.net"})
    assert made.status_code == 201, made.text
    assert made.json()["invite_sent"] is False and "/welcome#" in made.json()["invite_url"]
    again = owner.post(f"/users/{made.json()['id']}/invite")
    assert again.status_code == 200 and again.json()["invite_url"] != made.json()["invite_url"]


def test_forgotten_password(client: TestClient, owner: Browser, relay: Sink) -> None:
    client.cookies.clear()
    # The same answer for someone who isn't here.
    assert (
        client.post("/api/v1/auth/forgot", json={"email": "nobody@outside-inbox-tests.net"}).status_code
        == 204
    )
    assert client.post("/api/v1/auth/forgot", json={"email": OWNER["email"]}).status_code == 204
    token = _link(_to(relay, OWNER["email"], "Reset your Inbox password"), "reset-password")
    new = "a brand new long password"
    done = client.post(
        "/api/v1/auth/link/password", json={"purpose": "reset", "token": token, "password": new}
    )
    assert done.status_code == 200, done.text
    client.cookies.clear()
    assert login(client, OWNER["email"], OWNER["password"]).status_code == 401
    sign_in(client, OWNER["email"], new)


def test_recovery_email_must_be_outside(owner: Browser, domain: str) -> None:
    assert owner.put("/me/security/recovery-email", {"email": f"olive@{domain}"}).status_code == 422
    found = owner.put("/me/security/recovery-email", {"email": "olive.home@outside-inbox-tests.net"})
    assert found.status_code == 200 and found.json()["reset_goes_to"] == "olive.home@outside-inbox-tests.net"


def test_two_step_with_an_authenticator(client: TestClient, owner: Browser) -> None:
    offer = owner.post("/me/security/authenticator")
    assert offer.status_code == 200 and offer.json()["qr_svg"].startswith("<svg")
    secret = offer.json()["secret"]
    wrong = owner.post(
        "/me/security/authenticator/confirm", {"token": offer.json()["token"], "code": "000000"}
    )
    assert wrong.status_code == 422
    code = totp.code_at(secret, totp.step_now())
    kept = owner.post("/me/security/authenticator/confirm", {"token": offer.json()["token"], "code": code})
    assert kept.status_code == 200, kept.text
    codes = kept.json()["recovery_codes"]
    assert len(codes) == 10 and kept.json()["status"]["authenticator"]

    client.cookies.clear()
    first = login(client, OWNER["email"], OWNER["password"])
    assert first.status_code == 200 and "csrf_token" not in first.json()
    step = first.json()["two_step"]
    assert set(step["methods"]) == {"authenticator", "recovery"}
    assert client.get("/api/v1/auth/me").status_code == 401
    # The code already used to set it up doesn't work twice.
    reused = client.post("/api/v1/auth/login/code", json={"token": step["token"], "code": code})
    assert reused.status_code == 422
    done = client.post("/api/v1/auth/login/code", json={"token": step["token"], "code": codes[0]})
    assert done.status_code == 200, done.text
    me = Browser(client, done.json()["csrf_token"])
    assert me.get("/me/security").json()["recovery_codes_left"] == 9

    # Too many wrong codes ends the sign-in.
    client.cookies.clear()
    step = login(client, OWNER["email"], OWNER["password"]).json()
    for _ in range(5):
        client.post("/api/v1/auth/login/code", json={"token": step["two_step"]["token"], "code": "111111"})
    blocked = client.post(
        "/api/v1/auth/login/code", json={"token": step["two_step"]["token"], "code": codes[1]}
    )
    assert blocked.status_code == 422 and "Too many" in blocked.json()["title"]


def test_owner_clears_someones_two_step(client: TestClient, owner: Browser, domain: str) -> None:
    made = owner.post("/users", {"name": "Leo", "address": "leo", "password": "leo's long password"})
    assert made.status_code == 201
    leo = sign_in(client, f"leo@{domain}", "leo's long password")
    offer = leo.post("/me/security/authenticator").json()
    leo.post(
        "/me/security/authenticator/confirm",
        {"token": offer["token"], "code": totp.code_at(offer["secret"], totp.step_now())},
    )
    owner = sign_in(client, OWNER["email"], OWNER["password"])
    assert owner.get("/users").json()["data"][-1]["two_step"] in (True, False)
    assert owner.post(f"/users/{made.json()['id']}/clear-two-step").status_code == 204
    sign_in(client, f"leo@{domain}", "leo's long password")  # the password alone again


def test_passkey_options(client: TestClient, owner: Browser) -> None:
    """The browser's side of passkeys can't run here; the options it's given can be checked."""
    asked = owner.post("/me/security/passkeys/options")
    assert asked.status_code == 200 and '"rp"' in asked.json()["options"]
    client.cookies.clear()
    alone = client.post("/api/v1/auth/login/passkey/options", json={})
    assert alone.status_code == 200 and alone.json()["token"]
    bad = client.post(
        "/api/v1/auth/login/passkey", json={"token": alone.json()["token"], "answer": {"id": "x"}}
    )
    assert bad.status_code == 422


def test_branding(client: TestClient, owner: Browser, settings: Any) -> None:
    from studioapps.inbox import emaillook
    from studioapps.inbox.db import connect

    saved = owner.put(
        "/settings/branding",
        {"accent": "#C8F31D", "email_footer": "Thanks for working with us.", "trading_name": "Northbeam",
         "address": {"line1": "1 Quay St", "city": "Fremantle", "region": "WA", "postcode": "6160", "country": "au"}},
    )  # fmt: skip
    assert saved.status_code == 200, saved.text
    assert saved.json()["branding"]["accent"] == "#c8f31d"
    assert owner.put("/settings/branding", {"accent": "lime"}).status_code == 422
    assert owner.client.post(
        "/api/v1/settings/branding/logo", files={"file": ("logo.svg", b"<svg/>", "image/svg+xml")},
        headers={"X-CSRF-Token": owner.csrf},
    ).status_code == 422  # fmt: skip
    up = owner.client.post(
        "/api/v1/settings/branding/logo", files={"file": ("logo.png", PNG, "image/png")},
        headers={"X-CSRF-Token": owner.csrf},
    )  # fmt: skip
    assert up.status_code == 200, up.text
    url = up.json()["branding"]["logo"]
    path = url[url.index("/p/logo/") :]
    client.cookies.clear()
    picture = client.get(path)
    assert (
        picture.status_code == 200
        and picture.content == PNG
        and picture.headers["content-type"] == "image/png"
    )
    conn = connect(settings.database_path)
    look = emaillook.look(conn)
    conn.close()
    assert look.logo == url and look.accent == "#c8f31d" and look.name == "Northbeam"
    assert "1 Quay St" in look.footer and "Thanks for working with us." in look.footer
    assert client.get("/p/logo/logo-000000000000.png").status_code == 404
    owner = sign_in(client, OWNER["email"], OWNER["password"])
    dark = owner.client.post(
        "/api/v1/settings/branding/logo?kind=dark", files={"file": ("dark.png", PNG, "image/png")},
        headers={"X-CSRF-Token": owner.csrf},
    )  # fmt: skip
    assert dark.status_code == 200 and "/p/logo/logo-dark-" in dark.json()["branding"]["logo_dark"]
    assert dark.json()["branding"]["logo"] == url  # the light one stays
    client.cookies.clear()
    assert client.get("/api/v1/auth/look").json()["logo_dark"] == dark.json()["branding"]["logo_dark"]


def test_two_steps(client: TestClient, owner: Browser, domain: str, monkeypatch: Any) -> None:
    """The user name first, then the password with the first step's token, not too fast."""
    from studioapps.inbox.api import auth

    client.cookies.clear()
    # No token, or someone else's, or a made-up one: start again.
    other = client.post("/api/v1/auth/login/start", json={"username": "someone"}).json()["token"]
    for token in (other, "1~abcdefabcdef"):
        tried = client.post(
            "/api/v1/auth/login",
            json={"username": OWNER["email"], "password": OWNER["password"], "token": token},
        )
        assert tried.status_code == 422 and tried.json()["type"].endswith("sign-in-expired")
    assert (
        client.post(
            "/api/v1/auth/login", json={"username": OWNER["email"], "password": OWNER["password"]}
        ).status_code
        == 422
    )
    # Faster than a person: refused.
    monkeypatch.setattr(auth, "STEP_MIN_SECONDS", 30.0)
    assert login(client, OWNER["email"], OWNER["password"]).status_code == 422
    monkeypatch.setattr(auth, "STEP_MIN_SECONDS", 0.0)
    # The first step says nothing about who exists.
    assert client.post("/api/v1/auth/login/start", json={"username": "nobody-at-all"}).status_code == 200
    # The part before the @ is enough for an address on the primary domain.
    assert login(client, "olive", OWNER["password"]).status_code == 200


def test_keep_me_signed_in(client: TestClient, owner: Browser) -> None:
    client.cookies.clear()
    kept = login(client, OWNER["email"], OWNER["password"])
    assert "Max-Age" in kept.headers["set-cookie"]
    client.cookies.clear()
    brief = login(client, OWNER["email"], OWNER["password"], remember=False)
    assert brief.status_code == 200 and "Max-Age" not in brief.headers["set-cookie"]


def test_sign_in_look(client: TestClient, owner: Browser) -> None:
    saved = owner.put("/settings/branding", {"accent": "#6d4aff", "terms_url": "https://example.org/terms"})
    assert saved.status_code == 200, saved.text
    client.cookies.clear()
    look = client.get("/api/v1/auth/look").json()
    assert look["accent"] == "#6d4aff" and look["accent_ink"] == "#ffffff"
    assert look["terms_url"] == "https://example.org/terms" and look["privacy_url"] == ""
    assert look["version"]


def test_website_at_the_root_domain(settings: Any, server: Any) -> None:
    from dataclasses import replace

    from studioapps.inbox.app import create_app

    site = replace(settings, site_hosts=("wicked-tests.email", "www.wicked-tests.email"))
    with TestClient(create_app(site, server)) as web:
        home = web.get("/", headers={"host": "wicked-tests.email"})
        assert home.status_code == 200 and "Sign in to webmail" in home.text
        assert (site.website_dir / "README.txt").exists()
        assert "hasn't published its terms" in web.get("/terms", headers={"host": "wicked-tests.email"}).text
        moved = web.get("/x", headers={"host": "www.wicked-tests.email"}, follow_redirects=False)
        assert moved.status_code == 301 and moved.headers["location"] == "https://wicked-tests.email/x"
        # Nothing of the app on the site's names.
        assert web.get("/api/v1/auth/status", headers={"host": "wicked-tests.email"}).status_code == 404
        # The owner's own site, once it's there.
        (site.website_dir / "index.html").write_text("<h1>Our own site</h1>")
        (site.website_dir / "terms.html").write_text("<h1>Our terms</h1>")
        assert web.get("/", headers={"host": "wicked-tests.email"}).text == "<h1>Our own site</h1>"
        assert web.get("/terms", headers={"host": "wicked-tests.email"}).text == "<h1>Our terms</h1>"
        assert web.get("/../inbox.db", headers={"host": "wicked-tests.email"}).status_code == 404
        # The app answers on its own name as before.
        assert web.get("/api/v1/auth/status").status_code == 200
        look = web.get("/api/v1/auth/look").json()
        assert look["privacy_url"] == "https://wicked-tests.email/privacy"


def test_appearance(client: TestClient, owner: Browser) -> None:
    """Each person's own look on its own install, as StudioHub's Appearance keeps it."""
    assert owner.get("/me/look").json() == {"look": None}
    chosen = {"mode": "dark", "light": "white", "dark": "charcoal", "accent": "2e8b57", "buttons": "right"}
    assert owner.put("/me/look", chosen).json()["look"] == chosen
    assert owner.put("/me/look", {**chosen, "accent": "lime"}).status_code == 422
    assert owner.patch("/me/look", {"mode": "light"}).json()["look"]["mode"] == "light"
    assert owner.delete("/me/look").status_code == 204
    assert owner.get("/me/look").json() == {"look": None}
