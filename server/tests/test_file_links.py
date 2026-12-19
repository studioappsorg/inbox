"""Sharing in Files as in Google Drive: a file with a person, and anyone with the link."""

from __future__ import annotations

import pytest

from .conftest import Browser, sign_in
from .test_files_more import PW, _up
from .test_lifecycle import add_person

pytestmark = pytest.mark.stalwart


def _top(b: Browser) -> str:
    return b.get("/files/spaces").json()["data"][0]["id"] + "."


def test_a_file_shared_with_one_person(owner: Browser, domain: str) -> None:
    add_person(owner, "Kate Jones")
    top = _top(owner)
    note = _up(owner, top, "prices.txt", b"Class pass $120").json()["id"]
    r = owner.put(f"/files/nodes/{note}/sharing", {"people": {f"kate@{domain}": "see"}})
    assert r.status_code == 200, r.text
    assert r.json()["people"] == {f"kate@{domain}": "see"} and r.json()["link"] is None
    listed = owner.get(f"/files/list/{top}").json()["data"]
    assert next(n for n in listed if n["name"] == "prices.txt")["shared"] is True
    # The mail server shares folders; a single file is shared by Inbox: Files > Shared with me.
    kate = sign_in(owner.client, f"kate@{domain}", PW)
    shared = next(s for s in kate.get("/files/spaces").json()["data"] if s["name"] == "Shared with me")
    seen = kate.get(f"/files/list/{shared['id']}.").json()["data"]
    assert [(n["name"], n["where"], n["can_change"]) for n in seen] == [
        ("prices.txt", "From Olive Owner", False)
    ]
    assert kate.client.get(f"/api/v1/files/download/{seen[0]['id']}").content == b"Class pass $120"
    assert kate.client.get(f"/api/v1/files/zip?ids={seen[0]['id']}").status_code == 200
    assert [n["name"] for n in kate.get(f"/files/search/{shared['id']}?q=price").json()["data"]] == [
        "prices.txt"
    ]
    # Viewing isn't changing, and only the owner shares it.
    assert kate.patch(f"/files/nodes/{seen[0]['id']}", {"name": "x.txt"}).status_code == 422
    assert kate.put(f"/files/nodes/{seen[0]['id']}/link", {"on": True}).status_code == 422
    # A file is shared to view: "change" is for folders.
    owner = sign_in(owner.client, "olive@owners.example", "correct horse battery")
    assert (
        owner.put(f"/files/nodes/{note}/sharing", {"people": {f"kate@{domain}": "change"}}).status_code == 422
    )
    assert (
        owner.put(f"/files/nodes/{note}/sharing", {"people": {"nobody@else.test": "see"}}).status_code == 422
    )
    # Unshared, it's gone from theirs.
    assert owner.put(f"/files/nodes/{note}/sharing", {"people": {}}).json()["people"] == {}
    kate = sign_in(owner.client, f"kate@{domain}", PW)
    assert all(s["name"] != "Shared with me" for s in kate.get("/files/spaces").json()["data"])
    assert kate.client.get(f"/api/v1/files/download/{seen[0]['id']}").status_code == 422


def test_anyone_with_the_link(owner: Browser) -> None:
    top = _top(owner)
    folder = owner.post("/files/folders", {"parent": top, "name": "Brochures"}).json()["id"]
    inner = owner.post("/files/folders", {"parent": folder, "name": "2027"}).json()["id"]
    _up(owner, folder, "welcome.txt", b"Welcome to the studio")
    deep = _up(owner, inner, "timetable.txt", b"Mon 7am").json()["id"]
    secret = _up(owner, top, "secret.txt", b"not for you").json()["id"]

    r = owner.put(f"/files/nodes/{folder}/link", {"on": True})
    assert r.status_code == 200, r.text
    link = r.json()["link"]
    assert link and "/s/" in link
    path = link[link.index("/s/") :]
    assert (
        owner.put(f"/files/nodes/{folder}/link", {"on": True}).json()["link"] == link
    )  # the same link again
    assert (
        next(n for n in owner.get(f"/files/list/{top}").json()["data"] if n["id"] == folder)["link"] is True
    )

    anyone = owner.client
    anyone.cookies.clear()  # signed out
    page = anyone.get(path)
    assert (
        page.status_code == 200
        and "Brochures" in page.text
        and "welcome.txt" in page.text
        and "2027" in page.text
    )
    assert (
        "script" not in page.headers["content-security-policy"]
        or "script-src" not in page.headers["content-security-policy"]
    )
    deep_item = deep.split(".", 1)[1]
    inner_item = inner.split(".", 1)[1]
    sub = anyone.get(f"{path}/f/{inner_item}")
    assert sub.status_code == 200 and "timetable.txt" in sub.text
    got = anyone.get(f"{path}/d/{deep_item}")
    assert (
        got.status_code == 200
        and got.content == b"Mon 7am"
        and got.headers["content-disposition"].startswith("attachment")
    )
    assert anyone.get(f"{path}/zip").status_code == 200
    # Nothing outside what was shared.
    assert anyone.get(f"{path}/d/{secret.split('.', 1)[1]}").status_code == 404
    assert anyone.get(f"{path}/f/{top.split('.', 1)[1] or 'x'}").status_code == 404
    assert anyone.get("/s/not-a-real-link").status_code == 404

    owner2 = sign_in(owner.client, "olive@owners.example", "correct horse battery")
    assert owner2.put(f"/files/nodes/{folder}/link", {"on": False}).json()["link"] is None
    owner2.client.cookies.clear()
    assert owner2.client.get(path).status_code == 404


def test_a_single_file_by_link(owner: Browser) -> None:
    top = _top(owner)
    pic = owner.client.post(
        "/api/v1/files/upload",
        data={"folder": top},
        files={"file": ("logo.png", b"\x89PNG\r\n\x1a\n" + b"0" * 30, "image/png")},
        headers={"X-CSRF-Token": owner.csrf},
    ).json()["id"]
    link = owner.put(f"/files/nodes/{pic}/link", {"on": True}).json()["link"]
    path = link[link.index("/s/") :]
    owner.client.cookies.clear()
    page = owner.client.get(path)
    assert (
        page.status_code == 200
        and "logo.png" in page.text
        and "Download" in page.text
        and "<img" in page.text
    )
    shown = owner.client.get(f"{path}/d/{pic.split('.', 1)[1]}?show=1")
    assert shown.headers["content-type"].startswith("image/png") and shown.headers[
        "content-disposition"
    ].startswith("inline")


def test_only_the_owner_makes_a_link(owner: Browser, domain: str) -> None:
    add_person(owner, "Sam Smith")
    top = _top(owner)
    folder = owner.post("/files/folders", {"parent": top, "name": "Team"}).json()["id"]
    owner.put(f"/files/nodes/{folder}/sharing", {"people": {f"sam@{domain}": "change"}})
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    shared = next(s for s in sam.get("/files/spaces").json()["data"] if s["kind"] == "shared")
    theirs = sam.get(f"/files/list/{shared['id']}.").json()["data"][0]["id"]
    assert sam.put(f"/files/nodes/{theirs}/link", {"on": True}).status_code == 403
