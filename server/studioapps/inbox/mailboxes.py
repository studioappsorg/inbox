"""Mailboxes: made when the Owner adds a person, kept in step when they change, and forwarded
then deleted when they go (design §5).

| Event                                   | Inbox does                                          |
| --------------------------------------- | --------------------------------------------------- |
| Person added with Inbox access          | a mailbox at their address, 5 GB, random credential |
| Name or address changed                 | the new address, with the old one kept as an alias  |
| Inbox access removed, or suspended      | login off (phones' app passwords removed), mail kept |
| Person deleted                          | forward new mail to a chosen person for 90 days,    |
|                                         | export offered, a reminder 7 days before, deleted   |

Every function here that changes something takes a connection *outside* a transaction: it talks
to the mail server first and only records what the server actually did.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import addresses, domains, secretbox
from .db import now, transaction
from .errors import ProblemError, not_found
from .ids import new_id
from .repositories import settings as stored
from .server import MailServer, NotReady
from .stalwart import admin as server_admin
from .stalwart.client import SIEVE, Jmap, JmapError, MailServerDown, set_result

log = logging.getLogger("inbox")

FORWARD_SCRIPT = "inbox-forwarding"
REMIND_BEFORE = timedelta(days=7)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def problem_from(exc: Exception) -> ProblemError:
    if isinstance(exc, NotReady):
        return ProblemError(409, "not-ready", "Not set up yet", str(exc))
    if isinstance(exc, MailServerDown):
        return ProblemError(
            503, "mail-server-down", "The mail server isn't answering", "Try again in a minute."
        )
    if isinstance(exc, JmapError):
        return ProblemError(
            502, "mail-server-refused", "The mail server refused that", exc.description or exc.kind
        )
    raise exc


def _domain_id(conn: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    if "domain_id" in row.keys():  # noqa: SIM118 — a Row's `in` looks at its values
        return row["domain_id"]  # type: ignore[no-any-return]
    found = conn.execute("SELECT domain_id FROM mailboxes WHERE id = ?", (row["id"],)).fetchone()
    return found["domain_id"] if found else None


def address_of(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    return f"{row['local_part']}@{domains.name_of(conn, _domain_id(conn, row))}"


def send_from(conn: sqlite3.Connection, row: sqlite3.Row) -> tuple[str, ...]:
    """The aliases offered as From addresses: all but postmaster@ and abuse@, which are for
    other mail servers to write to."""
    return tuple(
        a for a in addresses_of(conn, row)[1:] if a.partition("@")[0] not in domains.RESERVED_ALIASES
    )


def addresses_of(conn: sqlite3.Connection, row: sqlite3.Row) -> list[str]:
    """Every address that arrives in the mailbox, its own first: what it can send From."""
    found = [address_of(conn, row)]
    for a in conn.execute(
        "SELECT a.local_part, d.name FROM aliases a LEFT JOIN domains d ON d.id = a.domain_id"
        " WHERE a.mailbox_id = ? ORDER BY d.is_default DESC, d.name, a.local_part",
        (row["id"],),
    ):
        address = f"{a['local_part']}@{a['name'] or domains.name_of(conn, None)}"
        if address not in found:
            found.append(address)
    return found


def get(conn: sqlite3.Connection, mailbox_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM mailboxes WHERE id = ?", (mailbox_id,)).fetchone()
    if row is None:
        raise not_found("Mailbox", mailbox_id)
    return row


def of_user(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM mailboxes WHERE user_id = ? AND kind = 'person'", (user_id,)
    ).fetchone()
    return row


def login(server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row) -> Jmap:
    if not row["credential"]:
        raise NotReady("This mailbox hasn't been made on the mail server yet")
    return server.login(address_of(conn, row), row["credential"])


def public(conn: sqlite3.Connection, row: sqlite3.Row, used: dict[str, int] | None = None) -> dict[str, Any]:
    from . import rules

    domain = domains.name_of(conn, row["domain_id"])
    aliases = addresses_of(conn, row)[1:]
    person = None
    if row["user_id"]:
        user = conn.execute(
            "SELECT id, name, email, active FROM users WHERE id = ?", (row["user_id"],)
        ).fetchone()
        if user:
            person = {
                "id": user["id"],
                "name": user["name"],
                "email": user["email"],
                "active": bool(user["active"]),
            }
    members = [
        {"id": m["id"], "name": m["name"], "email": m["email"]}
        for m in conn.execute(
            "SELECT u.id, u.name, u.email FROM shared_members s JOIN users u ON u.id = s.user_id"
            " WHERE s.mailbox_id = ? ORDER BY u.name",
            (row["id"],),
        ).fetchall()
    ]
    forward = None
    if row["forward_to"]:
        target = conn.execute("SELECT * FROM mailboxes WHERE id = ?", (row["forward_to"],)).fetchone()
        forward = address_of(conn, target) if target else None
    devices = conn.execute("SELECT COUNT(*) FROM devices WHERE mailbox_id = ?", (row["id"],)).fetchone()[0]
    return {
        "id": row["id"],
        "kind": row["kind"],
        "address": f"{row['local_part']}@{domain}" if domain else row["local_part"],
        "local_part": row["local_part"],
        "domain_id": row["domain_id"],
        "domain": domain,
        "name": row["display_name"],
        "status": row["status"],
        "quota_gb": row["quota_gb"],
        "used_bytes": (used or {}).get(str(row["server_id"]), None) if row["server_id"] else None,
        "person": person,
        "members": members,
        "aliases": aliases,
        "forward_to": forward,
        "forwards": rules.forwards(conn, row["id"]) if row["status"] == "active" else [],
        "delete_after": row["delete_after"],
        "devices": devices,
        "ready": bool(row["server_id"]),
        "own_domains_max": row["own_domains_max"],
        "own_addresses_max": row["own_addresses_max"],
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------------------- making them


def _record(
    conn: sqlite3.Connection,
    *,
    kind: str,
    user_id: str | None,
    local: str,
    domain_id: str,
    name: str,
    quota: float,
    server_id: str,
    credential: str | None,
) -> str:
    mailbox_id = new_id("mailbox")
    moment = now()
    conn.execute(
        "INSERT INTO mailboxes (id, kind, user_id, local_part, domain_id, display_name, server_id,"
        " credential, quota_gb, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mailbox_id, kind, user_id, local, domain_id, name, server_id, credential, quota, moment, moment),
    )
    return mailbox_id


def _check_free(conn: sqlite3.Connection, local: str, domain_id: str, ignore: str = "") -> None:
    why = addresses.problem(local)
    if why:
        raise ProblemError(422, "bad-address", "That address can't be used", why)
    clash = addresses.taken(conn, local, domain_id, ignore_mailbox=ignore)
    if clash:
        at = domains.name_of(conn, domain_id)
        raise ProblemError(409, "address-taken", "That address is taken", f"{local}@{at} is {clash}.")


def create_person(
    server: MailServer,
    conn: sqlite3.Connection,
    user_id: str,
    local: str | None = None,
    domain: str | None = None,
) -> str:
    """The person's mailbox, at `local` or the suggested address, on `domain` (an id or name) or
    the default. Returns its id. Does nothing (and returns the existing id) when they already
    have one."""
    existing = of_user(conn, user_id)
    if existing:
        return str(existing["id"])
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise not_found("Person", user_id)
    domain_id = domains.resolve(conn, domain)
    local = (local or addresses.suggest(conn, user["name"], user["email"], domain_id).local).lower()
    _check_free(conn, local, domain_id)
    options = stored.get_group(conn, "mailboxes", stored.Mailboxes)
    try:
        _domain, server_domain = server.domain_for(conn, domain_id)
        password = secretbox.new_password()
        server_id = server_admin.create_user(
            server.admin(),
            server_domain,
            local,
            user["name"],
            password,
            server_admin.Quota(options.default_quota_gb),
        )
    except (NotReady, JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    with transaction(conn):
        mailbox_id = _record(
            conn,
            kind="person",
            user_id=user_id,
            local=local,
            domain_id=domain_id,
            name=user["name"],
            quota=options.default_quota_gb,
            server_id=server_id,
            credential=secretbox.seal(server.settings.secrets_dir, password),
        )
        stored.event(conn, "mailbox.created", f"Mailbox {local}@ made for {user['name'] or user['email']}")
        first_owner = (
            not conn.execute("SELECT 1 FROM aliases WHERE local_part = 'postmaster'").fetchone()
            and user["role"] == "owner"
        )
    if first_owner:
        # Mail servers are expected to have postmaster@ and abuse@ on every domain: the first
        # owner gets them.
        for d in domains.all_rows(conn):
            for reserved in domains.RESERVED_ALIASES:
                add_reserved_alias(server, conn, mailbox_id, reserved, str(d["id"]))
    sync_groups(server, conn, user_id)
    return mailbox_id


def create_shared(
    server: MailServer,
    conn: sqlite3.Connection,
    local: str,
    name: str,
    member_ids: list[str],
    domain: str | None = None,
) -> str:
    local = local.strip().lower()
    domain_id = domains.resolve(conn, domain)
    _check_free(conn, local, domain_id)
    options = stored.get_group(conn, "mailboxes", stored.Mailboxes)
    try:
        _domain, server_domain = server.domain_for(conn, domain_id)
        server_id = server_admin.create_group(
            server.admin(), server_domain, local, name, server_admin.Quota(options.default_quota_gb)
        )
    except (NotReady, JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    with transaction(conn):
        mailbox_id = _record(
            conn,
            kind="shared",
            user_id=None,
            local=local,
            domain_id=domain_id,
            name=name,
            quota=options.default_quota_gb,
            server_id=server_id,
            credential=None,
        )
        stored.event(conn, "mailbox.created", f"Shared mailbox {local}@ made")
    set_members(server, conn, mailbox_id, member_ids)
    return mailbox_id


# ---------------------------------------------------------------------------- changes


def rename(
    server: MailServer,
    conn: sqlite3.Connection,
    mailbox_id: str,
    new_local: str,
    domain: str | None = None,
) -> None:
    """A new address (and perhaps domain). The old one keeps working as an alias, so nothing
    sent to it is lost."""
    from . import rules

    row = get(conn, mailbox_id)
    new_local = new_local.strip().lower()
    old_domain = row["domain_id"]
    new_domain = domains.resolve(conn, domain) if domain else old_domain
    if new_local == row["local_part"] and new_domain == old_domain:
        return
    own_alias = conn.execute(
        "SELECT id FROM aliases WHERE mailbox_id = ? AND local_part = ? AND domain_id IS ?",
        (mailbox_id, new_local, new_domain),
    ).fetchone()
    _check_free(conn, new_local, new_domain, ignore=mailbox_id)
    old = row["local_part"]
    old_address = address_of(conn, row)
    with transaction(conn):
        if own_alias:
            conn.execute("DELETE FROM aliases WHERE id = ?", (own_alias["id"],))
        conn.execute(
            "INSERT INTO aliases (id, mailbox_id, local_part, domain_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (new_id("alias"), mailbox_id, old, old_domain, now()),
        )
        conn.execute(
            "UPDATE mailboxes SET local_part = ?, domain_id = ?, updated_at = ? WHERE id = ?",
            (new_local, new_domain, now(), mailbox_id),
        )
        new_address = address_of(conn, get(conn, mailbox_id))
        stored.event(
            conn, "mailbox.renamed", f"{old_address} is now {new_address} (the old address still works)"
        )
    try:
        if new_domain == old_domain:
            server_admin.rename(server.admin(), row["server_id"], new_local)
        else:
            _name, server_domain = server.domain_for(conn, new_domain)
            server_admin.move(server.admin(), row["server_id"], new_local, server_domain)
        push_aliases(server, conn, mailbox_id)
    except (NotReady, JmapError, MailServerDown) as exc:
        with transaction(conn):  # put it back as it was
            conn.execute(
                "DELETE FROM aliases WHERE mailbox_id = ? AND local_part = ? AND domain_id IS ?",
                (mailbox_id, old, old_domain),
            )
            conn.execute(
                "UPDATE mailboxes SET local_part = ?, domain_id = ? WHERE id = ?",
                (old, old_domain, mailbox_id),
            )
        raise problem_from(exc) from None
    server.forget(old_address)
    domains.refresh_catch_alls(server, conn, mailbox_id)
    rules.try_refresh(server, conn, mailbox_id)  # forwarded mail is From the new address


def push_aliases(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    """The mailbox's aliases, each on its own domain, to the mail server."""
    row = get(conn, mailbox_id)
    wanted: list[tuple[str, str]] = []
    for a in conn.execute("SELECT local_part, domain_id FROM aliases WHERE mailbox_id = ?", (mailbox_id,)):
        _name, server_domain = server.domain_for(conn, a["domain_id"])
        wanted.append((str(a["local_part"]), server_domain))
    server_admin.set_aliases(server.admin(), row["server_id"], wanted)


