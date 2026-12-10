"""Reading and sending mail for the signed-in person, in their own mailbox and the shared ones
they belong to. Everything goes to the mail server over JMAP, signed in as their mailbox; Inbox
keeps no copy of anyone's mail.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote as urlquote

from . import mailboxes, sanitize
from .errors import ProblemError
from .server import MailServer
from .stalwart.client import Jmap, set_result

# The folders every mailbox has, by role, in the order the client lists them.
ROLE_ORDER = ["inbox", "drafts", "sent", "archive", "junk", "trash"]
ROLE_NAMES = {
    "inbox": "Inbox",
    "drafts": "Drafts",
    "sent": "Sent",
    "archive": "Archive",
    "junk": "Junk",
    "trash": "Deleted",
}
SUMMARY = [
    "id", "threadId", "mailboxIds", "keywords", "from", "to", "cc", "subject", "preview",
    "receivedAt", "size", "hasAttachment",
]  # fmt: skip
PAGE_SIZES = (25, 50, 100)


@dataclass(frozen=True, slots=True)
class Box:
    """A mailbox the person may open: their own, or a shared one."""

    mailbox_id: str
    jmap: Jmap
    account: str
    """The mail server's account id for it, as this login sees it."""
    address: str
    name: str
    shared: bool


def boxes(server: MailServer, conn: sqlite3.Connection, user_id: str) -> list[Box]:
    """The person's mailbox first, then the shared ones they belong to."""
    own = mailboxes.of_user(conn, user_id)
    if own is None or own["status"] != "active":
        raise ProblemError(404, "no-mailbox", "You don't have a mailbox yet", "Ask an owner to make you one.")
    jmap = mailboxes.login(server, conn, own)
    found = [
        Box(own["id"], jmap, jmap.account_id, mailboxes.address_of(conn, own), own["display_name"], False)
    ]
    shared = conn.execute(
        "SELECT m.* FROM shared_members s JOIN mailboxes m ON m.id = s.mailbox_id"
        " WHERE s.user_id = ? AND m.kind = 'shared' ORDER BY m.local_part",
        (user_id,),
    ).fetchall()
    if shared:
        by_address = {str(v.get("name", "")).lower(): k for k, v in jmap.accounts().items()}
        missing = [r for r in shared if mailboxes.address_of(conn, r).lower() not in by_address]
        if missing:
            by_address = {
                str(v.get("name", "")).lower(): k
                for k, v in jmap.session(refresh=True).get("accounts", {}).items()
            }
        for row in shared:
            address = mailboxes.address_of(conn, row)
            account = by_address.get(address.lower())
            if account:
                found.append(Box(row["id"], jmap, account, address, row["display_name"], True))
    return found


def box(server: MailServer, conn: sqlite3.Connection, user_id: str, mailbox_id: str) -> Box:
    for item in boxes(server, conn, user_id):
        if item.mailbox_id == mailbox_id:
            return item
    raise ProblemError(
        404, "not-found", "Mailbox not found", "It isn't yours, or it's no longer shared with you."
    )


# ---------------------------------------------------------------------------- folders


def folders(b: Box) -> list[dict[str, Any]]:
    found = b.jmap.one(
        "Mailbox/get",
        {
            "accountId": b.account,
            "properties": ["name", "role", "parentId", "totalEmails", "unreadEmails", "sortOrder"],
        },
    )["list"]

    def order(f: dict[str, Any]) -> tuple[int, int, str]:
        role = f.get("role") or ""
        return (
            ROLE_ORDER.index(role) if role in ROLE_ORDER else len(ROLE_ORDER),
            f.get("sortOrder") or 0,
            f["name"].lower(),
        )

    return [
        {
            "id": f["id"],
            "name": ROLE_NAMES.get(f.get("role") or "", f["name"]),
            "role": f.get("role"),
            "parent_id": f.get("parentId"),
            "total": f.get("totalEmails", 0),
            "unread": f.get("unreadEmails", 0),
        }
        for f in sorted(found, key=order)
    ]


def folder_by_role(b: Box, role: str) -> str:
    for f in folders(b):
        if f["role"] == role:
            return str(f["id"])
    if role == "archive":  # not every mailbox starts with one
        answer = b.jmap.one(
            "Mailbox/set", {"accountId": b.account, "create": {"a": {"name": "Archive", "role": "archive"}}}
        )
        return str(set_result(answer, "a")["id"])
    raise ProblemError(404, "no-folder", f"No {ROLE_NAMES.get(role, role)} folder", None)


def create_folder(b: Box, name: str, parent_id: str | None) -> str:
    answer = b.jmap.one(
        "Mailbox/set", {"accountId": b.account, "create": {"f": {"name": name, "parentId": parent_id}}}
    )
    return str(set_result(answer, "f")["id"])


def rename_folder(b: Box, folder_id: str, name: str) -> None:
    answer = b.jmap.one("Mailbox/set", {"accountId": b.account, "update": {folder_id: {"name": name}}})
    set_result(answer, folder_id, action="updated")


