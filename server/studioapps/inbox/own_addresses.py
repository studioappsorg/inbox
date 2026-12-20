"""A person's own domains and addresses: the ones they add themselves in My settings → Addresses.

An Owner sets how many each person may add (on their mailbox: own_domains_max, own_addresses_max;
0 means they can't). A domain a person adds is theirs: only they (and Owners) put addresses on it,
and its postmaster@ and abuse@ arrive in their mailbox. They can add addresses on the business's
domains too. Lowering a limit keeps what's there; it only stops more being added.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import domains, mailboxes
from .errors import ProblemError, not_found
from .server import MailServer

LIMIT_MAX = 50


def _box(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row = mailboxes.of_user(conn, user_id)
    if row is None:
        raise ProblemError(409, "no-mailbox", "You don't have a mailbox yet", None)
    return row


def _counts(conn: sqlite3.Connection, user_id: str) -> tuple[int, int]:
    own_domains = conn.execute("SELECT COUNT(*) FROM domains WHERE added_by = ?", (user_id,)).fetchone()[0]
    own_addresses = conn.execute(
        "SELECT COUNT(*) FROM aliases WHERE added_by = ? AND local_part NOT IN ('postmaster', 'abuse')",
        (user_id,),
    ).fetchone()[0]
    return int(own_domains), int(own_addresses)


def summary(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    """What My settings → Addresses shows."""
    box = _box(conn, user_id)
    n_domains, n_addresses = _counts(conn, user_id)
    added = [
        f"{r['local_part']}@{domains.name_of(conn, r['domain_id'])}"
        for r in conn.execute(
            "SELECT local_part, domain_id FROM aliases WHERE mailbox_id = ? AND added_by = ?"
            " AND local_part NOT IN ('postmaster', 'abuse') ORDER BY created_at",
            (box["id"], user_id),
        )
    ]
    # postmaster@ and abuse@ (every domain has them, for the mail server's sake) aren't shown here.
    others = [
        a
        for a in mailboxes.addresses_of(conn, box)
        if a not in added and a.partition("@")[0] not in domains.RESERVED_ALIASES
    ]
    mine = [
        domains.public(conn, r)
        for r in conn.execute("SELECT * FROM domains WHERE added_by = ? ORDER BY name", (user_id,))
    ]
    business = [str(r["name"]) for r in conn.execute(
        "SELECT name FROM domains WHERE added_by IS NULL ORDER BY is_default DESC, name"
    )]  # fmt: skip
    return {
        "mailbox_id": box["id"],
        "address": mailboxes.address_of(conn, box),
        "other_addresses": others[1:],
        "added": added,
        "domains": mine,
        "business_domains": business,
        "limits": {"domains": box["own_domains_max"], "addresses": box["own_addresses_max"]},
        "used": {"domains": n_domains, "addresses": n_addresses},
    }


def add_domain(server: MailServer, conn: sqlite3.Connection, user_id: str, name: str) -> str:
    box = _box(conn, user_id)
    if domains.default(conn) is None:
        raise ProblemError(409, "no-domain", "The business's domain isn't set up yet", None)
    count, _ = _counts(conn, user_id)
    if count >= box["own_domains_max"]:
        raise _over("domains", box["own_domains_max"])
    return domains.add(server, conn, name, added_by=user_id)


def remove_domain(server: MailServer, conn: sqlite3.Connection, user_id: str, domain_id: str) -> None:
    row = domains.get(conn, domain_id)
    if row["added_by"] != user_id:
        raise not_found("Domain", domain_id)
    domains.remove(server, conn, domain_id)


def add_address(
    server: MailServer, conn: sqlite3.Connection, user_id: str, address: str, domain: str | None
) -> str:
    box = _box(conn, user_id)
    _, count = _counts(conn, user_id)
    if count >= box["own_addresses_max"]:
        raise _over("addresses", box["own_addresses_max"])
    local, _at, given = address.strip().lower().partition("@")
    domain_id = domains.resolve(conn, given or domain)
    owner = domains.get(conn, domain_id)["added_by"]
    if owner is not None and owner != user_id:
        raise ProblemError(403, "not-your-domain", "That domain is someone else's", None)
    if local in ("postmaster", "abuse"):
        raise ProblemError(422, "bad-address", "That address can't be used", "It's kept for the mail server.")
    mailboxes.add_alias(server, conn, box["id"], local, domain_id, added_by=user_id)
    return f"{local}@{domains.name_of(conn, domain_id)}"


def remove_address(server: MailServer, conn: sqlite3.Connection, user_id: str, address: str) -> None:
    box = _box(conn, user_id)
    local, _at, given = address.strip().lower().partition("@")
    domain_id = domains.resolve(conn, given or None)
    mine = conn.execute(
        "SELECT 1 FROM aliases WHERE mailbox_id = ? AND local_part = ? AND domain_id IS ? AND added_by = ?",
        (box["id"], local, domain_id, user_id),
    ).fetchone()
    if not mine:
        raise not_found("Address you added", address)
    mailboxes.remove_alias(server, conn, box["id"], address)


def change_address(
    server: MailServer, conn: sqlite3.Connection, user_id: str, old: str, address: str, domain: str | None
) -> str:
    """Swap an address the person added for another. If the new one can't be had, the old one stays."""
    box = _box(conn, user_id)
    local, _at, given = old.strip().lower().partition("@")
    old_domain = domains.resolve(conn, given or None)
    remove_address(server, conn, user_id, old)
    try:
        return add_address(server, conn, user_id, address, domain)
    except Exception:
        mailboxes.add_alias(server, conn, box["id"], local, old_domain, added_by=user_id)
        raise


def set_limits(conn: sqlite3.Connection, mailbox_id: str, *, own_domains: int, own_addresses: int) -> None:
    """Call inside a transaction."""
    conn.execute(
        "UPDATE mailboxes SET own_domains_max = ?, own_addresses_max = ? WHERE id = ?",
        (_clamp(own_domains), _clamp(own_addresses), mailbox_id),
    )


def _clamp(value: int) -> int:
    return max(0, min(LIMIT_MAX, int(value)))


def _over(what: str, limit: int) -> ProblemError:
    if not limit:
        return ProblemError(
            403, "not-allowed", f"You can't add {what}", "An Owner can let you, in Settings > Mailboxes."
        )
    return ProblemError(
        409, "limit-reached", f"You've added all the {what} you can ({limit})",
        "Remove one, or ask an Owner for more.",
    )  # fmt: skip
