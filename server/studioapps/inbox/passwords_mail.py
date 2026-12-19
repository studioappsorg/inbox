"""Vaultwarden's email (passwords.py), delivered by Inbox.

Vaultwarden sends its mail (confirm your address, a new sign-in, emergency access, two-step
sign-in codes) by SMTP to Inbox, on 127.0.0.1 only. Inbox puts each message straight into the
mailbox it's for, here, and nowhere else: mail to any other address is refused. So only someone
who can read a mailbox here can confirm an address and make a vault with it, and nothing about
the vault ever leaves the server by email.

Only people Passwords is on for get mail (everyone with their own mailbox, or the people the
owner chose); never teams' shared mailboxes.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from email import message_from_bytes
from email.policy import default as policy
from typing import Any

from .config import CURRENT_ACCOUNT, Settings, account
from .db import connect

log = logging.getLogger("inbox.passwords")

_servers: dict[int, Any] = {}
_lock = threading.Lock()
MAX_BYTES = 2_000_000


def recipient(conn: sqlite3.Connection, address: str) -> sqlite3.Row | None:
    """The person's mailbox for this address, if Passwords is on for them."""
    from . import mailboxes
    from .repositories import settings as stored

    chosen = stored.get_group(conn, "passwords", stored.Passwords)
    if not chosen.for_address(address):
        return None
    for row in conn.execute("SELECT * FROM mailboxes WHERE status = 'active' AND kind = 'person'"):
        if mailboxes.address_of(conn, row).lower() == address.lower():
            row_: sqlite3.Row = row
            return row_
    return None


def place(settings: Settings, address: str, raw: bytes) -> bool:
    """Put the message in the person's Inbox folder. False when it isn't for anyone here."""
    from . import mailboxes
    from .server import MailServer

    server: MailServer | None = _mail_server
    if server is None:
        return False
    conn = connect(settings.database_path)
    try:
        row = recipient(conn, address)
        if row is None:
            return False
        jmap = mailboxes.login(server, conn, row)
        inbox = next(
            f["id"]
            for f in jmap.one("Mailbox/get", {"accountId": jmap.account_id, "properties": ["role"]})["list"]
            if f.get("role") == "inbox"
        )
        blob = jmap.upload(jmap.account_id, raw, "message/rfc822")
        answer = jmap.one(
            "Email/import",
            {
                "accountId": jmap.account_id,
                "emails": {"m": {"blobId": blob["blobId"], "mailboxIds": {inbox: True}}},
            },
        )
        return "m" in (answer.get("created") or {})
    finally:
        conn.close()


_mail_server: Any = None


def use(server: Any) -> None:
    """The mail server to deliver with (set when Inbox starts)."""
    global _mail_server
    _mail_server = server


class _Handler:
    def __init__(self, settings: Settings, account_name: str | None) -> None:
        self.settings = settings
        self.account_name = account_name

    async def handle_RCPT(self, server: Any, session: Any, envelope: Any, address: str, options: Any) -> str:
        import asyncio

        found = await asyncio.to_thread(self._known, address)
        if not found:
            return "550 Not a mailbox here"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    def _known(self, address: str) -> bool:
        def check() -> bool:
            conn = connect(self.settings.database_path)
            try:
                return recipient(conn, address) is not None
            finally:
                conn.close()

        if self.account_name is None:
            return check()
        with account(self.account_name):
            return check()

    async def handle_DATA(self, server: Any, session: Any, envelope: Any) -> str:
        import asyncio

        raw = envelope.original_content or envelope.content
        if isinstance(raw, str):
            raw = raw.encode()
        if len(raw) > MAX_BYTES:
            return "552 Too big"
        # Vaultwarden's own messages only: one recognisable sender, nothing else relayed.
        parsed = message_from_bytes(raw, policy=policy)
        if not str(parsed.get("From", "")).lower().rstrip(">").endswith(f"@{self._domain()}"):
            return "550 Not from Passwords"
        delivered = 0
        for address in envelope.rcpt_tos:
            ok = await asyncio.to_thread(self._place, address, raw)
            delivered += int(ok)
        return "250 Delivered" if delivered else "550 Not delivered"

    def _domain(self) -> str:
        from .repositories import settings as stored

        def read() -> str:
            conn = connect(self.settings.database_path)
            try:
                return stored.get_group(conn, "mail", stored.MailDomain).domain.lower()
            finally:
                conn.close()

        if self.account_name is None:
            return read()
        with account(self.account_name):
            return read()

    def _place(self, address: str, raw: bytes) -> bool:
        try:
            if self.account_name is None:
                return place(self.settings, address, raw)
            with account(self.account_name):
                return place(self.settings, address, raw)
        except Exception as exc:
            log.warning("Couldn't deliver Passwords mail to %s: %s", address, exc)
            return False


def listen(settings: Settings, port: int) -> None:
    """Start taking Vaultwarden's mail on 127.0.0.1:port (once)."""
    from aiosmtpd.controller import Controller

    with _lock:
        if port in _servers:
            return
        controller = Controller(
            _Handler(settings, CURRENT_ACCOUNT.get()),
            hostname="127.0.0.1",
            port=port,
            data_size_limit=MAX_BYTES,
        )
        controller.start()
        _servers[port] = controller


def stop() -> None:
    with _lock:
        for controller in _servers.values():
            controller.stop()
        _servers.clear()
