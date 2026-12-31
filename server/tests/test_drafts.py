"""Drafts that save themselves (compose.save_draft): each save replaces the last, and one whose
answer was lost is replaced too."""

from __future__ import annotations

from typing import Any

import pytest

from .conftest import Browser, Sink


def _drafts(owner: Browser) -> tuple[str, list[dict[str, Any]]]:
    box = owner.get("/mail").json()["data"][0]
    folder = next(f["id"] for f in box["folders"] if f["role"] == "drafts")
    return box["id"], owner.get(f"/mail/{box['id']}/messages?folder={folder}").json()["data"]


@pytest.mark.stalwart
def test_saving_again_never_leaves_two(owner: Browser, relay: Sink) -> None:
    box, none = _drafts(owner)
    assert none == []
    names = [f"{n:032x}" for n in range(1, 5)]

    def save(name: str, html: str, **more: Any) -> str:
        answer = owner.post(
            f"/mail/{box}/drafts", {"subject": "Plan", "html": f"<p>{html}</p>", "save_id": name, **more}
        )
        assert answer.status_code == 200, answer.text
        return str(answer.json()["id"])

    first = save(names[0], "one")
    # Made, but its answer never arrives: the browser still knows only the first.
    save(names[1], "two", draft_id=first)
    third = save(names[2], "three", draft_id=first, lost_saves=[names[1]])
    _, found = _drafts(owner)
    assert [d["id"] for d in found] == [third]
    assert "three" in owner.get(f"/mail/{box}/messages/{third}?keep_unread=1").json()["html"]

    # Someone else's draft in the folder isn't touched, and a lost save that was never made is no trouble.
    other = save(names[3], "another message")
    lost = {"draft_id": third, "lost_saves": ["f" * 32]}
    sent = owner.post(
        f"/mail/{box}/send",
        {"to": [{"email": "sam@outside-inbox-tests.net"}], "subject": "Plan", "html": "<p>done</p>", **lost},
    )
    assert sent.status_code == 200, sent.text
    _, left = _drafts(owner)
    assert [d["id"] for d in left] == [other]
    relay.wait_for("Plan")
    assert owner.post(f"/mail/{box}/drafts", {"save_id": "not a name!"}).status_code == 422
