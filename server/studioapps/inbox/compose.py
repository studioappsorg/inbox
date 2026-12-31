"""Writing mail: drafts, attachments and sending.

A message is made in the mailbox's Drafts, then handed to the mail server to send
(EmailSubmission). Once it's accepted it moves to Sent. The mail server sends it on through
the sending provider (Settings > Sending); Inbox never sends straight to other servers.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import html as htmllib
import re
import secrets
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated, Any
from urllib.parse import unquote

from pydantic import BaseModel, EmailStr, Field, field_validator

from . import sanitize
from .errors import ProblemError
from .mail import Box, folder_by_role
from .stalwart.client import JmapError, MailServerDown, set_result

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_RECIPIENTS = 100
MAX_PICTURES = 30
MAX_PICTURE_BYTES = 10 * 1024 * 1024
"""Pictures in a message's text, together. Plenty for photos the app has scaled down, and well
under what sending providers take (SES: 40 MB, and base64 adds a third)."""


class Address(BaseModel):
    name: str = Field(default="", max_length=200)
    email: EmailStr

    @field_validator("name", mode="before")
    @classmethod
    def _no_name(cls, value: object) -> object:
        """An address typed on its own (ada@acme.com) comes with no name: null, not text."""
        return "" if value is None else value


class Attachment(BaseModel):
    blob_id: str = Field(min_length=1, max_length=200)
    name: str = Field(default="attachment", max_length=255)
    type: str = Field(default="application/octet-stream", max_length=200)


SAVE_ID = r"^[A-Za-z0-9-]{16,64}$"


class Draft(BaseModel):
    to: list[Address] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    cc: list[Address] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    bcc: list[Address] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    subject: str = Field(default="", max_length=500)
    html: str = Field(default="", max_length=16_000_000)
    attachments: list[Attachment] = Field(default_factory=list, max_length=50)
    in_reply_to: str | None = Field(default=None, max_length=100)
    """The id of the message being answered (threads the reply, marks it answered)."""
    forward_of: str | None = Field(default=None, max_length=100)
    draft_id: str | None = Field(default=None, max_length=100)
    """The draft this replaces, removed once the new one is saved or sent."""
    save_id: str | None = Field(default=None, pattern=SAVE_ID)
    """The browser's own name for this save, kept as the draft's Message-ID."""
    lost_saves: list[Annotated[str, Field(pattern=SAVE_ID)]] = Field(default_factory=list, max_length=50)
    """Earlier saves of it that never got an answer (the connection dropped): they may have been made
    all the same, and are replaced too, so trying again can't leave a second draft behind."""
    writing_id: str | None = Field(default=None, pattern=SAVE_ID)
    """One name for this message from the moment it's begun until it's sent. Every save carries it (in
    the draft's Message-ID), and takes the place of every other with it, however the last one went."""
    save_number: int = Field(default=0, ge=0, le=10_000_000)
    """Which save this is, so one that was held up can't take the place of a later one."""
    send_id: str | None = Field(default=None, pattern=SAVE_ID)
    """The browser's own name for sending this message, kept as its Message-ID. Saving a draft gives it
    too once sending has been tried, in case it went after all."""
    send_again: bool = False
    """Sending was tried before with this `send_id` and its answer never came: it may have gone."""
    from_address: EmailStr | None = None
    """Which of the mailbox's addresses it's From (its own, or an alias on any of the
    business's domains). Empty: the mailbox's own address."""


def sender(b: Box, draft: Draft) -> str:
    """The From address: the one chosen, when it's one of the mailbox's, or its own."""
    if not draft.from_address:
        return b.address
    wanted = str(draft.from_address).lower()
    for address in (b.address, *b.aliases):
        if address.lower() == wanted:
            return address
    raise ProblemError(
        422, "not-your-address", "You can't send from that address",
        f"{draft.from_address} isn't one of this mailbox's addresses.",
    )  # fmt: skip


def identity(b: Box, name: str, address: str = "") -> str:
    """The sending identity for one of the mailbox's addresses, made the first time and given the
    name it's sent with now (it can be changed in My settings)."""
    address = address or b.address
    found = b.jmap.one("Identity/get", {"accountId": b.account})["list"]
    for item in found:
        if str(item.get("email", "")).lower() == address.lower():
            if name and item.get("name") != name:  # the name was changed since: keep the server's in step
                b.jmap.one("Identity/set", {"accountId": b.account, "update": {item["id"]: {"name": name}}})
            return str(item["id"])
    answer = b.jmap.one(
        "Identity/set", {"accountId": b.account, "create": {"i": {"name": name, "email": address}}}
    )
    return str(set_result(answer, "i")["id"])


