"""My Vault (vault.py, web/src/vault/core.ts): a person's own passwords.

The browser locks secrets before Inbox sees them, so these tests act as the browser does, with
the fixed example the web tests make and open too (web/test/vault-example.json): opening it here,
with Python's own Argon2id, HKDF and AES-GCM, checks both sides follow the same format.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient

from studioapps.inbox import mailboxes, vault
from studioapps.inbox.config import Settings
from studioapps.inbox.db import connect

from .conftest import Browser, Sink, sign_in
from .test_lifecycle import add_person

EXAMPLE = json.loads((Path(__file__).parents[2] / "web" / "test" / "vault-example.json").read_text())


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _open(key: bytes, sealed: str, ad: str) -> bytes:
    version, iv, body = sealed.split(".")
    assert version == "v1"
    return AESGCM(key).decrypt(_unb64(iv), _unb64(body), ad.encode())


def test_the_browsers_format_opens_here_too() -> None:
    """The example the browser code made opens with Python's own Argon2id, HKDF and AES-GCM."""
    from argon2.low_level import Type, hash_secret_raw

    kdf = EXAMPLE["keys"]["kdf"]
    by_passphrase = hash_secret_raw(
        EXAMPLE["passphrase"].encode(), _unb64(kdf["salt"]), time_cost=kdf["iterations"],
        memory_cost=kdf["memory"], parallelism=kdf["parallelism"], hash_len=32, type=Type.ID,
    )  # fmt: skip
    vault_key = _open(by_passphrase, EXAMPLE["keys"]["by_passphrase"], "inbox-myvault-v1:passphrase")
    by_code = HKDF(hashes.SHA256(), 32, _unb64(kdf["salt"]), b"inbox-myvault-v1:recovery").derive(
        EXAMPLE["recovery_code"].encode()
    )
    assert _open(by_code, EXAMPLE["keys"]["by_recovery"], "inbox-myvault-v1:recovery") == vault_key
    item = EXAMPLE["item"]
    plain = json.loads(_open(vault_key, item["secrets"], f"inbox-myvault-v1:item:{item['id']}"))
    assert plain == item["plain"]
    # Bound to its item: under another id it doesn't open.
    with pytest.raises(Exception):  # noqa: B017 (cryptography's InvalidTag)
        _open(vault_key, item["secrets"], "inbox-myvault-v1:item:vlt_someoneelse000000000")


def _example_item(name: str = "Studio gate") -> dict[str, Any]:
    return {
        "kind": "login", "name": name,
        "secrets": EXAMPLE["item"]["secrets"],
    }  # fmt: skip


@pytest.mark.stalwart
def test_my_vault_is_mine_alone(client: TestClient, owner: Browser, domain: str, settings: Settings) -> None:
    status = owner.get("/me/vault").json()
    assert status == {"set_up": False, "keys": None}
    item_id = EXAMPLE["item"]["id"]
    assert (
        owner.put("/me/vault/items", {"items": {item_id: _example_item()}}).status_code == 409
    )  # no keys yet
    made = owner.put("/me/vault/keys", EXAMPLE["keys"])
    assert made.status_code == 200, made.text
    assert owner.get("/me/vault").json() == {"set_up": True, "keys": EXAMPLE["keys"]}

    # Secrets must arrive locked: a plain password is refused, and so is a made-up id.
    plain = {**_example_item(), "secrets": "Gate-code-7730-Swan!"}
    assert owner.put("/me/vault/items", {"items": {item_id: plain}}).status_code == 422
    assert owner.put("/me/vault/items", {"items": {"x1": _example_item()}}).status_code == 422
    saved = owner.put("/me/vault/items", {"items": {item_id: _example_item()}})
    assert saved.status_code == 200, saved.text
    listed = owner.get("/me/vault/items").json()["data"]
    assert [(i["id"], i["name"], i["data"], i["secrets"]) for i in listed] == [
        (item_id, "Studio gate", {}, EXAMPLE["item"]["secrets"])
    ]
    # Only the name and kind may arrive readable: a username or website that isn't locked is refused.
    readable = {**_example_item(), "data": {"username": "frontdesk"}}
    refused = owner.put("/me/vault/items", {"items": {item_id: readable}})
    assert refused.status_code == 422 and "Reload Inbox" in refused.text

    # Nothing is readable in the database: not the secret, and not even the name (layer 1).
    raw = settings.database_path.read_bytes() + b"".join(
        p.read_bytes() for p in settings.database_path.parent.glob("*.db-wal")
    )
    for text in (b"Gate-code-7730-Swan!", b"Studio gate"):
        assert text not in raw, text

    # Someone else, even an owner, sees only their own (empty) vault: there's no way into another's.
    person = add_person(owner, "Ben Baker", role="owner")
    ben = sign_in(client, f"ben@{domain}", "a long enough password")
    assert ben.get("/me/vault").json()["set_up"] is False
    assert ben.put("/me/vault/keys", EXAMPLE["keys"]).status_code == 200
    assert ben.get("/me/vault/items").json()["data"] == []
    # An id already in someone else's vault can't be taken over.
    assert ben.put("/me/vault/items", {"items": {item_id: _example_item()}}).status_code == 409
    assert ben.delete(f"/me/vault/items/{item_id}").status_code == 404
    assert person["id"]

    olive = sign_in(client, "olive@owners.example", "correct horse battery")
    # A new passphrase: the keys are replaced; setting up again is refused once set up.
    relocked = {**EXAMPLE["keys"], "by_passphrase": EXAMPLE["keys"]["by_recovery"]}
    assert (
        olive.put("/me/vault/keys", relocked).json()["keys"]["by_passphrase"]
        == EXAMPLE["keys"]["by_recovery"]
    )
    assert olive.delete(f"/me/vault/items/{item_id}").status_code == 204
    assert olive.get("/me/vault/items").json()["data"] == []
    # Starting again (a lost passphrase and code) needs saying so.
    assert olive.post("/me/vault/start-again", {"confirm": "yes"}).status_code == 422
    assert olive.post("/me/vault/start-again", {"confirm": "delete my vault"}).json() == {"deleted": 0}
    assert olive.get("/me/vault").json()["set_up"] is False


