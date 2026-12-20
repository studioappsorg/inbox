"""What StudioHub's Add someone box asks for Inbox, and the address held while the invite waits.

The hub asks for the fields (`fields`), shows them beside Inbox in the box, and sends what the Owner
chose to `check` before inviting anyone: a problem stops the invite; otherwise the address is held
for that person (by their hub id) for HOLD_DAYS. When the hub sends the person once they've
accepted, `claim` hands back what was chosen and their mailbox is made at that address
(hub.put_user). Held addresses count as taken everywhere (addresses.taken).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

from . import addresses, domains, own_addresses
from .db import now, transaction

HOLD_DAYS = 30


def fields(conn: sqlite3.Connection, name: str, email: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    business = [str(r["name"]) for r in conn.execute(
        "SELECT name FROM domains WHERE added_by IS NULL ORDER BY is_default DESC, name"
    )]  # fmt: skip
    if business:
        primary = domains.default_id(conn)
        suggested = addresses.suggest(conn, name, email, primary).local if (name or email) else ""
        found.append({
            "key": "address", "type": "address", "label": "Mailbox address",
            "value": suggested, "domain": business[0], "domains": business,
            "hint": "Their email address here. They sign in with the email above.",
        })  # fmt: skip
    found += [
        {"key": "own_domains", "type": "number", "label": "Domains they can add", "value": 0,
         "min": 0, "max": own_addresses.LIMIT_MAX,
         "hint": "Domains of their own they can add for mail. 0: none."},
        {"key": "own_addresses", "type": "number", "label": "Addresses they can add", "value": 0,
         "min": 0, "max": own_addresses.LIMIT_MAX,
         "hint": "More addresses for their mailbox, on any of these domains or their own. 0: none."},
    ]  # fmt: skip
    return found


def check(conn: sqlite3.Connection, hub_user_id: str, values: dict[str, Any]) -> dict[str, Any]:
    """{"problems": {key: why}} when something's wrong; otherwise the address is held for them."""
    problems: dict[str, str] = {}
    limits = {}
    for key in ("own_domains", "own_addresses"):
        try:
            value = int(values.get(key) or 0)
        except (TypeError, ValueError):
            value = -1
        if not 0 <= value <= own_addresses.LIMIT_MAX:
            problems[key] = f"Use a number from 0 to {own_addresses.LIMIT_MAX}."
        limits[key] = max(value, 0)
    local = str(values.get("address") or "").strip().lower()
    domain_id = ""
    if local:
        local, _at, given = local.partition("@")
        given = given or str(values.get("domain") or "")
        row = domains.by_name(conn, given) if given else domains.default(conn)
        if row is None or row["added_by"] is not None:
            problems["address"] = "Choose one of the business's domains."
        else:
            domain_id = str(row["id"])
            why = addresses.problem(local)
            if why:
                problems["address"] = why
    if problems:
        return {"problems": problems}
    with transaction(conn):
        conn.execute(
            "DELETE FROM held_addresses WHERE hub_user_id = ? OR held_until <= ?", (hub_user_id, now())
        )
        if local:
            clash = addresses.taken(conn, local, domain_id)
            if clash:
                return {"problems": {"address": f"{local}@{domains.name_of(conn, domain_id)} is {clash}."}}
        until = (datetime.now(UTC) + timedelta(days=HOLD_DAYS)).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # as now()
        conn.execute(
            "INSERT INTO held_addresses (hub_user_id, local_part, domain_id, own_domains_max,"
            " own_addresses_max, held_until, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (hub_user_id, local, domain_id or domains.default_id(conn), limits["own_domains"],
             limits["own_addresses"], until, now()),
        )  # fmt: skip
    held = f"{local}@{domains.name_of(conn, domain_id)}" if local else ""
    return {"problems": {}, "address": held}


def claim(conn: sqlite3.Connection, hub_user_id: str) -> sqlite3.Row | None:
    """What was chosen for them, given up so their mailbox can be made at it. Call inside a transaction."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM held_addresses WHERE hub_user_id = ?", (hub_user_id,)
    ).fetchone()
    if row is not None:
        conn.execute("DELETE FROM held_addresses WHERE hub_user_id = ?", (hub_user_id,))
    return row