def delete_folder(b: Box, folder_id: str) -> None:
    """Only an empty folder of the person's own making (the mail server refuses others)."""
    answer = b.jmap.one(
        "Mailbox/set", {"accountId": b.account, "destroy": [folder_id], "onDestroyRemoveEmails": False}
    )
    if folder_id not in (answer.get("destroyed") or []):
        reason = (answer.get("notDestroyed") or {}).get(folder_id, {})
        detail = (
            "Move or delete what's in it first."
            if reason.get("type") == "mailboxHasEmail"
            else reason.get("description")
        )
        raise ProblemError(409, "folder-not-deleted", "That folder can't be deleted", detail)


# ---------------------------------------------------------------------------- lists


def _summary(e: dict[str, Any]) -> dict[str, Any]:
    keywords = e.get("keywords") or {}
    return {
        "id": e["id"],
        "thread_id": e.get("threadId"),
        "folders": sorted((e.get("mailboxIds") or {}).keys()),
        "from": e.get("from") or [],
        "to": e.get("to") or [],
        "cc": e.get("cc") or [],
        "subject": e.get("subject") or "",
        "preview": e.get("preview") or "",
        "received_at": e.get("receivedAt"),
        "size": e.get("size", 0),
        "attachments": bool(e.get("hasAttachment")),
        "seen": bool(keywords.get("$seen")),
        "flagged": bool(keywords.get("$flagged")),
        "answered": bool(keywords.get("$answered")),
        "draft": bool(keywords.get("$draft")),
    }


def search_filter(
    folder_id: str | None, text: str = "", unread: bool = False, flagged: bool = False,
    attachments: bool = False, after: str = "", before: str = "",
) -> dict[str, Any]:  # fmt: skip
    conditions: list[dict[str, Any]] = []
    if folder_id:
        conditions.append({"inMailbox": folder_id})
    if text.strip():
        conditions.append({"text": text.strip()[:200]})
    if unread:
        conditions.append({"notKeyword": "$seen"})
    if flagged:
        conditions.append({"hasKeyword": "$flagged"})
    if attachments:
        conditions.append({"hasAttachment": True})
    if after:
        conditions.append({"after": f"{after}T00:00:00Z"})
    if before:
        conditions.append({"before": f"{before}T23:59:59Z"})
    if not conditions:
        return {}
    return conditions[0] if len(conditions) == 1 else {"operator": "AND", "conditions": conditions}


def page(b: Box, filter_: dict[str, Any], position: int, limit: int) -> dict[str, Any]:
    """One page of a folder or a search, newest first, with how many there are altogether."""
    answers = b.jmap.call(
        [
            (
                "Email/query",
                {
                    "accountId": b.account,
                    "filter": filter_ or None,
                    "sort": [{"property": "receivedAt", "isAscending": False}],
                    "position": position,
                    "limit": limit,
                    "calculateTotal": True,
                },
                "q",
            ),
            (
                "Email/get",
                {
                    "accountId": b.account,
                    "#ids": {"resultOf": "q", "name": "Email/query", "path": "/ids"},
                    "properties": SUMMARY,
                },
                "g",
            ),
        ]
    )
    query, got = answers[0][1], answers[1][1]
    by_id = {e["id"]: e for e in got["list"]}
    return {
        "data": [_summary(by_id[i]) for i in query["ids"] if i in by_id],
        "total": query.get("total", len(query["ids"])),
        "position": query.get("position", position),
        "state": got.get("state"),
    }


# ---------------------------------------------------------------------------- one message


def _attachment_url(base: str, b: Box, message_id: str, blob: str, name: str, inline: bool = False) -> str:
    query = f"?name={urlquote(name or 'file')}" + ("&inline=1" if inline else "")
    return f"{base}/api/v1/mail/{b.mailbox_id}/messages/{message_id}/blobs/{urlquote(blob)}{query}"


