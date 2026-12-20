"""Passwords (passwords.py): Vaultwarden behind Inbox, spoken to as the Bitwarden apps do.

Needs a Vaultwarden to run: INBOX_TEST_VAULTWARDEN_BIN (and INBOX_TEST_VAULTWARDEN_WEB, its web
vault). A vault is made by signing in with Inbox (passwords_sso.py) and choosing a master password,
as the web vault does (the key made from it here, on "the device"); a login is saved in it, and the
server only ever held it encrypted. A vault made the old way, by email sign-up, is linked to its
person the first time they sign in with Inbox, and opens with the same master password.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import os
import re
import secrets
import socket
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import pytest
import uvicorn
from cryptography.hazmat.primitives import hashes, padding, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand
from fastapi import FastAPI

from studioapps.inbox import passwords, passwords_sso
from studioapps.inbox.api import passwords_sso as sso_api

from .conftest import Browser, my_box

pytestmark = [
    pytest.mark.stalwart,
    pytest.mark.skipif(not os.environ.get("INBOX_TEST_VAULTWARDEN_BIN"), reason="no Vaultwarden to run"),
]

ITERATIONS = 600_000
SECRET = "Gate-code-7730-Swan!"


# ---------------------------------------------------------------------------- the device's half


def master_key(password: str, email: str) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), email.lower().encode(), ITERATIONS, 32)


def master_hash(key: bytes, password: str) -> str:
    return base64.b64encode(hashlib.pbkdf2_hmac("sha256", key, password.encode(), 1, 32)).decode()


def stretch(key: bytes) -> tuple[bytes, bytes]:
    enc = HKDFExpand(hashes.SHA256(), 32, b"enc").derive(key)
    mac = HKDFExpand(hashes.SHA256(), 32, b"mac").derive(key)
    return enc, mac


def enc_string(data: bytes, enc: bytes, mac: bytes) -> str:
    iv = os.urandom(16)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    encryptor = Cipher(algorithms.AES(enc), modes.CBC(iv)).encryptor()
    ct = encryptor.update(padded) + encryptor.finalize()
    tag = hmac.new(mac, iv + ct, hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"2.{b64(iv)}|{b64(ct)}|{b64(tag)}"


class Device:
    """A Bitwarden app, as far as the server can tell."""

    def __init__(self, email: str, password: str) -> None:
        self.email = email
        self.password = password
        self.key = master_key(password, email)
        self.hash = master_hash(self.key, password)
        self.user_key = os.urandom(64)
        self.enc, self.mac = self.user_key[:32], self.user_key[32:]

    def keys(self) -> tuple[str, dict[str, str]]:
        """The user key sealed with the master key, and the key pair: made on the device."""
        enc, mac = stretch(self.key)
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_der = private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        private_der = private.private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        return enc_string(self.user_key, enc, mac), {
            "publicKey": base64.b64encode(public_der).decode(),
            "encryptedPrivateKey": enc_string(private_der, self.enc, self.mac),
        }

    def registration(self, token: str) -> dict[str, Any]:
        sealed, pair = self.keys()
        return {
            "email": self.email, "emailVerificationToken": token, "masterPasswordHash": self.hash,
            "masterPasswordHint": None, "userSymmetricKey": sealed, "userAsymmetricKeys": pair,
            "kdf": 0, "kdfIterations": ITERATIONS,
        }  # fmt: skip

    def set_password(self) -> dict[str, Any]:
        """What the web vault sends when a person signed in with Inbox chooses their master password."""
        sealed, pair = self.keys()
        return {
            "masterPasswordHash": self.hash, "masterPasswordHint": None, "key": sealed, "keys": pair,
            "kdf": 0, "kdfIterations": ITERATIONS, "orgIdentifier": passwords_sso.IDENTIFIER,
        }  # fmt: skip

    def seal(self, text: str) -> str:
        return enc_string(text.encode(), self.enc, self.mac)


# ---------------------------------------------------------------------------- Inbox, listening


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def settings(settings: Any) -> Iterator[Any]:
    """Inbox listening on a real port, as in the container: the vault calls it to sign people in."""
    live = dataclasses.replace(settings, port=_free_port())
    app = FastAPI()
    app.state.settings = live
    app.include_router(sso_api.internal)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=live.port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "Inbox didn't start listening for the vault"
        time.sleep(0.05)
    yield live
    server.should_exit = True
    thread.join(timeout=5)
    passwords.VAULTS.stop(live)


# ---------------------------------------------------------------------------- the device's half, signing in


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign_in_with_inbox(client: Any) -> dict[str, Any]:
    """As the web vault does: Vaultwarden's authorize, Inbox's (with the Inbox session), back to the
    vault, then the vault's token for the code. Returns the vault's answer."""
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(16)
    connector = "https://inbox.example.test/passwords/sso-connector.html"
    step = client.get(
        "/passwords/identity/connect/authorize",
        params={
            "client_id": "web", "redirect_uri": connector, "response_type": "code",
            "scope": "api offline_access", "state": state, "response_mode": "query",
            "domain_hint": passwords_sso.IDENTIFIER,
            "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
        },
        follow_redirects=False,
    )  # fmt: skip
    assert step.status_code in (302, 303, 307), step.text
    to_inbox = urlparse(step.headers["location"])
    assert to_inbox.path == "/api/v1/passwords/sso/authorize", to_inbox
    step = client.get(f"{to_inbox.path}?{to_inbox.query}", follow_redirects=False)
    assert step.status_code == 302, step.text
    to_vault = urlparse(step.headers["location"])
    assert to_vault.path == "/passwords/identity/connect/oidc-signin", step.headers["location"]
    step = client.get(f"{to_vault.path}?{to_vault.query}", follow_redirects=False)
    assert step.status_code in (302, 303, 307), step.text
    back = urlparse(step.headers["location"])
    found = parse_qs(back.query)
    assert f"https://{back.netloc}{back.path}" == connector and found["state"] == [state]
    answer = client.post(
        "/passwords/identity/connect/token",
        data={
            "grant_type": "authorization_code", "code": found["code"][0], "code_verifier": verifier,
            "redirect_uri": connector, "scope": "api offline_access", "client_id": "web",
            "deviceType": "9", "deviceIdentifier": str(uuid.uuid4()), "deviceName": "chrome",
        },
    )  # fmt: skip
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


def sign_in_as_an_app(client: Any, address: str, device: Device) -> Any:
    return client.post(
        "/passwords/identity/connect/token",
        data={
            "grant_type": "password", "username": address, "password": device.hash,
            "scope": "api offline_access", "client_id": "cli", "deviceType": "8",
            "deviceIdentifier": str(uuid.uuid4()), "deviceName": "test",
        },
    )  # fmt: skip


# ---------------------------------------------------------------------------- the tests


def _mail_text(owner: Browser, box: str, subject_part: str, timeout: float = 30) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = owner.get(f"/mail/{box}/messages").json()["data"]
        hit = next((m for m in found if subject_part.lower() in m["subject"].lower()), None)
        if hit:
            body = owner.get(f"/mail/{box}/messages/{hit['id']}").json()
            return str(body["html"]) + str(body["text"])
        time.sleep(0.5)
    raise AssertionError(f"No mail about {subject_part!r}")


def test_a_vault_made_by_signing_in_with_inbox(owner: Browser, settings: Any) -> None:
    address = owner.get("/mail").json()["data"][0]["address"]
    client = owner.client
    # Off until the owner turns it on.
    assert client.get("/passwords/alive").status_code == 404
    r = owner.put("/settings/passwords", {"enabled": True, "who": "everyone", "people": []})
    assert r.status_code == 200, r.text
    assert r.json()["installed"] and r.json()["address"].endswith("/passwords")
    assert client.get("/passwords/alive").status_code == 200
    # No admin pages, however they're asked for.
    for path in ("/passwords/admin", "/passwords//admin", "/passwords/%61dmin", "/passwords/x/../admin",
                 "/passwords/Admin/users/overview", "/passwords/admin/users/overview"):  # fmt: skip
        assert client.get(path).status_code == 404, path

    # No Create account: a vault is made only by signing in with Inbox.
    refused = client.post(
        "/passwords/identity/accounts/register/send-verification-email",
        json={"email": address, "name": "Olive", "receiveMarketingEmails": False},
    )
    assert refused.status_code >= 400

    # Signed in with Inbox (no second account), then the master password chosen on the device.
    first = sign_in_with_inbox(client)
    assert not first.get("Key"), first  # a new vault: no keys yet
    bearer = {"Authorization": f"Bearer {first['access_token']}"}
    device = Device(address, "correct horse battery staple vault")
    chosen = client.post("/passwords/api/accounts/set-password", json=device.set_password(), headers=bearer)
    assert chosen.status_code == 200, chosen.text

    # Signing in with Inbox again opens the same vault; so do the apps, with the master password.
    again = sign_in_with_inbox(client)
    assert again.get("Key"), again
    signed = sign_in_as_an_app(client, address, device)
    assert signed.status_code == 200, signed.text
    bearer = {"Authorization": f"Bearer {signed.json()['access_token']}"}
    me = client.get("/passwords/api/accounts/profile", headers=bearer).json()
    assert me["email"] == address
    login = {
        "type": 1,
        "encryptedFor": me["id"],
        "name": device.seal("Studio gate"),
        "notes": None,
        "login": {"username": device.seal("frontdesk"), "password": device.seal(SECRET), "uris": None},
    }
    saved = client.post("/passwords/api/ciphers", json=login, headers=bearer)
    assert saved.status_code == 200, saved.text
    assert len(client.get("/passwords/api/sync", headers=bearer).json()["ciphers"]) == 1

    # The web vault, and the apps' live notifications, come through Inbox's address too.
    page = client.get("/passwords/")
    assert page.status_code == 200 and "<html" in page.text.lower()
    token = signed.json()["access_token"]
    with client.websocket_connect(f"/passwords/notifications/hub?access_token={token}") as ws:
        ws.send_text('{"protocol":"messagepack","version":1}\x1e')
        answer = ws.receive()
        assert (answer.get("text") or answer.get("bytes", b"").decode()).startswith("{")

    # Taken off Passwords: their vault is off at once, and Inbox won't sign them in; back on again.
    assert (
        owner.put("/settings/passwords", {"enabled": True, "who": "chosen", "people": []}).status_code == 200
    )
    assert sign_in_as_an_app(client, address, device).status_code >= 400
    assert client.get("/passwords/api/sync", headers=bearer).status_code == 401
    owner.put("/settings/passwords", {"enabled": True, "who": "everyone", "people": []})
    assert sign_in_as_an_app(client, address, device).status_code == 200

    # The server only ever had it encrypted.
    raw = b"".join(p.read_bytes() for p in (settings.folder / "passwords").rglob("*") if p.is_file())
    assert SECRET.encode() not in raw and b"Studio gate" not in raw and b"frontdesk" not in raw

    # Turned off: gone from the address (the data stays).
    owner.put("/settings/passwords", {"enabled": False, "who": "everyone", "people": []})
    assert client.get("/passwords/alive").status_code == 404


def test_a_vault_made_before_is_kept_when_signing_in_with_inbox(
    owner: Browser, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = my_box(owner)
    address = owner.get("/mail").json()["data"][0]["address"]
    client = owner.client
    # As before this version: email sign-up on the business's domain, confirmed in Inbox.
    made_before = passwords.environment

    def before(*args: Any) -> dict[str, str]:
        env = made_before(*args)
        env.update({"SIGNUPS_ALLOWED": "true", "SIGNUPS_DOMAINS_WHITELIST": address.split("@")[1]})
        return env

    monkeypatch.setattr(passwords, "environment", before)
    assert (
        owner.put("/settings/passwords", {"enabled": True, "who": "everyone", "people": []}).status_code
        == 200
    )
    sent = client.post(
        "/passwords/identity/accounts/register/send-verification-email",
        json={"email": address, "name": "Olive", "receiveMarketingEmails": False},
    )
    assert sent.status_code in (200, 204), sent.text
    token = re.search(r"token=([A-Za-z0-9._%-]+)", _mail_text(owner, box, "verify"))
    assert token
    device = Device(address, "an older master password, kept")
    made = client.post(
        "/passwords/identity/accounts/register/finish", json=device.registration(unquote(token.group(1)))
    )
    assert made.status_code in (200, 204), made.text

    # Now this version: the same vault, signed in with Inbox, still with its keys and password.
    monkeypatch.setattr(passwords, "environment", made_before)
    passwords.VAULTS.stop(settings)
    assert client.get("/passwords/alive").status_code == 200
    linked = sign_in_with_inbox(client)
    assert linked.get("Key"), linked
    assert sign_in_as_an_app(client, address, device).status_code == 200
