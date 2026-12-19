"""The name people see on mail from each of a mailbox's addresses.

A person with addresses on more than one domain (jane@bakery.com.au, jane@cakes.com) often wants a
different name on each ("Jane at the Bakery", "Cakes by Jane"). Each address can have its own; one
without keeps the usual name: the person's own for their mailbox, the mailbox's for a shared one.
"""

from __future__ import annotations

import sqlite3

from .db import now
from .mail import Box

MAX_NAME = 100


def usual(b: Box, person_name: str) -> str:
    """The name an address has when none was chosen for it."""
    return b.name if b.shared else person_name


def chosen(conn: sqlite3.Connection, mailbox_id: str) -> dict[str, str]:
    """The names chosen for this mailbox's addresses, by lower-case address."""
    rows = conn.execute("SELECT address, name FROM sender_names WHERE mailbox_id = ?", (mailbox_id,))
    return {r["address"]: r["name"] for r in rows}


def all_names(conn: sqlite3.Connection, b: Box, person_name: str) -> dict[str, str]:
    """Every address the mailbox can send From, with the name mail from it shows."""
    picked = chosen(conn, b.mailbox_id)
    fallback = usual(b, person_name)
    return {a: picked.get(a.lower(), fallback) for a in (b.address, *b.aliases)}


def name_for(conn: sqlite3.Connection, b: Box, address: str, person_name: str) -> str:
    row = conn.execute(
        "SELECT name FROM sender_names WHERE mailbox_id = ? AND address = ?", (b.mailbox_id, address.lower())
    ).fetchone()
    return str(row["name"]) if row else usual(b, person_name)


def set_name(conn: sqlite3.Connection, mailbox_id: str, address: str, name: str) -> None:
    """Call inside a transaction. An empty name goes back to the usual one."""
    name = " ".join(name.split())[:MAX_NAME]
    if not name:
        conn.execute(
            "DELETE FROM sender_names WHERE mailbox_id = ? AND address = ?", (mailbox_id, address.lower())
        )
        return
    conn.execute(
        "INSERT INTO sender_names (mailbox_id, address, name, updated_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (mailbox_id, address)"
        " DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at",
        (mailbox_id, address.lower(), name, now()),
    )
