"""Passwords (passwords.py): Vaultwarden behind Inbox, spoken to as the Bitwarden apps do.

Needs a Vaultwarden to run: INBOX_TEST_VAULTWARDEN_BIN (and INBOX_TEST_VAULTWARDEN_WEB, its web
vault). The test makes a vault the way the apps do (the key made from the master password here,
on "the device"), saves a login in it, and checks that the server only ever held it encrypted.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import time
import uuid
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, padding, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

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

    def registration(self, token: str) -> dict[str, Any]:
        enc, mac = stretch(self.key)
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_der = private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        private_der = private.private_bytes(
            serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        return {
            "email": self.email,
            "emailVerificationToken": token,
            "masterPasswordHash": self.hash,
            "masterPasswordHint": None,
            "userSymmetricKey": enc_string(self.user_key, enc, mac),
            "userAsymmetricKeys": {
                "publicKey": base64.b64encode(public_der).decode(),
                "encryptedPrivateKey": enc_string(private_der, self.enc, self.mac),
            },
            "kdf": 0,
            "kdfIterations": ITERATIONS,
        }

    def seal(self, text: str) -> str:
        return enc_string(text.encode(), self.enc, self.mac)


# ---------------------------------------------------------------------------- the test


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


def test_a_vault_made_and_used_as_the_apps_do(owner: Browser, settings: Any) -> None:
    box = my_box(owner)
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

    # Signing up: only an address here, confirmed by the email only its mailbox gets.
    outside = client.post(
        "/passwords/identity/accounts/register/send-verification-email",
        json={"email": "someone@elsewhere.test", "name": "Someone", "receiveMarketingEmails": False},
    )
    assert outside.status_code >= 400
    sent = client.post(
        "/passwords/identity/accounts/register/send-verification-email",
        json={"email": address, "name": "Olive", "receiveMarketingEmails": False},
    )
    assert sent.status_code in (200, 204), sent.text
    text = _mail_text(owner, box, "verify")
    token = re.search(r"token=([A-Za-z0-9._%-]+)", text)
    assert token, text[:500]
    from urllib.parse import unquote

    device = Device(address, "correct horse battery staple vault")
    made = client.post(
        "/passwords/identity/accounts/register/finish", json=device.registration(unquote(token.group(1)))
    )
    assert made.status_code in (200, 204), made.text

    # Signing in, as an app.
    signed = client.post(
        "/passwords/identity/connect/token",
        data={
            "grant_type": "password",
            "username": address,
            "password": device.hash,
            "scope": "api offline_access",
            "client_id": "cli",
            "deviceType": "8",
            "deviceIdentifier": str(uuid.uuid4()),
            "deviceName": "test",
        },
    )
    assert signed.status_code == 200, signed.text
    bearer = {"Authorization": f"Bearer {signed.json()['access_token']}"}
    me = client.get("/passwords/api/accounts/profile", headers=bearer).json()
    login = {
        "type": 1,
        "encryptedFor": me["id"],
        "name": device.seal("Studio gate"),
        "notes": None,
        "login": {"username": device.seal("frontdesk"), "password": device.seal(SECRET), "uris": None},
    }
    saved = client.post("/passwords/api/ciphers", json=login, headers=bearer)
    assert saved.status_code == 200, saved.text
    synced = client.get("/passwords/api/sync", headers=bearer).json()
    assert len(synced["ciphers"]) == 1

    # The web vault, and the apps' live notifications, come through Inbox's address too.
    page = client.get("/passwords/")
    assert page.status_code == 200 and "<html" in page.text.lower()
    token = signed.json()["access_token"]
    with client.websocket_connect(f"/passwords/notifications/hub?access_token={token}") as ws:
        ws.send_text('{"protocol":"messagepack","version":1}\x1e')
        answer = ws.receive()
        assert (answer.get("text") or answer.get("bytes", b"").decode()).startswith("{")

    # Taken off Passwords: their vault is off at once (signed out, and can't sign in); back on again.
    def sign_in() -> int:
        return client.post(
            "/passwords/identity/connect/token",
            data={"grant_type": "password", "username": address, "password": device.hash, "scope": "api offline_access",
                  "client_id": "cli", "deviceType": "8", "deviceIdentifier": str(uuid.uuid4()), "deviceName": "test"},
        ).status_code  # fmt: skip

    assert (
        owner.put("/settings/passwords", {"enabled": True, "who": "chosen", "people": []}).status_code == 200
    )
    assert sign_in() >= 400
    assert client.get("/passwords/api/sync", headers=bearer).status_code == 401
    owner.put("/settings/passwords", {"enabled": True, "who": "everyone", "people": []})
    assert sign_in() == 200

    # The server only ever had it encrypted.
    raw = b"".join(p.read_bytes() for p in (settings.folder / "passwords").rglob("*") if p.is_file())
    assert SECRET.encode() not in raw and b"Studio gate" not in raw and b"frontdesk" not in raw

    # Turned off: gone from the address (the data stays).
    owner.put("/settings/passwords", {"enabled": False, "who": "everyone", "people": []})
    assert client.get("/passwords/alive").status_code == 404
