"""Files: each person's own, their teams' (each shared mailbox has a files space of its own), and
folders others share with them, all kept by the mail server (JMAP for File Storage) and read and
changed for them by Inbox (design: docs/Calendar-and-Files-Design.md §5).

A **space** is one of the mail server's accounts the person's login may open; a node's id is
`<space>.<id>`, and a space's top level is `<space>.` (no id). Files share the mailbox's storage
allowance with its mail.

The mail server keeps the whole tree; a small business's is small enough that Inbox reads the
nodes it needs (a folder's children, or all of a space's folders for the tree) as it goes.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
from collections.abc import Iterator
from typing import Any, BinaryIO, Literal

from .mail import Box
from .stalwart.client import CORE, QUOTA, JmapError, set_result

FILENODE = "urn:ietf:params:jmap:filenode"
PRINCIPALS = "urn:ietf:params:jmap:principals"
BLOB = "urn:ietf:params:jmap:blob"
USING = (CORE, FILENODE, BLOB)
FORBIDDEN = re.compile(r'[/<>:"\\|?*\x00-\x1f]')
RESERVED = {
    ".",
    "..",
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(10)),
    *(f"LPT{i}" for i in range(10)),
}
PROPERTIES = [
    "id",
    "parentId",
    "@type",
    "name",
    "size",
    "mediaType",
    "modified",
    "blobId",
    "myRights",
    "shareWith",
]
MAX_ZIP_BYTES = 1_000_000_000


class FilesProblem(Exception):
    """Something that can't be done, in words."""


class Clash(Exception):
    """A file or folder of that name is already there."""

    def __init__(self, name: str, existing: str) -> None:
        super().__init__(name)
        self.name = name
        self.existing = existing


def split(public_id: str) -> tuple[str, str | None]:
    """`<space>.<id>` → (space, id); `<space>.` or `<space>` → (space, None) for its top level."""
    space, _, item = public_id.partition(".")
    if not space:
        raise FilesProblem("That isn't there any more")
    return space, item or None


def join(space: str, item: str | None) -> str:
    return f"{space}.{item or ''}"


def clean_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise FilesProblem("A name is needed")
    if len(name) > 255:
        raise FilesProblem("That name is too long (255 characters at most)")
    if FORBIDDEN.search(name):
        raise FilesProblem("A name can't have any of / \\ : * ? \" < > |")
    if name.upper() in RESERVED or name.split(".")[0].upper() in RESERVED - {".", ".."}:
        raise FilesProblem(f"{name} is a name computers keep for themselves")
    return name


# ---------------------------------------------------------------------------- spaces


def spaces(b: Box, names: dict[str, str], teams: frozenset[str]) -> list[dict[str, Any]]:
    """The person's own files first, then their teams', then what others share with them."""
    out = []
    for account, info in b.jmap.accounts().items():
        if FILENODE not in (info.get("accountCapabilities") or {}):
            continue
        address = str(info.get("name") or "").lower()
        own = account == b.account
        kind = "mine" if own else "team" if address in teams else "shared"
        out.append(
            {
                "id": account,
                "name": "My files" if own else names.get(address, address),
                "kind": kind,
                "can_write": own or kind == "team" or not info.get("isReadOnly", False),
            }
        )
    order = {"mine": 0, "team": 1, "shared": 2}
    return sorted(out, key=lambda s: (order[s["kind"]], s["name"].lower()))


def storage(b: Box) -> dict[str, int] | None:
    """How much of the mailbox's allowance mail and files take together."""
    got = b.jmap.one("Quota/get", {"accountId": b.account}, (CORE, QUOTA, FILENODE))
    for q in got.get("list") or []:
        if q.get("scope") == "account" and q.get("resourceType") == "octets":
            return {"used": int(q.get("used") or 0), "limit": int(q.get("hardLimit") or 0)}
    return None


def max_upload(b: Box) -> int:
    """The biggest file the mail server takes: the owner sets it (Settings > Files)."""
    core = b.jmap.session().get("capabilities", {}).get(CORE, {})
    return int(core.get("maxSizeUpload") or 50_000_000)


def size_text_any(n: int) -> str:
    """A size as people read it: 820 KB, 3.4 MB."""
    for unit, step in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if n >= step:
            value = n / step
            return f"{value:.1f} {unit}".replace(".0 ", " ") if value < 10 else f"{round(value)} {unit}"
    return f"{n} bytes"


def size_text(n: int) -> str:
    return f"{n / 1_000_000_000:g} GB" if n >= 1_000_000_000 else f"{n // 1_000_000} MB"


