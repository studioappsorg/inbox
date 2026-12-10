"""Labels: names (with a colour) a person puts on messages, as many as they like on one message,
wherever it's filed. Gmail-style, alongside folders.

The list of labels is Inbox's (the `labels` table, one list per mailbox). Which messages have a
label is the mail server's: each label has a keyword (its id in lower case) that's set on the
message, so it survives moves, shows to every member of a shared mailbox, and can be searched
for with JMAP's hasKeyword. Phones see it as an IMAP flag.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .db import now
from .errors import ProblemError
from .ids import new_id

COLOURS = ("grey", "red", "orange", "yellow", "green", "teal", "blue", "purple", "pink")
PREFIX = "lbl_"
"""Every label keyword starts with this, so they're told apart from other keywords."""


def public(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "colour": row["colour"]}


def of_box(conn: sqlite3.Connection, mailbox_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM labels WHERE mailbox_id = ? ORDER BY name COLLATE NOCASE", (mailbox_id,)
        ).fetchall()
    )


def get(conn: sqlite3.Connection, mailbox_id: str, label_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM labels WHERE mailbox_id = ? AND id = ?", (mailbox_id, label_id)
    ).fetchone()
    if row is None:
        raise ProblemError(404, "no-label", "That label isn't there any more", None)
    return row  # type: ignore[no-any-return]


def keywords(conn: sqlite3.Connection, mailbox_id: str, label_ids: list[str]) -> list[str]:
    """The keywords for these labels, every one of which must be this mailbox's."""
    return [get(conn, mailbox_id, i)["keyword"] for i in dict.fromkeys(label_ids)]


def _clean(name: str, colour: str) -> tuple[str, str]:
    name = " ".join(name.split())
    if not name:
        raise ProblemError(422, "bad-label", "Give the label a name", None)
    if colour not in COLOURS:
        raise ProblemError(422, "bad-label", "Choose one of the colours", None)
    return name, colour


def _taken(conn: sqlite3.Connection, mailbox_id: str, name: str, but: str = "") -> None:
    row = conn.execute(
        "SELECT id FROM labels WHERE mailbox_id = ? AND name = ? COLLATE NOCASE AND id != ?",
        (mailbox_id, name, but),
    ).fetchone()
    if row:
        raise ProblemError(409, "label-exists", "There's already a label with that name", None)


def create(conn: sqlite3.Connection, mailbox_id: str, name: str, colour: str) -> dict[str, Any]:
    name, colour = _clean(name, colour)
    _taken(conn, mailbox_id, name)
    label_id = new_id("label")
    conn.execute(
        "INSERT INTO labels (id, mailbox_id, name, colour, keyword, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (label_id, mailbox_id, name, colour, label_id.lower(), now()),
    )
    return public(get(conn, mailbox_id, label_id))


def update(
    conn: sqlite3.Connection, mailbox_id: str, label_id: str, name: str, colour: str
) -> dict[str, Any]:
    get(conn, mailbox_id, label_id)
    name, colour = _clean(name, colour)
    _taken(conn, mailbox_id, name, but=label_id)
    conn.execute("UPDATE labels SET name = ?, colour = ? WHERE id = ?", (name, colour, label_id))
    return public(get(conn, mailbox_id, label_id))
