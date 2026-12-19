"""Behind StudioHub: people arrive from the hub and get mailboxes, are switched off when the hub
takes Inbox away, sending comes from the hub's Business settings, and each account has its own
domain on the one shared mail server."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from studioapps.inbox import backup, hub
from studioapps.inbox.app import create_app
from studioapps.inbox.config import MailPorts, Settings
from studioapps.inbox.server import MailServer

from .conftest import SINK_PORT, STALWART_BIN, Sink, deliver

pytestmark = pytest.mark.stalwart

KEY = Ed25519PrivateKey.generate()
KID = "kid_test"
CSRF = "hub-csrf-token"
IDS = {"acme": "acc_01JACMEBAKERY0000000000000", "zenith": "acc_01JZENITHSHOP000000000000"}
BASE = "/inbox/api/v1"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token(aud: str = "inbox", **claims: str) -> str:
    issued = int(time.time())
    parts = [
        _b64(json.dumps(p, separators=(",", ":")).encode())
        for p in (
            {"alg": "EdDSA", "typ": "JWT", "kid": KID},
            {"aud": aud, "iat": issued, "exp": issued + 120, **claims},
        )
    ]
    signing_input = ".".join(parts)
    return f"{signing_input}.{_b64(KEY.sign(signing_input.encode()))}"


def signed() -> dict[str, str]:
    return {"Authorization": f"Bearer {token()}"}


def person(
    name: str = "acme", user: str = "usr_ada", role: str = "owner", email: str = "ada@acme-hub-tests.net"
) -> dict[str, str]:
    return {
        "X-Studio-Account": name,
        "X-Studio-Account-Id": IDS[name],
        "X-Studio-User": user,
        "X-Studio-Email": email,
        "X-Studio-Name": "Ada%20Lovelace" if user == "usr_ada" else "Ben%20Baker",
        "X-Studio-Role": role,
        "X-Studio-Csrf": CSRF,
        "X-CSRF-Token": CSRF,
    }


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    yield
    hub._ready.clear()


@pytest.fixture
def behind(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    jwks = {
        "keys": [
            {
                "kty": "OKP",
                "crv": "Ed25519",
                "kid": KID,
                "x": _b64(KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)),
            }
        ]
    }
    monkeypatch.setattr(hub, "_get_json", lambda url, credential="": jwks)
    monkeypatch.setattr(hub, "report_started", lambda settings: None)
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text(
        "<!doctype html><html><head><title>Inbox</title></head><body></body></html>"
    )
    return replace(
        settings,
        base_url="https://{account}.getstudioapps-hub-tests.net/inbox",
        web_dir=web,
        hub=True,
        base_path="/inbox",
        hub_url="http://hub:8090",
        app_credential="shc_secret",
        gateway_ips=("testclient",),
    )


@pytest.fixture
def app(behind: Settings) -> Iterator[TestClient]:
    server = MailServer(behind)
    with TestClient(create_app(behind, server), base_url="http://inbox-app:8080") as client:
        deadline = time.monotonic() + 30
        while not server.configured and time.monotonic() < deadline:
            time.sleep(0.1)
        yield client


def test_manifest_asks_for_the_hubs_sending(app: TestClient) -> None:
    found = app.get("/_studio/manifest").json()
    assert found["slug"] == "inbox" and found["default_role"] == "user"
    assert found["uses_settings"] == ["profile", "sending"] and found["public_paths"] == [
        "/p/",
        "/s/",
        "/passwords/",
    ]
    assert app.get("/_studio/health").json()["mail_server"]["answering"]


def test_people_from_the_hub_get_mailboxes(app: TestClient, sink: Sink) -> None:
    domain = f"acme-{time.monotonic_ns()}-hub-tests.net"
    assert (
        app.post(
            "/_studio/accounts/acme/provision",
            json={"account_id": IDS["acme"], "name": "Acme"},
            headers=signed(),
        ).status_code
        == 200
    )
    # Ada (an owner) opens Inbox: no domain yet, so no mailbox yet.
    me = app.get(f"{BASE}/auth/me", headers=person())
    assert me.status_code == 200 and me.json()["mailbox"] is None
    # The hub adds Ben before the domain is chosen.
    ben = {
        "id": "usr_ben",
        "userName": "ben@acme-hub-tests.net",
        "name": {"formatted": "Ben Baker"},
        "role": "user",
    }
    assert app.put("/_studio/accounts/acme/users/usr_ben", json=ben, headers=signed()).status_code == 200
    # Choosing the domain gives both their mailboxes.
    assert app.put(f"{BASE}/settings/domain", json={"domain": domain}, headers=person()).status_code == 200
    listed = {m["address"]: m for m in app.get(f"{BASE}/mailboxes", headers=person()).json()["data"]}
    assert set(listed) == {f"ada@{domain}", f"ben@{domain}"}
    # People are the hub's to add here.
    assert (
        app.post(
            f"{BASE}/users", json={"name": "X", "password": "a long enough password"}, headers=person()
        ).status_code
        == 409
    )

    # Sending comes from the hub's Business settings (and is then locked here).
    sending = {
        "method": "smtp",
        "from_email": f"hello@{domain}",
        "smtp": {
            "host": "127.0.0.1",
            "port": SINK_PORT,
            "security": "none",
            "username": "u",
            "password": "p",
        },
    }
    assert (
        app.put(
            "/_studio/accounts/acme/settings",
            json={
                "version": 3,
                "settings": {"sending": sending, "profile": {"business_name": "Acme Bakery"}},
            },
            headers=signed(),
        ).status_code
        == 200
    )
    got = app.get(f"{BASE}/settings", headers=person()).json()
    assert (
        got["relay"]["from_hub"]
        and got["relay"]["host"] == "127.0.0.1"
        and got["business"]["name"] == "Acme Bakery"
    )
    assert app.put(f"{BASE}/settings/sending", json={"host": "x"}, headers=person()).status_code == 409
    ada_box = next(b for b in app.get(f"{BASE}/mail", headers=person()).json()["data"])
    sent = app.post(
        f"{BASE}/mail/{ada_box['id']}/send",
        json={"to": [{"email": "cust@cust-hub-tests.net"}], "subject": "From the hub"},
        headers=person(),
    )
    assert sent.status_code == 200, sent.text
    assert sink.wait_for("From the hub")["from"] == f"ada@{domain}"

    # The hub takes Inbox away from Ben: his mailbox is switched off, mail kept.
    assert app.delete("/_studio/accounts/acme/users/usr_ben", headers=signed()).status_code == 204
    listed = {m["address"]: m for m in app.get(f"{BASE}/mailboxes", headers=person()).json()["data"]}
    assert listed[f"ben@{domain}"]["status"] == "disabled"
    deliver(f"ben@{domain}", "Still kept")
    # Given back, it's on again.
    assert app.put("/_studio/accounts/acme/users/usr_ben", json=ben, headers=signed()).status_code == 200
    listed = {m["address"]: m for m in app.get(f"{BASE}/mailboxes", headers=person()).json()["data"]}
    assert listed[f"ben@{domain}"]["status"] == "active"
    stats: dict[str, Any] = app.get("/_studio/accounts/acme/stats", headers=signed()).json()
    assert stats["stats"]["mailboxes"] == 2


def test_mail_hosts_reach_inbox_without_an_account(app: TestClient) -> None:
    """The hub's Caddy sends mail.<domain>, autoconfig.<domain> and autodiscover.<domain> straight
    here, outside the gateway: no X-Studio-* headers and no base path."""
    found = app.get("/mail/config-v1.1.xml", params={"emailaddress": "ada@acme-hub-tests.net"})
    assert found.status_code == 200 and "acme-hub-tests.net" in found.text
    assert app.post("/autodiscover/autodiscover.xml", content="<x/>").status_code == 200
    assert app.get("/.well-known/acme-challenge/no-such-token-here").status_code in (404, 503)
    # Everything else still needs the hub.
    assert app.get("/inbox/api/v1/me").status_code == 404


def test_behind_the_hub_only_its_own_folders_are_written(tmp_path: Path) -> None:
    """Behind StudioHub the data folder's top level is the hub's: Inbox may write only in
    `_apps/inbox/` (its mail server, secrets, backups) and `<account>/inbox/`. Writing anywhere
    else fails on a server, where each app runs as a user of its own."""
    if not STALWART_BIN:
        pytest.skip("no Stalwart binary")
    data = tmp_path / "data"
    own = Settings(
        data_dir=data,
        base_url="https://{account}.getstudioapps-hub-tests.net/inbox",
        hub=True,
        base_path="/inbox",
        stalwart_bin=STALWART_BIN,
        ports=MailPorts(smtp=32525, submission=35587, submissions=34465, imaps=39993, http=38085),
        spam_network_checks=False,
        mail_host="mail.getstudioapps-hub-tests.net",
    )
    assert own.stalwart_dir == data / "_apps" / "inbox" / "stalwart"
    assert own.secrets_dir == data / "_apps" / "inbox" / "secrets"
    server = MailServer(own)
    server.start()
    try:
        assert server.configured, server.last_error
        backup.make(own, server)
    finally:
        server.stop()
    assert sorted(p.name for p in data.iterdir()) == ["_apps"]
    assert {p.name for p in (data / "_apps" / "inbox").iterdir()} >= {"stalwart", "secrets", "backups"}


def test_bookings_puts_appointments_on_calendars_and_reads_busy_times(app: TestClient) -> None:
    domain = f"acme-{time.monotonic_ns()}-hub-tests.net"
    app.post(
        "/_studio/accounts/acme/provision", json={"account_id": IDS["acme"], "name": "Acme"}, headers=signed()
    )
    ben = {
        "id": "usr_ben",
        "userName": "ben@acme-hub-tests.net",
        "name": {"formatted": "Ben Baker"},
        "role": "user",
    }
    assert app.put("/_studio/accounts/acme/users/usr_ben", json=ben, headers=signed()).status_code == 200
    assert app.put(f"{BASE}/settings/domain", json={"domain": domain}, headers=person()).status_code == 200
    as_bookings = {"Authorization": f"Bearer {token(**{'from': 'bookings'})}"}
    ask = "/_studio/accounts/acme/answers/"
    assert any(a["name"] == "calendar.put" for a in app.get("/_studio/manifest").json()["answers"])
    # Only Bookings asks, and only signed.
    assert app.post(ask + "calendar.busy", json={}, headers=signed()).status_code == 403
    assert app.post(ask + "calendar.busy", json={}).status_code == 401
    appt = {
        "email": "ben@acme-hub-tests.net", "ref": "bkg_01", "title": "Massage with Kim",
        "start": "2026-12-21T01:00:00Z", "end": "2026-12-21T02:00:00Z", "location": "Room 2",
    }  # fmt: skip
    r = app.post(ask + "calendar.put", json=appt, headers=as_bookings)
    assert r.status_code == 200 and r.json() == {"ok": True, "changed": False}, r.text
    r = app.post(
        ask + "calendar.put", json={**appt, "title": "Massage with Kim (moved)"}, headers=as_bookings
    )
    assert r.json()["changed"] is True
    assert (
        app.post(
            ask + "calendar.put", json={**appt, "email": "nobody@x.test"}, headers=as_bookings
        ).status_code
        == 404
    )
    bens = person(user="usr_ben", role="user", email="ben@acme-hub-tests.net")
    cals = app.get(f"{BASE}/calendar/calendars", headers=bens).json()["data"]
    booked = next(c for c in cals if c["from_bookings"])
    assert (
        booked["name"] == "From Bookings"
        and not booked["can_write"]
        and "Bookings" in booked["read_only_reason"]
    )
    events = app.get(f"{BASE}/calendar/events?start=2026-12-21&end=2026-12-21&tz=UTC", headers=bens).json()[
        "data"
    ]
    mine = [e for e in events if e["from_bookings"]]
    assert [(e["title"], e["start"], e["location"]) for e in mine] == [
        ("Massage with Kim (moved)", "2026-12-21T01:00", "Room 2")
    ]
    moved = app.post(
        f"{BASE}/calendar/events/{mine[0]['id']}/move",
        json={"start": "2026-12-21T05:00", "end": "2026-12-21T06:00", "tz": "UTC"},
        headers=bens,
    )
    assert moved.status_code == 403
    # Ben's own dentist counts as busy for Bookings; Bookings' own doesn't.
    own = next(c for c in cals if c["default"])
    made = app.post(
        f"{BASE}/calendar/events",
        json={
            "calendar_id": own["id"],
            "title": "Dentist",
            "start": "2026-12-21T03:00",
            "end": "2026-12-21T04:00",
            "time_zone": "UTC",
        },
        headers=bens,
    )
    assert made.status_code == 201, made.text
    r = app.post(ask + "calendar.busy", json={
        "people": [{"email": "ben@acme-hub-tests.net", "tz": "Australia/Perth"}, {"email": "nobody@x.test"}],
        "start": "2026-12-20T00:00:00Z", "end": "2026-12-23T00:00:00Z",
    }, headers=as_bookings)  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.json()["busy"] == {
        "ben@acme-hub-tests.net": [{"start": "2026-12-21T03:00:00Z", "end": "2026-12-21T04:00:00Z"}],
        "nobody@x.test": None,
    }
    r = app.post(
        ask + "calendar.remove",
        json={"email": "ben@acme-hub-tests.net", "ref": "bkg_01"},
        headers=as_bookings,
    )
    assert r.json() == {"removed": True}
    events = app.get(f"{BASE}/calendar/events?start=2026-12-21&end=2026-12-21&tz=UTC", headers=bens).json()[
        "data"
    ]
    assert [e["title"] for e in events] == ["Dentist"]


def test_the_primary_domain_is_the_hubs(app: TestClient) -> None:
    """docs/Domains-Design.md: the hub's Business settings name the primary domain, which
    Inbox then won't change; other domains are Inbox's own."""
    domain = f"zen-{time.monotonic_ns()}-hub-tests.net"
    other = f"zen2-{time.monotonic_ns()}-hub-tests.net"
    assert (
        app.post(
            "/_studio/accounts/zenith/provision",
            json={"account_id": IDS["zenith"], "name": "Zenith"},
            headers=signed(),
        ).status_code
        == 200
    )
    me = person("zenith", email="ada@zenith-hub-tests.net")
    app.get(f"{BASE}/auth/me", headers=me)
    sent = app.put(
        "/_studio/accounts/zenith/settings",
        json={"version": 1, "settings": {"profile": {"business_name": "Zenith", "domain": domain}}},
        headers=signed(),
    )
    assert sent.status_code == 200, sent.text
    got = app.get(f"{BASE}/settings", headers=me).json()
    assert got["mail"] == {"domain": domain, "from_hub": True}
    assert app.get(f"{BASE}/auth/me", headers=me).json()["mailbox"]["address"] == f"ada@{domain}"
    assert app.put(f"{BASE}/settings/domain", json={"domain": other}, headers=me).status_code == 409
    added = app.post(f"{BASE}/domains", json={"name": other}, headers=me)
    assert added.status_code == 201, added.text
    assert app.post(f"{BASE}/domains/{added.json()['id']}/primary", headers=me).status_code == 409