def _addresses(items: list[Address]) -> list[dict[str, Any]] | None:
    return [{"name": a.name or None, "email": str(a.email)} for a in items] or None


def _threading(b: Box, message_id: str | None) -> dict[str, Any]:
    if not message_id:
        return {}
    got = b.jmap.one(
        "Email/get",
        {"accountId": b.account, "ids": [message_id], "properties": ["messageId", "references"]},
    )["list"]
    if not got:
        return {}
    original = got[0]
    ids = original.get("messageId") or []
    return {"inReplyTo": ids or None, "references": [*(original.get("references") or []), *ids] or None}


# ---------------------------------------------------------------------------- pictures in the text

_IMG_SRC = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_DATA = re.compile(r"^data:(image/(?:png|jpeg|gif|webp));base64,(.*)$", re.I | re.S)
_UPLOADED = re.compile(r"^upload:([A-Za-z0-9_-]{1,200});(image/(?:png|jpeg|gif|webp))$", re.I)
"""A picture the browser has already uploaded (web/src/parts.ts), so it isn't sent with every save."""
_OURS = re.compile(
    r"/(?:api/v1/mail/[^/]+/messages/([^/?#]+)/blobs/([^/?#]+)"
    r"|p/pictures/[^/?#]+/[^/?#]+/([^/?#]+)/([^/?#]+)/)"  # a picture's signed link (api/mail.py)
)


@dataclass
class Picture:
    blob_id: str
    type: str
    name: str
    cid: str


def _pictures(b: Box, html: str) -> tuple[str, list[Picture]]:
    """The message's pictures made part of it: each one shown in the text (pasted or added in the
    editor as data:, or one already in a message, a reply's or a draft's) becomes an inline part
    the text points at with cid:, as mail apps expect. Pictures on the web stay links."""
    pictures: list[Picture] = []
    known: dict[str, Picture] = {}
    total = 0
    looked_up: dict[str, dict[str, Any]] = {}

    def parts_of(message_id: str) -> dict[str, Any]:
        if message_id not in looked_up:
            got = b.jmap.one(
                "Email/get",
                {"accountId": b.account, "ids": [message_id], "properties": ["attachments"],
                 "bodyProperties": ["blobId", "type", "name"]},
            )["list"]  # fmt: skip
            looked_up[message_id] = {
                str(a["blobId"]): a for a in (got[0].get("attachments") or [] if got else [])
            }
        return looked_up[message_id]

    def add(key: str, blob_id: str, kind: str, name: str) -> str:
        if key not in known:
            if len(known) >= MAX_PICTURES:
                raise ProblemError(
                    413, "too-many-pictures", "Too many pictures",
                    f"A message can have up to {MAX_PICTURES} pictures in its text. Attach the rest.",
                )  # fmt: skip
            known[key] = Picture(blob_id, kind, name, f"{secrets.token_hex(8)}@inbox")
            pictures.append(known[key])
        return "cid:" + known[key].cid

    def swap(match: re.Match[str]) -> str:
        nonlocal total
        quote = match.group(2)

        def put(cid: str) -> str:
            return f"{match.group(1)}{quote}{cid}{quote}"

        src = htmllib.unescape(match.group(3)).strip()
        data = _DATA.match(src)
        if data:
            try:
                raw = base64.b64decode(re.sub(r"\s+", "", data.group(2)), validate=True)
            except (binascii.Error, ValueError):
                return match.group(0)
            total += len(raw)
            if total > MAX_PICTURE_BYTES:
                raise ProblemError(
                    413, "pictures-too-big", "The pictures are too big",
                    "Pictures in a message's text can be up to 10 MB together. Make them smaller, "
                    "or attach them instead.",
                )  # fmt: skip
            kind = data.group(1).lower()
            key = "data:" + hashlib.sha256(raw).hexdigest()
            blob = known[key].blob_id if key in known else b.jmap.upload(b.account, raw, kind)["blobId"]
            return put(add(key, blob, kind, "picture." + kind[6:]))
        uploaded = _UPLOADED.match(src)
        if uploaded:
            blob_id, kind = uploaded.group(1), uploaded.group(2).lower()
            return put(add("blob:" + blob_id, blob_id, kind, "picture." + kind[6:]))
        ours = _OURS.search(src)
        if ours:
            message_id = unquote(ours.group(1) or ours.group(3))
            blob_id = unquote(ours.group(2) or ours.group(4))
            part = parts_of(message_id).get(blob_id)
            if part is None:
                return match.group(0)
            kind = str(part.get("type") or "application/octet-stream")
            name = str(part.get("name") or "picture")
            return put(add("blob:" + blob_id, blob_id, kind, name))
        return match.group(0)

    return _IMG_SRC.sub(swap, html), pictures


