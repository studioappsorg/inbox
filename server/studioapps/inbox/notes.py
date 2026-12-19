"""Notes, like Apple Notes, kept in the mailbox (design: docs/Notes-and-Passwords-Design.md §1).

Each note is a message in the mailbox's **Notes** folder (or a folder inside it), in the form
Apple uses for notes kept in a mail account over IMAP: so the same notes show in Apple Notes on
an iPhone, iPad or Mac set up with the Inbox account, and edits in either place reach the other.

- `X-Uniform-Type-Identifier: com.apple.mail-note` marks a message as a note;
- `X-Universally-Unique-Identifier` is the note's lasting id: a message can't be changed, so
  saving a note stores a new message and removes the one before (Apple does the same);
- the subject is the note's first line, its title; the body is HTML.

Pinned notes carry the keyword `$notepinned` (Apple's apps ignore it). Deleting a note moves it
to the mailbox's Deleted folder, where Recently deleted finds it; Mail doesn't list notes there.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import format_datetime, make_msgid
from html.parser import HTMLParser
from typing import Any

from . import mail, sanitize
from .errors import ProblemError
from .mail import Box
from .stalwart.client import set_result

ROOT = "Notes"
TYPE_HEADER = "X-Uniform-Type-Identifier"
NOTE_TYPE = "com.apple.mail-note"
UUID_HEADER = "X-Universally-Unique-Identifier"
PINNED = "$notepinned"
LOCKED = "$notelocked"
"""A locked note: its words are in an attachment encrypted to the person's own key, which only
their browser can open (with the mail passphrase); the note's text only says it's locked."""
PROPERTIES = [
    "id", "mailboxIds", "keywords", "subject", "preview", "receivedAt", "bodyStructure",
    f"header:{UUID_HEADER}:asText", f"header:{TYPE_HEADER}:asText",
]  # fmt: skip


class NotesProblem(Exception):
    """Something that can't be done, in words."""


# ---------------------------------------------------------------------------- folders


def _mailboxes(b: Box) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = b.jmap.one(
        "Mailbox/get", {"accountId": b.account, "properties": ["name", "role", "parentId", "totalEmails"]}
    )["list"]
    return found


