"""Passwords: sign in with Inbox (passwords_sso.py), as Vaultwarden and a browser use it.

No Vaultwarden needed here: the test plays Vaultwarden's part (test_passwords.py has the real one).
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from studioapps.inbox import passwords, passwords_sso
from studioapps.inbox.db import connect, transaction
from studioapps.inbox.repositories import settings as stored

from .conftest import Browser

pytestmark = pytest.mark.stalwart

BASE = "/_passwords_sso/install"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


@pytest.fixture
def on(owner: Browser, settings: Any, monkeypatch: pytest.MonkeyPatch) -> Browser:
    monkeypatch.setattr(passwords.VAULTS, "available", lambda _settings: True)
    conn = connect(settings.database_path)
    with transaction(conn):
        stored.put_group(conn, "passwords", stored.Passwords(enabled=True, who="everyone"))
    conn.close()
    return owner


def _start(client: Any, settings: Any, **change: str) -> tuple[Any, str, str]:
    verifier = secrets.token_urlsafe(40)
    params = {
        "client_id": "inbox",
        "redirect_uri": passwords_sso.vault_callback(settings),
        "response_type": "code",
        "scope": "openid email profile",
        "state": "st-123",
        "nonce": "n-456",
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
        **change,
    }
    answer = client.get("/api/v1/passwords/sso/authorize", params=params, follow_redirects=False)
    return answer, verifier, params["redirect_uri"]


def _token(
    client: Any, settings: Any, code: str, verifier: str, redirect: str, secret: str | None = None
) -> Any:
    secret = passwords_sso.client_secret(settings) if secret is None else secret
    basic = base64.b64encode(f"inbox:{secret}".encode()).decode()
    return client.post(
        f"{BASE}/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect,
        },
        headers={"Authorization": f"Basic {basic}"},
    )


def test_a_person_is_signed_in_to_their_vault_by_inbox(on: Browser, settings: Any) -> None:
    client = on.client
    mine = on.get("/me/passwords").json()
    assert mine["identifier"] == passwords_sso.IDENTIFIER and mine["for_me"]

    # What Vaultwarden reads first: from inside the container, as Inbox's own issuer.
    found = client.get(f"{BASE}/.well-known/openid-configuration").json()
    assert found["issuer"] == passwords_sso.issuer(settings) == f"http://127.0.0.1:8080{BASE}"
    assert found["authorization_endpoint"] == "https://inbox.example.test/api/v1/passwords/sso/authorize"
    keys = client.get(f"{BASE}/jwks").json()["keys"]

    # The browser, signed in to Inbox: straight back to the vault with a code, framable by Inbox.
    answer, verifier, redirect = _start(client, settings)
    assert answer.status_code == 302 and answer.headers["X-Frame-Options"] == "SAMEORIGIN"
    back = urlparse(answer.headers["location"])
    assert f"{back.scheme}://{back.netloc}{back.path}" == redirect
    code = parse_qs(back.query)["code"][0]
    assert parse_qs(back.query)["state"] == ["st-123"]

    # Vaultwarden, server to server: an ID token saying who they are, signed with Inbox's key.
    assert _token(client, settings, code, verifier, redirect, secret="wrong").status_code == 401
    answer, verifier, redirect = _start(client, settings)
    code = parse_qs(urlparse(answer.headers["location"]).query)["code"][0]
    assert _token(client, settings, code, "not-the-verifier", redirect).json()["error"] == "invalid_grant"
    answer, verifier, redirect = _start(client, settings)
    code = parse_qs(urlparse(answer.headers["location"]).query)["code"][0]
    tokens = _token(client, settings, code, verifier, redirect)
    assert tokens.status_code == 200, tokens.text
    assert _token(client, settings, code, verifier, redirect).json()["error"] == "invalid_grant"  # once only

    head, body, sig = tokens.json()["id_token"].split(".")
    header = json.loads(_unb64(head))
    claims = json.loads(_unb64(body))
    key = next(k for k in keys if k["kid"] == header["kid"])
    public = rsa.RSAPublicNumbers(
        int.from_bytes(_unb64(key["e"]), "big"), int.from_bytes(_unb64(key["n"]), "big")
    ).public_key()
    public.verify(_unb64(sig), f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    address = on.get("/mail").json()["data"][0]["address"]
    assert header["alg"] == "RS256"
    assert claims["iss"] == found["issuer"] and claims["aud"] == "inbox" and claims["nonce"] == "n-456"
    assert claims["email"] == address and claims["email_verified"] is True

    who = client.get(f"{BASE}/userinfo", headers={"Authorization": f"Bearer {tokens.json()['access_token']}"})
    assert who.json()["email"] == address
    assert client.get(f"{BASE}/userinfo", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_only_this_vault_and_only_people_passwords_is_on_for(on: Browser, settings: Any) -> None:
    client = on.client
    # Another address to come back to: refused here, and the browser isn't sent there.
    answer, _, _ = _start(client, settings, redirect_uri="https://evil.example/cb")
    assert answer.status_code == 400 and "location" not in answer.headers
    answer, _, _ = _start(client, settings, client_id="someone-else")
    assert answer.status_code == 400

    # Passwords taken off them: the vault is told no.
    conn = connect(settings.database_path)
    with transaction(conn):
        stored.put_group(conn, "passwords", stored.Passwords(enabled=True, who="chosen", people=[]))
    conn.close()
    answer, _, _ = _start(client, settings)
    assert parse_qs(urlparse(answer.headers["location"]).query)["error"] == ["access_denied"]

    # Not signed in to Inbox: Inbox's sign-in first, which brings them back here afterwards.
    client.cookies.clear()
    answer, _, _ = _start(client, settings)
    assert answer.status_code == 302
    then = parse_qs(urlparse(answer.headers["location"]).query)["then"][0]
    assert then.startswith("/api/v1/passwords/sso/authorize?") and "state=st-123" in then

    # Vaultwarden's own calls only for this install.
    assert client.get("/_passwords_sso/other/.well-known/openid-configuration").status_code == 404


def test_the_vault_signs_in_with_inbox_and_no_one_makes_an_account(settings: Any) -> None:
    env = passwords.environment(settings, passwords.Ports(8095, 8096), "shop.test", "Shop")
    assert env["SSO_ENABLED"] == "true" and env["SSO_ONLY"] == "false"
    assert env["SSO_AUTHORITY"] == f"http://127.0.0.1:8080{BASE}"
    assert env["SSO_CLIENT_SECRET"] == passwords_sso.client_secret(settings)
    assert env["SIGNUPS_ALLOWED"] == "false" and "SIGNUPS_DOMAINS_WHITELIST" not in env
    assert env["SSO_SIGNUPS_MATCH_EMAIL"] == "true" and env["SSO_ALLOW_UNKNOWN_EMAIL_VERIFICATION"] == "false"
    # The signing key and secret are Inbox's, beside the vault's folder, not in it.
    assert not any("sso" in p.name for p in (settings.folder / "passwords").rglob("*"))