def _add_alias(
    server: MailServer,
    conn: sqlite3.Connection,
    mailbox_id: str,
    local: str,
    domain_id: str,
    *,
    check: bool = True,
    added_by: str | None = None,
) -> None:
    if check:
        _check_free(conn, local, domain_id)
    with transaction(conn):
        added = conn.execute(
            "INSERT OR IGNORE INTO aliases (id, mailbox_id, local_part, domain_id, created_at, added_by)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (new_id("alias"), mailbox_id, local, domain_id, now(), added_by),
        ).rowcount
    if not added:
        return
    try:
        push_aliases(server, conn, mailbox_id)
    except (NotReady, JmapError, MailServerDown) as exc:
        with transaction(conn):
            conn.execute(
                "DELETE FROM aliases WHERE mailbox_id = ? AND local_part = ? AND domain_id IS ?",
                (mailbox_id, local, domain_id),
            )
        raise problem_from(exc) from None


def add_reserved_alias(
    server: MailServer, conn: sqlite3.Connection, mailbox_id: str, local: str, domain_id: str
) -> None:
    """postmaster@ or abuse@ on a domain, unless something already has it (best effort)."""
    if conn.execute(
        "SELECT 1 FROM aliases WHERE local_part = ? AND domain_id IS ?", (local, domain_id)
    ).fetchone():
        return
    try:
        _add_alias(server, conn, mailbox_id, local, domain_id, check=False)
    except ProblemError as exc:
        log.warning("Couldn't give %s@ on a domain: %s", local, exc.detail or exc.title)