# ---------------------------------------------------------------------------- reading


def _all(
    b: Box, space: str, filter_: dict[str, Any] | None = None, properties: list[str] | None = None
) -> list[dict[str, Any]]:
    """Every node in a space (or those matching `filter_`), a few hundred at a time."""
    ids: list[str] = []
    position = 0
    while True:
        args: dict[str, Any] = {"accountId": space, "position": position, "limit": 1000}
        if filter_:
            args["filter"] = filter_
        got = b.jmap.one("FileNode/query", args, USING)
        page = got.get("ids") or []
        ids.extend(page)
        if len(page) < 1000:
            break
        position += len(page)
    out: list[dict[str, Any]] = []
    for i in range(0, len(ids), 500):
        out.extend(
            b.jmap.one(
                "FileNode/get",
                {"accountId": space, "ids": ids[i : i + 500], "properties": properties or PROPERTIES},
                USING,
            )["list"]
        )
    return out


def _node(b: Box, space: str, item: str, properties: list[str] | None = None) -> dict[str, Any]:
    found = b.jmap.one(
        "FileNode/get", {"accountId": space, "ids": [item], "properties": properties or PROPERTIES}, USING
    )["list"]
    if not found:
        raise FilesProblem("That isn't there any more")
    return dict(found[0])


def public(space: str, n: dict[str, Any]) -> dict[str, Any]:
    rights = n.get("myRights") or {}
    folder = n.get("@type") == "Directory"
    return {
        "id": join(space, n["id"]),
        "parent": join(space, n.get("parentId")),
        "name": n.get("name") or "",
        "folder": folder,
        "size": None if folder else int(n.get("size") or 0),
        "type": None if folder else (n.get("mediaType") or "application/octet-stream"),
        "modified": n.get("modified"),
        "can_change": bool(rights.get("mayRename", True)) and bool(rights.get("mayDelete", True)),
        "shared": bool(n.get("shareWith")),
    }


def tree(b: Box, space: str) -> list[dict[str, Any]]:
    """Every folder in a space, for the tree on the left."""
    found = _all(b, space, properties=["id", "parentId", "@type", "name"])
    folders = [n for n in found if n.get("@type") == "Directory"]
    return sorted(
        (
            {
                "id": join(space, n["id"]),
                "parent": join(space, n.get("parentId")),
                "name": n.get("name") or "",
            }
            for n in folders
        ),
        key=lambda f: f["name"].lower(),
    )


def path_of(b: Box, space: str, item: str | None) -> list[dict[str, str]]:
    """The folders from the top of the space down to this one."""
    out: list[dict[str, str]] = []
    seen = set()
    while item and item not in seen:
        seen.add(item)
        n = _node(b, space, item, ["id", "parentId", "name", "@type"])
        if n.get("@type") != "Directory":
            raise FilesProblem("That's a file, not a folder")
        out.append({"id": join(space, n["id"]), "name": n.get("name") or ""})
        item = n.get("parentId")
    return list(reversed(out))


def _order(n: dict[str, Any], sort: str) -> tuple[Any, ...]:
    folder = n.get("@type") == "Directory"
    name = str(n.get("name") or "").lower()
    if sort == "size":
        return (not folder, -(n.get("size") or 0), name)
    if sort == "modified":
        return (not folder, "" if not n.get("modified") else "~" + str(n.get("modified")), name)
    return (not folder, name)


def listing(
    b: Box, folder_id: str, position: int, limit: int, sort: Literal["name", "size", "modified"] = "name"
) -> dict[str, Any]:
    """A folder's folders, then its files, a page at a time."""
    space, item = split(folder_id)
    path = path_of(b, space, item)
    if item:
        children = _all(b, space, {"parentId": item})
    else:
        # The top: in someone else's space, what's shared with this person, wherever it sits there.
        everything = _all(b, space)
        seen = {n["id"] for n in everything}
        children = [n for n in everything if not n.get("parentId") or n["parentId"] not in seen]
    children.sort(key=lambda n: _order(n, sort))
    if sort == "modified":
        folders = [n for n in children if n.get("@type") == "Directory"]
        files = sorted(
            (n for n in children if n.get("@type") != "Directory"),
            key=lambda n: str(n.get("modified") or ""),
            reverse=True,
        )
        children = folders + files
    return {
        "path": path,
        "data": [public(space, n) for n in children[position : position + limit]],
        "total": len(children),
        "position": position,
    }


