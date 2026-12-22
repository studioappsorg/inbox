"""Telling people things, by putting a message straight into their Inbox.

Inbox's own notices (a mailbox nearly full, a mailbox about to be deleted, an export ready)
don't need sending: Inbox places them in the mailbox directly (JMAP Email/import), from
postmaster@ the business's domain. So they arrive even before sending is set up. They're in
the business's look, like the rest of Studio Apps' email (emaillook.py), with the plain text kept.
"""

from __future__ import annotations

import logging
import sqlite3
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from . import email_design, mailboxes, outbound
from .repositories import settings as stored
from .server import MailServer, NotReady
from .stalwart.client import JmapError, MailServerDown

log = logging.getLogger("inbox")


def deliver(
    server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, key: str, values: dict[str, str]
) -> bool:
    """Place a notice, from the owner's template `key` (email_design.py), in the mailbox's Inbox
    folder. False (logged) when it couldn't be."""
    person = conn.execute("SELECT name FROM users WHERE id = ?", (row["user_id"],)).fetchone()
    filled = {"name": (person["name"] if person else "") or "there", **values}
    return place(server, conn, row, email_design.render(conn, server.settings, key, filled, carry_logo=True))


def place(
    server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, rendered: email_design.Rendered
) -> bool:
    """Place a finished email in the mailbox's Inbox folder (a notice, or a test of one)."""
    mail = stored.get_group(conn, "mail", stored.MailDomain)
    sender = email_design.brand(conn, server.settings).name
    message = EmailMessage()
    message["From"] = formataddr((sender, f"postmaster@{mail.domain or 'localhost'}"))
    message["To"] = mailboxes.address_of(conn, row)
    message["Subject"] = rendered.subject
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid(domain=mail.domain or "localhost")
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(rendered.text)
    message.add_alternative(rendered.html, subtype="html")
    outbound.add_pictures(message, rendered.pictures)
    try:
        jmap = mailboxes.login(server, conn, row)
        account = jmap.account_id
        inbox = next(
            f["id"]
            for f in jmap.one("Mailbox/get", {"accountId": account, "properties": ["role"]})["list"]
            if f.get("role") == "inbox"
        )
        blob = jmap.upload(account, message.as_bytes(), "message/rfc822")
        answer = jmap.one(
            "Email/import",
            {"accountId": account, "emails": {"n": {"blobId": blob["blobId"], "mailboxIds": {inbox: True}}}},
        )
        return "n" in (answer.get("created") or {})
    except (JmapError, MailServerDown, StopIteration, NotReady) as exc:
        log.warning("Couldn't place a notice in %s: %s", row["local_part"], exc)
        return False


def owners(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT m.* FROM mailboxes m JOIN users u ON u.id = m.user_id"
        " WHERE u.role = 'owner' AND u.active = 1 AND m.status = 'active' AND m.kind = 'person'"
    ).fetchall()


def to_owners(server: MailServer, conn: sqlite3.Connection, key: str, values: dict[str, str]) -> int:
    return sum(deliver(server, conn, row, key, values) for row in owners(conn))
