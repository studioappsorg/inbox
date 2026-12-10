"""A whole mailbox as a download: a .zip with one .mbox file per folder (design §5: before a
deleted person's mailbox goes, the Owner can keep a copy). Opens in Thunderbird, Apple Mail and
most mail programs.

Made in the background (it can take a while), by the worker; the Owner downloads it from
Settings > Mailboxes once it's done. Kept 7 days.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import mailboxes
from .db import now, transaction
from .ids import new_id
from .server import MailServer, NotReady
from .stalwart.client import Jmap

log = logging.getLogger("inbox")
KEEP = timedelta(days=7)
_FROM_LINE = re.compile(rb"^(>*From )", re.M)


def request(conn: sqlite3.Connection, mailbox_id: str, person_id: str | None) -> str:
    row = mailboxes.get(conn, mailbox_id)
    export_id = new_id("export")
    with transaction(conn):
        conn.execute(
            "INSERT INTO exports (id, mailbox_id, address, requested_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (export_id, mailbox_id, mailboxes.address_of(conn, row), person_id, now()),
        )
    return export_id


def public(row: sqlite3.Row, base: str) -> dict[str, Any]:
    return {
        "id": row["id"],
        "mailbox_id": row["mailbox_id"],
        "address": row["address"],
        "status": row["status"],
        "size": row["size"],
        "error": row["error"],
        "created_at": row["created_at"],
        "finished_at": row["finished_at"],
        "download": f"{base}/api/v1/exports/{row['id']}/download" if row["status"] == "done" else None,
    }


def _mbox_entry(raw: bytes, sender: str, received: str | None) -> bytes:
    try:
        moment = datetime.fromisoformat((received or "").replace("Z", "+00:00"))
    except ValueError:
        moment = datetime.now(UTC)
    stamp = moment.strftime("%a %b %d %H:%M:%S %Y")
    body = _FROM_LINE.sub(rb">\1", raw.replace(b"\r\n", b"\n"))
    return f"From {sender or 'MAILER-DAEMON'} {stamp}\n".encode() + body.rstrip(b"\n") + b"\n\n"


def _write(jmap: Jmap, account: str, target: Path) -> int:
    folders = jmap.one("Mailbox/get", {"accountId": account, "properties": ["name", "role"]})["list"]
    count = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for folder in folders:
            name = re.sub(r"[^\w .-]", "_", folder["name"]) or folder["id"]
            with archive.open(f"{name}.mbox", "w", force_zip64=True) as out:
                position = 0
                while True:
                    query = {
                        "accountId": account,
                        "filter": {"inMailbox": folder["id"]},
                        "sort": [{"property": "receivedAt"}],
                        "position": position,
                        "limit": 200,
                    }
                    ids = {"resultOf": "q", "name": "Email/query", "path": "/ids"}
                    get = {"accountId": account, "#ids": ids, "properties": ["blobId", "from", "receivedAt"]}
                    answers = jmap.call([("Email/query", query, "q"), ("Email/get", get, "g")])
                    found = answers[1][1]["list"]
                    if not found:
                        break
                    for e in found:
                        raw = jmap.download(account, e["blobId"], "message.eml")
                        sender = ((e.get("from") or [{}])[0] or {}).get("email") or ""
                        out.write(_mbox_entry(raw, sender, e.get("receivedAt")))
                        count += 1
                    position += len(found)
    return count


def run_due(server: MailServer, conn: sqlite3.Connection, folder: Path) -> int:
    """Make any queued exports, and remove old ones. Returns how many were made."""
    made = 0
    cutoff = (datetime.now(UTC) - KEEP).isoformat()
    for old in conn.execute("SELECT * FROM exports WHERE created_at < ?", (cutoff,)).fetchall():
        if old["file"]:
            Path(old["file"]).unlink(missing_ok=True)
        with transaction(conn):
            conn.execute("DELETE FROM exports WHERE id = ?", (old["id"],))
    for job in conn.execute("SELECT * FROM exports WHERE status = 'queued' ORDER BY created_at").fetchall():
        with transaction(conn):
            conn.execute("UPDATE exports SET status = 'running' WHERE id = ?", (job["id"],))
        target = folder / f"{job['id']}.zip"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            row = mailboxes.get(conn, job["mailbox_id"])
            if row["kind"] == "shared":
                raise NotReady("Shared mailboxes are exported by one of their members")
            jmap = mailboxes.login(server, conn, row)
            count = _write(jmap, jmap.account_id, target)
            with transaction(conn):
                conn.execute(
                    "UPDATE exports SET status = 'done', file = ?, size = ?, finished_at = ? WHERE id = ?",
                    (str(target), target.stat().st_size, now(), job["id"]),
                )
            log.info("Exported %s (%s messages)", job["address"], count)
            made += 1
        except Exception as exc:  # recorded for the Owner, never stops the worker
            log.exception("Export of %s failed", job["address"])
            target.unlink(missing_ok=True)
            with transaction(conn):
                conn.execute(
                    "UPDATE exports SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                    (str(exc)[:300], now(), job["id"]),
                )
    return made