def search(b: Box, space: str, words: str, limit: int = 200) -> list[dict[str, Any]]:
    """Files and folders whose name has all these words, and files with the words inside them
    (PDF, Office, text: the mail server reads them as they arrive), anywhere in the space, with
    where they are."""
    wanted = [w for w in words.lower().split() if w]
    nodes = _all(b, space)
    by_id = {n["id"]: n for n in nodes}
    inside = _inside(b, space, words) if wanted else set()
    out = []
    for n in nodes:
        name = str(n.get("name") or "").lower()
        if wanted and (all(w in name for w in wanted) or n["id"] in inside):
            where, parent, hops = [], n.get("parentId"), 0
            while parent and parent in by_id and hops < 50:
                where.append(by_id[parent].get("name") or "")
                parent, hops = by_id[parent].get("parentId"), hops + 1
            item = public(space, n)
            item["where"] = " / ".join(reversed(where))
            out.append(item)
    out.sort(key=lambda n: (not n["folder"], n["name"].lower()))
    return out[:limit]


def _inside(b: Box, space: str, words: str) -> set[str]:
    """Ids of the files with these words in them; none if the server doesn't search inside files."""
    try:
        got = b.jmap.one(
            "FileNode/query", {"accountId": space, "filter": {"body": words}, "limit": 1000}, USING
        )
    except JmapError:
        return set()
    return {str(i) for i in got.get("ids") or []}


# ---------------------------------------------------------------------------- changing


def _children_named(b: Box, space: str, parent: str | None) -> dict[str, str]:
    nodes = (
        _all(b, space, {"parentId": parent}, ["id", "name", "parentId"])
        if parent
        else [n for n in _all(b, space, properties=["id", "name", "parentId"]) if not n.get("parentId")]
    )
    return {str(n.get("name") or "").lower(): n["id"] for n in nodes}


def _set(b: Box, space: str, args: dict[str, Any], key: str, action: str = "created") -> dict[str, Any]:
    answer = b.jmap.one("FileNode/set", {"accountId": space, **args}, USING)
    failed = (answer.get("not" + action[0].upper() + action[1:]) or {}).get(key)
    if failed and failed.get("type") == "alreadyExists":
        raise Clash(key, join(space, failed.get("existingId")))
    if failed and failed.get("type") == "overQuota":
        raise FilesProblem(
            "There's no room left: the mailbox's storage is full. Delete something, or ask an owner for more."
        )
    try:
        return set_result(answer, key, action=action)
    except JmapError as exc:
        raise FilesProblem(exc.description or f"The mail server refused that ({exc.kind})") from None


def create_folder(b: Box, parent_id: str, name: str) -> str:
    space, parent = split(parent_id)
    folder = {"@type": "Directory", "name": clean_name(name), "parentId": parent}
    made = _set(b, space, {"create": {"d": folder}}, "d")
    return join(space, made["id"])


def ensure_folders(b: Box, parent_id: str, parts: list[str]) -> str:
    """Folders inside `parent_id`, one inside the next (an uploaded folder's own folders), made
    where they aren't there yet."""
    space, parent = split(parent_id)
    for part in parts:
        name = clean_name(part)
        existing = _children_named(b, space, parent).get(name.lower())
        if existing:
            parent = existing
            continue
        folder = {"@type": "Directory", "name": name, "parentId": parent}
        parent = _set(b, space, {"create": {"d": folder}}, "d")["id"]
    return join(space, parent)


def _free_name(taken: set[str], name: str) -> str:
    stem, ext = posixpath.splitext(name)
    n = 2
    while f"{stem} ({n}){ext}".lower() in taken:
        n += 1
    return f"{stem} ({n}){ext}"


