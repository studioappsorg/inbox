"""Files with the rest: sharing folders, Save to Files, Attach from Files, WebDAV for desktops."""

from __future__ import annotations

import base64

import pytest

from .conftest import OWNER, Browser, my_box, sign_in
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
    assert kate.put(f"/files/nodes/{listed[0]['id']}/sharing", {"people": {}}).status_code == 403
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


def test_the_owner_sets_the_biggest_file(owner: Browser, domain: str) -> None:
    from studioapps.inbox.stalwart.client import ADMIN_USING

    shown = owner.get("/settings/files").json()
    assert shown["max_file_mb"] == 50 and shown["can_change"] is True
    # The mail server's own limits are one: uploads, the file store (25 MiB to start) and WebDAV.
    jmap = owner.client.app.state.mail.admin()
    store = jmap.one("x:FileStorage/get", {"ids": ["singleton"]}, ADMIN_USING)["list"][0]
    assert store["maxSize"] == 50_000_000
    top = owner.get("/files/spaces").json()["data"][0]["id"] + "."

    # 30 MB went over the file store's old 25 MiB; it streams through now.
    big = bytes(range(256)) * (30_000_000 // 256)
    up = owner.client.post(
        "/api/v1/files/upload", data={"folder": top},
        files={"file": ("video.bin", big, "application/octet-stream")}, headers={"X-CSRF-Token": owner.csrf},
    )  # fmt: skip
    assert up.status_code == 201, up.text
    down = owner.client.get(f"/api/v1/files/download/{up.json()['id']}")
    assert down.status_code == 200 and down.content == big and down.headers["content-length"] == str(len(big))

    # Down to 2 MB: 3 MB is refused, with the limit said plainly; 1.5 MB is fine.
    assert owner.put("/settings/files", {"max_file_mb": 0}).status_code == 422
    changed = owner.put("/settings/files", {"max_file_mb": 2})
    assert changed.status_code == 200 and changed.json()["max_file_mb"] == 2
    assert owner.get("/files/spaces").json()["max_upload"] == 2_000_000
    dav = jmap.one("x:WebDav/get", {"ids": ["singleton"]}, ADMIN_USING)["list"][0]
    assert dav["maxRequestSize"] == 3_000_000

    def up_sized(n: int, name: str):
        return owner.client.post(
            "/api/v1/files/upload", data={"folder": top},
            files={"file": (name, b"x" * n, "application/octet-stream")}, headers={"X-CSRF-Token": owner.csrf},
        )  # fmt: skip

    too_big = up_sized(3_000_000, "three.bin")
    assert too_big.status_code == 413 and "2 MB" in too_big.text
    assert up_sized(1_500_000, "small.bin").status_code == 201
    # Only the owner.
    add_person(owner, "Sam Smith")
    sam = sign_in(owner.client, f"sam@{domain}", PW)
    assert sam.put("/settings/files", {"max_file_mb": 900}).status_code == 403
    owner = sign_in(owner.client, OWNER["email"], OWNER["password"])
    assert owner.put("/settings/files", {"max_file_mb": 50}).json()["max_file_mb"] == 50
