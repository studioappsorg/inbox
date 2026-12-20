"""The domains the business receives mail for (docs/Domains-Design.md).

One is the default: new people get `firstname@` on it, and the settings group `mail` keeps its
name for the code that only needs the default (notices, Passwords' sender, the demo). A mailbox's
address and its aliases can be on any of them. Each has an optional catch-all: mail to an address
nobody has goes to a chosen mailbox (Stalwart's `catchAllAddress`).

Functions that change the mail server take a connection *outside* a transaction, like
mailboxes.py: they talk to the server first and record what it did.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .db import now, transaction
from .errors import ProblemError, not_found
from .ids import new_id
from .repositories import settings as stored
from .server import MailServer, NotReady
from .stalwart import admin as server_admin
from .stalwart.client import JmapError, MailServerDown

RESERVED_ALIASES = ("postmaster", "abuse")


def clean(name: str) -> str:
    """The domain as stored, or a 422 saying how to type it."""
    try:
        value = stored.MailDomain(domain=name).domain
    except ValueError:
        value = ""
    if not value:
        raise ProblemError(
            422, "bad-domain", "That isn't a domain", "Use just the domain, like yourbakery.com.au"
        )
    return value


def all_rows(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM domains ORDER BY is_default DESC, name").fetchall()


def default(conn: sqlite3.Connection) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM domains WHERE is_default = 1").fetchone()
    return row


def default_id(conn: sqlite3.Connection) -> str:
    row = default(conn)
    return str(row["id"]) if row else ""


def get(conn: sqlite3.Connection, domain_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM domains WHERE id = ?", (domain_id,)).fetchone()
    if row is None:
        raise not_found("Domain", domain_id)
    return row


def by_name(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM domains WHERE name = ?", (name.strip().lower(),)
    ).fetchone()
    return row


def names(conn: sqlite3.Connection) -> list[str]:
    return [str(r["name"]) for r in all_rows(conn)]


def resolve(conn: sqlite3.Connection, given: str | None) -> str:
    """A domain's id from an id or a name, or the default's when none is given."""
    if not given:
        found = default_id(conn)
        if not found:
            raise ProblemError(409, "no-domain", "Choose your email domain first", None)
        return found
    row = conn.execute("SELECT id FROM domains WHERE id = ? OR name = ?", (given, given.lower())).fetchone()
    if row is None:
        raise ProblemError(
            422,
            "unknown-domain",
            "That domain isn't one of yours",
            f"Add {given} in Settings > Domains first.",
        )
    return str(row["id"])


def name_of(conn: sqlite3.Connection, domain_id: str | None) -> str:
    if not domain_id:
        row = default(conn)
    else:
        row = conn.execute("SELECT name FROM domains WHERE id = ?", (domain_id,)).fetchone()
    return str(row["name"]) if row else ""


def _mirror(conn: sqlite3.Connection) -> None:
    """The default's name (and server id) into the settings group `mail`."""
    row = default(conn)
    stored.put_group(
        conn,
        "mail",
        stored.MailDomain(domain=row["name"], server_domain_id=row["server_id"])
        if row
        else stored.MailDomain(),
    )


def choose_first(conn: sqlite3.Connection, name: str) -> bool:
    """Set-up: the default domain, before any mailbox exists. Replaces an unused default; refuses
    (409) to change one that mailboxes use. Returns whether anything changed. Runs in its own
    transaction; the mail server learns of it in `MailServer.domain_for`."""
    name = clean(name)
    current = default(conn)
    if current is not None and current["name"] == name:
        return False
    with transaction(conn):
        if current is not None:
            if used_by(conn, str(current["id"])):
                raise ProblemError(
                    409, "domain-in-use", "Mailboxes already use this domain",
                    "Add the new domain in Settings > Domains, move the addresses, then make it the default.",
                )  # fmt: skip
            conn.execute("DELETE FROM domains WHERE id = ?", (current["id"],))
        existing = by_name(conn, name)
        if existing is not None:
            conn.execute("UPDATE domains SET is_default = 1 WHERE id = ?", (existing["id"],))
        else:
            conn.execute(
                "INSERT INTO domains (id, name, is_default, created_at) VALUES (?, ?, 1, ?)",
                (new_id("domain"), name, now()),
            )
        _mirror(conn)
    return True


def used_by(conn: sqlite3.Connection, domain_id: str) -> list[str]:
    """The addresses on the domain, other than the postmaster@ and abuse@ Inbox gives it."""
    found = [
        f"{r['local_part']}@"
        for r in conn.execute(
            "SELECT local_part FROM mailboxes WHERE domain_id = ? ORDER BY local_part", (domain_id,)
        )
    ]
    found += [
        f"{r['local_part']}@ (alias)"
        for r in conn.execute(
            "SELECT local_part FROM aliases WHERE domain_id = ? ORDER BY local_part", (domain_id,)
        )
        if r["local_part"] not in RESERVED_ALIASES
    ]
    return found


