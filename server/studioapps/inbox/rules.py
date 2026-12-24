"""A person's rules, forwarding and out-of-office: kept here, and put on the mail server as the one
Sieve script it runs for their mailbox (sieve.py writes it).

The script is written again whenever something in it changes underneath: the mailbox gets another
address, or it's switched off (a mailbox nobody uses doesn't go on forwarding) and on again.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from pydantic import BaseModel, Field

from . import domains, labels, mailboxes, sieve
from .errors import ProblemError
from .repositories import settings as stored
from .server import MailServer
from .stalwart.client import SIEVE, Jmap, JmapError, MailServerDown, set_result

log = logging.getLogger("inbox")

_USING = ("urn:ietf:params:jmap:core", SIEVE, "urn:ietf:params:jmap:blob")


class Prefs(BaseModel):
    signature: str = Field(default="", max_length=3_000_000)
    """HTML, added under new messages and replies: text, links and pictures (kept as data: in it,
    so they go out with each message)."""
    out_of_office: sieve.OutOfOffice = Field(default_factory=sieve.OutOfOffice)
    rules: list[sieve.Rule] = Field(default_factory=list, max_length=100)
    forwarding: sieve.Forwarding = Field(default_factory=sieve.Forwarding)
    """Left out when saving: it stays as it is."""


def load(conn: sqlite3.Connection, mailbox_id: str) -> Prefs:
    row = conn.execute("SELECT * FROM mail_prefs WHERE mailbox_id = ?", (mailbox_id,)).fetchone()
    if row is None:
        return Prefs()
    data = json.loads(row["rules"] or "[]")
    if isinstance(data, list):  # rules only, before out-of-office was kept beside them
        data = {"rules": data}
    return Prefs.model_validate({"signature": row["signature"], **data})


def dump(prefs: Prefs) -> str:
    """What `mail_prefs.rules` holds: everything but the signature."""
    return json.dumps(prefs.model_dump(mode="json", exclude={"signature"}))


def targets(prefs: Prefs) -> list[str]:
    """Every address these forward to, in lower case: all mail's first, then the rules'."""
    found = [prefs.forwarding.to] if prefs.forwarding.enabled else []
    found += [r.to for r in prefs.rules if r.action == "forward"]
    return list(dict.fromkeys(a.lower() for a in found if a))


def forwards(conn: sqlite3.Connection, mailbox_id: str) -> list[dict[str, Any]]:
    """Where the mailbox's mail is forwarded, for the Owner to see: [{to, all}]."""
    prefs = load(conn, mailbox_id)
    everything = prefs.forwarding.to.lower() if prefs.forwarding.enabled else ""
    return [{"to": a, "all": a == everything} for a in targets(prefs)]


def _outside(conn: sqlite3.Connection, address: str) -> bool:
    return domains.by_name(conn, address.rpartition("@")[2]) is None


def check(conn: sqlite3.Connection, row: sqlite3.Row, prefs: Prefs, before: Prefs) -> None:
    """A 422 or 409 when these can't be used."""
    mine = {r["id"] for r in labels.of_box(conn, row["id"])}
    own = {a.lower() for a in mailboxes.addresses_of(conn, row)}
    for rule in prefs.rules:
        if rule.action == "label" and rule.label not in mine:
            raise ProblemError(422, "no-label", "A rule's label isn't there any more", "Choose another.")
        if rule.action == "move" and not rule.folder.strip("/ "):
            raise ProblemError(422, "no-folder", "Choose a folder for each rule that moves mail", None)
        if rule.action == "forward" and not rule.to:
            raise ProblemError(422, "no-address", "Type an address for each rule that forwards mail", None)
    if prefs.forwarding.enabled and not prefs.forwarding.to:
        raise ProblemError(422, "no-address", "Type the address to forward your mail to", None)
    wanted = targets(prefs)
    for address in wanted:
        if not sieve.ADDRESS.match(address):
            raise ProblemError(
                422, "bad-address", f"{address} isn't an email address", "Use one like you@gmail.com."
            )
        if address in own:
            raise ProblemError(
                422, "own-address", f"{address} already arrives here", "Forward to a different address."
            )
    if len(wanted) > sieve.MAX_FORWARDS:
        raise ProblemError(
            422, "too-many", f"Mail can be forwarded to {sieve.MAX_FORWARDS} addresses at most", None
        )
    new = [a for a in wanted if a not in targets(before) and _outside(conn, a)]
    if new and not stored.get_group(conn, "relay", stored.Relay).configured:
        raise ProblemError(
            409, "no-sending", "Mail can't be forwarded outside yet",
            "Sending isn't set up: an Owner does that in Settings > Email.",
        )  # fmt: skip


