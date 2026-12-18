"""Files: spaces, folders, uploads, moving, deleting, downloads, search, teams."""

from __future__ import annotations

import io
import zipfile

import pytest

from .conftest import Browser, sign_in
from .test_lifecycle import add_person

pytestmark = pytest.mark.stalwart


def _up(b: Browser, folder: str, name: str, data: bytes, path: str = "", on_clash: str = "ask"):
    return b.client.post(
        "/api/v1/files/upload",
        data={"folder": folder, "path": path, "on_clash": on_clash},
        files={"file": (name, data, "text/plain")},
        headers={"X-CSRF-Token": b.csrf},
    )


def test_folders_files_and_moves(owner: Browser) -> None:
    got = owner.get("/files/spaces").json()
    mine = got["data"][0]
    assert mine["kind"] == "mine" and mine["name"] == "My files" and got["storage"]["limit"] > 0
    top = f"{mine['id']}."
    clients = owner.post("/files/folders", {"parent": top, "name": "Clients"}).json()["id"]
    acme = owner.post("/files/folders", {"parent": clients, "name": "Acme"}).json()["id"]
    assert owner.post("/files/folders", {"parent": top, "name": "Bad/name"}).status_code == 422
    r = _up(owner, clients, "notes.txt", b"hello")
    assert r.status_code == 201, r.text
    note = r.json()["id"]
    _up(owner, top, "readme.txt", b"top")
    # Folders first, then files, at every level.
    top_list = owner.get(f"/files/list/{top}").json()
    assert [(n["name"], n["folder"]) for n in top_list["data"]] == [("Clients", True), ("readme.txt", False)]
    inside = owner.get(f"/files/list/{clients}").json()
    assert [n["name"] for n in inside["data"]] == ["Acme", "notes.txt"] and [
        p["name"] for p in inside["path"]
    ] == ["Clients"]
    # The same name again: asked, then replaced or kept beside it.
    assert _up(owner, clients, "notes.txt", b"again").status_code == 409
    assert _up(owner, clients, "notes.txt", b"replaced", on_clash="replace").status_code == 201
    kept = _up(owner, clients, "notes.txt", b"both", on_clash="keep").json()
    assert kept["name"] == "notes (2).txt"
    assert owner.client.get(f"/api/v1/files/download/{note}").content == b"replaced"
    # A dropped folder keeps its folders.
    assert _up(owner, acme, "a.txt", b"a", path="Photos/2026/a.txt").status_code == 201
    tree = owner.get(f"/files/tree/{mine['id']}").json()["data"]
    assert {f["name"] for f in tree} == {"Clients", "Acme", "Photos", "2026"}
    # Rename, move, and not into itself.
    assert owner.patch(f"/files/nodes/{note}", {"name": "meeting notes.txt"}).status_code == 200
    assert owner.post("/files/move", {"ids": [note], "to": acme}).json()["moved"] == 1
    assert owner.post("/files/move", {"ids": [clients], "to": acme}).status_code == 422
    found = owner.get(f"/files/search/{mine['id']}?q=meeting").json()["data"]
    assert [(f["name"], f["where"]) for f in found] == [("meeting notes.txt", "Clients / Acme")]
    # A zip of a folder has everything in it.
    z = zipfile.ZipFile(io.BytesIO(owner.client.get(f"/api/v1/files/zip?ids={clients}").content))
    assert (
        "Clients/Acme/meeting notes.txt" in z.namelist() and "Clients/Acme/Photos/2026/a.txt" in z.namelist()
    )
    # Shown in the browser only when it's safe to.
    r = owner.client.get(f"/api/v1/files/download/{kept['id']}?show=1")
    assert (
        r.headers["content-disposition"].startswith("inline")
        and "sandbox" in r.headers["content-security-policy"]
    )
    # Deleting a folder takes what's in it.
    assert owner.post("/files/delete", {"ids": [clients]}).json()["deleted"] >= 1
    assert [n["name"] for n in owner.get(f"/files/list/{top}").json()["data"]] == ["readme.txt"]


def test_team_files(owner: Browser, domain: str) -> None:
    sam = add_person(owner, "Sam Smith")
    owner.post("/mailboxes", {"address": "classes", "name": "Classes team", "members": [sam["id"]]})
    samb = sign_in(owner.client, f"sam@{domain}", "a long enough password")
    spaces = samb.get("/files/spaces").json()["data"]
    team = next(s for s in spaces if s["kind"] == "team")
    assert team["name"] == "Classes team" and team["can_write"]
    assert _up(samb, f"{team['id']}.", "timetable.txt", b"Mon 7am").status_code == 201
    assert [n["name"] for n in samb.get(f"/files/list/{team['id']}.").json()["data"]] == ["timetable.txt"]
    # Olive isn't in the team: not hers to open.
    olive = sign_in(owner.client, "olive@owners.example", "correct horse battery")
    assert olive.get(f"/files/list/{team['id']}.").status_code == 404


def test_search_finds_words_inside_files(owner: Browser) -> None:
    import time

    mine = owner.get("/files/spaces").json()["data"][0]
    top = f"{mine['id']}."
    assert (
        _up(owner, top, "plan.txt", b"Saturday kombucha workshop for the beginners class").status_code == 201
    )
    _up(owner, top, "other.txt", b"nothing to see")
    found: list = []
    for _ in range(60):  # the server reads files in the background, a moment after they arrive
        found = owner.get(f"/files/search/{mine['id']}?q=kombucha").json()["data"]
        if found:
            break
        time.sleep(0.5)
    assert [f["name"] for f in found] == ["plan.txt"]
