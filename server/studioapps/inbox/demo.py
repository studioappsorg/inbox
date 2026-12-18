"""The Demo module's sample business (StudioHub README, "Demo accounts").

StudioHub's Demo module sends Inbox a document (format 1, studioappsorg/demo docs/formats/inbox.md):
the email domain, the staff who sign in, a shared mailbox, two months of mail, and (since Inbox
0.11) a few events and files. `load` sets the
domain (if none is chosen yet), gives the staff their mailboxes, makes the shared one, and places
each message straight into its folder on the mail server (JMAP Email/import), read or unread,
starred or answered, as if it had arrived. Nothing is sent.

An account counts as empty while it has no shared mailboxes and no mail in anyone's mailbox.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from typing import Any
from urllib.parse import urlsplit

from . import calendar, files, mail, mailboxes
from .db import transaction
from .errors import ProblemError
from .repositories import settings as stored
from .server import MailServer
from .stalwart.client import as_set

FORMAT = 1
FOLDERS = {"inbox": "inbox", "sent": "sent", "junk": "junk", "archive": "archive"}


class DemoError(ValueError):
    """The document isn't one Inbox can load."""


def _person_boxes(server: MailServer, conn: sqlite3.Connection) -> list[mail.Box]:
    out = []
    for row in conn.execute(
        "SELECT user_id FROM mailboxes WHERE kind = 'person' AND status = 'active' AND user_id IS NOT NULL"
    ).fetchall():
        out.append(mail.boxes(server, conn, row["user_id"])[0])
    return out


def _total(b: mail.Box) -> int:
    answer = b.jmap.one("Email/query", {"accountId": b.account, "limit": 1, "calculateTotal": True})
    return int(answer.get("total") or 0)


RESERVED = (".example", ".test", ".invalid", ".localhost", ".local")
"""Names kept out of the internet (RFC 2606, 6761), which the mail server won't take as a domain."""


def _reserved(domain: str) -> bool:
    return domain.endswith(RESERVED) or "." not in domain


def _usable(server: MailServer, wanted: str) -> str:
    """`wanted`, or for a reserved name its first part under this server's own address:
    swanriveryoga.example on demo.studioapps.org → swanriveryoga.demo.studioapps.org."""
    if not wanted:
        raise DemoError("The document has no domain")
    if not _reserved(wanted):
        return wanted
    settings = server.settings
    host = (
        urlsplit(settings.base_url.replace("{account}", settings.account_name or "")).hostname or ""
    ).lower()
    if not host or "." not in host or host.replace(".", "").isdigit() or _reserved(host):
        raise DemoError(
            f"{wanted} can't be a mail domain, and this server has no web address to make one from:"
            " set StudioHub's address first (Settings > Domain)"
        )
    return f"{wanted.split('.')[0]}.{host}"


def is_empty(server: MailServer, conn: sqlite3.Connection) -> bool:
    if not stored.get_group(conn, "mail", stored.MailDomain).domain:
        return True
    if conn.execute("SELECT 1 FROM mailboxes WHERE kind = 'shared'").fetchone():
        return False
    return all(_total(b) == 0 for b in _person_boxes(server, conn))


def clear(server: MailServer, conn: sqlite3.Connection) -> None:
    """The shared mailboxes go; everyone keeps their own mailbox, emptied."""
    for row in conn.execute("SELECT id FROM mailboxes WHERE kind = 'shared'").fetchall():
        mailboxes.set_members(server, conn, row["id"], [])  # the server won't remove a group with members
        mailboxes.delete(server, conn, row["id"])
    for b in _person_boxes(server, conn):
        while True:
            ids = b.jmap.one("Email/query", {"accountId": b.account, "limit": 500}).get("ids") or []
            if not ids:
                break
            b.jmap.one("Email/set", {"accountId": b.account, "destroy": ids})
        # Their own events (not Bookings', which Bookings keeps) and files go too.
        events = (
            b.jmap.one("CalendarEvent/query", {"accountId": b.account, "limit": 1000}, calendar.USING).get(
                "ids"
            )
            or []
        )
        if events:
            got = b.jmap.one(
                "CalendarEvent/get",
                {"accountId": b.account, "ids": events, "properties": ["id", "uid"]},
                calendar.USING,
            )["list"]
            mine = [e["id"] for e in got if not str(e.get("uid") or "").endswith(calendar.BOOKINGS_UID)]
            if mine:
                b.jmap.one("CalendarEvent/set", {"accountId": b.account, "destroy": mine}, calendar.USING)
        top = [n["id"] for n in files.tree(b, b.account) if n["parent"] == f"{b.account}."]
        loose = [n for n in files.listing(b, f"{b.account}.", 0, 1000)["data"] if not n["folder"]]
        gone = top + [n["id"] for n in loose]
        if gone:
            files.delete(b, gone)