def read(
    b: Box, message_id: str, *, base: str, show_remote: bool = False, mark_seen: bool = True
) -> dict[str, Any]:
    got = b.jmap.one(
        "Email/get",
        {
            "accountId": b.account,
            "ids": [message_id],
            "properties": [
                *SUMMARY, "replyTo", "bcc", "sentAt", "messageId", "inReplyTo", "references",
                "htmlBody", "textBody", "attachments", "bodyValues",
            ],
            "fetchHTMLBodyValues": True,
            "fetchTextBodyValues": True,
            "maxBodyValueBytes": 2_000_000,
            "bodyProperties": ["partId", "blobId", "type", "name", "size", "cid", "disposition"],
        },
    )  # fmt: skip
    if not got["list"]:
        raise ProblemError(404, "not-found", "Message not found", "It may have been moved or deleted.")
    e = got["list"][0]
    values = e.get("bodyValues") or {}
    html_parts = [
        values[p["partId"]]["value"]
        for p in e.get("htmlBody") or []
        if p.get("partId") in values and p.get("type") == "text/html"
    ]
    text_parts = [values[p["partId"]]["value"] for p in e.get("textBody") or [] if p.get("partId") in values]
    attachments = e.get("attachments") or []
    by_cid = {str(a.get("cid") or "").strip("<>"): a for a in attachments if a.get("cid")}

    def inline(cid: str) -> str | None:
        part = by_cid.get(cid)
        return (
            _attachment_url(base, b, message_id, part["blobId"], part.get("name") or cid, inline=True)
            if part
            else None
        )

    held = False
    if html_parts:
        body, held = sanitize.clean("".join(html_parts), show_remote=show_remote, inline=inline)
    else:
        body = sanitize.text_to_html("\n".join(text_parts))
    if mark_seen and not (e.get("keywords") or {}).get("$seen"):
        b.jmap.one("Email/set", {"accountId": b.account, "update": {message_id: {"keywords/$seen": True}}})
        e.setdefault("keywords", {})["$seen"] = True
    return {
        **_summary(e),
        "reply_to": e.get("replyTo") or [],
        "bcc": e.get("bcc") or [],
        "sent_at": e.get("sentAt"),
        "message_id": (e.get("messageId") or [None])[0],
        "references": [*(e.get("references") or [])],
        "html": body,
        "text": "\n".join(text_parts) if text_parts else sanitize.html_to_text("".join(html_parts)),
        "remote_held": held,
        "attachments": [
            {
                "name": a.get("name") or "attachment",
                "type": a.get("type") or "application/octet-stream",
                "size": a.get("size") or 0,
                "url": _attachment_url(base, b, message_id, a["blobId"], a.get("name") or "attachment"),
                "inline": bool(a.get("cid")) and (a.get("disposition") or "") != "attachment",
            }
            for a in attachments
        ],
    }


def blob(b: Box, blob_id: str, name: str) -> bytes:
    return b.jmap.download(b.account, blob_id, name)


# ---------------------------------------------------------------------------- changes


def change(
    b: Box,
    ids: list[str],
    *,
    seen: bool | None = None,
    flagged: bool | None = None,
    move_to: str | None = None,
) -> list[str]:
    """Mark read/unread, star, or move to a folder (by id). Returns the ids changed."""
    patch: dict[str, Any] = {}
    if seen is not None:
        patch["keywords/$seen"] = True if seen else None
    if flagged is not None:
        patch["keywords/$flagged"] = True if flagged else None
    if move_to:
        patch["mailboxIds"] = {move_to: True}
    if not patch or not ids:
        return []
    answer = b.jmap.one("Email/set", {"accountId": b.account, "update": {i: patch for i in ids[:500]}})
    return sorted((answer.get("updated") or {}).keys())


def junk(b: Box, ids: list[str], is_junk: bool) -> list[str]:
    """Junk, or not junk: moves it, and says so with the $junk/$notjunk keywords, which the mail
    server's spam filter learns from."""
    target = folder_by_role(b, "junk" if is_junk else "inbox")
    patch = {
        "mailboxIds": {target: True},
        "keywords/$junk": True if is_junk else None,
        "keywords/$notjunk": None if is_junk else True,
    }
    answer = b.jmap.one("Email/set", {"accountId": b.account, "update": {i: patch for i in ids[:500]}})
    return sorted((answer.get("updated") or {}).keys())


def trash(b: Box, ids: list[str]) -> dict[str, list[str]]:
    """To Deleted; already in Deleted (or Junk): gone for good."""
    trash_id = folder_by_role(b, "trash")
    junk_id = next((f["id"] for f in folders(b) if f["role"] == "junk"), None)
    found = b.jmap.one("Email/get", {"accountId": b.account, "ids": ids[:500], "properties": ["mailboxIds"]})[
        "list"
    ]
    destroy = [e["id"] for e in found if set(e["mailboxIds"]) <= {trash_id, junk_id}]
    move = [e["id"] for e in found if e["id"] not in destroy]
    args: dict[str, Any] = {"accountId": b.account}
    if move:
        args["update"] = {i: {"mailboxIds": {trash_id: True}} for i in move}
    if destroy:
        args["destroy"] = destroy
    answer = b.jmap.one("Email/set", args)
    return {"moved": sorted((answer.get("updated") or {}).keys()), "deleted": answer.get("destroyed") or []}


def empty_folder(b: Box, folder_id: str) -> int:
    """Deleted or Junk only: everything in it gone for good."""
    roles = {f["id"]: f["role"] for f in folders(b)}
    if roles.get(folder_id) not in ("trash", "junk"):
        raise ProblemError(409, "not-emptiable", "Only Deleted and Junk can be emptied", None)
    total = 0
    while True:
        ids = b.jmap.one(
            "Email/query", {"accountId": b.account, "filter": {"inMailbox": folder_id}, "limit": 500}
        )["ids"]
        if not ids:
            return total
        b.jmap.one("Email/set", {"accountId": b.account, "destroy": ids})
        total += len(ids)
