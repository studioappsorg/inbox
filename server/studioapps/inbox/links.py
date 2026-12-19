"""Sharing in Files that the mail server doesn't do itself, as in Google Drive.

- **Anyone with the link.** A person can turn on a link for a file or folder in their own files.
  The link holds a random token; anyone who opens it sees that file (or that folder, and
  everything in it) and can download it, without signing in, until the person turns the link
  off (links_page.py).
- **A single file with a person.** The mail server shares folders with people, not single files,
  so Inbox keeps those itself: the person sees the file in Files > Shared with me, to view and
  download.

Either way Inbox reads the file from the mail server as the person who shared it, and only ever
what was shared.
"""

from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass
from typing import Any

from . import mailboxes
from .config import Settings
from .db import now, transaction
from .mail import Box
from .server import MailServer


def token_of(conn: sqlite3.Connection, mailbox_id: str, node_id: str) -> str | None:
    row = conn.execute(
        "SELECT token FROM file_links WHERE mailbox_id = ? AND node_id = ?", (mailbox_id, node_id)
    ).fetchone()
    return str(row["token"]) if row else None


def linked(conn: sqlite3.Connection, mailbox_id: str) -> set[str]:
    """The ids of everything this mailbox has a link for."""
    rows = conn.execute("SELECT node_id FROM file_links WHERE mailbox_id = ?", (mailbox_id,))
    return {str(r["node_id"]) for r in rows}


def turn_on(conn: sqlite3.Connection, mailbox_id: str, node_id: str, user_id: str) -> str:
    found = token_of(conn, mailbox_id, node_id)
    if found:
        return found
    token = secrets.token_urlsafe(18)
    with transaction(conn):
        conn.execute(
            "INSERT INTO file_links (token, mailbox_id, node_id, created_by, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (token, mailbox_id, node_id, user_id, now()),
        )
    return token


def turn_off(conn: sqlite3.Connection, mailbox_id: str, node_id: str) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM file_links WHERE mailbox_id = ? AND node_id = ?", (mailbox_id, node_id))


def url(settings: Settings, token: str) -> str:
    return f"{settings.public_url}/s/{token}"


@dataclass(frozen=True)
class Shared:
    box: Box
    space: str
    item: str
    owner: str
    """Who shared it, by name, for the page."""


def resolve(conn: sqlite3.Connection, server: MailServer, token: str) -> Shared | None:
    """What a link is for, opened as the person who shared it; None if there's no such link."""
    if not token or len(token) > 64:
        return None
    row = conn.execute("SELECT * FROM file_links WHERE token = ?", (token,)).fetchone()
    if row is None:
        return None
    found = _owner_box(conn, server, str(row["mailbox_id"]))
    if found is None:
        return None
    box, owner = found
    space, _, item = str(row["node_id"]).partition(".")
    if space != box.account or not item:
        return None
    return Shared(box, space, item, owner)


# ---------------------------------------------------------------------------- a file with a person

SHARED_SPACE = "~shared"
"""Files > Shared with me: the single files people here have shared with this person."""


def _mailbox_by_address(conn: sqlite3.Connection, address: str) -> sqlite3.Row | None:
    rows: list[sqlite3.Row] = conn.execute("SELECT * FROM mailboxes WHERE status = 'active'").fetchall()
    return next((r for r in rows if mailboxes.address_of(conn, r).lower() == address.lower()), None)


def file_people(conn: sqlite3.Connection, mailbox_id: str, node_id: str) -> dict[str, str]:
    """Address → "see", for the people a single file is shared with."""
    rows = conn.execute(
        "SELECT m.* FROM file_grants g JOIN mailboxes m ON m.id = g.grantee_id"
        " WHERE g.mailbox_id = ? AND g.node_id = ?",
        (mailbox_id, node_id),
    ).fetchall()
    return {mailboxes.address_of(conn, r).lower(): "see" for r in rows}


