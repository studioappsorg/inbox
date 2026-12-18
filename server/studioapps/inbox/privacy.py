"""Only I can read my mail (design §8.2; Inbox 0.13).

A person turns it on in My settings > Privacy. Their browser makes an OpenPGP key pair, locks the
private key with a passphrase only they know, and sends Inbox the public key and the locked
private key. From then on:

- the mail server encrypts every message delivered to them with the public key as it's stored
  (Stalwart's encryption at rest: `x:AccountSettings.encryptionAtRest`, Aes256, OpenPGP/MIME);
- Inbox encrypts what the mail server doesn't, the same way, before storing it: the copy of each
  message they send, their drafts, and (if they ask) the mail already there. Only the public key
  is needed for that, so Inbox never sees anything it couldn't already;
- their browser unlocks the private key with the passphrase and decrypts each message as it's
  opened. Inbox keeps the locked private key (it can't open it) so any computer they sign in on
  can do the same.

Subjects, senders and dates stay readable (as in Proton), so lists, search by them, rules and spam
filtering still work. Shared mailboxes can't use it: several people read them.
"""

from __future__ import annotations

import re
import sqlite3
import uuid
from email import message_from_bytes
from email.policy import SMTP
from typing import Any

from pysequoia import Cert, Tsk, encrypt

from .db import now, transaction
from .errors import ProblemError
from .mail import Box
from .stalwart.client import ADMIN_USING, Jmap, JmapError, set_result

STALWART = ("urn:ietf:params:jmap:core", "urn:stalwart:jmap")
MAIL = ("urn:ietf:params:jmap:core", "urn:ietf:params:jmap:mail")
ENCRYPTED = "multipart/encrypted"
DESCRIPTION = "Inbox: only I can read my mail"
_HEADER_END = re.compile(rb"\r?\n\r?\n")
# Headers that describe the body: they go inside the encrypted part, with it.
_BODY_HEADERS = ("content-type", "content-transfer-encoding", "content-disposition", "content-id",
                 "content-description", "mime-version")  # fmt: skip


def cert(armored: str) -> Cert:
    """The public key, checked: OpenPGP, and able to encrypt."""
    try:
        found = Cert.from_bytes(armored.encode())
    except Exception as exc:  # pysequoia raises plain exceptions
        raise ProblemError(422, "bad-key", "That isn't an OpenPGP key", str(exc)[:200]) from None
    if "PRIVATE KEY BLOCK" in armored:
        raise ProblemError(422, "bad-key", "That's a private key", "Send the public key here.")
    try:
        encrypt(recipients=[found], bytes=b"check")
    except Exception as exc:
        raise ProblemError(422, "bad-key", "That key can't encrypt", str(exc)[:200]) from None
    return found


def plain_armor(armored: str) -> str:
    """The key without armor headers (Comment:, Version:), which the mail server can't read."""
    out: list[str] = []
    in_headers = False
    for line in armored.replace("\r\n", "\n").split("\n"):
        if line.startswith("-----BEGIN "):
            out.append(line)
            in_headers = True
            continue
        if in_headers:
            if ": " in line:
                continue
            in_headers = False
            if line.strip():
                out.append("")
        out.append(line)
    return "\n".join(out).strip() + "\n"


def _private_matches(locked: str, fingerprint: str) -> None:
    """The locked private key is the one for this public key (checked without unlocking it)."""
    if "PRIVATE KEY BLOCK" not in locked:
        raise ProblemError(422, "bad-key", "That isn't an OpenPGP private key", None)
    try:
        found = Tsk.from_bytes(locked.encode()).extract_certificate()
    except Exception as exc:
        raise ProblemError(422, "bad-key", "That isn't an OpenPGP private key", str(exc)[:200]) from None
    if found.fingerprint.lower() != fingerprint.lower():
        raise ProblemError(422, "bad-key", "That private key doesn't go with this public key", None)