def _email(b: Box, draft: Draft, sender_name: str, drafts_id: str) -> dict[str, Any]:
    html, pictures = _pictures(b, draft.html.strip() or "<p></p>")
    email: dict[str, Any] = {
        "mailboxIds": {drafts_id: True},
        "keywords": {"$draft": True, "$seen": True},
        "from": [{"name": sender_name or None, "email": sender(b, draft)}],
        "to": _addresses(draft.to),
        "cc": _addresses(draft.cc),
        "bcc": _addresses(draft.bcc),
        "subject": draft.subject,
        "bodyValues": {"h": {"value": html}, "t": {"value": sanitize.html_to_text(html)}},
        **_threading(b, draft.in_reply_to),
    }
    # Spelled out, so the pictures sit with the HTML in multipart/related, where every mail app
    # looks for them, and the attachments come after it.
    text_part: dict[str, Any] = {"partId": "t", "type": "text/plain"}
    html_part: dict[str, Any] = {"partId": "h", "type": "text/html"}
    if pictures:
        html_part = {
            "type": "multipart/related",
            "subParts": [
                html_part,
                *(
                    {
                        "blobId": p.blob_id,
                        "type": p.type,
                        "name": p.name,
                        "cid": p.cid,
                        "disposition": "inline",
                    }
                    for p in pictures
                ),
            ],
        }
    structure: dict[str, Any] = {"type": "multipart/alternative", "subParts": [text_part, html_part]}
    if draft.attachments:
        structure = {
            "type": "multipart/mixed",
            "subParts": [
                structure,
                *(
                    {"blobId": a.blob_id, "name": a.name, "type": a.type, "disposition": "attachment"}
                    for a in draft.attachments
                ),
            ],
        }
    email["bodyStructure"] = structure
    return {k: v for k, v in email.items() if v is not None}


def _save_name(b: Box, save_id: str) -> str:
    return f"draft-{save_id}@{b.address.rsplit('@', 1)[-1]}"


@dataclass
class Earlier:
    ids: list[str]
    """The drafts this one takes the place of."""
    later: str | None = None
    """One of them that was saved after this one, which was held up on the way."""


def _earlier(b: Box, draft: Draft, drafts_id: str) -> Earlier:
    found = [draft.draft_id] if draft.draft_id else []
    later: str | None = None
    if draft.lost_saves or draft.writing_id:
        names = {_save_name(b, s) for s in draft.lost_saves}
        ours = f"draft-{draft.writing_id}." if draft.writing_id else None
        ids = b.jmap.one(
            "Email/query",
            {
                "accountId": b.account,
                "filter": {"inMailbox": drafts_id},
                "sort": [{"property": "receivedAt", "isAscending": False}],
                "limit": 100,
            },
        )["ids"]
        recent = b.jmap.one(
            "Email/get", {"accountId": b.account, "ids": ids, "properties": ["id", "messageId"]}
        )["list"]
        for e in recent:
            for name in e.get("messageId") or []:
                if name in names:
                    found.append(e["id"])
                elif ours and name.startswith(ours):
                    found.append(e["id"])
                    number = name[len(ours) :].split("@", 1)[0]
                    if number.isdigit() and int(number) > draft.save_number:
                        later = e["id"]
    return Earlier(list(dict.fromkeys(found)), later)


def _replaced(b: Box, draft: Draft, drafts_id: str) -> list[str]:
    return _earlier(b, draft, drafts_id).ids


def sent_before(b: Box, draft: Draft) -> str | None:
    """The sent message this one already went as (its answer was lost), and no draft left of it."""
    if not draft.send_id:
        return None
    ids = b.jmap.one(
        "Email/query",
        {
            "accountId": b.account,
            "filter": {"inMailbox": folder_by_role(b, "sent")},
            "sort": [{"property": "receivedAt", "isAscending": False}],
            "limit": 100,
        },
    )["ids"]
    recent = b.jmap.one("Email/get", {"accountId": b.account, "ids": ids, "properties": ["id", "messageId"]})
    for e in recent["list"]:
        if any(str(m).split("@", 1)[0] == f"sent-{draft.send_id}" for m in e.get("messageId") or []):
            if old := _replaced(b, draft, folder_by_role(b, "drafts")):
                b.jmap.one("Email/set", {"accountId": b.account, "destroy": old})
            return str(e["id"])
    return None


_sending: dict[str, tuple[threading.Lock, int]] = {}
_sending_lock = threading.Lock()