@pytest.mark.stalwart
def test_older_items_are_locked_again(owner: Browser, settings: Settings) -> None:
    """Before 0.46.0 usernames and websites were readable here. They still open, the browser locks
    them, and one changed in the meantime isn't overwritten by that."""
    assert owner.put("/me/vault/keys", EXAMPLE["keys"]).status_code == 200
    ids = [EXAMPLE["item"]["id"], "vlt_changedmeanwhile00000"]
    for item_id in ids:
        assert owner.put("/me/vault/items", {"items": {item_id: _example_item()}}).status_code == 200
    old = {"url": "https://gate.example", "username": "frontdesk@example.com"}
    conn = connect(settings.database_path)
    try:
        for item_id in ids:
            sealed = vault._seal(settings, {**_example_item(), "data": old})
            conn.execute(
                "UPDATE vault_items SET sealed = ?, updated_at = '2026-12-30T00:00:00.000Z' WHERE id = ?",
                (sealed, item_id),
            )
        conn.commit()
    finally:
        conn.close()
    listed = owner.get("/me/vault/items").json()["data"]
    assert [i["data"] for i in listed] == [old, old]
    as_of = {i["id"]: i["updated_at"] for i in listed}

    assert (
        owner.put("/me/vault/items", {"items": {ids[1]: _example_item("Changed since")}}).status_code == 200
    )
    again = {i: _example_item() for i in ids} | {"vlt_deletedmeanwhile00000": _example_item()}
    as_of["vlt_deletedmeanwhile00000"] = "2026-12-30T00:00:00.000Z"
    assert owner.put("/me/vault/items", {"items": again, "as_of": as_of}).json() == {"saved": 1}
    now = {i["id"]: i for i in owner.get("/me/vault/items").json()["data"]}
    assert {i: (v["name"], v["data"]) for i, v in now.items()} == {
        ids[0]: ("Studio gate", {}),
        ids[1]: ("Changed since", {}),
    }


@pytest.mark.stalwart
def test_someone_leaving_can_take_their_passwords(
    client: TestClient, owner: Browser, domain: str, settings: Settings, server: Any, relay: Sink
) -> None:
    """Kept as long as their mail is; a one-off link to take them, emailed to their outside address;
    gone with the mailbox."""
    person = add_person(owner, "Lee Ver")
    lee = sign_in(client, f"lee@{domain}", "a long enough password")
    assert lee.put("/me/vault/keys", EXAMPLE["keys"]).status_code == 200
    assert lee.put("/me/vault/items", {"items": {EXAMPLE["item"]["id"]: _example_item()}}).status_code == 200
    olive = sign_in(client, "olive@owners.example", "correct horse battery")
    mine = olive.get("/auth/me").json()["mailbox"]["id"]
    assert olive.post(f"/users/{person['id']}/remove", {"forward_to": mine}).status_code == 204
    box = person["mailbox"]["id"]
    conn = connect(settings.database_path)
    try:
        # They sign in with their mailbox's own address, so there's nowhere else to send a link.
        assert not any("Take your passwords" in m["data"] for m in relay.messages)
        # Their vault is kept while their mail is.
        assert (
            conn.execute("SELECT COUNT(*) FROM vault_items WHERE mailbox_id = ?", (box,)).fetchone()[0] == 1
        )
        # Behind StudioHub they have an outside address: the link goes there.
        row = mailboxes.get(conn, box)
        token = vault.offer_export(settings, conn, row, "lee@home.example", row["delete_after"])
        assert token
        link = f"{settings.public_url}/p/vault/{token}"
        assert vault.send_export_link(settings, conn, "lee@home.example", link, row["delete_after"])
        sent = relay.wait_for("Take your passwords with you")
        assert sent["to"] == ["lee@home.example"]
        found = re.search(r"/p/vault/([A-Za-z0-9_-]+)", sent["data"].replace("=\r\n", "").replace("=\n", ""))
        assert found and found.group(1) == token

        # The page and its locked vault, without signing in; the secrets are still locked.
        client.cookies.clear()
        page = client.get(f"/p/vault/{token}")
        assert page.status_code == 200 and "My Vault passphrase" in page.text
        assert page.headers["cache-control"] == "no-store"
        data = client.get(f"/p/vault/{token}/data").json()
        assert data["keys"] == EXAMPLE["keys"]
        assert [i["secrets"] for i in data["items"]] == [EXAMPLE["item"]["secrets"]]
        assert client.get("/p/vault/export.js").status_code in (200, 404)  # 404 only before the web build
        # Downloaded: the link stops working.
        assert client.post(f"/p/vault/{token}/done").status_code == 204
        assert client.get(f"/p/vault/{token}").status_code == 404
        assert client.get(f"/p/vault/{token}/data").status_code == 404
        assert client.get("/p/vault/not-a-real-token-at-all-not-real-0000").status_code == 404

        # The mailbox goes: so does the vault.
        mailboxes.delete(server, conn, box)
        for table in ("vault_items", "vault_keys", "vault_exports"):
            assert (
                conn.execute(f"SELECT COUNT(*) FROM {table} WHERE mailbox_id = ?", (box,)).fetchone()[0] == 0
            )
    finally:
        conn.close()
