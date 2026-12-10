"""Choosing someone's address (decided 10 Dec 2026).

The default is `firstname@domain`, lower case, with accents taken off and spaces and punctuation
removed (Mary-Jane → maryjane@). The Owner sees the suggestion when adding someone and can change
it. If it's taken (by a person, a shared mailbox or an alias), the suggestion becomes
`firstname.lastinitial@`, then `firstname.lastname@`, then a number, and the popup says why.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from dataclasses import dataclass

LOCAL = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?$")

RESERVED = frozenset(
    {
        "postmaster",
        "abuse",
        "hostmaster",
        "webmaster",
        "mailer-daemon",
        "root",
        "noreply",
        "no-reply",
        "admin",
    }
)
"""Addresses mail servers are expected to have (postmaster, abuse) or that look official. The
first two arrive in the first owner's mailbox; the rest can't be given to anyone."""


def plain(text: str) -> str:
    """Lower case a-z and 0-9 only: "Mary-Jane" → "maryjane", "Zoë" → "zoe"."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", folded.lower())


def taken(conn: sqlite3.Connection, local: str, *, ignore_mailbox: str = "") -> str | None:
    """What already uses `local` ("someone else's address", "a shared mailbox", ...), or None."""
    if local in RESERVED:
        return "reserved for the mail server"
    row = conn.execute(
        "SELECT id, kind FROM mailboxes WHERE local_part = ? AND id != ?", (local, ignore_mailbox)
    ).fetchone()
    if row:
        return "a shared mailbox" if row["kind"] == "shared" else "someone else's address"
    row = conn.execute(
        "SELECT mailbox_id FROM aliases WHERE local_part = ? AND mailbox_id != ?", (local, ignore_mailbox)
    ).fetchone()
    if row:
        return "an alias of another mailbox"
    return None


def problem(local: str) -> str | None:
    if not LOCAL.match(local):
        return "Use letters, numbers, dots or dashes, starting and ending with a letter or number."
    if ".." in local:
        return "Two dots in a row aren't allowed."
    return None


@dataclass(frozen=True, slots=True)
class Suggestion:
    local: str
    clash: str
    """Why the plain first name wasn't used, or ""."""


def suggest(conn: sqlite3.Connection, name: str, email: str = "", *, ignore_mailbox: str = "") -> Suggestion:
    words = [plain(w) for w in re.split(r"\s+", name.strip()) if plain(w)]
    if not words:
        words = [plain(email.partition("@")[0]) or "user"]
    first, last = words[0], (words[-1] if len(words) > 1 else "")
    candidates = [first]
    if last:
        candidates += [f"{first}.{last[0]}", f"{first}.{last}"]
    clash = ""
    for candidate in candidates:
        why = taken(conn, candidate, ignore_mailbox=ignore_mailbox)
        if why is None:
            return Suggestion(candidate, clash)
        if not clash:
            clash = f"{candidate}@ is {why}"
    stem = candidates[-1]
    for number in range(2, 1000):
        candidate = f"{stem}{number}"
        if taken(conn, candidate, ignore_mailbox=ignore_mailbox) is None:
            return Suggestion(candidate, clash)
    raise ValueError("No free address")
