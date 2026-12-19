"""Notes (notes.py): kept as Apple-style notes in the mailbox's Notes folder."""

from __future__ import annotations

import time

import pytest

from .conftest import Browser, my_box

pytestmark = pytest.mark.stalwart


def test_notes_folders_saving_and_search(owner: Browser) -> None:
    box = my_box(owner)
    folders = owner.get(f"/notes/{box}/folders").json()["data"]
    assert [f["name"] for f in folders] == ["Notes"]
    root = folders[0]["id"]
    # Mail doesn't list the Notes folder.
    mail_folders = [f["name"] for f in owner.get("/mail").json()["data"][0]["folders"]]
    assert "Notes" not in mail_folders

    work = owner.post(f"/notes/{box}/folders", {"name": "Studio"}).json()["id"]
    r = owner.put(
        f"/notes/{box}",
        {"html": '<div>Shopping</div><ul class="checklist"><li class="done">Mats</li><li>Blocks</li></ul>'},
    )
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["title"] == "Shopping" and first["folder"] == root and not first["pinned"]
    # Saving again keeps one note, with the same lasting id.
    again = owner.put(
        f"/notes/{box}",
        {
            "html": "<div>Shopping list</div><div>Mats, blocks, straps</div>",
            "uuid": first["uuid"],
            "replaces": first["id"],
        },
    ).json()
    assert again["uuid"] == first["uuid"] and again["id"] != first["id"] and again["title"] == "Shopping list"
    listed = owner.get(f"/notes/{box}?folder={root}").json()["data"]
    assert [(n["title"], n["preview"]) for n in listed] == [("Shopping list", "Mats, blocks, straps")]
    opened = owner.get(f"/notes/{box}/{again['id']}").json()
    assert "Mats, blocks, straps" in opened["html"]

    other = owner.put(
        f"/notes/{box}", {"html": "<div>Class plan</div><div>Sun salutations</div>", "folder": work}
    ).json()
    # Pinned first.
    owner.post(f"/notes/{box}/{other['id']}/pin", {"pinned": True})
    everything = owner.get(f"/notes/{box}").json()["data"]
    assert [n["title"] for n in everything] == ["Class plan", "Shopping list"] and everything[0]["pinned"]
    # Search looks inside.
    found: list = []
    for _ in range(40):
        found = owner.get(f"/notes/{box}?q=salutations").json()["data"]
        if found:
            break
        time.sleep(0.5)
    assert [n["title"] for n in found] == ["Class plan"]
    # Move, delete, restore, and gone for good.
    assert owner.post(f"/notes/{box}/move", {"ids": [again["id"]], "folder": work}).json()["moved"] == 1
    assert [n["title"] for n in owner.get(f"/notes/{box}?folder={work}").json()["data"]] == [
        "Class plan",
        "Shopping list",
    ]
    owner.post(f"/notes/{box}/delete", {"ids": [again["id"]]})
    deleted = owner.get(f"/notes/{box}?deleted=1").json()["data"]
    assert [n["title"] for n in deleted] == ["Shopping list"] and deleted[0]["deleted"]
    # Mail's Deleted doesn't show notes.
    mailbox = owner.get("/mail").json()["data"][0]
    trash = next(f["id"] for f in mailbox["folders"] if f["role"] == "trash")
    assert owner.get(f"/mail/{box}/messages?folder={trash}").json()["data"] == []
    assert owner.post(f"/notes/{box}/restore", {"ids": [again["id"]]}).json()["restored"] == 1
    assert "Shopping list" in [n["title"] for n in owner.get(f"/notes/{box}?folder={root}").json()["data"]]
    owner.post(f"/notes/{box}/delete", {"ids": [again["id"]]})
    owner.post(f"/notes/{box}/delete", {"ids": [again["id"]]})
    assert owner.get(f"/notes/{box}?deleted=1").json()["data"] == []
    # A folder deleted: its notes go to Recently deleted.
    assert (
        owner.client.delete(
            f"/api/v1/notes/{box}/folders/{work}", headers={"X-CSRF-Token": owner.csrf}
        ).status_code
        == 200
    )
    assert [n["title"] for n in owner.get(f"/notes/{box}?deleted=1").json()["data"]] == ["Class plan"]
    assert [f["name"] for f in owner.get(f"/notes/{box}/folders").json()["data"]] == ["Notes"]