def share_file(conn: sqlite3.Connection, mailbox_id: str, node_id: str, addresses: list[str]) -> None:
    """Exactly these people can see the file; anyone left out no longer does."""
    wanted: dict[str, str] = {}
    for address in addresses:
        row = _mailbox_by_address(conn, address)
        if row is None:
            raise LookupError(f"{address} doesn't have a mailbox here")
        if row["id"] != mailbox_id:
            wanted[str(row["id"])] = address
    with transaction(conn):
        marks = ",".join("?" * len(wanted)) or "''"
        conn.execute(
            f"DELETE FROM file_grants WHERE mailbox_id = ? AND node_id = ? AND grantee_id NOT IN ({marks})",
            (mailbox_id, node_id, *wanted),
        )
        for grantee in wanted:
            conn.execute(
                "INSERT OR IGNORE INTO file_grants (id, mailbox_id, node_id, grantee_id, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (secrets.token_urlsafe(9), mailbox_id, node_id, grantee, now()),
            )


def forget(conn: sqlite3.Connection, mailbox_id: str, node_id: str) -> None:
    """A file or folder that's gone: no link to it, and nobody it's shared with."""
    with transaction(conn):
        conn.execute("DELETE FROM file_links WHERE mailbox_id = ? AND node_id = ?", (mailbox_id, node_id))
        conn.execute("DELETE FROM file_grants WHERE mailbox_id = ? AND node_id = ?", (mailbox_id, node_id))


def shared_files(conn: sqlite3.Connection, mailbox_id: str) -> set[str]:
    """The ids of this mailbox's single files that are shared with someone."""
    rows = conn.execute("SELECT DISTINCT node_id FROM file_grants WHERE mailbox_id = ?", (mailbox_id,))
    return {str(r["node_id"]) for r in rows}


def granted(conn: sqlite3.Connection, grantee_id: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = conn.execute(
        "SELECT * FROM file_grants WHERE grantee_id = ? ORDER BY created_at", (grantee_id,)
    ).fetchall()
    return rows


def _owner_box(conn: sqlite3.Connection, server: MailServer, mailbox_id: str) -> tuple[Box, str] | None:
    mailbox = conn.execute("SELECT * FROM mailboxes WHERE id = ?", (mailbox_id,)).fetchone()
    if mailbox is None or mailbox["status"] != "active":
        return None
    jmap = mailboxes.login(server, conn, mailbox)
    box = Box(
        mailbox["id"],
        jmap,
        jmap.account_id,
        mailboxes.address_of(conn, mailbox),
        mailbox["display_name"],
        False,
    )
    return box, str(mailbox["display_name"] or mailbox["local_part"])


def open_grant(conn: sqlite3.Connection, server: MailServer, grantee_id: str, grant_id: str) -> Shared | None:
    """A file shared with this person, opened as whoever shared it; None if it isn't (any more)."""
    row = conn.execute(
        "SELECT * FROM file_grants WHERE id = ? AND grantee_id = ?", (grant_id, grantee_id)
    ).fetchone()
    if row is None:
        return None
    found = _owner_box(conn, server, str(row["mailbox_id"]))
    if found is None:
        return None
    box, owner = found
    space, _, item = str(row["node_id"]).partition(".")
    if space != box.account or not item:
        return None
    return Shared(box, space, item, owner)


def shared_with_me(conn: sqlite3.Connection, server: MailServer, grantee_id: str) -> list[dict[str, Any]]:
    """The files people have shared with this person, as Files lists them, with who from."""
    from . import files

    out = []
    for row in granted(conn, grantee_id):
        s = open_grant(conn, server, grantee_id, str(row["id"]))
        if s is None:
            continue
        try:
            n = files.node(s.box, f"{s.space}.{s.item}")
        except files.FilesProblem:
            continue
        out.append({**n, "id": f"{SHARED_SPACE}.{row['id']}", "parent": f"{SHARED_SPACE}.",
                    "can_change": False, "shared": False, "where": f"From {s.owner}"})  # fmt: skip
    return out
