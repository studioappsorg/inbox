"""My Vault: a person's own passwords, in Inbox (Vault-Design.md §4, in the passwords repo).

Two layers:

- **Layer 2, the person's browser** (web/src/vault/core.ts): each item's secrets (passwords, PINs,
  card numbers, anything marked hidden) are locked there with a key only the person's passphrase or
  recovery code opens. Inbox never sees the passphrase, the code, the key or the secrets.
- **Layer 1, here**: everything is sealed again with Inbox's own key (secretbox.py), the one kept
  beside the data and never in the database, so a copied database alone opens nothing.

It's the person's alone: only they can reach it, owners have no settings for it and no way in, and
nobody can recover it for them. It belongs to their own mailbox, so it follows the same retention as
their mail: when the mailbox is deleted, so is the vault. When a mailbox is set to be deleted (its
person has left), they're emailed a one-off link to take their passwords with them (`offer_export`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import mailboxes, secretbox
from .config import Settings
from .db import now, transaction
from .errors import ProblemError

log = logging.getLogger("inbox")

ITEM_ID = re.compile(r"^vlt_[A-Za-z0-9_-]{16,40}$")
SEALED = re.compile(r"^v1\.[A-Za-z0-9_-]{16}\.[A-Za-z0-9_-]{22,65536}$")
"""What the browser sends for anything it locked (core.ts): "v1." iv "." ciphertext."""

MAX_ITEMS = 5000
KINDS = ("login", "bank", "card", "note", "wifi")


class Kdf(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Literal["argon2id"]
    memory: int = Field(ge=19456, le=1048576)
    iterations: int = Field(ge=2, le=20)
    parallelism: int = Field(ge=1, le=8)
    salt: str = Field(pattern=r"^[A-Za-z0-9_-]{22,64}$")


class Keys(BaseModel):
    """The vault key, locked twice in the browser: by the passphrase and by the recovery code."""

    model_config = ConfigDict(extra="forbid")
    kdf: Kdf
    by_passphrase: str = Field(pattern=SEALED.pattern, max_length=200)
    by_recovery: str = Field(pattern=SEALED.pattern, max_length=200)


class Item(BaseModel):
    """One item. `data`: what's not secret (name, website, username, bank details, notes),
    readable here. `secrets`: locked in the browser; Inbox can't read them."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["login", "bank", "card", "note", "wifi"]
    name: str = Field(min_length=1, max_length=200)
    data: dict[str, str] = Field(default_factory=dict)
    secrets: str = Field(default="", max_length=65536)

    @field_validator("data")
    @classmethod
    def _data(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 40 or any(len(k) > 60 or len(v) > 10000 for k, v in value.items()):
            raise ValueError("Too many fields, or a field too long")
        return value

    @field_validator("secrets")
    @classmethod
    def _secrets(cls, value: str) -> str:
        if value and not SEALED.match(value):
            raise ValueError("Secrets must be locked in the browser first")
        return value


# ---------------------------------------------------------------------------- whose vault


def own_mailbox(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    """The person's own mailbox, which their vault belongs to."""
    row = mailboxes.of_user(conn, user_id)
    if row is None or row["kind"] != "person" or row["status"] != "active":
        raise ProblemError(
            409,
            "no-mailbox",
            "My Vault needs your mailbox",
            "It's kept with your mail, so it needs a mailbox first.",
        )
    return row


def _seal(settings: Settings, value: dict[str, Any]) -> str:
    return secretbox.seal(settings.secrets_dir, json.dumps(value, separators=(",", ":")))


def _unseal(settings: Settings, sealed: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(secretbox.unseal(settings.secrets_dir, sealed))
    return found


# ---------------------------------------------------------------------------- keys


def keys(settings: Settings, conn: sqlite3.Connection, mailbox_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT sealed FROM vault_keys WHERE mailbox_id = ?", (mailbox_id,)).fetchone()
    return _unseal(settings, row["sealed"]) if row else None


def set_keys(
    settings: Settings, conn: sqlite3.Connection, mailbox_id: str, given: Keys, *, first: bool
) -> None:
    """The vault's keys: made (first), or locked again with a new passphrase. Inbox can't check a
    new lock opens the same vault key (it can't open either); a wrong one only locks its person
    out of their own vault, which their recovery code undoes."""
    sealed = _seal(settings, given.model_dump())
    with transaction(conn):
        have = conn.execute("SELECT 1 FROM vault_keys WHERE mailbox_id = ?", (mailbox_id,)).fetchone()
        if first and have:
            raise ProblemError(409, "vault-exists", "Your vault is already set up")
        if not first and not have:
            raise ProblemError(409, "no-vault", "Set up your vault first")
        if have:
            conn.execute(
                "UPDATE vault_keys SET sealed = ?, updated_at = ? WHERE mailbox_id = ?",
                (sealed, now(), mailbox_id),
            )
        else:
            conn.execute(
                "INSERT INTO vault_keys (mailbox_id, sealed, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (mailbox_id, sealed, now(), now()),
            )


def start_again(conn: sqlite3.Connection, mailbox_id: str) -> int:
    """Everything in the vault deleted, keys too: for a person who has lost both their passphrase
    and their recovery code. Returns how many items went."""
    with transaction(conn):
        count = conn.execute("DELETE FROM vault_items WHERE mailbox_id = ?", (mailbox_id,)).rowcount
        conn.execute("DELETE FROM vault_keys WHERE mailbox_id = ?", (mailbox_id,))
        conn.execute("DELETE FROM vault_exports WHERE mailbox_id = ?", (mailbox_id,))
    return int(count)


# ---------------------------------------------------------------------------- items


def _view(settings: Settings, row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], **_unseal(settings, row["sealed"]), "created_at": row["created_at"],
            "updated_at": row["updated_at"]}  # fmt: skip


def items(settings: Settings, conn: sqlite3.Connection, mailbox_id: str) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM vault_items WHERE mailbox_id = ?", (mailbox_id,)).fetchall()
    return sorted((_view(settings, r) for r in rows), key=lambda i: str(i.get("name", "")).lower())


def _needs_keys(conn: sqlite3.Connection, mailbox_id: str) -> None:
    if not conn.execute("SELECT 1 FROM vault_keys WHERE mailbox_id = ?", (mailbox_id,)).fetchone():
        raise ProblemError(409, "no-vault", "Set up your vault first")


def put_items(settings: Settings, conn: sqlite3.Connection, mailbox_id: str, given: dict[str, Item]) -> int:
    """Items added or changed, by the ids the browser made. Another vault's id is refused."""
    _needs_keys(conn, mailbox_id)
    for item_id in given:
        if not ITEM_ID.match(item_id):
            raise ProblemError(422, "bad-id", "Not an item id")
    with transaction(conn):
        count = conn.execute(
            "SELECT COUNT(*) FROM vault_items WHERE mailbox_id = ?", (mailbox_id,)
        ).fetchone()[0]
        for item_id, item in given.items():
            sealed = _seal(settings, item.model_dump())
            have = conn.execute("SELECT mailbox_id FROM vault_items WHERE id = ?", (item_id,)).fetchone()
            if have is not None and have["mailbox_id"] != mailbox_id:
                raise ProblemError(409, "taken", "That item id is taken")
            if have is not None:
                conn.execute(
                    "UPDATE vault_items SET sealed = ?, updated_at = ? WHERE id = ?", (sealed, now(), item_id)
                )
                continue
            count += 1
            if count > MAX_ITEMS:
                raise ProblemError(422, "too-many", f"My Vault holds up to {MAX_ITEMS} items")
            conn.execute(
                "INSERT INTO vault_items (id, mailbox_id, sealed, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (item_id, mailbox_id, sealed, now(), now()),
            )
    return len(given)


def delete_item(conn: sqlite3.Connection, mailbox_id: str, item_id: str) -> None:
    with transaction(conn):
        gone = conn.execute(
            "DELETE FROM vault_items WHERE id = ? AND mailbox_id = ?", (item_id, mailbox_id)
        ).rowcount
    if not gone:
        raise ProblemError(404, "not-found", "No such item")


# ---------------------------------------------------------------------------- leaving: a one-off export


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def offer_export(
    settings: Settings, conn: sqlite3.Connection, mailbox: sqlite3.Row, to: str, until: str
) -> str | None:
    """A mailbox set to be deleted: if its person has passwords in My Vault, a one-off link to take
    them with them, valid until the mailbox goes. Returns the link's token (None: nothing to offer).
    Sending it (to their outside address) is the caller's (mailboxes.start_forwarding)."""
    has = conn.execute("SELECT 1 FROM vault_items WHERE mailbox_id = ? LIMIT 1", (mailbox["id"],)).fetchone()
    if not has or not to:
        return None
    token = secrets.token_urlsafe(32)
    with transaction(conn):
        conn.execute("DELETE FROM vault_exports WHERE mailbox_id = ?", (mailbox["id"],))
        conn.execute(
            "INSERT INTO vault_exports (token_hash, mailbox_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (_hash(token), mailbox["id"], until, now()),
        )
    return token


def export_for(
    settings: Settings, conn: sqlite3.Connection, token: str, *, use: bool
) -> dict[str, Any] | None:
    """What a one-off export link opens: the vault's locked keys and its items (secrets still locked:
    the page opens them with the person's passphrase, in their browser). `use`: this is the
    download, after which the link no longer works. None: no such link, used, or expired."""
    row = conn.execute("SELECT * FROM vault_exports WHERE token_hash = ?", (_hash(token),)).fetchone()
    if row is None or row["used_at"] or datetime.fromisoformat(row["expires_at"]) <= datetime.now(UTC):
        return None
    found = keys(settings, conn, row["mailbox_id"])
    if found is None:
        return None
    if use:
        with transaction(conn):
            taken = conn.execute(
                "UPDATE vault_exports SET used_at = ? WHERE token_hash = ? AND used_at IS NULL",
                (now(), row["token_hash"]),
            ).rowcount
        if not taken:
            return None
    return {"keys": found, "items": items(settings, conn, row["mailbox_id"])}


def send_export_link(settings: Settings, conn: sqlite3.Connection, to: str, link: str, until: str) -> bool:
    """Email the one-off link to the person's outside address, through the business's sending
    (Inbox's relay, or StudioHub's). False (logged) when it couldn't be sent."""
    from studioapps.mail import HubSender, MailError, Message, SmtpSender

    from . import emaillook
    from .repositories import settings as stored

    look = emaillook.look(conn)
    domain = stored.get_group(conn, "mail", stored.MailDomain).domain or "localhost"
    business = look.name or "your workplace"
    text = (
        f"Your mailbox at {business} is closing on {until[:10]}. The passwords you kept in My Vault "
        "go with it, so here's a one-off link to take them with you.\n\n"
        f"{link}\n\n"
        "Open it and enter your My Vault passphrase: your passwords are opened on your own device and "
        "saved as a file you can import into another password manager. Nobody at "
        f"{business} can open them.\n\n"
        "The link works once, until your mailbox closes."
    )
    message = Message(
        to=to, subject="Take your passwords with you", text=text,
        html=emaillook.page(look, text, button="Take my passwords"),
        from_name=f"{business} Inbox", from_email=f"postmaster@{domain}",
    )  # fmt: skip
    relay = stored.get_group(conn, "relay", stored.Relay)
    try:
        if relay.configured:
            SmtpSender(relay.host, relay.port, relay.security, relay.username, relay.password).send(message)
        elif settings.hub and settings.hub_url and settings.app_credential:
            hub = HubSender(settings.hub_url, "inbox", settings.account_name or "", settings.app_credential)
            hub.send(message)
        else:
            log.warning("No way to send the My Vault export link to %s: sending isn't set up", to)
            return False
    except MailError as exc:
        log.warning("Couldn't send the My Vault export link to %s: %s", to, exc)
        return False
    return True