def root_of(found: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The top-level Notes folder, if there is one."""
    return next((f for f in found if not f.get("parentId") and not f.get("role") and f["name"] == ROOT), None)


def tree_ids(found: list[dict[str, Any]]) -> set[str]:
    """The Notes folder and every folder inside it (none if there's no Notes folder)."""
    root = root_of(found)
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


def _root(b: Box, found: list[dict[str, Any]] | None = None) -> str:
    """The Notes folder's id, made the first time."""
    root = root_of(found if found is not None else _mailboxes(b))
    if root is not None:
        return str(root["id"])
    answer = b.jmap.one("Mailbox/set", {"accountId": b.account, "create": {"n": {"name": ROOT}}})
    return str(set_result(answer, "n")["id"])


def folders(b: Box) -> list[dict[str, Any]]:
    """The Notes folder first (named Notes), then the folders inside it, each after its parent."""
    found = _mailboxes(b)
    root = _root(b, found)
    if root_of(found) is None:
        found = _mailboxes(b)
    inside: dict[str, list[dict[str, Any]]] = {}
    for f in found:
        if f.get("parentId"):
            inside.setdefault(str(f["parentId"]), []).append(f)
    by_id = {f["id"]: f for f in found}
    out: list[dict[str, Any]] = []

    def walk(fid: str, depth: int) -> None:
        f = by_id[fid]
        parent = f.get("parentId") if depth else None
        out.append(
            {"id": fid, "name": f["name"], "depth": depth, "parent": parent, "count": f.get("totalEmails", 0)}
        )
        for child in sorted(inside.get(fid, []), key=lambda c: c["name"].lower()):
            if len(out) < 500:
                walk(child["id"], depth + 1)

    walk(root, 0)
    return out


def _clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise NotesProblem("A folder needs a name")
    if len(name) > 100:
        raise NotesProblem("That name is too long (100 characters at most)")
    if mail.SEPARATOR in name:
        raise NotesProblem(f"A folder name can't have {mail.SEPARATOR} in it")
    return name


def create_folder(b: Box, name: str, parent: str | None = None) -> str:
    found = _mailboxes(b)
    ids = tree_ids(found) or {_root(b)}
    parent = parent or _root(b, found)
    if parent not in ids:
        raise NotesProblem("That folder isn't one of your notes folders")
    name = _clean_name(name)
    if any(f.get("parentId") == parent and f["name"].lower() == name.lower() for f in found):
        raise NotesProblem(f"There's already a folder called {name}")
    answer = b.jmap.one(
        "Mailbox/set", {"accountId": b.account, "create": {"f": {"name": name, "parentId": parent}}}
    )
    return str(set_result(answer, "f")["id"])


def _a_folder(b: Box, folder_id: str, found: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    found = found if found is not None else _mailboxes(b)
    root = root_of(found)
    if folder_id not in tree_ids(found) or (root and folder_id == root["id"]):
        raise NotesProblem("That folder can't be changed")
    return found


def rename_folder(b: Box, folder_id: str, name: str) -> None:
    _a_folder(b, folder_id)
    answer = b.jmap.one(
        "Mailbox/set", {"accountId": b.account, "update": {folder_id: {"name": _clean_name(name)}}}
    )
    set_result(answer, folder_id, action="updated")


def delete_folder(b: Box, folder_id: str) -> None:
    """The folder goes, and the notes in it (and in folders inside it) go to Recently deleted."""
    found = _a_folder(b, folder_id)
    gone = {folder_id}
    grew = True
    while grew:
        grew = False
        for f in found:
            if f.get("parentId") in gone and f["id"] not in gone:
                gone.add(f["id"])
                grew = True
    trash = mail.folder_by_role(b, "trash")
    ids = _query(b, {"operator": "OR", "conditions": [{"inMailbox": f} for f in gone]})
    if ids:
        b.jmap.one(
            "Email/set", {"accountId": b.account, "update": {i: {"mailboxIds": {trash: True}} for i in ids}}
        )
    # Deepest first, so each is empty when it goes.
    parent_of = {str(x["id"]): x.get("parentId") for x in found}
    depth = dict.fromkeys(gone, 0)
    for fid in gone:
        parent = parent_of.get(fid)
        while parent in gone:
            depth[fid] += 1
            parent = parent_of.get(str(parent))
    for fid in sorted(gone, key=lambda x: -depth[x]):
        b.jmap.one("Mailbox/set", {"accountId": b.account, "destroy": [fid], "onDestroyRemoveEmails": True})


# ---------------------------------------------------------------------------- the notes


def _query(b: Box, filter_: dict[str, Any], limit: int = 2000) -> list[str]:
    got = b.jmap.one(
        "Email/query",
        {
            "accountId": b.account,
            "filter": filter_,
            "sort": [{"property": "receivedAt", "isAscending": False}],
            "limit": limit,
        },
    )
    return [str(i) for i in got.get("ids") or []]


def _summary(e: dict[str, Any], trash: str | None) -> dict[str, Any]:
    keywords = e.get("keywords") or {}
    folders_ = [f for f in (e.get("mailboxIds") or {}) if f != trash]
    preview = str(e.get("preview") or "")
    title = str(e.get("subject") or "").strip()
    rest = preview.strip()
    if title and rest.startswith(title):
        rest = rest[len(title) :].strip()
    sealed = (e.get("bodyStructure") or {}).get("type") == "multipart/encrypted"
    return {
        "id": e["id"],
        "uuid": str(e.get(f"header:{UUID_HEADER}:asText") or "").strip() or e["id"],
        "title": title or "New note",
        "preview": "" if sealed or keywords.get(LOCKED) or preview.startswith("OpenPGP/MIME") else rest[:160],
        "updated": e.get("receivedAt"),
        "pinned": bool(keywords.get(PINNED)),
        "locked": bool(keywords.get(LOCKED)),
        "folder": folders_[0] if folders_ else trash,
        "deleted": bool(trash and trash in (e.get("mailboxIds") or {})),
        "encrypted": sealed,
    }


def _get(b: Box, ids: list[str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), 500):
        out.extend(
            b.jmap.one(
                "Email/get", {"accountId": b.account, "ids": ids[i : i + 500], "properties": PROPERTIES}
            )["list"]
        )
    return out


def listing(
    b: Box, folder: str | None = None, words: str = "", deleted: bool = False
) -> list[dict[str, Any]]:
    """Notes newest edit first (pinned ones first): in one folder, in all of them, or deleted."""
    found = _mailboxes(b)
    ids = tree_ids(found)
    trash = next((f["id"] for f in found if f.get("role") == "trash"), None)
    if deleted:
        if not trash:
            return []
        where: dict[str, Any] = {"inMailbox": trash}
    elif folder:
        if folder not in ids:
            raise NotesProblem("That folder isn't one of your notes folders")
        where = {"inMailbox": folder}
    else:
        if not ids:
            return []
        where = {"operator": "OR", "conditions": [{"inMailbox": f} for f in sorted(ids)]}
    if words.strip():
        where = {"operator": "AND", "conditions": [where, {"text": words.strip()[:200]}]}
    got = _get(b, _query(b, where))
    if deleted:  # what's in Deleted that's a note (not by search: its index can lag behind)
        got = [e for e in got if str(e.get(f"header:{TYPE_HEADER}:asText") or "").strip() == NOTE_TYPE]
    notes = [_summary(e, trash) for e in got]
    if not deleted:
        notes = _newest_only(b, notes)
    notes.sort(key=lambda n: (not n["pinned"], _desc(n["updated"])))
    return notes


def _newest_only(b: Box, notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One note per lasting id: if a note was saved in two places at once, the newer copy is the
    note and the older one goes."""
    newest: dict[str, dict[str, Any]] = {}
    older: list[str] = []
    for n in sorted(notes, key=lambda n: _desc(n["updated"])):
        if n["uuid"] in newest:
            older.append(n["id"])
        else:
            newest[n["uuid"]] = n
    if older:
        b.jmap.one("Email/set", {"accountId": b.account, "destroy": older})
    return [n for n in notes if n["id"] not in older]


def _desc(when: str | None) -> str:
    """Sorts newest first when sorted ascending."""
    return "".join(chr(0x10FFFF - ord(c)) for c in (when or ""))


def read(b: Box, note_id: str, base: str) -> dict[str, Any]:
    found = _mailboxes(b)
    trash = next((f["id"] for f in found if f.get("role") == "trash"), None)
    got = _get(b, [note_id])
    if not got:
        raise ProblemError(
            404, "not-found", "That note isn't there any more", "It may have changed on another device."
        )
    e = got[0]
    if not (set(e.get("mailboxIds") or {}) & (tree_ids(found) | ({trash} if trash else set()))):
        raise ProblemError(404, "not-found", "That isn't a note", None)
    body = mail.read(b, note_id, base=base, show_remote=True, mark_seen=False)
    html = body.get("html") or ""
    # Mail shows the subject above the message; a note's first line is its title already.
    attached = [a for a in body.get("attachments") or [] if not a.get("inline")]
    return {
        **_summary(e, trash),
        "html": html,
        "encrypted_url": (body.get("encrypted") or {}).get("url"),
        "attachments": [{k: a[k] for k in ("name", "type", "size", "blob_id", "url")} for a in attached],
    }


class _Text(HTMLParser):
    """The words of a note, with line breaks where its blocks are."""

    BLOCKS = frozenset(
        {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "tr", "pre"}
    )

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def title_of(html: str) -> str:
    """A note's title: its first line with words in it."""
    reader = _Text()
    reader.feed(html)
    for line in "".join(reader.parts).splitlines():
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            return line[:200]
    return ""


@dataclass(frozen=True)
class Attached:
    """A file attached to a note: already uploaded to the mail server."""

    blob_id: str
    name: str
    type: str


def save(
    b: Box, html: str, *, note_uuid: str | None = None, folder: str | None = None, pinned: bool = False,
    replaces: str | None = None, attachments: list[Attached] | None = None, locked: bool = False,
) -> dict[str, Any]:  # fmt: skip
    """Store the note as it is now; the copy it replaces (the one the editor opened, with the same
    lasting id) goes. A copy changed elsewhere meanwhile stays, and the list keeps the newest.

    Pictures in the text become parts of the note that it points at (cid:), as they do in a
    message (compose.py), so Apple Notes shows them too; attached files come after the text."""
    from . import compose

    found = _mailboxes(b)
    ids = tree_ids(found)
    folder = folder or _root(b, found)
    if folder not in (ids or {folder}):
        raise NotesProblem("That folder isn't one of your notes folders")
    clean, _ = sanitize.clean(html, show_remote=True)
    if len(clean) > 2_000_000:
        raise NotesProblem("That note is too long to keep (2 MB of text at most)")
    note_uuid = (note_uuid or str(uuid.uuid4())).upper()
    if not re.fullmatch(r"[0-9A-F-]{8,64}", note_uuid):
        raise NotesProblem("That isn't a note's id")
    earlier = []
    if replaces:
        was = _get(b, [replaces])
        if was and str(was[0].get(f"header:{UUID_HEADER}:asText") or "").strip().upper() == note_uuid:
            earlier = [replaces]
    created = _created(b, earlier) or format_datetime(datetime.now(UTC))
    title = title_of(clean)
    body, pictures = compose._pictures(b, clean)
    page = f'<html><head><meta charset="utf-8"></head><body>{body}</body></html>'
    html_part: dict[str, Any] = {"partId": "h", "type": "text/html"}
    if pictures:
        html_part = {
            "type": "multipart/related",
            "subParts": [
                html_part,
                *({"blobId": p.blob_id, "type": p.type, "name": p.name, "cid": p.cid, "disposition": "inline"}
                  for p in pictures),
            ],
        }  # fmt: skip
    structure = html_part
    if attachments:
        structure = {
            "type": "multipart/mixed",
            "subParts": [
                html_part,
                *({"blobId": a.blob_id, "name": a.name, "type": a.type, "disposition": "attachment"}
                  for a in attachments),
            ],
        }  # fmt: skip
    email = {
        "mailboxIds": {folder: True},
        "keywords": {
            "$seen": True,
            **({PINNED: True} if pinned else {}),
            **({LOCKED: True} if locked else {}),
        },
        "from": [{"email": b.address}],
        "subject": title or "New note",
        "messageId": [make_msgid(domain=b.address.rsplit("@", 1)[-1]).strip("<>")],
        f"header:{TYPE_HEADER}:asText": NOTE_TYPE,
        f"header:{UUID_HEADER}:asText": note_uuid,
        "header:X-Mail-Created-Date:asText": created,
        "bodyValues": {"h": {"value": page}},
        "bodyStructure": structure,
    }
    answer = b.jmap.one("Email/set", {"accountId": b.account, "create": {"n": email}})
    made = str(set_result(answer, "n")["id"])
    old = [i for i in earlier if i != made]
    if old:
        b.jmap.one("Email/set", {"accountId": b.account, "destroy": old})
    return {"id": made}


def summary_of(b: Box, note_id: str) -> dict[str, Any]:
    found = _mailboxes(b)
    trash = next((f["id"] for f in found if f.get("role") == "trash"), None)
    got = _get(b, [note_id])
    if not got:
        raise NotesProblem("That note isn't there any more")
    return _summary(got[0], trash)


def _created(b: Box, ids: list[str]) -> str | None:
    if not ids:
        return None
    got = b.jmap.one(
        "Email/get",
        {"accountId": b.account, "ids": ids[:1], "properties": ["header:X-Mail-Created-Date:asText"]},
    )["list"]
    return str(got[0].get("header:X-Mail-Created-Date:asText") or "").strip() or None if got else None


def _notes_only(b: Box, ids: list[str]) -> tuple[list[dict[str, Any]], set[str], str]:
    found = _mailboxes(b)
    tree = tree_ids(found)
    trash = next((f["id"] for f in found if f.get("role") == "trash"), None) or mail.folder_by_role(
        b, "trash"
    )
    got = _get(b, ids)
    for e in got:
        if not set(e.get("mailboxIds") or {}) & (tree | {trash}):
            raise NotesProblem("That isn't a note")
    return got, tree, trash


def move(b: Box, note_ids: list[str], folder: str) -> int:
    got, tree, _ = _notes_only(b, note_ids)
    if folder not in tree:
        raise NotesProblem("That folder isn't one of your notes folders")
    answer = b.jmap.one(
        "Email/set",
        {"accountId": b.account, "update": {e["id"]: {"mailboxIds": {folder: True}} for e in got}},
    )
    return len(answer.get("updated") or {})


def pin(b: Box, note_id: str, on: bool) -> None:
    _notes_only(b, [note_id])
    patch = {f"keywords/{PINNED}": True if on else None}
    answer = b.jmap.one("Email/set", {"accountId": b.account, "update": {note_id: patch}})
    set_result(answer, note_id, action="updated")


def delete(b: Box, note_ids: list[str]) -> dict[str, int]:
    """To Recently deleted; already there: gone for good."""
    got, _, trash = _notes_only(b, note_ids)
    destroy = [e["id"] for e in got if trash in (e.get("mailboxIds") or {})]
    move_ = [e["id"] for e in got if e["id"] not in destroy]
    args: dict[str, Any] = {"accountId": b.account}
    if move_:
        args["update"] = {i: {"mailboxIds": {trash: True}, f"keywords/{PINNED}": None} for i in move_}
    if destroy:
        args["destroy"] = destroy
    answer = b.jmap.one("Email/set", args)
    return {"deleted": len(answer.get("updated") or {}), "gone": len(answer.get("destroyed") or [])}


def restore(b: Box, note_ids: list[str]) -> int:
    """Back from Recently deleted, into Notes."""
    got, _, trash = _notes_only(b, note_ids)
    root = _root(b)
    back = [e["id"] for e in got if trash in (e.get("mailboxIds") or {})]
    if not back:
        return 0
    answer = b.jmap.one(
        "Email/set", {"accountId": b.account, "update": {i: {"mailboxIds": {root: True}} for i in back}}
    )
    return len(answer.get("updated") or {})