def test_a_note_is_an_apple_note_and_safe(owner: Browser) -> None:
    box = my_box(owner)
    made = owner.put(
        f"/notes/{box}", {"html": "<div>Hi</div><script>alert(1)</script><img src=x onerror=alert(1)>"}
    ).json()
    opened = owner.get(f"/notes/{box}/{made['id']}").json()
    assert "<script" not in opened["html"] and "onerror" not in opened["html"]
    # Mail sees it in All mail? No: notes are left out of mail everywhere.
    assert all(m["subject"] != "Hi" for m in owner.get(f"/mail/{box}/messages").json()["data"])


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def test_pictures_and_attachments_in_a_note(owner: Browser) -> None:
    box = my_box(owner)
    up = owner.client.post(
        f"/api/v1/mail/{box}/attachments",
        files={"file": ("plan.txt", b"Week 1: breathing", "text/plain")},
        headers={"X-CSRF-Token": owner.csrf},
    ).json()
    made = owner.put(
        f"/notes/{box}",
        {
            "html": f'<div>Studio photo</div><div><img src="data:image/png;base64,{PNG}"></div>',
            "attachments": [{"blob_id": up["blob_id"], "name": "plan.txt", "type": "text/plain"}],
        },
    )
    assert made.status_code == 200, made.text
    note = owner.get(f"/notes/{box}/{made.json()['id']}").json()
    assert "/blobs/" in note["html"] and "data:image" not in note["html"]
    assert [a["name"] for a in note["attachments"]] == ["plan.txt"]
    # Saved again as it reads back: the picture stays part of it.
    again = owner.put(
        f"/notes/{box}",
        {
            "html": note["html"] + "<div>More</div>",
            "uuid": note["uuid"],
            "replaces": note["id"],
            "attachments": [
                {"blob_id": a["blob_id"], "name": a["name"], "type": a["type"]} for a in note["attachments"]
            ],
        },
    ).json()
    reread = owner.get(f"/notes/{box}/{again['id']}").json()
    assert "/blobs/" in reread["html"] and [a["name"] for a in reread["attachments"]] == ["plan.txt"]
    # In the Apple form: the note's headers are there.
    raw = owner.client.get(f"/api/v1/mail/{box}/messages/{again['id']}/raw")
    if raw.status_code == 200:
        assert b"com.apple.mail-note" in raw.content


def test_a_locked_note_keeps_only_what_the_browser_sealed(owner: Browser) -> None:
    box = my_box(owner)
    sealed = owner.client.post(
        f"/api/v1/mail/{box}/attachments",
        files={
            "file": (
                "locked-note.asc",
                b"-----BEGIN PGP MESSAGE-----\n...\n-----END PGP MESSAGE-----\n",
                "application/pgp-encrypted",
            )
        },
        headers={"X-CSRF-Token": owner.csrf},
    ).json()
    made = owner.put(
        f"/notes/{box}",
        {
            "html": "<div>Door codes</div><div>This note is locked.</div>",
            "locked": True,
            "attachments": [
                {"blob_id": sealed["blob_id"], "name": "locked-note.asc", "type": "application/pgp-encrypted"}
            ],
        },
    ).json()
    assert made["locked"] and made["title"] == "Door codes" and made["preview"] == ""
    note = owner.get(f"/notes/{box}/{made['id']}").json()
    assert note["locked"] and [a["name"] for a in note["attachments"]] == ["locked-note.asc"]
