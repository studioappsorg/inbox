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

from . import addresses, secretbox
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


def address_of(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    mail = stored.get_group(conn, "mail", stored.MailDomain)
    return f"{row['local_part']}@{mail.domain}"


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
    mail = stored.get_group(conn, "mail", stored.MailDomain)
    aliases = [
        f"{a['local_part']}@{mail.domain}"
        for a in conn.execute(
            "SELECT local_part FROM aliases WHERE mailbox_id = ? ORDER BY local_part", (row["id"],)
        ).fetchall()
    ]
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
        target = conn.execute(
            "SELECT local_part FROM mailboxes WHERE id = ?", (row["forward_to"],)
        ).fetchone()
        forward = f"{target['local_part']}@{mail.domain}" if target else None
    devices = conn.execute("SELECT COUNT(*) FROM devices WHERE mailbox_id = ?", (row["id"],)).fetchone()[0]
    return {
        "id": row["id"],
        "kind": row["kind"],
        "address": f"{row['local_part']}@{mail.domain}" if mail.domain else row["local_part"],
        "local_part": row["local_part"],
        "name": row["display_name"],
        "status": row["status"],
        "quota_gb": row["quota_gb"],
        "used_bytes": (used or {}).get(str(row["server_id"]), None) if row["server_id"] else None,
        "person": person,
        "members": members,
        "aliases": aliases,
        "forward_to": forward,
        "delete_after": row["delete_after"],
        "devices": devices,
        "ready": bool(row["server_id"]),
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------------------- making them


def _record(
    conn: sqlite3.Connection,
    *,
    kind: str,
    user_id: str | None,
    local: str,
    name: str,
    quota: float,
    server_id: str,
    credential: str | None,
) -> str:
    mailbox_id = new_id("mailbox")
    moment = now()
    conn.execute(
        "INSERT INTO mailboxes (id, kind, user_id, local_part, display_name, server_id, credential, quota_gb,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (mailbox_id, kind, user_id, local, name, server_id, credential, quota, moment, moment),
    )
    return mailbox_id


def _check_free(conn: sqlite3.Connection, local: str, ignore: str = "") -> None:
    why = addresses.problem(local)
    if why:
        raise ProblemError(422, "bad-address", "That address can't be used", why)
    clash = addresses.taken(conn, local, ignore_mailbox=ignore)
    if clash:
        raise ProblemError(409, "address-taken", "That address is taken", f"{local}@ is {clash}.")


def create_person(
    server: MailServer, conn: sqlite3.Connection, user_id: str, local: str | None = None
) -> str:
    """The person's mailbox, at `local` or the suggested address. Returns its id. Does nothing
    (and returns the existing id) when they already have one."""
    existing = of_user(conn, user_id)
    if existing:
        return str(existing["id"])
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise not_found("Person", user_id)
    local = (local or addresses.suggest(conn, user["name"], user["email"]).local).lower()
    _check_free(conn, local)
    options = stored.get_group(conn, "mailboxes", stored.Mailboxes)
    try:
        _domain, domain_id = server.domain_for(conn)
        password = secretbox.new_password()
        server_id = server_admin.create_user(
            server.admin(),
            domain_id,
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
        # Mail servers are expected to have postmaster@ and abuse@: the first owner gets them.
        for reserved in ("postmaster", "abuse"):
            _add_alias(server, conn, mailbox_id, reserved, check=False)
    sync_groups(server, conn, user_id)
    return mailbox_id


def create_shared(
    server: MailServer, conn: sqlite3.Connection, local: str, name: str, member_ids: list[str]
) -> str:
    local = local.strip().lower()
    _check_free(conn, local)
    options = stored.get_group(conn, "mailboxes", stored.Mailboxes)
    try:
        _domain, domain_id = server.domain_for(conn)
        server_id = server_admin.create_group(
            server.admin(), domain_id, local, name, server_admin.Quota(options.default_quota_gb)
        )
    except (NotReady, JmapError, MailServerDown) as exc:
        raise problem_from(exc) from None
    with transaction(conn):
        mailbox_id = _record(
            conn,
            kind="shared",
            user_id=None,
            local=local,
            name=name,
            quota=options.default_quota_gb,
            server_id=server_id,
            credential=None,
        )
        stored.event(conn, "mailbox.created", f"Shared mailbox {local}@ made")
    set_members(server, conn, mailbox_id, member_ids)
    return mailbox_id


# ---------------------------------------------------------------------------- changes


def rename(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, new_local: str) -> None:
    """A new address. The old one keeps working as an alias, so nothing sent to it is lost."""
    row = get(conn, mailbox_id)
    new_local = new_local.strip().lower()
    if new_local == row["local_part"]:
        return
    own_alias = conn.execute(
        "SELECT id FROM aliases WHERE mailbox_id = ? AND local_part = ?", (mailbox_id, new_local)
    ).fetchone()
    _check_free(conn, new_local, ignore=mailbox_id)
    old = row["local_part"]
    old_address = address_of(conn, row)
    with transaction(conn):
        if own_alias:
            conn.execute("DELETE FROM aliases WHERE id = ?", (own_alias["id"],))
        conn.execute(
            "INSERT INTO aliases (id, mailbox_id, local_part, created_at) VALUES (?, ?, ?, ?)",
            (new_id("alias"), mailbox_id, old, now()),
        )
        conn.execute(
            "UPDATE mailboxes SET local_part = ?, updated_at = ? WHERE id = ?", (new_local, now(), mailbox_id)
        )
        stored.event(conn, "mailbox.renamed", f"{old}@ is now {new_local}@ (the old address still works)")
    try:
        server_admin.rename(server.admin(), row["server_id"], new_local)
        _push_aliases(server, conn, mailbox_id)
    except (NotReady, JmapError, MailServerDown) as exc:
        with transaction(conn):  # put it back as it was
            conn.execute("DELETE FROM aliases WHERE mailbox_id = ? AND local_part = ?", (mailbox_id, old))
            conn.execute("UPDATE mailboxes SET local_part = ? WHERE id = ?", (old, mailbox_id))
        raise problem_from(exc) from None
    server.forget(old_address)


def _push_aliases(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    row = get(conn, mailbox_id)
    _domain, domain_id = server.domain_for(conn)
    locals_ = [
        a["local_part"]
        for a in conn.execute("SELECT local_part FROM aliases WHERE mailbox_id = ?", (mailbox_id,)).fetchall()
    ]
    server_admin.set_aliases(server.admin(), row["server_id"], domain_id, locals_)


def _add_alias(
    server: MailServer, conn: sqlite3.Connection, mailbox_id: str, local: str, *, check: bool = True
) -> None:
    if check:
        _check_free(conn, local)
    with transaction(conn):
        conn.execute(
            "INSERT OR IGNORE INTO aliases (id, mailbox_id, local_part, created_at) VALUES (?, ?, ?, ?)",
            (new_id("alias"), mailbox_id, local, now()),
        )
    try:
        _push_aliases(server, conn, mailbox_id)
    except (NotReady, JmapError, MailServerDown) as exc:
        with transaction(conn):
            conn.execute("DELETE FROM aliases WHERE mailbox_id = ? AND local_part = ?", (mailbox_id, local))
        raise problem_from(exc) from None


def add_alias(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, local: str) -> None:
    get(conn, mailbox_id)
    _add_alias(server, conn, mailbox_id, local.strip().lower())
    with transaction(conn):
        stored.event(conn, "alias.added", f"{local}@ now arrives in {get(conn, mailbox_id)['local_part']}@")


def remove_alias(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, local: str) -> None:
    with transaction(conn):
        removed = conn.execute(
            "DELETE FROM aliases WHERE mailbox_id = ? AND local_part = ?", (mailbox_id, local)
        ).rowcount
        if removed:
            stored.event(conn, "alias.removed", f"{local}@ no longer arrives anywhere")
    if not removed:
        raise not_found("Alias", local)
    try:
        _push_aliases(server, conn, mailbox_id)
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
    """Their Inbox access was taken away: mail keeps arriving and is kept; phones stop working."""
    row = get(conn, mailbox_id)
    if row["status"] != "active":
        return
    _revoke_devices(server, conn, row)
    with transaction(conn):
        conn.execute(
            "UPDATE mailboxes SET status = 'disabled', updated_at = ? WHERE id = ?", (now(), mailbox_id)
        )
        stored.event(conn, "mailbox.disabled", f"{row['local_part']}@ switched off (mail kept)")
    _passwords(server, conn, row, False)


def enable(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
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
    chosen = stored.get_group(conn, "passwords", stored.Passwords)
    if row["kind"] == "person" and chosen.for_address(address_of(conn, row)):
        _passwords(server, conn, row, True)


def _passwords(server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, allowed: bool) -> None:
    """Their password vault follows their mailbox: off when it's switched off or they leave."""
    if row["kind"] != "person":
        return
    from . import passwords

    passwords.review(server.settings, {address_of(conn, row): allowed})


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
    jmap = login(server, conn, row)
    account = jmap.account_id
    scripts = jmap.one("SieveScript/get", {"accountId": account}, using=_SIEVE_USING)["list"]
    have = next((s for s in scripts if s["name"] == FORWARD_SCRIPT), None)
    if target is None:
        if have:
            jmap.one("SieveScript/set", {"accountId": account, "destroy": [have["id"]]}, using=_SIEVE_USING)
        return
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
    _passwords(server, conn, row, False)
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
    _passwords(server, conn, row, False)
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