def _message(item: dict[str, Any], address: Any) -> bytes:
    message = EmailMessage()
    message["From"] = address(item["from"])
    message["To"] = ", ".join(address(a) for a in item.get("to", []))
    if item.get("cc"):
        message["Cc"] = ", ".join(address(a) for a in item["cc"])
    message["Subject"] = item["subject"]
    message["Date"] = format_datetime(_when(item["at"]))
    message["Message-ID"] = item["message_id"]
    if item.get("in_reply_to"):
        message["In-Reply-To"] = item["in_reply_to"]
    if item.get("references"):
        message["References"] = " ".join(item["references"])
    message.set_content(item.get("text", ""))
    return message.as_bytes()


def _when(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        raise DemoError(f"{value!r} has no time zone")
    return moment


def load(server: MailServer, conn: sqlite3.Connection, body: dict[str, Any]) -> dict[str, Any]:
    """Everything in the document, into the account. The caller has checked it's empty, or cleared it."""
    from .hub import make_missing, upsert_user

    if body.get("format") != FORMAT:
        raise DemoError(f"Inbox loads format {FORMAT}, not {body.get('format')!r}")
    records = body.get("records") or {}
    people: dict[str, str] = body.get("people") or {}
    warnings: list[str] = []

    # The domain: the sample's, unless the account has chosen one already. A reserved name such as
    # swanriveryoga.example, which the mail server refuses, becomes one under this server's address.
    current = stored.get_group(conn, "mail", stored.MailDomain)
    unused = not conn.execute("SELECT 1 FROM mailboxes").fetchone()
    if not current.domain or (_reserved(current.domain) and unused):
        domain = _usable(server, str(records.get("domain") or "").strip().lower())
        with transaction(conn):
            stored.put_group(conn, "mail", stored.MailDomain(domain=domain))
            stored.event(conn, "domain.set", f"Email domain set to {domain} (demo)")
    server.domain_for(conn)
    server.apply_routing()

    # The staff who sign in, with their mailboxes (and everyone else the hub has given Inbox to).
    users: dict[str, str] = {}
    with transaction(conn):
        for s in records.get("staff", []):
            hub_id = people.get(s["key"])
            if hub_id:
                users[s["key"]], _new = upsert_user(conn, hub_id, s["email"], s["name"], "user")
    make_missing(server, conn)
    owners = [
        r["id"]
        for r in conn.execute("SELECT id FROM users WHERE role = 'owner' AND active = 1 ORDER BY created_at")
    ]

    # The mailboxes: a key → (the mailbox's id, someone who can open it).
    boxes: dict[str, tuple[str, str]] = {}
    for m in records.get("mailboxes", []):
        if m["kind"] == "person":
            user_id = users.get(m["key"])
            row = mailboxes.of_user(conn, user_id) if user_id else None
            if row is None:
                warnings.append(f"{m['key']} has no mailbox (not in StudioHub's people)")
                continue
            boxes[m["key"]] = (str(row["id"]), str(user_id))
        elif m["kind"] == "shared":
            members: list[str] = []
            for who in m.get("members", []):
                members += owners if who == "owners" else [users[who]] if who in users else []
            members = list(dict.fromkeys(members))
            mailbox_id = mailboxes.create_shared(
                server, conn, m["local"], m.get("name") or m["local"], members
            )
            if not members:
                warnings.append(f"{m['local']}@ has nobody to open it, so its mail was left out")
                continue
            boxes[m["key"]] = (mailbox_id, members[0])
        else:
            raise DemoError(f"{m['kind']!r} isn't a kind of mailbox")

    addresses = {
        key: mailboxes.address_of(conn, mailboxes.get(conn, mailbox_id))
        for key, (mailbox_id, _u) in boxes.items()
    }
    names = {key: mailboxes.get(conn, mailbox_id)["display_name"] for key, (mailbox_id, _u) in boxes.items()}

    def address(a: dict[str, str]) -> str:
        if "mailbox" in a:
            key = a["mailbox"]
            if key not in addresses:
                raise DemoError(f"No mailbox {key!r}")
            return formataddr((names[key] or "", addresses[key]))
        return formataddr((a.get("name", ""), a["email"]))

    # The mail, mailbox by mailbox, straight into its folders.
    placed = 0
    by_box: dict[str, list[dict[str, Any]]] = {}
    for item in records.get("messages", []):
        if item["mailbox"] in boxes:
            by_box.setdefault(item["mailbox"], []).append(item)
    for key, items in by_box.items():
        mailbox_id, user_id = boxes[key]
        b = mail.box(server, conn, user_id, mailbox_id)
        folders: dict[str, str] = {}
        batch: dict[str, Any] = {}
        for n, item in enumerate(items):
            role = FOLDERS.get(item.get("folder", "inbox"))
            if role is None:
                raise DemoError(f"{item.get('folder')!r} isn't a folder")
            if role not in folders:
                folders[role] = mail.folder_by_role(b, role)
            blob = b.jmap.upload(b.account, _message(item, address), "message/rfc822")
            keywords = [k for k, on in (("$seen", item.get("seen", True)), ("$flagged", item.get("flagged")),
                                        ("$answered", item.get("answered"))) if on]  # fmt: skip
            batch[f"m{n}"] = {
                "blobId": blob["blobId"], "mailboxIds": {folders[role]: True}, "keywords": as_set(keywords),
                "receivedAt": _when(item["at"]).isoformat().replace("+00:00", "Z"),
            }  # fmt: skip
        for start in range(0, len(batch), 50):
            part = dict(list(batch.items())[start : start + 50])
            answer = b.jmap.one("Email/import", {"accountId": b.account, "emails": part})
            if answer.get("notCreated"):
                raise ProblemError(
                    502, "mail-server", "The mail server refused some of the mail", str(answer["notCreated"])
                )
            placed += len(answer.get("created") or {})

    events = _events(server, conn, boxes, records.get("events") or [], warnings)
    files_made = _files(server, conn, boxes, records.get("files") or [], warnings)
    return {
        "ids": {key: mailbox_id for key, (mailbox_id, _u) in boxes.items()},
        "counts": {"mailboxes": len(boxes), "messages": placed, "events": events, "files": files_made},
        "warnings": warnings,
    }


def _viewer(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, user_id: str) -> calendar.Viewer:
    b = mail.box(server, conn, user_id, mailbox_id)
    return calendar.Viewer(box=b, me=frozenset({b.address.lower()}), names={}, teams=frozenset())


EVENT_FIELDS = ("title", "start", "end", "all_day", "time_zone", "location", "notes", "repeat", "reminders")


def _events(
    server: MailServer,
    conn: sqlite3.Connection,
    boxes: dict[str, tuple[str, str]],
    items: list[dict[str, Any]],
    warnings: list[str],
) -> int:
    """Events in a mailbox's calendar (its default one): a team meeting, a dentist's appointment."""
    made = 0
    for item in items:
        if item["mailbox"] not in boxes:
            warnings.append(f"{item.get('key')}: no mailbox {item['mailbox']!r} for it")
            continue
        mailbox_id, user_id = boxes[item["mailbox"]]
        v = _viewer(server, conn, mailbox_id, user_id)
        default = next(
            (
                c
                for c in calendar.calendars(v)
                if calendar.split(c["id"])[0] == v.box.account and c["can_write"]
            ),
            None,
        )
        if default is None:
            warnings.append(f"{item.get('key')}: {item['mailbox']} has no calendar")
            continue
        try:
            e = calendar.EventIn.model_validate(
                {
                    "calendar_id": default["id"],
                    **{k: item[k] for k in EVENT_FIELDS if k in item},
                }
            )
        except ValueError as exc:
            raise DemoError(f"{item.get('key')}: {exc}") from exc
        calendar.create_event(v, e)
        made += 1
    return made


def _files(
    server: MailServer,
    conn: sqlite3.Connection,
    boxes: dict[str, tuple[str, str]],
    items: list[dict[str, Any]],
    warnings: list[str],
) -> int:
    """Files in a mailbox's files space, in their folders: a team's timetable and pose sheets."""
    made = 0
    for item in items:
        if item["mailbox"] not in boxes:
            warnings.append(f"{item.get('key')}: no mailbox {item['mailbox']!r} for it")
            continue
        mailbox_id, user_id = boxes[item["mailbox"]]
        b = mail.box(server, conn, user_id, mailbox_id)
        parts = [p for p in str(item["path"]).split("/") if p]
        if not parts:
            raise DemoError(f"{item.get('key')}: no path")
        name = parts.pop()
        try:
            folder = files.ensure_folders(b, f"{b.account}.", parts) if parts else f"{b.account}."
            files.upload(
                b,
                folder,
                name,
                str(item.get("text", "")).encode(),
                item.get("type") or "text/plain",
                "replace",
            )
        except files.FilesProblem as exc:
            raise DemoError(f"{item.get('key')}: {exc}") from exc
        made += 1
    return made
