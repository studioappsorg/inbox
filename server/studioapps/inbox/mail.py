"""Reading and sending mail for the signed-in person, in their own mailbox and the shared ones
they belong to. Everything goes to the mail server over JMAP, signed in as their mailbox; Inbox
keeps no copy of anyone's mail.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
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
    "receivedAt", "size", "hasAttachment", "header:X-Uniform-Type-Identifier:asText",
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
    aliases: tuple[str, ...] = ()
    """Its other addresses, on any of the business's domains: it can send From these too."""


def boxes(server: MailServer, conn: sqlite3.Connection, user_id: str) -> list[Box]:
    """The person's mailbox first, then the shared ones they belong to."""
    own = mailboxes.of_user(conn, user_id)
    if own is None or own["status"] != "active":
        raise ProblemError(404, "no-mailbox", "You don't have a mailbox yet", "Ask an owner to make you one.")
    jmap = mailboxes.login(server, conn, own)
    found = [
        Box(
            own["id"],
            jmap,
            jmap.account_id,
            mailboxes.address_of(conn, own),
            own["display_name"],
            False,
            mailboxes.send_from(conn, own),
        )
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
                aliases = mailboxes.send_from(conn, row)
                found.append(Box(row["id"], jmap, account, address, row["display_name"], True, aliases))
    return found


def box(server: MailServer, conn: sqlite3.Connection, user_id: str, mailbox_id: str) -> Box:
    for item in boxes(server, conn, user_id):
        if item.mailbox_id == mailbox_id:
            return item
    raise ProblemError(
        404, "not-found", "Mailbox not found", "It isn't yours, or it's no longer shared with you."
    )


# ---------------------------------------------------------------------------- folders


SEPARATOR = "/"
"""Between a folder and the one it's inside, in the mail server's folder paths ("Inbox/Archive"),
as rules (Sieve fileinto) and phones (IMAP) name them. So no folder name may have one."""


def folders(b: Box) -> list[dict[str, Any]]:
    """Every folder as a tree, flattened: each one straight after the folder it's inside.

    `path` is the mail server's name for it ("Inbox/Archive"), which rules use; `label` is the
    same in the names people see, with arrows between; `depth` is how far in it is (0 at the top).
    """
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

    notes = notes_tree(found)  # Notes are their own tool, not mail folders (notes.py)
    found = [f for f in found if f["id"] not in notes]
    ids = {f["id"] for f in found}
    inside: dict[str | None, list[dict[str, Any]]] = {}
    for f in found:
        parent = f.get("parentId")
        inside.setdefault(parent if parent in ids else None, []).append(f)

    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def walk(parent: str | None, path: str, label: str, depth: int) -> None:
        for f in sorted(inside.get(parent, []), key=order):
            if f["id"] in seen:  # a loop: shouldn't happen, but never hang on one
                continue
            seen.add(f["id"])
            shown = ROLE_NAMES.get(f.get("role") or "", f["name"])
            here = f"{path}{SEPARATOR}{f['name']}" if path else f["name"]
            here_label = f"{label} \u203a {shown}" if label else shown
            out.append(
                {
                    "id": f["id"],
                    "name": shown,
                    "role": f.get("role"),
                    "parent_id": f.get("parentId") if f.get("parentId") in ids else None,
                    "path": here,
                    "label": here_label,
                    "depth": depth,
                    "total": f.get("totalEmails", 0),
                    "unread": f.get("unreadEmails", 0),
                }
            )
            walk(f["id"], here, here_label, depth + 1)

    walk(None, "", "", 0)
    return out


def notes_tree(found: list[dict[str, Any]]) -> set[str]:
    """The Notes folder (top level, no role, named Notes) and every folder inside it."""
    root = next(
        (f for f in found if not f.get("parentId") and not f.get("role") and f["name"] == "Notes"), None
    )
    if root is None:
        return set()
    ids = {root["id"]}
    grew = True
    while grew:
        grew = False
        for f in found:
            if f.get("parentId") in ids and f["id"] not in ids:
                ids.add(f["id"])
                grew = True
    return ids


def notes_folders(b: Box) -> set[str]:
    found = b.jmap.one("Mailbox/get", {"accountId": b.account, "properties": ["name", "role", "parentId"]})[
        "list"
    ]
    return notes_tree(found)


NOT_A_NOTE = {
    "operator": "NOT",
    "conditions": [{"header": ["X-Uniform-Type-Identifier", "com.apple.mail-note"]}],
}


def without_notes(b: Box, filter_: dict[str, Any], folder_id: str | None) -> dict[str, Any]:
    """Mail's lists leave notes out: everywhere, the Notes folders; in Deleted, deleted notes."""
    extra: list[dict[str, Any]] = []
    if not folder_id:
        tree = notes_folders(b)
        if tree:
            extra.append({"inMailboxOtherThan": sorted(tree)})
    elif folder_id == next((f["id"] for f in folders(b) if f["role"] == "trash"), None):
        extra.append(NOT_A_NOTE)
    if not extra:
        return filter_
    return {"operator": "AND", "conditions": [*([filter_] if filter_ else []), *extra]}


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


def _folder_name(name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise ProblemError(422, "bad-folder-name", "Give the folder a name", None)
    if SEPARATOR in name:
        raise ProblemError(
            422, "bad-folder-name", f"A folder name can't have “{SEPARATOR}” in it",
            "To put a folder inside another, choose that folder under Inside.",
        )  # fmt: skip
    return name


def _check_parent(b: Box, folder_id: str | None, parent_id: str | None) -> None:
    """The folder it goes inside must be one of this mailbox's, and (when moving one) not
    itself or a folder inside it."""
    if parent_id is None:
        return
    tree = folders(b)
    if not any(f["id"] == parent_id for f in tree):
        raise ProblemError(422, "no-folder", "That folder isn't there any more", "Choose another.")
    if folder_id is None:
        return
    below = {folder_id}
    for f in tree:  # in tree order, so a folder's parent is always seen before it
        if f["parent_id"] in below:
            below.add(f["id"])
    if parent_id in below:
        raise ProblemError(422, "folder-in-itself", "A folder can't go inside itself", None)


def _not_set(answer: dict[str, Any], key: str, action: str) -> None:
    """A clear problem when the mail server didn't make or change a folder (a name taken, say)."""
    failed = (answer.get(f"not{action.capitalize()}") or {}).get(key)
    if not failed:
        set_result(answer, key, action=action)
        return
    if failed.get("type") in ("alreadyExists",) or "exist" in str(failed.get("description", "")).lower():
        raise ProblemError(409, "folder-exists", "There's already a folder with that name there", None)
    raise ProblemError(
        422, "folder-not-saved", "That folder couldn't be saved", str(failed.get("description") or "")
    )


def create_folder(b: Box, name: str, parent_id: str | None) -> str:
    name = _folder_name(name)
    _check_parent(b, None, parent_id)
    answer = b.jmap.one(
        "Mailbox/set", {"accountId": b.account, "create": {"f": {"name": name, "parentId": parent_id}}}
    )
    _not_set(answer, "f", "created")
    return str(answer["created"]["f"]["id"])


def change_folder(b: Box, folder_id: str, name: str, *, parent_id: str | None, move: bool) -> None:
    """Rename it, and (when `move`) put it inside `parent_id`, or at the top when that's None."""
    patch: dict[str, Any] = {"name": _folder_name(name)}
    if move:
        _check_parent(b, folder_id, parent_id)
        patch["parentId"] = parent_id
    answer = b.jmap.one("Mailbox/set", {"accountId": b.account, "update": {folder_id: patch}})
    _not_set(answer, folder_id, "updated")


def rename_folder(b: Box, folder_id: str, name: str) -> None:
    change_folder(b, folder_id, name, parent_id=None, move=False)


def delete_folder(b: Box, folder_id: str) -> None:
    """Only an empty folder of the person's own making, with no folders inside it (the mail
    server refuses others)."""
    answer = b.jmap.one(
        "Mailbox/set", {"accountId": b.account, "destroy": [folder_id], "onDestroyRemoveEmails": False}
    )
    if folder_id not in (answer.get("destroyed") or []):
        reason = (answer.get("notDestroyed") or {}).get(folder_id, {})
        detail = {
            "mailboxHasEmail": "Move or delete what's in it first.",
            "mailboxHasChild": "Move or delete the folders inside it first.",
        }.get(reason.get("type") or "", reason.get("description"))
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
        # An encrypted message's preview is only the server's note about it (privacy.py).
        "preview": ""
        if str(e.get("preview") or "").startswith("OpenPGP/MIME message")
        else e.get("preview") or "",
        "received_at": e.get("receivedAt"),
        "size": e.get("size", 0),
        "attachments": bool(e.get("hasAttachment")),
        "seen": bool(keywords.get("$seen")),
        "flagged": bool(keywords.get("$flagged")),
        "answered": bool(keywords.get("$answered")),
        "draft": bool(keywords.get("$draft")),
        "labels": sorted(k.lower() for k, v in keywords.items() if v and k.lower().startswith("lbl_")),
        # Label keywords here; the API turns them into label ids (labels.on_message).
    }


def search_filter(
    folder_id: str | None, text: str = "", unread: bool = False, flagged: bool = False,
    attachments: bool = False, after: str = "", before: str = "", keyword: str = "",
) -> dict[str, Any]:  # fmt: skip
    conditions: list[dict[str, Any]] = []
    if folder_id:
        conditions.append({"inMailbox": folder_id})
    if keyword:  # a label
        conditions.append({"hasKeyword": keyword})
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
    # Notes (notes.py) are left out of mail; the search index may not have caught up with one yet.
    is_note = {
        i
        for i, e in by_id.items()
        if str(e.get("header:X-Uniform-Type-Identifier:asText") or "").strip() == "com.apple.mail-note"
    }
    return {
        "data": [_summary(by_id[i]) for i in query["ids"] if i in by_id and i not in is_note],
        "total": query.get("total", len(query["ids"])),
        "position": query.get("position", position),
        "state": got.get("state"),
    }


# ---------------------------------------------------------------------------- one message


PICTURE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


def _picture_name(part: dict[str, Any], cid: str) -> str:
    """A name for a picture inside a message that says what it is: its own, else one from its type
    (a picture with no name, or a cid like logo.png@inbox, would otherwise not be shown)."""
    name = str(part.get("name") or "")
    if name.rsplit(".", 1)[-1].lower() in ("png", "jpg", "jpeg", "gif", "webp"):
        return name
    ext = PICTURE_TYPES.get(str(part.get("type") or "").lower())
    return f"picture.{ext}" if ext else (name or cid)


def _attachment_url(base: str, b: Box, message_id: str, blob: str, name: str, inline: bool = False) -> str:
    query = f"?name={urlquote(name or 'file')}" + ("&inline=1" if inline else "")
    return f"{base}/api/v1/mail/{b.mailbox_id}/messages/{message_id}/blobs/{urlquote(blob)}{query}"


def read(
    b: Box,
    message_id: str,
    *,
    base: str,
    show_remote: bool = False,
    mark_seen: bool = True,
    picture_url: Callable[[str, str], str] | None = None,
    own_picture: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """`picture_url(blob, name)`: the address of a picture inside the message, for one that has
    to work without the sign-in cookie (the reader's sandboxed frame doesn't send it).
    `own_picture(url)`: where a linked picture that's this install's own logo is (branding.own_logo)."""
    got = b.jmap.one(
        "Email/get",
        {
            "accountId": b.account,
            "ids": [message_id],
            "properties": [
                *SUMMARY, "replyTo", "bcc", "sentAt", "messageId", "inReplyTo", "references",
                "htmlBody", "textBody", "attachments", "bodyValues", "bodyStructure",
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
        if not part:
            return None
        name = _picture_name(part, cid)
        if picture_url:
            return picture_url(str(part["blobId"]), name)
        return _attachment_url(base, b, message_id, part["blobId"], name, inline=True)

    held = False
    sealed = _encrypted_part(e)
    if sealed is not None:
        # Only I can read my mail (privacy.py): the person's browser decrypts it, not Inbox.
        if mark_seen and not (e.get("keywords") or {}).get("$seen"):
            b.jmap.one(
                "Email/set", {"accountId": b.account, "update": {message_id: {"keywords/$seen": True}}}
            )
            e.setdefault("keywords", {})["$seen"] = True
        return {
            **_summary(e),
            "reply_to": e.get("replyTo") or [],
            "bcc": e.get("bcc") or [],
            "sent_at": e.get("sentAt"),
            "message_id": (e.get("messageId") or [None])[0],
            "references": [*(e.get("references") or [])],
            "html": "",
            "text": "",
            "remote_held": False,
            "invitation": False,
            "attachments": [],
            "encrypted": {
                "url": _attachment_url(base, b, message_id, sealed["blobId"], "encrypted.asc"),
            },
        }
    if html_parts:
        body, held = sanitize.clean(
            "".join(html_parts), show_remote=show_remote, inline=inline, own=own_picture
        )
        body = sanitize.name_missing(body)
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
        "invitation": any(
            str(a.get("type") or "").lower() in ("text/calendar", "application/ics") for a in attachments
        ),
        "attachments": [
            {
                "name": a.get("name") or "attachment",
                "type": a.get("type") or "application/octet-stream",
                "size": a.get("size") or 0,
                "blob_id": a["blobId"],
                "url": _attachment_url(base, b, message_id, a["blobId"], a.get("name") or "attachment"),
                "inline": bool(a.get("cid")) and (a.get("disposition") or "") != "attachment",
            }
            for a in attachments
        ],
    }


def headers(b: Box, message_id: str) -> str:
    """The message's headers as text, unchanged (long ones stay folded over several lines)."""
    got = b.jmap.one("Email/get", {"accountId": b.account, "ids": [message_id], "properties": ["headers"]})[
        "list"
    ]
    if not got:
        raise ProblemError(404, "not-found", "Message not found", "It may have been moved or deleted.")
    lines = (f"{h['name']}:{h['value']}".rstrip() for h in got[0].get("headers") or [])
    return "\n".join(lines).replace("\r\n", "\n")


def _encrypted_part(e: dict[str, Any]) -> dict[str, Any] | None:
    """The OpenPGP part of an encrypted message (RFC 3156), or None for an ordinary one."""
    structure = e.get("bodyStructure") or {}
    if structure.get("type") != "multipart/encrypted":
        return None
    parts = structure.get("subParts") or []
    found = next((p for p in parts if p.get("type") != "application/pgp-encrypted" and p.get("blobId")), None)
    return found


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
    add_keywords: list[str] | None = None,
    remove_keywords: list[str] | None = None,
) -> list[str]:
    """Mark read/unread, star, move to a folder (by id), or put on and take off labels (by their
    keywords). Returns the ids changed."""
    patch: dict[str, Any] = {}
    for keyword in add_keywords or []:
        patch[f"keywords/{keyword}"] = True
    for keyword in remove_keywords or []:
        patch[f"keywords/{keyword}"] = None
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


def drop_keyword(b: Box, keyword: str) -> int:
    """Take a label off every message that has it (when the label is deleted)."""
    total = 0
    while True:
        ids = b.jmap.one(
            "Email/query", {"accountId": b.account, "filter": {"hasKeyword": keyword}, "limit": 500}
        )["ids"]
        if not ids:
            return total
        answer = b.jmap.one(
            "Email/set",
            {"accountId": b.account, "update": {i: {f"keywords/{keyword}": None} for i in ids}},
        )
        changed = len(answer.get("updated") or {})
        total += changed
        if not changed:  # nothing would change: don't go round for ever
            return total