def public(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    catch_all = None
    if row["catch_all"]:
        target = conn.execute(
            "SELECT id, local_part, domain_id, display_name FROM mailboxes WHERE id = ?", (row["catch_all"],)
        ).fetchone()
        if target:
            catch_all = {
                "mailbox_id": target["id"],
                "address": f"{target['local_part']}@{name_of(conn, target['domain_id'])}",
                "name": target["display_name"],
            }
    return {
        "id": row["id"],
        "name": row["name"],
        "default": bool(row["is_default"]),
        "catch_all": catch_all,
        "used_by": len(used_by(conn, str(row["id"]))),
        "added_by": _added_by(conn, row),
        "created_at": row["created_at"],
    }


def _added_by(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, str] | None:
    """The person who added it as their own (own_addresses.py), or None for the business's."""
    if not row["added_by"]:
        return None
    person = conn.execute("SELECT id, name, email FROM users WHERE id = ?", (row["added_by"],)).fetchone()
    return {"id": person["id"], "name": person["name"] or person["email"]} if person else None


def _problem(exc: Exception) -> ProblemError:
    from .mailboxes import problem_from

    return problem_from(exc)


def _box_of(conn: sqlite3.Connection, user_id: str) -> str | None:
    row = conn.execute(
        "SELECT id FROM mailboxes WHERE user_id = ? AND kind = 'person'", (user_id,)
    ).fetchone()
    return str(row["id"]) if row else None


def _postmaster_box(conn: sqlite3.Connection) -> str | None:
    """The mailbox that has postmaster@ on the default domain (the first owner's)."""
    row = conn.execute(
        "SELECT a.mailbox_id FROM aliases a JOIN domains d ON d.id = a.domain_id"
        " WHERE a.local_part = 'postmaster' AND d.is_default = 1"
    ).fetchone()
    return str(row["mailbox_id"]) if row else None


def add(server: MailServer, conn: sqlite3.Connection, name: str, *, added_by: str | None = None) -> str:
    """A new domain, on the mail server and here. The first becomes the default. `added_by`: the
    person adding it as their own (own_addresses.py): its postmaster@ and abuse@ go to them."""
    from . import mailboxes

    name = clean(name)
    if by_name(conn, name) is not None:
        raise ProblemError(409, "domain-exists", "You already have that domain", None)
    domain_id = new_id("domain")
    with transaction(conn):
        first = default(conn) is None
        conn.execute(
            "INSERT INTO domains (id, name, is_default, created_at, added_by) VALUES (?, ?, ?, ?, ?)",
            (domain_id, name, int(first), now(), added_by),
        )
        if first:
            _mirror(conn)
        stored.event(conn, "domain.added", f"{name} added")
    try:
        server.domain_for(conn, domain_id)
        server.apply_routing()
    except (NotReady, JmapError, MailServerDown) as exc:
        with transaction(conn):
            conn.execute("DELETE FROM domains WHERE id = ?", (domain_id,))
            if first:
                _mirror(conn)
        raise _problem(exc) from None
    # Mail servers are expected to have postmaster@ and abuse@ on every domain.
    owner_box = _postmaster_box(conn) if added_by is None else _box_of(conn, added_by)
    if owner_box and not first:
        for reserved in RESERVED_ALIASES:
            mailboxes.add_reserved_alias(server, conn, owner_box, reserved, domain_id)
    _passwords_changed(server)
    return domain_id


def make_default(conn: sqlite3.Connection, domain_id: str) -> None:
    row = get(conn, domain_id)
    with transaction(conn):
        conn.execute("UPDATE domains SET is_default = 0 WHERE is_default = 1")
        conn.execute("UPDATE domains SET is_default = 1 WHERE id = ?", (domain_id,))
        _mirror(conn)
        stored.event(conn, "domain.default", f"{row['name']} is now the default domain")


def remove(server: MailServer, conn: sqlite3.Connection, domain_id: str) -> None:
    """Refused while it's the default or any address uses it. Inbox's own postmaster@ and abuse@
    on it go with it."""
    from . import mailboxes

    row = get(conn, domain_id)
    if row["is_default"]:
        raise ProblemError(
            409, "domain-default", "That's your default domain", "Make another domain the default first."
        )
    using = used_by(conn, domain_id)
    if using:
        shown = ", ".join(using[:10]) + (f" and {len(using) - 10} more" if len(using) > 10 else "")
        raise ProblemError(
            409, "domain-in-use", "Addresses still use this domain",
            f"Change or remove these first: {shown}.",
        )  # fmt: skip
    holders = [
        str(r["mailbox_id"])
        for r in conn.execute("SELECT DISTINCT mailbox_id FROM aliases WHERE domain_id = ?", (domain_id,))
    ]
    with transaction(conn):
        conn.execute("DELETE FROM aliases WHERE domain_id = ?", (domain_id,))
    try:
        for mailbox_id in holders:
            mailboxes.push_aliases(server, conn, mailbox_id)
        if row["server_id"]:
            server_admin.destroy_domain(server.admin(), str(row["server_id"]))
    except (NotReady, JmapError, MailServerDown) as exc:
        raise _problem(exc) from None
    with transaction(conn):
        conn.execute("DELETE FROM domains WHERE id = ?", (domain_id,))
        stored.event(conn, "domain.removed", f"{row['name']} removed")
    try:
        server.apply_routing()
    except (JmapError, MailServerDown) as exc:
        raise _problem(exc) from None
    _passwords_changed(server)


def set_catch_all(
    server: MailServer, conn: sqlite3.Connection, domain_id: str, mailbox_id: str | None
) -> None:
    """Mail to an unknown address on the domain goes to the mailbox (None: it's refused)."""
    from . import mailboxes

    row = get(conn, domain_id)
    address = None
    if mailbox_id:
        target = mailboxes.get(conn, mailbox_id)
        if target["status"] != "active":
            raise ProblemError(409, "mailbox-off", "That mailbox is switched off", None)
        address = mailboxes.address_of(conn, target)
    try:
        _name, server_id = server.domain_for(conn, domain_id)
        server_admin.set_catch_all(server.admin(), server_id, address)
    except (NotReady, JmapError, MailServerDown) as exc:
        raise _problem(exc) from None
    with transaction(conn):
        conn.execute("UPDATE domains SET catch_all = ? WHERE id = ?", (mailbox_id, domain_id))
        stored.event(
            conn,
            "domain.catch-all",
            f"Mail to unknown addresses at {row['name']} now goes to {address}"
            if address
            else f"Mail to unknown addresses at {row['name']} is now refused",
        )


def refresh_catch_alls(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    """After a mailbox's address changed, or it went: the catch-alls that send mail to it."""

    rows = conn.execute("SELECT id FROM domains WHERE catch_all = ?", (mailbox_id,)).fetchall()
    if not rows:
        return
    target = conn.execute("SELECT * FROM mailboxes WHERE id = ?", (mailbox_id,)).fetchone()
    keep = target is not None and target["status"] == "active"
    for r in rows:
        if keep:
            set_catch_all(server, conn, str(r["id"]), mailbox_id)
        else:
            set_catch_all(server, conn, str(r["id"]), None)


def _passwords_changed(server: MailServer) -> None:
    """Passwords' sign-up is allowed for every domain here: its vault restarts with the list."""
    try:
        from . import passwords

        passwords.domains_changed(server.settings)
    except Exception:
        pass


# ---------------------------------------------------------------------------- StudioHub

HUB_KEY = "primary_domain_from_hub"


def primary_from_hub(conn: sqlite3.Connection) -> bool:
    """Under StudioHub with a domain in its Business settings: the primary is the hub's."""
    return bool(stored.get_value(conn, HUB_KEY))


def domain_from_hub(settings_document: dict[str, Any]) -> str:
    """The business's email domain in the hub's Business settings: profile.domain, or failing
    that the domain of sending.from_email. "" when it has neither."""
    profile = settings_document.get("profile") or {}
    sending = settings_document.get("sending") or {}
    given = str(profile.get("domain") or "").strip().lower()
    if not given:
        given = str(sending.get("from_email") or "").strip().lower().rpartition("@")[2]
    try:
        return stored.MailDomain(domain=given).domain
    except ValueError:
        return ""


def set_from_hub(server: MailServer, conn: sqlite3.Connection, name: str) -> None:
    """The hub's domain becomes the primary, locked. An unused primary is replaced; one that
    addresses use stays as another domain, so nobody's address changes."""
    current = default(conn)
    with transaction(conn):
        stored.put_value(conn, HUB_KEY, name)
    if current is not None and current["name"] == name:
        return
    if current is None or not used_by(conn, str(current["id"])):
        choose_first(conn, name)
    else:
        if by_name(conn, name) is None:
            add(server, conn, name)
        make_default(conn, str(by_name(conn, name)["id"]))  # type: ignore[index]
    try:
        server.domain_for(conn)
        server.apply_routing()
    except (NotReady, JmapError, MailServerDown) as exc:
        raise _problem(exc) from None