def install(
    server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, prefs: Prefs, *, forward: bool = True
) -> None:
    """Put these on the mail server. `forward` False: everything but the forwarding."""
    keywords = {r["id"]: r["keyword"] for r in labels.of_box(conn, row["id"])}
    text = sieve.script(
        prefs.rules,
        prefs.out_of_office,
        keywords,
        prefs.forwarding,
        me=mailboxes.address_of(conn, row),
        outside={a for a in targets(prefs) if _outside(conn, a)},
        forward=forward,
    )
    _put_script(mailboxes.login(server, conn, row), text)


def refresh(server: MailServer, conn: sqlite3.Connection, mailbox_id: str, *, forward: bool = True) -> None:
    """Write the script again from what's kept (nothing to do for someone with no rules)."""
    row = mailboxes.get(conn, mailbox_id)
    if row["kind"] != "person" or not row["credential"]:
        return
    prefs = load(conn, mailbox_id)
    if prefs.rules or prefs.out_of_office.enabled or prefs.forwarding.enabled:
        install(server, conn, row, prefs, forward=forward)


def try_refresh(server: MailServer, conn: sqlite3.Connection, mailbox_id: str) -> None:
    """The same, for after a change that has already been made: a problem is only logged."""
    try:
        refresh(server, conn, mailbox_id)
    except (ProblemError, JmapError, MailServerDown) as exc:
        log.warning("Couldn't write the rules of %s again: %s", mailbox_id, exc)


def remove_script(jmap: Jmap, name: str) -> None:
    """The script switched off, then deleted: the mail server refuses to delete one it's using."""
    account = jmap.account_id
    scripts = jmap.one("SieveScript/get", {"accountId": account}, using=_USING)["list"]
    have = next((s for s in scripts if s["name"] == name), None)
    if have is None:
        return
    if have.get("isActive"):
        jmap.one("SieveScript/set", {"accountId": account, "onSuccessDeactivateScript": True}, using=_USING)
    answer = jmap.one("SieveScript/set", {"accountId": account, "destroy": [have["id"]]}, using=_USING)
    failed = (answer.get("notDestroyed") or {}).get(have["id"])
    if failed and failed.get("type") != "notFound":
        raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")))


def _put_script(jmap: Jmap, text: str) -> None:
    """The person's one active Sieve script, replaced (or removed when there's nothing to do)."""
    if not text:
        remove_script(jmap, sieve.SCRIPT_NAME)
        return
    account = jmap.account_id
    scripts = jmap.one("SieveScript/get", {"accountId": account}, using=_USING)["list"]
    have = next((s for s in scripts if s["name"] == sieve.SCRIPT_NAME), None)
    blob = jmap.upload(account, text.encode(), "application/sieve")["blobId"]
    check = jmap.one("SieveScript/validate", {"accountId": account, "blobId": blob}, using=_USING)
    if check.get("error"):
        raise ProblemError(
            422, "bad-rules", "Those rules couldn't be used", str(check["error"].get("description", ""))
        )
    change: dict[str, Any]
    if have:
        change = {"update": {have["id"]: {"blobId": blob}}, "onSuccessActivateScript": have["id"]}
    else:
        change = {
            "create": {"s": {"name": sieve.SCRIPT_NAME, "blobId": blob}},
            "onSuccessActivateScript": "#s",
        }
    answer = jmap.one("SieveScript/set", {"accountId": account, **change}, using=_USING)
    if have:
        set_result(answer, have["id"], action="updated")
    else:
        set_result(answer, "s")