def row(conn: sqlite3.Connection, mailbox_id: str) -> sqlite3.Row | None:
    found: sqlite3.Row | None = conn.execute(
        "SELECT * FROM mail_keys WHERE mailbox_id = ?", (mailbox_id,)
    ).fetchone()
    return found


def encrypting(conn: sqlite3.Connection, mailbox_id: str) -> str | None:
    """The public key to encrypt this mailbox's mail with, while it's on."""
    found = row(conn, mailbox_id)
    return str(found["public_key"]) if found is not None and found["encrypting"] else None


def status(conn: sqlite3.Connection, b: Box) -> dict[str, Any]:
    found = row(conn, b.mailbox_id)
    if found is None:
        return {"on": False, "has_key": False}
    return {
        "on": bool(found["encrypting"]),
        "has_key": True,
        "fingerprint": found["fingerprint"],
        "since": found["created_at"],
        "existing": {
            "state": found["existing"],
            "done": found["existing_done"],
            "total": found["existing_total"],
        },
    }


def enabled(key_id: str) -> dict[str, Any]:
    """The mail server's setting for a mailbox that encrypts what arrives, with its public key.
    No header protection (RFC 9788): the message is encrypted just as Inbox's own reseal does it,
    which the browser opens."""
    return {
        "@type": "Enabled",
        "publicKey": key_id,
        "encryptOnAppend": True,
        "allowSpamTraining": False,
        "headerProtection": "none",
    }


def reapply(conn: sqlite3.Connection, admin: Jmap) -> int:
    """After the mail server's data was moved to a new version: every mailbox that encrypts its
    mail gets the setting back exactly as Inbox sets it. Returns how many."""
    rows = conn.execute(
        "SELECT k.server_key_id, m.server_id FROM mail_keys k JOIN mailboxes m ON m.id = k.mailbox_id"
        " WHERE k.encrypting = 1 AND k.server_key_id != '' AND m.server_id IS NOT NULL AND m.server_id != ''"
    ).fetchall()
    for key_id, server_id in rows:
        answer = admin.one(
            "x:Account/set",
            {"update": {str(server_id): {"encryptionAtRest": enabled(str(key_id))}}},
            ADMIN_USING,
        )
        set_result(answer, str(server_id), action="updated")
    return len(rows)


def _settings(b: Box, value: dict[str, Any]) -> None:
    answer = b.jmap.one(
        "x:AccountSettings/set",
        {"accountId": b.account, "update": {"singleton": {"encryptionAtRest": value}}},
        STALWART,
    )
    set_result(answer, "singleton", action="updated")


def turn_on(conn: sqlite3.Connection, b: Box, public_key: str, locked_private_key: str) -> dict[str, Any]:
    if b.shared:
        raise ProblemError(422, "shared", "Shared mailboxes can't use this", "Several people read them.")
    public = cert(public_key)
    _private_matches(locked_private_key, public.fingerprint)
    existing = row(conn, b.mailbox_id)
    if existing is not None and existing["fingerprint"].lower() != public.fingerprint.lower():
        raise ProblemError(
            409, "has-key", "There's a key already",
            "Mail is already encrypted with your key: turn it on again with that one (it's kept).",
        )  # fmt: skip
    made = b.jmap.one(
        "x:PublicKey/set",
        {
            "accountId": b.account,
            "create": {"k": {"description": DESCRIPTION, "key": plain_armor(public_key)}},
        },
        STALWART,
    )
    key_id = str(set_result(made, "k")["id"])
    _settings(b, enabled(key_id))
    with transaction(conn):
        if existing is None:
            conn.execute(
                "INSERT INTO mail_keys (mailbox_id, public_key, locked_private_key, fingerprint,"
                " server_key_id, encrypting, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    b.mailbox_id,
                    plain_armor(public_key),
                    locked_private_key,
                    public.fingerprint,
                    key_id,
                    now(),
                    now(),
                ),
            )
        else:
            conn.execute(
                "UPDATE mail_keys SET encrypting = 1, server_key_id = ?, updated_at = ? WHERE mailbox_id = ?",
                (key_id, now(), b.mailbox_id),
            )
    return status(conn, b)


