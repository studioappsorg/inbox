"""The name people see on mail from each address (sender_names.py): a different one per address,
even on another domain, used when sending, and back to the usual name when cleared."""

from __future__ import annotations

import itertools
import os

import pytest

from .conftest import OWNER, Browser, Sink, my_box

_n = itertools.count()


def _other() -> str:
    return f"cakes{next(_n)}-{os.getpid()}-inbox-tests.net"


def _send(owner: Browser, box: str, subject: str, from_address: str = "") -> None:
    body = {"to": [{"email": "cust@cust-inbox-tests.net"}], "subject": subject}
    if from_address:
        body["from_address"] = from_address
    sent = owner.post(f"/mail/{box}/send", body)
    assert sent.status_code == 200, sent.text


@pytest.mark.stalwart
def test_a_name_for_each_address(owner: Browser, relay: Sink, domain: str) -> None:
    other = _other()
    assert owner.post("/domains", {"name": other}).status_code == 201
    box = my_box(owner)
    assert owner.post(f"/mailboxes/{box}/aliases", {"address": f"olive@{other}"}).status_code == 200

    # At first every address has the person's own name.
    names = owner.get("/mail").json()["data"][0]["sender_names"]
    assert names[f"olive@{other}"] == OWNER["name"]

    # A name of its own for the address on the other domain; the main address keeps the usual one.
    changed = owner.put(
        f"/mail/{box}/sender-names", {"address": f"Olive@{other}", "name": "  Cakes   by Olive "}
    )
    assert changed.status_code == 200, changed.text
    names = changed.json()["sender_names"]
    assert names[f"olive@{other}"] == "Cakes by Olive"
    assert all(n == OWNER["name"] for a, n in names.items() if a != f"olive@{other}")

    _send(owner, box, "From the cake shop", f"olive@{other}")
    got = relay.wait_for("From the cake shop")
    assert f'From: "Cakes by Olive" <olive@{other}>' in got["data"]

    # Changing it again changes the next message (the mail server's identity follows).
    owner.put(f"/mail/{box}/sender-names", {"address": f"olive@{other}", "name": "Olive's Cakes"})
    _send(owner, box, "Renamed", f"olive@{other}")
    assert "Olive's Cakes" in relay.wait_for("Renamed")["data"]

    # Mail from the main address still has the person's own name.
    _send(owner, box, "From the main address")
    assert f'"{OWNER["name"]}" <' in relay.wait_for("From the main address")["data"]

    # Cleared: back to the usual name.
    cleared = owner.put(f"/mail/{box}/sender-names", {"address": f"olive@{other}", "name": ""})
    assert cleared.json()["sender_names"][f"olive@{other}"] == OWNER["name"]

    # Only the mailbox's own addresses.
    refused = owner.put(
        f"/mail/{box}/sender-names", {"address": "boss@elsewhere-inbox-tests.net", "name": "X"}
    )
    assert refused.status_code == 422
