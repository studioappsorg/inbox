"""Drafts that save themselves (compose.save_draft): each save replaces the last, and one whose
answer was lost is replaced too."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from studioapps.inbox import privacy
from studioapps.inbox.stalwart.client import MailServerDown

from .conftest import Browser, Sink
from .test_privacy import _keys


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


@pytest.mark.stalwart
def test_sending_again_never_sends_twice(owner: Browser, relay: Sink) -> None:
    """It went, but its answer was lost: trying again finds it, and leaves no draft."""
    box, _ = _drafts(owner)
    message = {
        "to": [{"email": "sam@outside-inbox-tests.net"}],
        "subject": "Once only",
        "html": "<p>Hello</p>",
        "send_id": "a" * 32,
    }
    draft = owner.post(f"/mail/{box}/drafts", {**message, "send_id": None, "save_id": "b" * 32}).json()
    assert draft["sent"] is False
    first = owner.post(f"/mail/{box}/send", {**message, "draft_id": draft["id"]}).json()
    assert first["before"] is False
    relay.wait_for("Once only")
    again = owner.post(f"/mail/{box}/send", {**message, "draft_id": draft["id"], "send_again": True})
    assert again.status_code == 200 and again.json()["before"] is True, again.text
    # Autosaving it meanwhile is told so too, rather than putting a draft back.
    saved = owner.post(f"/mail/{box}/drafts", {**message, "save_id": "c" * 32}).json()
    assert saved["sent"] is True
    assert _drafts(owner)[1] == []
    time.sleep(3)
    assert sum("Subject: Once only" in m["data"] for m in relay.messages) == 1

    # Tried again when the first never arrived: it goes, once.
    never = {**message, "subject": "Never arrived", "send_id": "d" * 32, "send_again": True}
    assert owner.post(f"/mail/{box}/send", never).json()["before"] is False
    relay.wait_for("Never arrived")


@pytest.mark.stalwart
def test_two_tries_at_the_same_moment(owner: Browser, relay: Sink) -> None:
    """The browser gave up on the first while it was still being sent."""
    box, _ = _drafts(owner)
    message = {
        "to": [{"email": "sam@outside-inbox-tests.net"}],
        "subject": "Same moment",
        "html": "<p>Hello</p>",
        "send_id": "e" * 32,
        "send_again": True,
    }
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: owner.post(f"/mail/{box}/send", message).json(), range(4)))
    assert sorted(a["before"] for a in answers) == [False, True, True, True]
    relay.wait_for("Same moment")
    time.sleep(3)
    assert sum("Subject: Same moment" in m["data"] for m in relay.messages) == 1


@pytest.mark.stalwart
def test_one_message_is_one_draft_whatever_happens(
    owner: Browser, domain: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Encrypted, with a save that fails part way, one whose answer never came, and one held up."""
    _, public, locked = _keys(f"olive@{domain}")
    assert owner.post("/me/privacy", {"public_key": public, "locked_private_key": locked}).status_code < 300
    box, _ = _drafts(owner)

    def save(number: int, subject: str, writing: str = "f" * 32) -> Any:
        body = {"subject": subject, "html": "<p>x</p>", "writing_id": writing, "save_number": number}
        return owner.post(f"/mail/{box}/drafts", body)

    def subjects() -> list[str]:
        return [d["subject"] for d in _drafts(owner)[1]]

    real = privacy.reseal

    def failing(*_: Any) -> str:
        raise MailServerDown("timed out")

    # The first save fails part way: nothing of it is left, least of all readable.
    monkeypatch.setattr(privacy, "reseal", failing)
    assert save(1, "first").status_code == 503
    assert subjects() == []
    monkeypatch.setattr(privacy, "reseal", real)
    # The browser never learns the id of what it saved, and it's still one draft.
    assert save(2, "second").status_code == 200 and save(3, "third").status_code == 200
    assert subjects() == ["third"]
    # A later one fails: the one before is still there, whole.
    monkeypatch.setattr(privacy, "reseal", failing)
    assert save(4, "fourth").status_code == 503
    assert subjects() == ["third"]
    monkeypatch.setattr(privacy, "reseal", real)
    # One that was held up on the way doesn't take the place of a later one.
    kept = save(6, "sixth").json()["id"]
    assert save(5, "fifth").json()["id"] == kept
    assert subjects() == ["sixth"]
    # Another message is another draft.
    assert save(1, "another", "1" * 32).status_code == 200
    assert sorted(subjects()) == ["another", "sixth"]


@pytest.mark.stalwart
def test_a_photo_can_be_autosaved_for_an_hour(owner: Browser, domain: str) -> None:
    """The picture is uploaded once, and there's room for the encrypted copies."""
    _, public, locked = _keys(f"olive@{domain}")
    owner.post("/me/privacy", {"public_key": public, "locked_private_key": locked})
    box, _ = _drafts(owner)
    photo = owner.client.post(
        f"/api/v1/mail/{box}/attachments",
        files={"file": ("picture.png", os.urandom(3_000_000), "image/png")},
        headers=owner._headers(),
    ).json()["blob_id"]
    for n in range(1, 61):
        html = f'<p>{n}</p><img src="upload:{photo};image/png">'
        body = {"subject": "Photo", "html": html, "writing_id": "2" * 32, "save_number": n}
        saved = owner.post(f"/mail/{box}/drafts", body)
        assert saved.status_code == 200, (n, saved.text)
    assert len(_drafts(owner)[1]) == 1
