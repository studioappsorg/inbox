"""Files with the rest: sharing folders, Save to Files, Attach from Files, WebDAV for desktops."""

from __future__ import annotations

import base64

import pytest

from .conftest import Browser, my_box, sign_in
from .test_lifecycle import add_person

pytestmark = pytest.mark.stalwart
PW = "a long enough password"


def _up(b: Browser, folder: str, name: str, data: bytes):
    return b.client.post(
        "/api/v1/files/upload",
        data={"folder": folder},
        files={"file": (name, data, "text/plain")},
        headers={"X-CSRF-Token": b.csrf},
    )


def test_sharing_a_folder(owner: Browser, domain: str) -> None:
    add_person(owner, "Sam Smith")
    add_person(owner, "Kate Jones")
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    top = sam.get("/files/spaces").json()["data"][0]["id"] + "."
    folder = sam.post("/files/folders", {"parent": top, "name": "Timetables"}).json()["id"]
    assert _up(sam, folder, "summer.txt", b"6am flow").status_code == 201
    r = sam.put(f"/files/nodes/{folder}/sharing", {"people": {f"kate@{domain}": "see"}})
    assert r.status_code == 200, r.text
    assert r.json()["people"] == {f"kate@{domain}": "see"}
    assert (
        sam.put(f"/files/nodes/{folder}/sharing", {"people": {"nobody@else.test": "see"}}).status_code == 422
    )
    kate = sign_in(owner.client, f"kate@{domain}", PW)
    shared = next(s for s in kate.get("/files/spaces").json()["data"] if s["kind"] == "shared")
    assert shared["name"] == "Sam Smith"
    listed = kate.get(f"/files/list/{shared['id']}.").json()["data"]
    assert [n["name"] for n in listed] == ["Timetables"]
    inside = kate.get(f"/files/list/{listed[0]['id']}").json()["data"]
    assert [n["name"] for n in inside] == ["summer.txt"]
    # Seeing isn't changing.
    assert _up(kate, listed[0]["id"], "mine.txt", b"x").status_code >= 400
    # Only the owner shares it.
    assert kate.put(f"/files/nodes/{listed[0]['id']}/sharing", {"people": {}}).status_code == 422
    # Unshared, it's gone.
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    assert sam.put(f"/files/nodes/{folder}/sharing", {"people": {}}).json()["people"] == {}


def test_save_to_files_and_attach_from_files(owner: Browser) -> None:
    box = my_box(owner)
    top = owner.get("/files/spaces").json()["data"][0]["id"] + "."
    got = owner.client.post(
        f"/api/v1/mail/{box}/attachments",
        files={"file": ("menu.txt", b"Chai 5", "text/plain")},
        headers={"X-CSRF-Token": owner.csrf},
    ).json()
    r = owner.post(
        "/files/from-mail",
        {"box": box, "blob_id": got["blob_id"], "name": "menu.txt", "type": "text/plain", "folder": top},
    )
    assert r.status_code == 201, r.text
    saved = r.json()
    assert owner.client.get(f"/api/v1/files/download/{saved['id']}").content == b"Chai 5"
    # Again: it's already there, so it asks; keep both makes "menu (2).txt".
    again = {"box": box, "blob_id": got["blob_id"], "name": "menu.txt", "folder": top}
    assert owner.post("/files/from-mail", again).status_code == 409
    assert owner.post("/files/from-mail", {**again, "on_clash": "keep"}).json()["name"] == "menu (2).txt"
    # And back again, as an attachment.
    r = owner.post(f"/mail/{box}/attachments/from-files", {"ids": [saved["id"]]})
    assert r.status_code == 200, r.text
    att = r.json()["data"][0]
    assert att["name"] == "menu.txt" and att["size"] == 6 and att["blob_id"]
    assert owner.post(f"/mail/{box}/attachments/from-files", {"ids": ["zz.nope"]}).status_code == 404


def test_webdav_with_an_app_password(owner: Browser, domain: str) -> None:
    phone = owner.post("/me/devices", {"label": "My Mac", "kind": "other"})
    assert phone.status_code == 201, phone.text
    made = phone.json()
    address = owner.get("/mail").json()["data"][0]["address"]
    auth = "Basic " + base64.b64encode(f"{address}:{made['password']}".encode()).decode()
    top = owner.get("/files/spaces").json()["data"][0]["id"] + "."
    assert _up(owner, top, "hello.txt", b"from the web").status_code == 201
    r = owner.client.request(
        "PROPFIND", f"/dav/file/{address}/", headers={"Authorization": auth, "Depth": "1"}
    )
    assert r.status_code == 207, r.text
    assert "hello.txt" in r.text
    r = owner.client.get(f"/dav/file/{address}/hello.txt", headers={"Authorization": auth})
    assert r.status_code == 200 and r.content == b"from the web"
    r = owner.client.put(
        f"/dav/file/{address}/from-finder.txt", content=b"dragged in", headers={"Authorization": auth}
    )
    assert r.status_code in (201, 204), r.text
    names = [n["name"] for n in owner.get(f"/files/list/{top}").json()["data"]]
    assert "from-finder.txt" in names
    assert (
        owner.client.request("PROPFIND", f"/dav/file/{address}/", headers={"Depth": "1"}).status_code == 401
    )
    assert owner.client.get("/.well-known/caldav", follow_redirects=False).headers["location"] == "/dav/cal/"
