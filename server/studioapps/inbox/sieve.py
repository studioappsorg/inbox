"""Each person's rules and out-of-office reply, as the one Sieve script the mail server runs for
their mailbox as mail arrives (RFC 5228, with vacation, fileinto, imap4flags and date).

A mailbox has one active script, so rules and the out-of-office reply are written together, by
Inbox, from what the person chose in Settings. They never see or edit Sieve itself.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

SCRIPT_NAME = "inbox"


class Rule(BaseModel):
    """When <field> contains <text>, do <action>."""

    field: Literal["from", "to", "subject"] = "from"
    contains: str = Field(min_length=1, max_length=200)
    action: Literal["move", "read", "star", "delete", "label"] = "move"
    folder: str = Field(default="", max_length=500)
    """For move: the folder's path in the mail server, a folder inside another after a "/"
    ("Inbox/Archive"). Made if it isn't there."""
    label: str = Field(default="", max_length=60)
    """For label: the label's id."""
    stop: bool = True
    """Don't look at later rules for this message."""

    @field_validator("contains", "folder", "label")
    @classmethod
    def _plain(cls, value: str) -> str:
        if any(c in value for c in "\r\n\0"):
            raise ValueError("Use one line of text")
        return value.strip()


class OutOfOffice(BaseModel):
    enabled: bool = False
    subject: str = Field(default="Away from the office", max_length=200)
    message: str = Field(default="", max_length=5000)
    start: date | None = None
    end: date | None = None
    """Inclusive. Empty: from now on / until switched off."""

    @field_validator("subject")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join(value.split())


def quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _multiline(text: str) -> str:
    """A Sieve text: block, so any message survives (a line with just "." is doubled)."""
    lines = [
        ("." + line if line.startswith(".") else line) for line in text.replace("\r\n", "\n").split("\n")
    ]
    return "text:\n" + "\n".join(lines) + "\n.\n"


_HEADER = {"from": "From", "to": "To", "subject": "Subject"}


def script(rules: list[Rule], away: OutOfOffice, label_keywords: dict[str, str] | None = None) -> str:
    """The Sieve script for these choices ("" when there's nothing to do). `label_keywords`: each
    label id's keyword, for rules that label mail (a rule for a label that's gone does nothing)."""
    label_keywords = label_keywords or {}
    body: list[str] = []
    needs: set[str] = set()
    for rule in rules:
        test = f"header :contains {quote(_HEADER[rule.field])} {quote(rule.contains)}"
        if rule.field != "subject":
            test = f"address :contains {quote(_HEADER[rule.field])} {quote(rule.contains)}"
        actions: list[str] = []
        if rule.action == "move" and rule.folder.strip("/ "):
            needs |= {"fileinto", "mailbox"}
            path = "/".join(part.strip() for part in rule.folder.split("/") if part.strip())
            actions.append(f"fileinto :create {quote(path)};")
        elif rule.action == "read":
            needs.add("imap4flags")
            actions.append('addflag "\\\\Seen";')
        elif rule.action == "star":
            needs.add("imap4flags")
            actions.append('addflag "\\\\Flagged";')
        elif rule.action == "label" and rule.label in label_keywords:
            needs.add("imap4flags")
            actions.append(f"addflag {quote(label_keywords[rule.label])};")
        elif rule.action == "delete":
            needs |= {"fileinto", "mailbox"}
            actions.append('fileinto :specialuse "\\\\Trash" "Deleted Items";')
            needs.add("special-use")
        if not actions:
            continue
        if rule.stop:
            actions.append("stop;")
        body.append(f"if {test} {{\n    " + "\n    ".join(actions) + "\n}")
    if away.enabled and away.message.strip():
        needs.add("vacation")
        reply = (
            f"vacation :days 1 :subject {quote(away.subject or 'Away')} {_multiline(away.message.strip())};"
        )
        conditions: list[str] = []
        if away.start or away.end:
            needs |= {"date", "relational"}
        if away.start:
            conditions.append(f'currentdate :value "ge" "date" {quote(away.start.isoformat())}')
        if away.end:
            conditions.append(f'currentdate :value "le" "date" {quote(away.end.isoformat())}')
        if conditions:
            reply = f"if allof ({', '.join(conditions)}) {{\n    {reply}\n}}"
        # Out-of-office first, so a rule's "stop" doesn't skip the reply.
        body.insert(0, reply)
    if not body:
        return ""
    head = f"require [{', '.join(quote(n) for n in sorted(needs))}];\n" if needs else ""
    return "# Written by Inbox from your rules and out-of-office settings.\n" + head + "\n".join(body) + "\n"
