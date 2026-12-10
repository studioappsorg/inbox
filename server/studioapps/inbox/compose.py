"""Writing mail: drafts, attachments and sending.

A message is made in the mailbox's Drafts, then handed to the mail server to send
(EmailSubmission). Once it's accepted it moves to Sent. The mail server sends it on through
the sending provider (Settings > Sending); Inbox never sends straight to other servers.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, EmailStr, Field, field_validator

from . import sanitize
from .errors import ProblemError
from .mail import Box, folder_by_role
from .stalwart.client import JmapError, set_result

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_RECIPIENTS = 100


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


class Draft(BaseModel):
    to: list[Address] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    cc: list[Address] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    bcc: list[Address] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    subject: str = Field(default="", max_length=500)
    html: str = Field(default="", max_length=2_000_000)
    attachments: list[Attachment] = Field(default_factory=list, max_length=50)
    in_reply_to: str | None = Field(default=None, max_length=100)
    """The id of the message being answered (threads the reply, marks it answered)."""
    forward_of: str | None = Field(default=None, max_length=100)
    draft_id: str | None = Field(default=None, max_length=100)
    """The draft this replaces, removed once the new one is saved or sent."""


def identity(b: Box, name: str) -> str:
    """The sending identity for the mailbox's address, made the first time."""
    found = b.jmap.one("Identity/get", {"accountId": b.account})["list"]
    for item in found:
        if str(item.get("email", "")).lower() == b.address.lower():
            return str(item["id"])
    answer = b.jmap.one(
        "Identity/set", {"accountId": b.account, "create": {"i": {"name": name, "email": b.address}}}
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


def _email(b: Box, draft: Draft, sender_name: str, drafts_id: str) -> dict[str, Any]:
    html = draft.html.strip() or "<p></p>"
    email: dict[str, Any] = {
        "mailboxIds": {drafts_id: True},
        "keywords": {"$draft": True, "$seen": True},
        "from": [{"name": sender_name or None, "email": b.address}],
        "to": _addresses(draft.to),
        "cc": _addresses(draft.cc),
        "bcc": _addresses(draft.bcc),
        "subject": draft.subject,
        "bodyValues": {"h": {"value": html}, "t": {"value": sanitize.html_to_text(html)}},
        "textBody": [{"partId": "t", "type": "text/plain"}],
        "htmlBody": [{"partId": "h", "type": "text/html"}],
        **_threading(b, draft.in_reply_to),
    }
    if draft.attachments:
        email["attachments"] = [
            {"blobId": a.blob_id, "name": a.name, "type": a.type, "disposition": "attachment"}
            for a in draft.attachments
        ]
    return {k: v for k, v in email.items() if v is not None}


def save_draft(b: Box, draft: Draft, sender_name: str) -> str:
    drafts_id = folder_by_role(b, "drafts")
    args: dict[str, Any] = {"accountId": b.account, "create": {"d": _email(b, draft, sender_name, drafts_id)}}
    if draft.draft_id:
        args["destroy"] = [draft.draft_id]
    try:
        answer = b.jmap.one("Email/set", args)
        return str(set_result(answer, "d")["id"])
    except JmapError as exc:
        raise ProblemError(
            422, "draft-not-saved", "The draft couldn't be saved", exc.description or exc.kind
        ) from None


def send(b: Box, draft: Draft, sender_name: str) -> dict[str, Any]:
    if not (draft.to or draft.cc or draft.bcc):
        raise ProblemError(422, "no-recipients", "Who is it to?", "Add at least one address.")
    drafts_id = folder_by_role(b, "drafts")
    sent_id = folder_by_role(b, "sent")
    identity_id = identity(b, sender_name)
    create: dict[str, Any] = {
        "accountId": b.account,
        "create": {"m": _email(b, draft, sender_name, drafts_id)},
    }
    if draft.draft_id:
        create["destroy"] = [draft.draft_id]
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
