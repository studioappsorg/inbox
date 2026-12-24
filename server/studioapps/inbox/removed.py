"""Addresses people no longer use but that can't be given to anyone yet, and freeing them (owners).

An address stays taken while:

- its person was removed, and their mailbox is still being forwarded (90 days) or, behind
  StudioHub, is switched off with its mail kept; the mailbox's other addresses stay with it;
- it was chosen for someone invited from StudioHub who hasn't accepted (30 days).

Freeing a mailbox's own address deletes the mailbox and all its mail. Freeing one of its other
addresses, or an invitation's, deletes nothing else.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import domains, mailboxes
from .db import now, transaction
from .errors import ProblemError, not_found
from .repositories import settings as stored
from .server import MailServer

_GONE = (
    "SELECT m.* FROM mailboxes m LEFT JOIN users u ON u.id = m.user_id WHERE m.kind = 'person'"
    " AND (m.status = 'forwarding' OR (m.status = 'disabled' AND coalesce(u.active, 0) = 0))"
    " ORDER BY m.local_part"
)


def _invited(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT h.*, d.name AS domain FROM held_addresses h JOIN domains d ON d.id = h.domain_id"
        " WHERE h.local_part != '' AND h.held_until > ? ORDER BY h.local_part",
        (now(),),
    ).fetchall()


def listed(conn: sqlite3.Connection, used: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """`kind`: mailbox (freeing it deletes its mail), alias (another address of one) or invited."""
    found: list[dict[str, Any]] = []
    for row in conn.execute(_GONE).fetchall():
        own, *others = mailboxes.addresses_of(conn, row)
        base = {
            "name": row["display_name"],
            "mailbox": own,
            "mailbox_id": row["id"],
            "status": row["status"],
            "until": row["delete_after"],
        }
        size = (used or {}).get(str(row["server_id"])) if row["server_id"] else None
        found.append({"address": own, "kind": "mailbox", **base, "used_bytes": size})
        found += [
            {"address": a, "kind": "alias", **base, "used_bytes": None}
            for a in others
            if a.partition("@")[0] not in domains.RESERVED_ALIASES
        ]
    found += [
        {
            "address": f"{r['local_part']}@{r['domain']}",
            "kind": "invited",
            "name": "",
            "mailbox": None,
            "mailbox_id": None,
            "status": "invited",
            "until": r["held_until"],
            "used_bytes": None,
        }
        for r in _invited(conn)
    ]
    return found


def free(server: MailServer, conn: sqlite3.Connection, address: str, confirm: str = "") -> None:
    """Give the address up, so it can be used again. A mailbox's own needs `confirm`: the address,
    typed by the Owner, since its mail goes too."""
    address = address.strip().lower()
    item = next((x for x in listed(conn) if x["address"].lower() == address), None)
    if item is None:
        raise not_found("Removed address", address)
    if item["kind"] == "mailbox":
        if confirm.strip().lower() != address:
            raise ProblemError(422, "not-confirmed", "Type the address to confirm", None)
        mailboxes.delete(server, conn, item["mailbox_id"])
    elif item["kind"] == "alias":
        mailboxes.remove_alias(server, conn, item["mailbox_id"], address)
    else:
        local, _at, domain = address.partition("@")
        with transaction(conn):  # what else was chosen for them stays; they'll get the usual address
            conn.execute(
                "UPDATE held_addresses SET local_part = '' WHERE local_part = ?"
                " AND domain_id = (SELECT id FROM domains WHERE name = ?)",
                (local, domain),
            )
    with transaction(conn):
        stored.event(conn, "address.freed", f"{address} can be used again")
