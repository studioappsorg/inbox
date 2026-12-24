"""Each person's rules and out-of-office reply, as the one Sieve script the mail server runs for
their mailbox as mail arrives (RFC 5228, with vacation, fileinto, imap4flags and date).

A mailbox has one active script, so rules and the out-of-office reply are written together, by
Inbox, from what the person chose in Settings. They never see or edit Sieve itself.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

SCRIPT_NAME = "inbox"

ADDRESS = re.compile(r"^[A-Za-z0-9.!#%&'*+/=?^_`{|}~-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]{2,}$")
"""An address mail can be forwarded to."""

MAX_FORWARDS = 5
"""How many addresses one mailbox can forward to. The mail server is told to allow as many
(stalwart/admin.py: it allows one)."""

FORWARDED_HEADER = "X-Inbox-Forwarded"
"""Says which mailboxes have forwarded a message, so none forwards it twice (a loop)."""


class Rule(BaseModel):
    """When <field> contains <text>, do <action>."""

    field: Literal["from", "to", "subject"] = "from"
    contains: str = Field(min_length=1, max_length=200)
    action: Literal["move", "read", "star", "delete", "label", "forward"] = "move"
    folder: str = Field(default="", max_length=500)
    """For move: the folder's path in the mail server, a folder inside another after a "/"
    ("Inbox/Archive"). Made if it isn't there."""
    label: str = Field(default="", max_length=60)
    """For label: the label's id."""
    to: str = Field(default="", max_length=254)
    """For forward: the address a copy goes to."""
    stop: bool = True
    """Don't look at later rules for this message."""

    @field_validator("contains", "folder", "label", "to")
    @classmethod
    def _plain(cls, value: str) -> str:
        if any(c in value for c in "\r\n\0"):
            raise ValueError("Use one line of text")
        return value.strip()


class Forwarding(BaseModel):
    """All mail, to another address."""

    enabled: bool = False
    to: str = Field(default="", max_length=254)
    keep: bool = True
    """Leave a copy in this mailbox too."""

    @field_validator("to")
    @classmethod
    def _plain(cls, value: str) -> str:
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


def script(
    rules: list[Rule],
    away: OutOfOffice,
    label_keywords: dict[str, str] | None = None,
    forwarding: Forwarding | None = None,
    *,
    me: str = "",
    outside: set[str] | None = None,
    forward: bool = True,
) -> str:
    """The Sieve script for these choices ("" when there's nothing to do). `label_keywords`: each
    label id's keyword, for rules that label mail (a rule for a label that's gone does nothing).

    For forwarding: `me` is the mailbox's address, `outside` the addresses (lower case) that aren't
    on this Inbox's own domains, and `forward` False leaves it all out."""
    label_keywords = label_keywords or {}
    body: list[str] = []
    needs: set[str] = set()
    everything = forwarding.to.lower() if forward and forwarding and forwarding.enabled else ""
    # Forwarding comes after every rule, because it changes the message's headers. So with any, a
    # rule's "stop" sets a variable the later rules look at, rather than ending the script.
    chosen: dict[str, str] = {}  # the address, and the variable a rule sets to send mail there
    if forward:
        for rule in rules:
            if rule.action == "forward" and rule.to and rule.to.lower() != everything:
                chosen.setdefault(rule.to.lower(), f"to{len(chosen) + 1}")
    forwards = bool(everything or chosen)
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
        elif rule.action == "forward" and rule.to.lower() in chosen:
            actions.append(f'set "{chosen[rule.to.lower()]}" "1";')
        elif rule.action == "forward" and forward and rule.to and rule.stop:
            actions.append("# goes there with everything else")
        if not actions:
            continue
        if rule.stop:
            actions.append('set "stopped" "1";' if forwards else "stop;")
        if forwards:
            test = f'allof (not string :is "${{stopped}}" "1", {test})'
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
    if forwards:
        needs |= {"copy", "editheader", "envelope", "regex", "variables"}
        keep = forwarding.keep if forwarding else True
        body.append(_forward(everything, keep, chosen, me, outside or set()))
    if not body:
        return ""
    head = f"require [{', '.join(quote(n) for n in sorted(needs))}];\n" if needs else ""
    return "# Written by Inbox from your rules and out-of-office settings.\n" + head + "\n".join(body) + "\n"


_PLAIN_NAME = r"""^"?([A-Za-z0-9][A-Za-z0-9 .,'&_-]*[A-Za-z0-9.])"? *<"""


def _forward(everything: str, keep: bool, chosen: dict[str, str], me: str, outside: set[str]) -> str:
    """The end of the script: send the message on. `everything`: where all mail goes ("": nowhere);
    `chosen`: the addresses rules send some to, and the variable each one's rule sets.

    Never sent on: junk (it would count against the business's own sending), returned mail (a
    forward that bounces would be forwarded, and bounce, again) and mail this mailbox has already
    forwarded once.

    Mail to outside addresses leaves through the sending provider, which only takes mail From the
    business's own domain. So there it's From this mailbox, showing who wrote it, and a reply goes to
    them. Mail to the business's own addresses goes as it came. The copy kept here is never changed."""

    def send(address: str, variable: str) -> str:
        # :copy keeps the message here as well.
        action = f"redirect{' :copy' if variable or keep else ''} {quote(address)};"
        return f'if string :is "${{{variable}}}" "1" {{ {action} }}' if variable else action

    going = ([(everything, "")] if everything else []) + list(chosen.items())
    lines = [f"addheader {quote(FORWARDED_HEADER)} {quote(me)};"]
    lines += [send(a, v) for a, v in going if a not in outside]
    away = [send(a, v) for a, v in going if a in outside]
    if away:
        lines += [
            'set "shown" "Forwarded";',
            # Plain characters only, so nothing in a sender's name can break the header.
            'if address :all :regex "From" "^([A-Za-z0-9._%+=@-]+)$" {',
            '    set "writer" "${1}";',
            '    set "shown" "${writer}";',
            '    if not exists "Reply-To" { addheader "Reply-To" "${writer}"; }',
            "}",
            f'if header :regex "From" {quote(_PLAIN_NAME)} {{',
            '    set "shown" "${1} (${shown})";',
            "}",
            # The writer's own signature no longer matches once From changes.
            'deleteheader "DKIM-Signature";',
            'deleteheader "Return-Path";',
            'deleteheader "Sender";',
            'deleteheader "From";',
            f'addheader "From" "\\"${{shown}}\\" <{me}>";',
            *away,
        ]
    return (
        'if not anyof (envelope :is "from" "",\n'
        '              header :matches "X-Spam-Score" "spam*",\n'
        f"              header :is {quote(FORWARDED_HEADER)} {quote(me)}) {{\n    "
        + "\n    ".join(lines)
        + "\n}"
    )