def upload(
    b: Box,
    folder_id: str,
    name: str,
    data: bytes | BinaryIO,
    content_type: str,
    on_clash: Literal["ask", "replace", "keep"] = "ask",
    size: int | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """A file into a folder: its bytes, or an open file of `size` bytes, streamed (big files
    aren't held in memory). A name already there: `ask` (Clash), `replace` its contents, or
    `keep` both (this one gets a number)."""
    space, parent = split(folder_id)
    name = clean_name(name)
    limit = limit or max_upload(b)
    length = len(data) if isinstance(data, bytes) else int(size or 0)
    if length > limit:
        raise FilesProblem(f"{name} is bigger than {size_text(limit)}, the most one file can be")
    try:
        blob = b.jmap.upload(space, data, content_type or "application/octet-stream", length)["blobId"]
    except JmapError as exc:
        raise FilesProblem(exc.description or "The mail server didn't take that file") from None
    node = {
        "@type": "File",
        "name": name,
        "parentId": parent,
        "blobId": blob,
        "mediaType": content_type or "application/octet-stream",
    }
    try:
        made = _set(b, space, {"create": {"f": node}}, "f")
        return public(space, {**node, "id": made["id"], "@type": "File", "size": length})
    except Clash as clash:
        if on_clash == "ask":
            raise
        existing = split(clash.existing)[1]
        if on_clash == "replace":
            if _node(b, space, str(existing), ["@type"]).get("@type") == "Directory":
                raise FilesProblem(f"There's a folder called {name} there already") from None
            _set(
                b,
                space,
                {"update": {existing: {"blobId": blob, "mediaType": node["mediaType"]}}},
                str(existing),
                "updated",
            )
            return public(space, {**node, "id": existing, "@type": "File", "size": length})
        node["name"] = _free_name(set(_children_named(b, space, parent)), name)
        made = _set(b, space, {"create": {"f": node}}, "f")
        return public(space, {**node, "id": made["id"], "@type": "File", "size": length})


def rename(b: Box, node_id: str, name: str) -> None:
    space, item = split(node_id)
    if not item:
        raise FilesProblem("The top of a space can't be renamed")
    try:
        _set(b, space, {"update": {item: {"name": clean_name(name)}}}, item, "updated")
    except Clash:
        raise FilesProblem(f"There's already something called {name} there") from None


def move(b: Box, node_ids: list[str], to_folder: str) -> int:
    """Into another folder in the same space (moving between spaces is download and upload)."""
    space, target = split(to_folder)
    if target:
        inside = {n["id"] for n in [_node(b, space, target, ["id"])]}
        # Not into itself or anything inside it.
        walk: str | None = target
        hops = 0
        while walk and hops < 100:
            inside.add(walk)
            walk = _node(b, space, walk, ["parentId"]).get("parentId")
            hops += 1
    else:
        inside = set()
    moved = 0
    for node_id in node_ids:
        node_space, item = split(node_id)
        if node_space != space:
            raise FilesProblem("Files can only be moved within the same space")
        if not item or item in inside:
            raise FilesProblem("A folder can't go inside itself")
        try:
            _set(b, space, {"update": {item: {"parentId": target}}}, item, "updated")
        except Clash as clash:
            raise FilesProblem(f"There's already something called {clash.name} in that folder") from None
        moved += 1
    return moved


def delete(b: Box, node_ids: list[str]) -> int:
    """Files, and folders with everything in them. For good: there's no bin."""
    by_space: dict[str, list[str]] = {}
    for node_id in node_ids:
        space, item = split(node_id)
        if item:
            by_space.setdefault(space, []).append(item)
    gone = 0
    for space, items in by_space.items():
        answer = b.jmap.one(
            "FileNode/set", {"accountId": space, "destroy": items, "onDestroyRemoveChildren": True}, USING
        )
        gone += len([i for i in answer.get("destroyed") or [] if i in items])
    return gone


# ---------------------------------------------------------------------------- downloading


def download(b: Box, node_id: str) -> tuple[str, str, bytes]:
    space, item = split(node_id)
    if not item:
        raise FilesProblem("That's a whole space: download it as a zip")
    n = _node(b, space, item)
    if n.get("@type") == "Directory" or not n.get("blobId"):
        raise FilesProblem("That's a folder: download it as a zip")
    name = str(n.get("name") or "file")
    return (
        name,
        str(n.get("mediaType") or "application/octet-stream"),
        b.jmap.download(space, str(n["blobId"]), name),
    )


def open_file(b: Box, node_id: str) -> tuple[str, str, int, Any]:
    """A file's name, type, size, and its contents to read a piece at a time (close it after)."""
    space, item = split(node_id)
    if not item:
        raise FilesProblem("That's a whole space: download it as a zip")
    n = _node(b, space, item)
    if n.get("@type") == "Directory" or not n.get("blobId"):
        raise FilesProblem("That's a folder: download it as a zip")
    name = str(n.get("name") or "file")
    stream = b.jmap.open_download(space, str(n["blobId"]), name)
    return name, str(n.get("mediaType") or "application/octet-stream"), int(n.get("size") or 0), stream


def _walk(
    nodes: dict[str, dict[str, Any]], children: dict[str | None, list[str]], item: str, prefix: str
) -> Iterator[tuple[str, dict[str, Any]]]:
    n = nodes[item]
    path = f"{prefix}{n.get('name') or 'file'}"
    if n.get("@type") == "Directory":
        yield path + "/", n
        for child in children.get(item, []):
            yield from _walk(nodes, children, child, path + "/")
    else:
        yield path, n


def zip_of(b: Box, node_ids: list[str]) -> bytes:
    """Files and folders (with what's in them) in one zip."""
    if not node_ids:
        raise FilesProblem("Choose something to download")
    space = split(node_ids[0])[0]
    all_nodes = {n["id"]: n for n in _all(b, space)}
    children: dict[str | None, list[str]] = {}
    for n in all_nodes.values():
        children.setdefault(n.get("parentId"), []).append(n["id"])
    out = io.BytesIO()
    total = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for node_id in node_ids:
            node_space, item = split(node_id)
            if node_space != space:
                raise FilesProblem("Download from one space at a time")
            roots = [item] if item else children.get(None, [])
            for root in roots:
                if root not in all_nodes:
                    continue
                for path, n in _walk(all_nodes, children, root, ""):
                    if path.endswith("/"):
                        z.writestr(path, b"")
                        continue
                    total += int(n.get("size") or 0)
                    if total > MAX_ZIP_BYTES:
                        raise FilesProblem("That's more than 1 GB: download fewer at a time")
                    z.writestr(path, b.jmap.download(space, str(n["blobId"]), str(n.get("name") or "file")))
    return out.getvalue()


# ---------------------------------------------------------------------------- sharing

READ = {"mayRead": True}
WRITE = {
    "mayRead": True,
    "mayAddChildren": True,
    "mayRename": True,
    "mayDelete": True,
    "mayModifyContent": True,
}


def sharing(b: Box, node_id: str) -> dict[str, str]:
    """Address → "see" or "change", for the people a file or folder is shared with."""
    space, item = split(node_id)
    if not item:
        raise FilesProblem("Share a file or folder in it, not the whole space")
    got = b.jmap.call(
        [
            ("FileNode/get", {"accountId": space, "ids": [item], "properties": ["shareWith"]}, "n"),
            ("Principal/get", {"accountId": space}, "p"),
        ],
        (*USING, PRINCIPALS),
    )
    shared = ((got[0][1].get("list") or [{}])[0] or {}).get("shareWith") or {}
    emails = {p["id"]: str(p.get("email") or "").lower() for p in got[1][1].get("list") or []}
    return {
        emails[p]: "change"
        if (rights or {}).get("mayModifyContent") or (rights or {}).get("mayAddChildren")
        else "see"
        for p, rights in shared.items()
        if p in emails
    }


def share(b: Box, node_id: str, people: dict[str, Literal["see", "change"]]) -> None:
    """Who else may see the file or folder (and everything in a folder), or change it too. Anyone
    left out no longer sees it. Only its owner shares it."""
    space, item = split(node_id)
    if not item:
        raise FilesProblem("Share a file or folder in it, not the whole space")
    if space != b.account:
        raise FilesProblem("Only its owner can share it")
    found = b.jmap.one("Principal/get", {"accountId": space}, (*USING, PRINCIPALS))["list"]
    by_address = {str(p.get("email") or "").lower(): p["id"] for p in found}
    share_with: dict[str, Any] = {}
    for address, level in people.items():
        principal = by_address.get(address.lower())
        if principal is None:
            raise FilesProblem(f"{address} doesn't have a mailbox here")
        if principal != space:
            share_with[principal] = WRITE if level == "change" else READ
    _set(b, space, {"update": {item: {"shareWith": share_with}}}, item, "updated")


# ---------------------------------------------------------------------------- with mail


def node(b: Box, node_id: str) -> dict[str, Any]:
    """One file or folder, as the list shows it."""
    space, item = split(node_id)
    if not item:
        raise FilesProblem("That's a whole space, not a file or folder")
    return public(space, _node(b, space, item))


def inside(b: Box, space: str, item: str, root: str) -> bool:
    """Is `item` the folder `root`, or somewhere inside it?"""
    current: str | None = item
    for _ in range(64):
        if current is None:
            return False
        if current == root:
            return True
        current = _node(b, space, current, ["id", "parentId"]).get("parentId")
    return False


def save_from_mail(
    files_box: Box,
    mail_box: Box,
    blob_id: str,
    name: str,
    content_type: str,
    folder_id: str,
    on_clash: Literal["ask", "replace", "keep"] = "ask",
) -> dict[str, Any]:
    """An email's attachment into a folder (a copy: the email keeps it)."""
    data = mail_box.jmap.download(mail_box.account, blob_id, name)
    return upload(files_box, folder_id, name, data, content_type, on_clash)
