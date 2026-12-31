"""Sending a notification to a browser or installed app (Web Push), from this server.

The browser gives its own address at its maker's push service (Apple, Google, Mozilla or
Microsoft) and a public key. What's sent is encrypted for that key (RFC 8291, RFC 8188), so the
service passes it on without being able to read it, and signed with this install's own key (VAPID,
RFC 8292), so nobody else can send to it. There's no account with anyone, and nothing to pay.

The message is Apple's declarative format, which newer Apple devices show by themselves and the
service worker (web/src/pwa/sw.js) reads everywhere else.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_pem_private_key,
)

from .config import Settings
from .secretbox import read_or_make

log = logging.getLogger("inbox")

SERVICES = re.compile(
    r"^(fcm\.googleapis\.com|([a-z0-9-]+\.)*push\.apple\.com|([a-z0-9-]+\.)*push\.services\.mozilla\.com"
    r"|([a-z0-9-]+\.)*notify\.windows\.com)$"
)
"""The push services browsers use. The address comes from the browser, so anything else is refused:
otherwise this server could be made to call addresses of someone's choosing."""

KEEP_FOR = 24 * 3600
"""How long the push service holds a message for a device that's off."""
MAX_TEXT = 180


class Gone(Exception):
    """The device no longer wants notifications (turned off, or the app was removed)."""


class NotSent(Exception):
    """The push service didn't take it."""


@dataclass(frozen=True, slots=True)
class Subscription:
    endpoint: str
    p256dh: str
    auth: str


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def problem(sub: Subscription) -> str | None:
    """Why this can't be a browser's subscription, or None."""
    at = urlsplit(sub.endpoint)
    try:
        port = at.port
    except ValueError:
        return "Not a push address"
    if (
        at.scheme != "https"
        or port not in (None, 443)
        or at.username
        or not SERVICES.match(at.hostname or "")
    ):
        return "Not a push service Inbox knows"
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(sub.p256dh))
        if len(unb64(sub.auth)) != 16:
            return "Not a push key"
    except ValueError:
        return "Not a push key"
    return None


# ---------------------------------------------------------------------------- this install's key


def _new_key() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def signing_key(settings: Settings) -> ec.EllipticCurvePrivateKey:
    """Made once and kept with the other secrets, so backups have it: with another key, every
    device would have to turn notifications on again."""
    path = settings.secrets_dir / "push.key"
    key = load_pem_private_key(read_or_make(path, None if path.exists() else _new_key()), None)
    assert isinstance(key, ec.EllipticCurvePrivateKey)
    return key


def _point(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def public_key(settings: Settings) -> str:
    """What the browser subscribes with (applicationServerKey)."""
    return b64(_point(signing_key(settings).public_key()))


def _authorization(settings: Settings, endpoint: str) -> str:
    key = signing_key(settings)
    at = urlsplit(endpoint)
    ours = settings.public_url
    claims = {
        "aud": f"{at.scheme}://{at.netloc}",
        "exp": int(time.time()) + 12 * 3600,
        "sub": ours if ours.startswith("https://") else "mailto:postmaster@localhost",
    }
    signing = ".".join(
        b64(json.dumps(part, separators=(",", ":")).encode())
        for part in ({"typ": "JWT", "alg": "ES256"}, claims)
    )
    r, s = decode_dss_signature(key.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
    token = f"{signing}.{b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    return f"vapid t={token}, k={b64(_point(key.public_key()))}"


# ---------------------------------------------------------------------------- encrypting


def encrypt(
    sub: Subscription, plain: bytes, *, ours: ec.EllipticCurvePrivateKey | None = None, salt: bytes = b""
) -> bytes:
    """RFC 8291: only the device can open it. `ours` and `salt` are new for every message; they're
    given only to check this against the RFC's own example."""
    ours = ours or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    theirs_raw = unb64(sub.p256dh)
    theirs = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs_raw)
    ours_raw = _point(ours.public_key())

    def derive(secret: bytes, with_salt: bytes, info: bytes, length: int) -> bytes:
        return HKDF(hashes.SHA256(), length, with_salt, info).derive(secret)

    shared = ours.exchange(ec.ECDH(), theirs)
    secret = derive(shared, unb64(sub.auth), b"WebPush: info\0" + theirs_raw + ours_raw, 32)
    key = derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(secret, salt, b"Content-Encoding: nonce\0", 12)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(ours_raw)]) + ours_raw
    return header + AESGCM(key).encrypt(nonce, plain + b"\x02", None)


# ---------------------------------------------------------------------------- sending


def message(title: str, body: str, link: str, *, tag: str = "", badge: int | None = None) -> bytes:
    note: dict[str, Any] = {"title": title[:MAX_TEXT], "body": body[:MAX_TEXT], "navigate": link}
    if tag:
        note["tag"] = tag
    if badge is not None:
        note["app_badge"] = str(badge)
    return json.dumps({"web_push": 8030, "notification": note}, ensure_ascii=False).encode()


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any, **__: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def post(endpoint: str, body: bytes, headers: dict[str, str]) -> tuple[int, str]:
    """(status, what it said). Its own function so tests can stand in for the push service."""
    request = urllib.request.Request(endpoint, data=body, method="POST", headers=headers)
    try:
        with _opener.open(request, timeout=20) as answer:
            return int(answer.status), ""
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read(300).decode(errors="replace")


def send(settings: Settings, sub: Subscription, body: bytes, *, waits: tuple[float, ...] = (2, 10)) -> None:
    """Send it, trying again for a moment if the service is busy. Gone: forget the device."""
    if why := problem(sub):
        raise NotSent(why)
    host = urlsplit(sub.endpoint).hostname
    for wait in (*waits, None):
        try:
            status, said = post(
                sub.endpoint,
                encrypt(sub, body),
                {
                    "Authorization": _authorization(settings, sub.endpoint),
                    "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream",
                    "TTL": str(KEEP_FOR),
                    "Urgency": "high",
                },
            )
        except OSError as exc:
            status, said = 0, str(exc)
        if 200 <= status < 300:
            return
        if status in (404, 410):
            raise Gone
        if wait is None or (status and status != 429 and status < 500):
            raise NotSent(f"{host} answered {status or 'nothing'}: {said}")
        time.sleep(wait)
