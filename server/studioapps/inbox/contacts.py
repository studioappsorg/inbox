"""Contacts: each mailbox's address book, kept by the mail server (JMAP for Contacts), so the same
contacts show on phones and computers set up with the Inbox account (CardDAV, dav.py) and edits
in either place reach the other (design: docs/Contacts-Design.md).

A person's own mailbox has their contacts; a team's (shared) mailbox has the team's, for everyone
in it. A contact here is a name and an email address. Cards made elsewhere (a phone) can have
more: several addresses, phone numbers. Inbox shows their first address and keeps the rest as
they are when the name or that address is changed.
"""

from __future__ import annotations

from typing import Any

from .errors import ProblemError, not_found
from .mail import Box
from .stalwart.client import CORE, set_result

CONTACTS = "urn:ietf:params:jmap:contacts"
USING = (CORE, CONTACTS)
MAX = 5000
"""Contacts listed at most (one page: a small business's address book is far smaller)."""
CHUNK = 500
"""Cards read per call: the mail server's own limit for one get."""


def _call(b: Box, method: str, args: dict[str, Any]) -> dict[str, Any]:
    return b.jmap.one(method, {"accountId": b.account, **args}, USING)


def book(b: Box) -> str:
    """The mailbox's address book (its default one), made if it has none."""
    found = _call(b, "AddressBook/get", {"properties": ["id", "isDefault"]})["list"]
    if found:
        return str(next((a for a in found if a.get("isDefault")), found[0])["id"])
    answer = _call(b, "AddressBook/set", {"create": {"a": {"name": "Contacts", "isDefault": True}}})
    return str(set_result(answer, "a")["id"])


def _name(card: dict[str, Any]) -> str:
    name = card.get("name") or {}
    if name.get("full"):
        return str(name["full"]).strip()
    parts = [str(c.get("value", "")) for c in (name.get("components") or []) if c.get("kind") != "separator"]
    return " ".join(p for p in parts if p).strip()


def _emails(card: dict[str, Any]) -> list[tuple[str, str]]:
    """(key, address) for each address, the preferred one first."""
    found = [
        (str(k), str(v.get("address", "")).strip(), int(v.get("pref") or 100))
        for k, v in (card.get("emails") or {}).items()
        if v.get("address")
    ]
    found.sort(key=lambda e: (e[2], e[0]))
    return [(k, a) for k, a, _p in found]


def public(card: dict[str, Any]) -> dict[str, Any]:
    emails = [a for _k, a in _emails(card)]
    phones = [str(p.get("number", "")) for p in (card.get("phones") or {}).values() if p.get("number")]
    return {
        "id": card["id"],
        "name": _name(card),
        "email": emails[0] if emails else "",
        "emails": emails,
        "phones": phones,
    }


def _sort_key(c: dict[str, Any]) -> tuple[str, str]:
    return ((c["name"] or c["email"]).lower(), c["email"].lower())


def _get(b: Box, ids: list[str]) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for start in range(0, len(ids), CHUNK):
        cards += _call(b, "ContactCard/get", {"ids": ids[start : start + CHUNK]})["list"]
    return cards


def listing(b: Box, q: str = "", limit: int = MAX) -> list[dict[str, Any]]:
    """The address book's contacts, by name; with `q`, those whose name or an address has it
    anywhere (as you type: "babb" finds Babbage, which the mail server's word search doesn't)."""
    found = [public(c) for c in _all_cards(b)]
    words = q.strip().lower().split()
    if words:
        found = [c for c in found if all(w in " ".join([c["name"], *c["emails"]]).lower() for w in words)]
    return sorted(found, key=_sort_key)[: max(1, min(limit, MAX))]


def known(b: Box, addresses: list[str]) -> list[str]:
    """Which of these addresses are in the address book (lower case)."""
    wanted = sorted({a.strip().lower() for a in addresses if "@" in a})[:100]
    if not wanted:
        return []
    have = {a.lower() for card in _all_cards(b) for _k, a in _emails(card)}
    return [a for a in wanted if a in have]


def _all_cards(b: Box) -> list[dict[str, Any]]:
    return _get(b, [str(i) for i in _call(b, "ContactCard/query", {"limit": MAX})["ids"]])


def _same_address(b: Box, email: str, ignore: str = "") -> bool:
    """Another card has this address (the mail server's search is by words, so every card is
    read: an address book is small)."""
    return any(
        str(card["id"]) != ignore and any(a.lower() == email.lower() for _k, a in _emails(card))
        for card in _all_cards(b)
    )


def create(b: Box, name: str, email: str) -> dict[str, Any]:
    name, email = name.strip(), email.strip()
    if _same_address(b, email):
        raise ProblemError(
            409, "contact-exists", "Already in your contacts", f"{email} is already a contact."
        )
    card: dict[str, Any] = {
        "@type": "Card",
        "version": "1.0",
        "addressBookIds": {book(b): True},
        "emails": {"e1": {"address": email}},
    }
    if name:
        card["name"] = {"full": name}
    answer = _call(b, "ContactCard/set", {"create": {"c": card}})
    made = set_result(answer, "c")
    return public({**card, "id": made["id"]})


def _card(b: Box, contact_id: str) -> dict[str, Any]:
    found = _call(b, "ContactCard/get", {"ids": [contact_id]})["list"]
    if not found:
        raise not_found("Contact", contact_id)
    card: dict[str, Any] = found[0]
    return card


def update(b: Box, contact_id: str, name: str | None, email: str | None) -> dict[str, Any]:
    """A new name and/or first address. Everything else on the card stays as it was."""
    card = _card(b, contact_id)
    changes: dict[str, Any] = {}
    if name is not None:
        changes["name"] = {"full": name.strip()} if name.strip() else None
    if email is not None:
        email = email.strip()
        emails = _emails(card)
        current = emails[0][1] if emails else ""
        if email.lower() != current.lower():
            if _same_address(b, email, ignore=contact_id):
                raise ProblemError(
                    409,
                    "contact-exists",
                    "Already in your contacts",
                    f"{email} is another contact's address.",
                )
            if emails:
                changes[f"emails/{emails[0][0]}/address"] = email
            else:
                changes["emails"] = {"e1": {"address": email}}
    if changes:
        answer = _call(b, "ContactCard/set", {"update": {contact_id: changes}})
        set_result(answer, contact_id, action="updated")
    return public(_card(b, contact_id))


def delete(b: Box, contact_id: str) -> None:
    answer = _call(b, "ContactCard/set", {"destroy": [contact_id]})
    if contact_id not in (answer.get("destroyed") or []):
        raise not_found("Contact", contact_id)
