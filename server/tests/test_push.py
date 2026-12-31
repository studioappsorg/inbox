"""Notifications (push.py, watch.py, api/push.py): new mail and calendar reminders on a device.

A stand-in for the push service keeps what's sent; each message is opened with the device's own key,
as the browser does.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient

from studioapps.inbox import calendar, push, watch
from studioapps.inbox.config import Settings
from studioapps.inbox.db import connect
from studioapps.inbox.server import MailServer

from .conftest import OWNER, Browser, deliver, sign_in


def test_encrypting_matches_the_standards_own_example() -> None:
    """RFC 8291, section 5 and appendix A."""
    ours = ec.derive_private_key(
        int.from_bytes(push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1()
    )
    sub = push.Subscription(
        "https://fcm.googleapis.com/x",
        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
        "BTBZMqHH6r4Tts7J_aSIgg",
    )
    sealed = push.encrypt(
        sub,
        b"When I grow up, I want to be a watermelon",
        ours=ours,
        salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"),
    )
    assert push.b64(sealed) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6Tlz"
        "AC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
    )


class Phone:
    """A device: its push address and keys, and what it has been sent."""

    def __init__(self, name: str = "phone", host: str = "web.push.apple.com") -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)
        self.endpoint = f"https://{host}/{name}-{push.b64(os.urandom(6))}"
        self.sent: list[dict[str, Any]] = []
        self.status = 201

    def ask(self, **more: Any) -> dict[str, Any]:
        return {
            "endpoint": self.endpoint, "p256dh": push.b64(push._point(self.key.public_key())),
            "auth": push.b64(self.auth), "label": "My phone", "time_zone": "Australia/Perth", **more,
        }  # fmt: skip

    def take(self, body: bytes) -> None:
        salt, theirs = body[:16], body[21:86]
        point = push._point(self.key.public_key())

        def derive(secret: bytes, with_salt: bytes, info: bytes, length: int) -> bytes:
            return HKDF(hashes.SHA256(), length, with_salt, info).derive(secret)

        shared = self.key.exchange(
            ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs)
        )
        secret = derive(shared, self.auth, b"WebPush: info\0" + point + theirs, 32)
        key = derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)
        nonce = derive(secret, salt, b"Content-Encoding: nonce\0", 12)
        plain = AESGCM(key).decrypt(nonce, body[86:], None)
        assert plain.endswith(b"\x02")
        self.sent.append(json.loads(plain[:-1])["notification"])

    def titles(self) -> list[str]:
        return [n["title"] for n in self.sent]


class Service:
    def __init__(self) -> None:
        self.phones: dict[str, Phone] = {}
        self.headers: dict[str, str] = {}

    def phone(self, name: str = "phone") -> Phone:
        made = Phone(name)
        self.phones[made.endpoint] = made
        return made

    def post(self, endpoint: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
        phone, self.headers = self.phones[endpoint], headers
        if phone.status == 201:
            phone.take(body)
        return phone.status, ""


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> Service:
    made = Service()
    monkeypatch.setattr(push, "post", made.post)
    return made


@pytest.fixture
def conn(settings: Settings, owner: Browser) -> Iterator[Any]:
    with closing(connect(settings.database_path)) as found:
        yield found


def me(owner: Browser) -> str:
    return str(owner.get("/auth/me").json()["user"]["id"])


def until(settings: Settings, server: MailServer, conn: Any, user: str, count: int) -> int:
    """Look for new mail until this many notifications have gone, as a delivery would make it."""
    sent, deadline = 0, time.monotonic() + 20
    while sent < count and time.monotonic() < deadline:
        sent += watch.tell_mail(settings, server, conn, user)
        time.sleep(0.2)
    return sent


@pytest.mark.stalwart
def test_only_a_browsers_push_service_is_accepted(owner: Browser, service: Service) -> None:
    status = owner.get("/me/push").json()
    assert len(push.unb64(status["key"])) == 65 and status["devices"] == []
    for bad in (
        "http://web.push.apple.com/x",
        "https://127.0.0.1/x",
        "https://evil.example/web.push.apple.com",
        "https://web.push.apple.com.evil.example/x",
        "https://user@web.push.apple.com/x",
        "https://web.push.apple.com:8443/x",
    ):
        assert owner.put("/me/push", {**service.phone().ask(), "endpoint": bad}).status_code == 422, bad
    assert owner.put("/me/push", {**service.phone().ask(), "p256dh": "AAAA"}).status_code == 422
    for good in ("fcm.googleapis.com", "updates.push.services.mozilla.com", "wns2-sg2p.notify.windows.com"):
        assert owner.put("/me/push", Phone(host=good).ask()).status_code == 200, good


@pytest.mark.stalwart
def test_new_mail_is_told_once_and_junk_never(
    owner: Browser, domain: str, settings: Settings, server: MailServer, service: Service, conn: Any
) -> None:
    phone = service.phone()
    deliver(f"olive@{domain}", "Before it was on")
    made = owner.put("/me/push", phone.ask()).json()["devices"]
    assert [(d["label"], d["mail"], d["calendar"], d["private"]) for d in made] == [
        ("My phone", True, True, False)
    ]
    user = me(owner)
    assert watch.tell_mail(settings, server, conn, user) == 0  # nothing from before

    deliver(f"olive@{domain}", "Thursday's class")
    assert until(settings, server, conn, user, 1) == 1
    note = phone.sent[0]
    assert note["title"] == "someone@outside-inbox-tests.net" and note["body"] == "Thursday's class"
    box = owner.get("/mail").json()["data"][0]
    assert note["navigate"].startswith(f"{settings.public_url}/mail/{box['id']}?message=")
    assert note["app_badge"] == "2"
    assert watch.tell_mail(settings, server, conn, user) == 0  # told once

    # The signature is this install's, for that push service.
    token = service.headers["Authorization"].split("t=")[1].split(",")[0]
    head, claims, signed = token.split(".")
    raw = push.unb64(signed)
    push.signing_key(settings).public_key().verify(
        encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
        f"{head}.{claims}".encode(),
        ec.ECDSA(hashes.SHA256()),
    )
    assert json.loads(push.unb64(claims))["aud"] == "https://web.push.apple.com"

    # Filed elsewhere by a rule: not told.
    rule = {
        "field": "subject",
        "contains": "newsletter",
        "action": "move",
        "folder": "Junk Mail",
        "stop": True,
    }
    junk = next(f["path"] for f in box["folders"] if f["role"] == "junk")
    prefs = owner.get("/me/prefs").json()
    saved = owner.put(
        "/me/prefs",
        {k: prefs[k] for k in ("signature", "out_of_office")} | {"rules": [{**rule, "folder": junk}]},
    )
    assert saved.status_code == 200, saved.text
    deliver(f"olive@{domain}", "A newsletter")
    deliver(f"olive@{domain}", "Real")
    assert until(settings, server, conn, user, 1) == 1
    assert phone.sent[-1]["body"] == "Real" and len(phone.sent) == 2


@pytest.mark.stalwart
def test_what_it_says(
    owner: Browser, domain: str, settings: Settings, server: MailServer, service: Service, conn: Any
) -> None:
    """Private devices, and several emails at once."""
    open_, private = service.phone("open"), service.phone("private")
    owner.put("/me/push", open_.ask())
    owner.put("/me/push", private.ask(label="Work PC", private=True))
    user = me(owner)
    watch.tell_mail(settings, server, conn, user)
    deliver(f"olive@{domain}", "Pay review", sender="kim@outside-inbox-tests.net")
    assert until(settings, server, conn, user, 2) == 2
    assert (private.sent[0]["title"], private.sent[0]["body"]) == ("New email", "")
    assert "kim" not in json.dumps(private.sent) and "Pay" not in json.dumps(private.sent)

    b = watch.mail.boxes(server, conn, user)[0]
    several = [{"id": f"e{i}", "subject": "x", "from": [{"name": n}]} for i, n in enumerate("ABCD")]
    said = json.loads(watch.mail_message(settings, b, several, private=False, unread=4))["notification"]
    assert (said["title"], said["body"]) == ("4 new emails", "D, C, B and others")
    said = json.loads(watch.mail_message(settings, b, several, private=True, unread=4))["notification"]
    assert (said["title"], said["body"]) == ("4 new emails", "")


@pytest.mark.stalwart
def test_shared_mailboxes_only_when_asked(
    owner: Browser, domain: str, settings: Settings, server: MailServer, service: Service, conn: Any
) -> None:
    phone, user = service.phone(), me(owner)
    made = owner.post("/mailboxes", {"address": "info", "name": "Info", "members": [user]})
    assert made.status_code == 201, made.text
    shared = made.json()["id"]
    owner.put("/me/push", phone.ask())
    watch.tell_mail(settings, server, conn, user)
    deliver(f"info@{domain}", "For everyone")
    time.sleep(2)
    assert watch.tell_mail(settings, server, conn, user) == 0

    answer = owner.put("/me/push", phone.ask(shared=[shared, "mbx_someoneelses"])).json()
    assert answer["devices"][0]["shared"] == [shared] and len(answer["devices"]) == 1
    watch.tell_mail(settings, server, conn, user)
    deliver(f"info@{domain}", "A question")
    assert until(settings, server, conn, user, 1) == 1
    assert phone.sent[-1]["title"].endswith(f"· info@{domain}")


@pytest.mark.stalwart
def test_it_stops_with_the_sign_in(
    client: TestClient,
    owner: Browser,
    domain: str,
    settings: Settings,
    server: MailServer,
    service: Service,
    conn: Any,
) -> None:
    user = me(owner)
    gone = service.phone("gone")
    owner.put("/me/push", gone.ask())
    assert len(watch.devices(settings, conn, user)) == 1
    # The app was removed from the phone: forgotten the first time it's tried.
    gone.status = 410
    watch.tell_mail(settings, server, conn, user)
    deliver(f"olive@{domain}", "Hello")
    deadline = time.monotonic() + 20
    while watch.devices(settings, conn, user) and time.monotonic() < deadline:
        watch.tell_mail(settings, server, conn, user)
        time.sleep(0.2)
    assert watch.devices(settings, conn, user) == []

    # Signed in on two devices; a new password on one ends the other, and its notifications.
    owner.put("/me/push", service.phone("old").ask())
    again = sign_in(client, OWNER["email"], OWNER["password"])
    again.put("/me/push", service.phone("new").ask(label="New phone"))
    changed = again.post(
        "/auth/password", {"current_password": OWNER["password"], "new_password": "another long password"}
    )
    assert changed.status_code == 204, changed.text
    assert [d["label"] for d in again.get("/me/push").json()["devices"]] == ["New phone"]
    assert again.post("/auth/logout", None).status_code == 204
    assert conn.execute("SELECT COUNT(*) FROM push_devices").fetchone()[0] == 0


@pytest.mark.stalwart
def test_reminders(
    owner: Browser, domain: str, settings: Settings, server: MailServer, service: Service, conn: Any
) -> None:
    phone, user = service.phone(), me(owner)
    owner.put("/me/push", phone.ask())
    perth = calendar.zone("Australia/Perth")
    start = (datetime.now(perth) + timedelta(hours=3)).replace(second=0, microsecond=0)
    cal = owner.get("/calendar/calendars").json()["data"][0]["id"]
    event = {
        "calendar_id": cal, "title": "Team catch-up", "start": f"{start:%Y-%m-%dT%H:%M}",
        "end": f"{start + timedelta(hours=1):%Y-%m-%dT%H:%M}", "all_day": False, "time_zone": "Australia/Perth",
        "location": "Studio 2", "video": "", "notes": "", "reminders": [10, 60], "attendees": [],
        "repeat": {"frequency": "daily", "interval": 1, "days": [], "until": None, "count": 30},
    }  # fmt: skip
    made = owner.post("/calendar/events", event)
    assert made.status_code in (200, 201), made.text
    v = calendar.viewer_for(server, conn, user)
    moment = datetime.now(UTC)
    due = watch.reminders(settings, v, "Australia/Perth", moment, timedelta(seconds=30))
    first = start.astimezone(UTC)
    assert [r.at for r in due][:2] == [first - timedelta(minutes=60), first - timedelta(minutes=10)]
    assert all(moment <= r.at <= moment + watch.AHEAD for r in due)
    assert due[0].title == "Team catch-up" and due[0].body.endswith("· Studio 2")
    assert due[0].link == f"{settings.public_url}/calendar?view=day&date={start:%Y-%m-%d}"

    # Given once, even if it's worked out again after a restart.
    assert watch.tell_reminder(settings, conn, user, due[0]) == 1
    assert watch.tell_reminder(settings, conn, user, due[0]) == 0
    assert watch.tell_reminder(settings, conn, user, due[1]) == 1
    assert phone.titles() == ["Team catch-up", "Team catch-up"]

    # The mail server's own email about it isn't told as well, unless calendars are off here.
    email = {"from": [{"name": "Stalwart Calendar", "email": f"calendar-notification@{domain}"}]}
    assert watch._is_reminder(email, domain)
    assert not watch._is_reminder({"from": [{"email": "calendar-notification@elsewhere.example"}]}, domain)
    owner.put("/me/push", phone.ask(calendar=False))
    assert watch.tell_reminder(settings, conn, user, due[2]) == 0


@pytest.mark.stalwart
def test_it_all_happens_by_itself(
    owner: Browser,
    domain: str,
    settings: Settings,
    server: MailServer,
    service: Service,
    conn: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The listener: mail and a reminder arrive with nobody looking, and it stops when asked."""
    monkeypatch.setattr(watch, "TOGETHER", 0.5)
    phone, user = service.phone(), me(owner)
    owner.put("/me/push", phone.ask(time_zone="UTC"))
    notifier = watch.Notifier(settings, server)
    notifier.start()
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not (
            conn.execute("SELECT 1 FROM push_seen").fetchone() and user in notifier._planned
        ):
            time.sleep(0.1)
        deliver(f"olive@{domain}", "By itself")
        soon = datetime.now(UTC) + timedelta(minutes=2)
        cal = owner.get("/calendar/calendars").json()["data"][0]["id"]
        made = owner.post(
            "/calendar/events",
            {
                "calendar_id": cal, "title": "Soon", "start": f"{soon:%Y-%m-%dT%H:%M}",
                "end": f"{soon + timedelta(minutes=30):%Y-%m-%dT%H:%M}", "all_day": False, "time_zone": "UTC",
                "location": "", "video": "", "notes": "", "reminders": [1], "attendees": [], "repeat": None,
            },
        )  # fmt: skip
        assert made.status_code in (200, 201), made.text
        deadline = time.monotonic() + 80
        while time.monotonic() < deadline and len(phone.sent) < 2:
            time.sleep(0.2)
        assert sorted(n["body"].split(",")[0] for n in phone.sent if n["title"] != "Soon") == ["By itself"]
        assert phone.titles().count("Soon") == 1
    finally:
        notifier.stop()
