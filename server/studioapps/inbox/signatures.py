"""A person's signature for each address they send from.

The usual one (mail_prefs) goes under everything. An address can have its own instead, or none: a
person who answers sales@ or an address on another domain often signs those differently. They're
the person's own, on a shared mailbox's address too: each member signs as themselves.
"""

from __future__ import annotations

import sqlite3

from . import sanitize
from .db import now


def chosen(conn: sqlite3.Connection, mailbox_id: str) -> dict[str, str]:
    """The signatures that differ from the usual one, by lower-case address ("": none at all)."""
    rows = conn.execute("SELECT address, signature FROM signatures WHERE mailbox_id = ?", (mailbox_id,))
    return {r["address"]: r["signature"] for r in rows}


def cleaned(html: str) -> str:
    return sanitize.clean(html, show_remote=True)[0] if html.strip() else ""


def set_for(conn: sqlite3.Connection, mailbox_id: str, address: str, html: str | None) -> None:
    """Call inside a transaction. None goes back to the usual signature."""
    if html is None:
        conn.execute(
            "DELETE FROM signatures WHERE mailbox_id = ? AND address = ?", (mailbox_id, address.lower())
        )
        return
    conn.execute(
        "INSERT INTO signatures (mailbox_id, address, signature, updated_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (mailbox_id, address)"
        " DO UPDATE SET signature = excluded.signature, updated_at = excluded.updated_at",
        (mailbox_id, address.lower(), cleaned(html), now()),
    )