def turn_off(conn: sqlite3.Connection, b: Box) -> dict[str, Any]:
    """New mail is stored readable again. Mail already encrypted stays so, and still opens with
    the passphrase, so the key is kept."""
    found = row(conn, b.mailbox_id)
    if found is None:
        return status(conn, b)
    _settings(b, {"@type": "Disabled"})
    with transaction(conn):
        conn.execute(
            "UPDATE mail_keys SET encrypting = 0, existing = CASE existing WHEN 'running' THEN 'not-started'"
            " ELSE existing END, updated_at = ? WHERE mailbox_id = ?",
            (now(), b.mailbox_id),
        )
    return status(conn, b)


def change_passphrase(conn: sqlite3.Connection, b: Box, locked_private_key: str) -> None:
    """The same private key, locked again with a new passphrase in the browser."""
    found = row(conn, b.mailbox_id)
    if found is None:
        raise ProblemError(404, "no-key", "There's no key yet", None)
    _private_matches(locked_private_key, found["fingerprint"])
    with transaction(conn):
        conn.execute(
            "UPDATE mail_keys SET locked_private_key = ?, updated_at = ? WHERE mailbox_id = ?",
            (locked_private_key, now(), b.mailbox_id),
        )


# ---------------------------------------------------------------------------- encrypting a message


def seal(raw: bytes, public_key: str) -> bytes | None:
    """The message as OpenPGP/MIME (RFC 3156), as the mail server makes them: its headers stay
    readable, and the body, with the headers that describe it, is encrypted. None when it's
    already encrypted."""
    message = message_from_bytes(raw, policy=SMTP)
    if message.get_content_type() == ENCRYPTED:
        return None
    split = _HEADER_END.search(raw)
    body = raw[split.end() :] if split else b""
    inner_headers = [
        f"{k}: {v}" for k, v in message.items() if k.lower() in _BODY_HEADERS and k.lower() != "mime-version"
    ]
    if not any(h.lower().startswith("content-type:") for h in inner_headers):
        inner_headers.insert(0, "Content-Type: text/plain; charset=us-ascii")
    inner = ("\r\n".join(inner_headers) + "\r\n\r\n").encode() + body
    armored = encrypt(recipients=[Cert.from_bytes(public_key.encode())], bytes=inner)
    if isinstance(armored, str):
        armored = armored.encode()
    armored = armored.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    boundary = f"inbox-{uuid.uuid4().hex}"
    outer = [f"{k}: {v}" for k, v in message.items() if k.lower() not in _BODY_HEADERS]
    outer += [
        "MIME-Version: 1.0",
        f'Content-Type: multipart/encrypted; protocol="application/pgp-encrypted"; boundary="{boundary}"',
    ]
    parts = (
        (
            f"OpenPGP/MIME message (encrypted by Inbox)\r\n\r\n--{boundary}\r\n"
            "Content-Type: application/pgp-encrypted\r\n\r\nVersion: 1\r\n\r\n"
            f"--{boundary}\r\n"
            'Content-Type: application/octet-stream; name="encrypted.asc"\r\n'
            'Content-Disposition: inline; filename="encrypted.asc"\r\n\r\n'
        ).encode()
        + armored
        + f"\r\n--{boundary}--\r\n".encode()
    )
    return (
        "\r\n".join(str(h).replace("\n", "\r\n") if "\r\n" not in str(h) else str(h) for h in outer)
        + "\r\n\r\n"
    ).encode() + parts