@contextlib.contextmanager
def one_at_a_time(send_id: str | None) -> Iterator[None]:
    """Trying again waits for the first try to finish, if it's still going: the browser gave up on it,
    but Inbox may be sending it this moment."""
    if not send_id:
        yield
        return
    with _sending_lock:
        lock, using = _sending.get(send_id, (threading.Lock(), 0))
        _sending[send_id] = (lock, using + 1)
    try:
        with lock:
            yield
    finally:
        with _sending_lock:
            using = _sending[send_id][1] - 1
            if using:
                _sending[send_id] = (lock, using)
            else:
                del _sending[send_id]


def save_draft(
    b: Box, draft: Draft, sender_name: str, seal: Callable[[str], str | None] | None = None
) -> str:
    """Save it, in place of the one before. `seal` (only I can read my mail) stores it encrypted, and
    returns its id then. The one before goes only once this is safely in, and if this can't be
    finished nothing of it is left: there's always one draft, and it's whole."""
    drafts_id = folder_by_role(b, "drafts")
    earlier = _earlier(b, draft, drafts_id)
    if earlier.later:
        return earlier.later
    email = _email(b, draft, sender_name, drafts_id)
    if draft.writing_id:
        email["messageId"] = [_save_name(b, f"{draft.writing_id}.{draft.save_number}")]
    elif draft.save_id:
        email["messageId"] = [_save_name(b, draft.save_id)]
    args: dict[str, Any] = {"accountId": b.account, "create": {"d": email}}
    if earlier.ids and seal is None:
        args["destroy"] = earlier.ids
    try:
        saved = str(set_result(b.jmap.one("Email/set", args), "d")["id"])
    except JmapError as exc:
        raise ProblemError(
            422, "draft-not-saved", "The draft couldn't be saved", exc.description or exc.kind
        ) from None
    if seal is None:
        return saved
    try:
        sealed = seal(saved) or saved
    except Exception:
        with contextlib.suppress(JmapError, MailServerDown):
            b.jmap.one("Email/set", {"accountId": b.account, "destroy": [saved]})
        raise
    if earlier.ids:
        # If this fails, the next save finds them again by their name.
        with contextlib.suppress(JmapError, MailServerDown):
            b.jmap.one("Email/set", {"accountId": b.account, "destroy": earlier.ids})
    return sealed


def send(b: Box, draft: Draft, sender_name: str) -> dict[str, Any]:
    if not (draft.to or draft.cc or draft.bcc):
        raise ProblemError(422, "no-recipients", "Who is it to?", "Add at least one address.")
    drafts_id = folder_by_role(b, "drafts")
    sent_id = folder_by_role(b, "sent")
    identity_id = identity(b, sender_name, sender(b, draft))
    message = _email(b, draft, sender_name, drafts_id)
    if draft.send_id:
        message["messageId"] = [f"sent-{draft.send_id}@{sender(b, draft).rsplit('@', 1)[-1]}"]
    create: dict[str, Any] = {"accountId": b.account, "create": {"m": message}}
    if old := _replaced(b, draft, drafts_id):
        create["destroy"] = old
    submit = {
        "accountId": b.account,
        "create": {"s": {"identityId": identity_id, "emailId": "#m"}},
        "onSuccessUpdateEmail": {
            "#s": {f"mailboxIds/{drafts_id}": None, f"mailboxIds/{sent_id}": True, "keywords/$draft": None}
        },
    }
    calls: list[tuple[str, dict[str, Any], str]] = [
        ("Email/set", create, "e"),
        ("EmailSubmission/set", submit, "s"),
    ]
    original = draft.in_reply_to or draft.forward_of
    if original:
        keyword = "keywords/$answered" if draft.in_reply_to else "keywords/$forwarded"
        calls.append(("Email/set", {"accountId": b.account, "update": {original: {keyword: True}}}, "a"))
    try:
        answers = b.jmap.call(calls)
        email = set_result(answers[0][1], "m")
        set_result(answers[1][1], "s")
    except JmapError as exc:
        raise ProblemError(
            422, "not-sent", "The message wasn't sent", exc.description or "The mail server refused it."
        ) from None
    return {"id": email.get("id"), "sent": True}


def upload(b: Box, data: bytes, content_type: str, name: str) -> dict[str, Any]:
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise ProblemError(413, "too-big", "That file is too big", "Attachments can be up to 25 MB.")
    found = b.jmap.upload(b.account, data, content_type or "application/octet-stream")
    return {
        "blob_id": found["blobId"],
        "name": name,
        "type": found.get("type") or content_type,
        "size": found.get("size", len(data)),
    }