def _split(conn: sqlite3.Connection, address: str, domain: str | None) -> tuple[str, str]:
    """(local part, domain id) from `jane`, `jane` and a domain, or `jane@yourbakery.com.au`."""
    local, _at, given = address.strip().lower().partition("@")
    return local, domains.resolve(conn, given or domain)


def add_alias(
    server: MailServer,
    conn: sqlite3.Connection,
    mailbox_id: str,
    address: str,
    domain: str | None = None,
    *,
    added_by: str | None = None,
) -> None:
    row = get(conn, mailbox_id)
    local, domain_id = _split(conn, address, domain)
    _add_alias(server, conn, mailbox_id, local, domain_id, added_by=added_by)
    with transaction(conn):
        stored.event(
            conn,
            "alias.added",
            f"{local}@{domains.name_of(conn, domain_id)} now arrives in {address_of(conn, row)}",
        )


def remove_alias(
    server: MailServer, conn: sqlite3.Connection, mailbox_id: str, address: str, domain: str | None = None
) -> None:
    local, domain_id = _split(conn, address, domain)
    with transaction(conn):
        removed = conn.execute(
            "DELETE FROM aliases WHERE mailbox_id = ? AND local_part = ? AND domain_id IS ?",
            (mailbox_id, local, domain_id),
        ).rowcount
        if removed:
            stored.event(
                conn,
                "alias.removed",
                f"{local}@{domains.name_of(conn, domain_id)} no longer arrives anywhere",
            )
    if not removed:
        raise not_found("Alias", address)
    try:
        push_aliases(server, conn, mailbox_id)
    except (NotReady, JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None


def set_quota(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, gigabytes: float) -> None:
    row = get(conn, mailbox_id)
    try:
        server_admin.set_quota(server.admin(), row["server_id"], server_admin.Quota(gigabytes))
    except (JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET quota_gb = ?, warned_level = 0, updated_at = ? WHERE id = ?",
            (gigabytes, now(), mailbox_id),
        )


def set_name(conn: sqlite3.Connection, server: MailServer, mailbox_id: str, name: str) -> None:
    row = get(conn, mailbox_id)
    try:
        server_admin.update_account(server.admin(), row["server_id"], {"description": name})
    except (JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET display_name = ?, updated_at = ? WHERE id = ?", (name, now(), mailbox_id)
        )


# ---------------------------------------------------------------------------- shared mailboxes


def set_members(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, user_ids: list[str]) -> None:
    row = get(conn, mailbox_id)
    if row["kind"] != "shared":
        raise ProblemError(409, "not-shared", "Only shared mailboxes have members", None)
    before = {
        r["user_id"]
        for r in conn.execute("SELECT user_id FROM shared_members WHERE mailbox_id = ?", (mailbox_id,))
    }
    wanted = set(user_ids)
    for user_id in wanted:
        if not conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
            raise not_found("Person", user_id)
    with transaction(conn):
        conn.execute("DELETE FROM shared_members WHERE mailbox_id = ?", (mailbox_id,))
        conn.executemany(
            "INSERT INTO shared_members (mailbox_id, user_id) VALUES (?, ?)",
            [(mailbox_id, u) for u in wanted],
        )
    for user_id in before | wanted:
        sync_groups(server, conn, user_id)


def sync_groups(server: MailServer, conn: sqlite3.Connection, user_id: str) -> None:
    """The person's shared mailboxes, as the mail server's group memberships."""
    mine = of_user(conn, user_id)
    if mine is None or not mine["server_id"]:
        return
    groups = [
        r["server_id"]
        for r in conn.execute(
            "SELECT m.server_id FROM shared_members s JOIN mailboxes m ON m.id = s.mailbox_id"
            " WHERE s.user_id = ? AND m.server_id IS NOT NULL",
            (user_id,),
        )
    ]
    try:
        server_admin.set_groups(server.admin(), mine["server_id"], groups)
    except (JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    server.forget(address_of(conn, mine))  # its session now lists other accounts


# ---------------------------------------------------------------------------- access on and off


def _revoke_devices(server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    devices = conn.execute("SELECT * FROM devices WHERE mailbox_id = ?", (row["id"],)).fetchall()
    if devices and row["credential"]:
        try:
            login(server, conn, row).one("x:AppPassword/set", {"destroy": [d["server_id"] for d in devices]})
        except (JmapError, MailServerDown) as exc:
            raise problem_from(exc) from None
    with transaction(conn):
        conn.execute("DELETE FROM devices WHERE mailbox_id = ?", (row["id"],))


def disable(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    """Their Inbox access was taken away: mail keeps arriving and is kept; phones stop working, and
    so does any forwarding they set up (the business's mail mustn't go on leaving with them)."""
    from . import rules

    row = get(conn, mailbox_id)
    if row["status"] != "active":
        return
    _revoke_devices(server, conn, row)
    try:
        rules.refresh(server, conn, mailbox_id, forward=False)
    except (JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET status = 'disabled', updated_at = ? WHERE id = ?", (now(), mailbox_id)
        )
        stored.event(conn, "mailbox.disabled", f"{row['local_part']}@ switched off (mail kept)")


def enable(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    from . import rules

    row = get(conn, mailbox_id)
    if row["status"] == "active":
        return
    if row["status"] == "forwarding":
        _set_forward_script(server, conn, row, None)
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET status = 'active', forward_to = NULL, delete_after = NULL,"
            " reminded_at = NULL, updated_at = ? WHERE id = ?",
            (now(), mailbox_id),
        )
        stored.event(conn, "mailbox.enabled", f"{row['local_part']}@ switched back on")
    rules.try_refresh(server, conn, mailbox_id)


# ---------------------------------------------------------------------------- when someone goes


def _upload_script(jmap: Jmap, text: str) -> str:
    account = jmap.account_id
    blob = jmap.upload(account, text.encode(), "application/sieve")
    return str(blob["blobId"])


def _set_forward_script(
    server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, target: str | None
) -> None:
    """Every new message redirected to `target` (None: stop). A Sieve script in the mailbox, run
    by the mail server as mail arrives. It replaces the person's own rules, which no longer
    matter once they've gone."""
    from . import rules

    jmap = login(server, conn, row)
    if target is None:
        rules.remove_script(jmap, FORWARD_SCRIPT)
        return
    account = jmap.account_id
    scripts = jmap.one("SieveScript/get", {"accountId": account}, using=_SIEVE_USING)["list"]
    have = next((s for s in scripts if s["name"] == FORWARD_SCRIPT), None)
    quoted = target.replace("\\", "").replace('"', "")
    blob = _upload_script(
        jmap, f'# Forwarding by Inbox until this mailbox is deleted\nredirect "{quoted}";\n'
    )
    if have:
        answer = jmap.one(
            "SieveScript/set",
            {
                "accountId": account,
                "update": {have["id"]: {"blobId": blob}},
                "onSuccessActivateScript": have["id"],
            },
            using=_SIEVE_USING,
        )
        set_result(answer, have["id"], action="updated")
    else:
        answer = jmap.one(
            "SieveScript/set",
            {
                "accountId": account,
                "create": {"f": {"name": FORWARD_SCRIPT, "blobId": blob}},
                "onSuccessActivateScript": "#f",
            },
            using=_SIEVE_USING,
        )
        set_result(answer, "f")


_SIEVE_USING = ("urn:ietf:params:jmap:core", SIEVE, "urn:ietf:params:jmap:blob")


def start_forwarding(
    server: MailServer,
    conn: sqlite3.Connection,
    mailbox_id: str,
    forward_to: str | None,
    days: int | None = None,
) -> None:
    """The person was deleted (design §5): their new mail goes to `forward_to` (a mailbox id) for
    90 days, then the mailbox is deleted. Their phones stop at once."""
    row = get(conn, mailbox_id)
    options = stored.get_group(conn, "mailboxes", stored.Mailboxes)
    days = days or options.forward_days
    target_address = None
    if forward_to:
        target = get(conn, forward_to)
        if target["id"] == mailbox_id or target["status"] != "active":
            raise ProblemError(422, "bad-forward", "Choose someone whose mailbox is on", None)
        target_address = address_of(conn, target)
    _revoke_devices(server, conn, row)
    try:
        _set_forward_script(server, conn, row, target_address)
    except (NotReady, JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    until = _iso(datetime.now(UTC) + timedelta(days=days))
    leaver = (
        conn.execute("SELECT email FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        if row["user_id"]
        else None
    )
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET status = 'forwarding', forward_to = ?, delete_after = ?,"
            " reminded_at = NULL, user_id = NULL, updated_at = ? WHERE id = ?",
            (forward_to, until, now(), mailbox_id),
        )
        stored.event(
            conn,
            "mailbox.forwarding",
            f"{row['local_part']}@ forwards to {target_address or 'nobody'} until {until[:10]},"
            " then it's deleted",
        )
    _offer_vault_export(server, conn, row, leaver["email"] if leaver else "", until)


def _offer_vault_export(
    server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, to: str, until: str
) -> None:
    """Their passwords in My Vault go with the mailbox: email them a one-off link to take them,
    to their outside address (never to the mailbox that's closing). Best effort."""
    from . import vault

    own = {a.lower() for a in addresses_of(conn, row)}
    if not to or to.lower() in own:
        return
    settings = server.settings
    token = vault.offer_export(settings, conn, row, to, until)
    if token:
        person = conn.execute("SELECT name FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        name = person["name"] if person else ""
        vault.send_export_link(settings, conn, to, f"{settings.public_url}/p/vault/{token}", until, name)


def extend(conn: sqlite3.Connection, mailbox_id: str, days: int) -> None:
    row = get(conn, mailbox_id)
    if row["status"] != "forwarding" or not row["delete_after"]:
        raise ProblemError(409, "not-forwarding", "This mailbox isn't due to be deleted", None)
    later = datetime.fromisoformat(row["delete_after"]) + timedelta(days=days)
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET delete_after = ?, reminded_at = NULL, updated_at = ? WHERE id = ?",
            (_iso(later), now(), mailbox_id),
        )
        stored.event(conn, "mailbox.extended", f"{row['local_part']}@ kept until {_iso(later)[:10]}")


def delete(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    """Gone from the mail server, with all its mail. Its address becomes free."""
    row = get(conn, mailbox_id)
    address = address_of(conn, row)
    # Leavers' mail stops coming to it: whoever has the address next mustn't get theirs.
    for other in conn.execute("SELECT * FROM mailboxes WHERE forward_to = ?", (mailbox_id,)).fetchall():
        try:
            _set_forward_script(server, conn, other, None)
        except (NotReady, JmapError, MailServerDown) as exc:
            raise problem_from(exc) from None
    if row["kind"] == "shared":
        members = [
            r["user_id"]
            for r in conn.execute("SELECT user_id FROM shared_members WHERE mailbox_id = ?", (mailbox_id,))
        ]
    else:
        members = []
    if row["server_id"]:
        try:
            server_admin.destroy_account(server.admin(), row["server_id"])
        except (JmapError, MailServerDown) as exc:
            raise problem_from(exc) from None
    server.forget(address)
    with transaction(conn):
        conn.execute("UPDATE mailboxes SET forward_to = NULL WHERE forward_to = ?", (mailbox_id,))
        conn.execute("DELETE FROM mailboxes WHERE id = ?", (mailbox_id,))
        stored.event(conn, "mailbox.deleted", f"{address} deleted")
    for user_id in members:
        sync_groups(server, conn, user_id)
    try:
        domains.refresh_catch_alls(server, conn, mailbox_id)
    except ProblemError as exc:
        log.warning("Couldn't switch off a catch-all to %s: %s", address, exc.detail or exc.title)


def due(
    conn: sqlite3.Connection, moment: datetime | None = None
) -> tuple[list[sqlite3.Row], list[sqlite3.Row]]:
    """(to delete now, to remind the Owner about) among forwarding mailboxes."""
    moment = moment or datetime.now(UTC)
    rows = conn.execute(
        "SELECT * FROM mailboxes WHERE status = 'forwarding' AND delete_after IS NOT NULL"
    ).fetchall()
    delete_now = [r for r in rows if datetime.fromisoformat(r["delete_after"]) <= moment]
    remind = [
        r
        for r in rows
        if r not in delete_now
        and not r["reminded_at"]
        and datetime.fromisoformat(r["delete_after"]) - REMIND_BEFORE <= moment
    ]
    return delete_now, remind


# ---------------------------------------------------------------------------- usage


def usage(server: MailServer, conn: sqlite3.Connection) -> dict[str, int]:
    ids = [
        r["server_id"] for r in conn.execute("SELECT server_id FROM mailboxes WHERE server_id IS NOT NULL")
    ]
    try:
        return server_admin.used_bytes(server.admin(), ids)
    except (JmapError, MailServerDown):
        return {}


def fullness(row: sqlite3.Row, used: int) -> int:
    """How full, in percent of its quota."""
    limit = float(row["quota_gb"]) * server_admin.GB
    return int(used * 100 / limit) if limit else 0
