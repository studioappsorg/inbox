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

from .db import now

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


def taken(conn: sqlite3.Connection, local: str, domain_id: str, *, ignore_mailbox: str = "") -> str | None:
    """What already uses `local`@ the domain ("someone else's address", "a shared mailbox",
    ...), or None. The same local part on another domain is a different address."""
    if local in RESERVED:
        return "reserved for the mail server"
    domain = domain_id or None  # None: an install from before domains (and the unit tests)
    row = conn.execute(
        "SELECT id, kind, status, (SELECT active FROM users u WHERE u.id = user_id) AS used"
        " FROM mailboxes WHERE local_part = ? AND domain_id IS ? AND id != ?",
        (local, domain, ignore_mailbox),
    ).fetchone()
    if row:
        if row["kind"] == "person" and row["status"] != "active" and not row["used"]:
            return "still kept for someone who's left (Mailboxes > Removed addresses)"
        return "a shared mailbox" if row["kind"] == "shared" else "someone else's address"
    row = conn.execute(
        "SELECT mailbox_id FROM aliases WHERE local_part = ? AND domain_id IS ? AND mailbox_id != ?",
        (local, domain, ignore_mailbox),
    ).fetchone()
    if row:
        return "an alias of another mailbox"
    if domain is not None:
        held = conn.execute(
            "SELECT 1 FROM held_addresses WHERE local_part = ? AND domain_id = ? AND held_until > ?",
            (local, domain, now()),
        ).fetchone()
        if held:
            return "kept for someone who's been invited"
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


def suggest(
    conn: sqlite3.Connection, name: str, email: str = "", domain_id: str = "", *, ignore_mailbox: str = ""
) -> Suggestion:
    words = [plain(w) for w in re.split(r"\s+", name.strip()) if plain(w)]
    if not words:
        words = [plain(email.partition("@")[0]) or "user"]
    first, last = words[0], (words[-1] if len(words) > 1 else "")
    candidates = [first]
    if last:
        candidates += [f"{first}.{last[0]}", f"{first}.{last}"]
    clash = ""
    for candidate in candidates:
        why = taken(conn, candidate, domain_id, ignore_mailbox=ignore_mailbox)
        if why is None:
            return Suggestion(candidate, clash)
        if not clash:
            clash = f"{candidate}@ is {why}"
    stem = candidates[-1]
    for number in range(2, 1000):
        candidate = f"{stem}{number}"
        if taken(conn, candidate, domain_id, ignore_mailbox=ignore_mailbox) is None:
            return Suggestion(candidate, clash)
    raise ValueError("No free address")