def reseal(b: Box, email_id: str, public_key: str) -> str:
    """Store a readable message again, encrypted, in the same folders with the same flags and
    date; the readable one goes. Returns its id (the same if it was already encrypted)."""
    got = b.jmap.one(
        "Email/get",
        {
            "accountId": b.account,
            "ids": [email_id],
            "properties": ["blobId", "mailboxIds", "keywords", "receivedAt"],
        },
        MAIL,
    )["list"]
    if not got:
        return email_id
    e = got[0]
    raw = b.jmap.download(b.account, str(e["blobId"]), "message.eml")
    sealed = seal(raw, public_key)
    if sealed is None:
        return email_id
    blob = b.jmap.upload(b.account, sealed, "message/rfc822")["blobId"]
    answer = b.jmap.one(
        "Email/import",
        {"accountId": b.account, "emails": {"e": {
            "blobId": blob, "mailboxIds": e["mailboxIds"], "keywords": e.get("keywords") or {},
            "receivedAt": e.get("receivedAt"),
        }}},
        MAIL,
    )  # fmt: skip
    created = (answer.get("created") or {}).get("e")
    if not created:
        raise JmapError("notCreated", str((answer.get("notCreated") or {}).get("e")))
    b.jmap.one("Email/set", {"accountId": b.account, "destroy": [email_id]}, MAIL)
    return str(created["id"])


def reseal_if_on(conn: sqlite3.Connection, b: Box, email_id: str | None) -> str | None:
    """After Inbox stores a message itself (a sent copy, a draft): encrypted, if it's on."""
    if not email_id or b.shared:
        return email_id
    public = encrypting(conn, b.mailbox_id)
    return reseal(b, email_id, public) if public else email_id


# ---------------------------------------------------------------------------- the mail already there


def start_existing(conn: sqlite3.Connection, b: Box) -> dict[str, Any]:
    found = row(conn, b.mailbox_id)
    if found is None or not found["encrypting"]:
        raise ProblemError(409, "off", "Turn it on first", None)
    total = int(b.jmap.one("Email/query", {"accountId": b.account, "calculateTotal": True, "limit": 1}, MAIL)
                .get("total") or 0)  # fmt: skip
    with transaction(conn):
        conn.execute(
            "UPDATE mail_keys SET existing = 'running', existing_done = 0, existing_total = ?,"
            " existing_cursor = '', existing_skip = 0, updated_at = ? WHERE mailbox_id = ?",
            (total, now(), b.mailbox_id),
        )
    return status(conn, b)


def existing_step(conn: sqlite3.Connection, b: Box, budget: int = 40) -> bool:
    """Encrypt up to `budget` readable messages, oldest first, from where the last step stopped.
    True when there's nothing left."""
    found = row(conn, b.mailbox_id)
    if found is None or found["existing"] != "running" or not found["encrypting"]:
        return True
    cursor, skip = found["existing_cursor"], int(found["existing_skip"])
    args: dict[str, Any] = {
        "accountId": b.account,
        "sort": [{"property": "receivedAt", "isAscending": True}],
        "position": skip,
        "limit": budget,
    }
    if cursor:
        args["filter"] = {"after": cursor}
    ids = b.jmap.one("Email/query", args, MAIL).get("ids") or []
    listed = (
        b.jmap.one(
            "Email/get",
            {"accountId": b.account, "ids": ids, "properties": ["id", "bodyStructure", "receivedAt"]},
            MAIL,
        )["list"]
        if ids
        else []
    )
    order = {email_id: n for n, email_id in enumerate(ids)}
    listed.sort(key=lambda e: order.get(e["id"], 0))
    sealed = 0
    for e in listed:
        if (e.get("bodyStructure") or {}).get("type") != ENCRYPTED:
            try:
                reseal(b, e["id"], found["public_key"])
                sealed += 1
            except JmapError:
                pass  # gone meanwhile, or the server refused it: left as it is
        at = str(e.get("receivedAt") or cursor)
        skip = skip + 1 if at == cursor else 1
        cursor = at
    finished = len(ids) < budget
    with transaction(conn):
        conn.execute(
            "UPDATE mail_keys SET existing_done = existing_done + ?, existing = ?, existing_cursor = ?,"
            " existing_skip = ?, updated_at = ? WHERE mailbox_id = ?",
            (sealed, "done" if finished else "running", cursor, skip, now(), b.mailbox_id),
        )
    return finished
