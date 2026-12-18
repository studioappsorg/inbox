"""Background work, a minute at a time: forwarding that has ended, reminders before a mailbox
is deleted, mailboxes getting full, and exports.

Alone, one worker for the install; behind StudioHub, one per account (hub.Workers), each run in
turn with its account current.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import UTC, datetime

from . import export, mailboxes, notices
from .config import Settings
from .db import connect, now, transaction
from .errors import ProblemError
from .repositories import settings as stored
from .server import MailServer

log = logging.getLogger("inbox")

EVERY = 60.0  # seconds between passes
FULL_LEVELS = (95, 80)


class Worker:
    def __init__(self, settings: Settings, server: MailServer) -> None:
        self.settings = settings
        self.server = server
        self._last = 0.0

    def tick(self, force: bool = False) -> int:
        """One pass, at most once a minute (or now, with force). Returns how much it did."""
        if not force and time.monotonic() - self._last < EVERY:
            return 0
        self._last = time.monotonic()
        if not self.settings.database_path.exists():
            return 0
        conn = connect(self.settings.database_path)
        try:
            return (
                self.forwarding(conn)
                + self.fullness(conn)
                + export.run_due(self.server, conn, self.settings.exports_dir)
                + self.encrypting(conn)
            )
        finally:
            conn.close()

    def forwarding(self, conn: sqlite3.Connection, moment: datetime | None = None) -> int:
        done = 0
        delete_now, remind = mailboxes.due(conn, moment)
        for row in remind:
            when = (row["delete_after"] or "")[:10]
            notices.to_owners(
                self.server,
                conn,
                f"{row['local_part']}@ will be deleted on {when}",
                f"The mailbox {row['local_part']}@ belonged to someone who has left. Its new mail is being "
                f"forwarded, and it will be deleted, with all its mail, on {when}.\n\n"
                "To keep a copy, open Inbox > Settings > Mailboxes and press Export. To keep the mailbox "
                "longer, press Keep longer.",
            )
            with transaction(conn):
                conn.execute("UPDATE mailboxes SET reminded_at = ? WHERE id = ?", (now(), row["id"]))
            done += 1
        for row in delete_now:
            try:
                mailboxes.delete(self.server, conn, row["id"])
                done += 1
            except ProblemError as exc:
                log.warning("Couldn't delete %s yet: %s", row["local_part"], exc.detail or exc.title)
        return done

    def fullness(self, conn: sqlite3.Connection) -> int:
        """Warn a person at 80% and 95% full (once each), in their own Inbox."""
        rows = conn.execute("SELECT * FROM mailboxes WHERE status = 'active' AND kind = 'person'").fetchall()
        if not rows:
            return 0
        used = mailboxes.usage(self.server, conn)
        done = 0
        for row in rows:
            percent = mailboxes.fullness(row, used.get(str(row["server_id"]), 0))
            level = next((lvl for lvl in FULL_LEVELS if percent >= lvl), 0)
            if level > row["warned_level"]:
                notices.deliver(
                    self.server,
                    conn,
                    row,
                    f"Your mailbox is {percent}% full",
                    f"Your mailbox is {percent}% full ({row['quota_gb']:g} GB). When it's full, new mail "
                    "can't arrive.\n\nEmpty Deleted and Junk, or delete old mail with big attachments. "
                    "If you need more room, ask an owner.",
                )
                done += 1
            if level != row["warned_level"]:
                with transaction(conn):
                    conn.execute("UPDATE mailboxes SET warned_level = ? WHERE id = ?", (level, row["id"]))
        return done

    def encrypting(self, conn: sqlite3.Connection, budget: int = 200) -> int:
        """Only I can read my mail: encrypt the mail already there for whoever asked (privacy.py),
        a few hundred messages a minute, so the server stays quick."""
        from . import mail, privacy

        done = 0
        rows = conn.execute(
            "SELECT k.mailbox_id, m.user_id FROM mail_keys k JOIN mailboxes m ON m.id = k.mailbox_id"
            " WHERE k.existing = 'running' AND k.encrypting = 1 AND m.status = 'active'"
        ).fetchall()
        for r in rows:
            try:
                b = mail.box(self.server, conn, r["user_id"], r["mailbox_id"])
                for _ in range(budget // 40):
                    done += 1
                    if privacy.existing_step(conn, b):
                        break
            except Exception:
                log.exception("Encrypting the mail already in %s failed; trying again later", r["mailbox_id"])
        return done

    def close(self) -> None:
        pass

    def run(self, stop: threading.Event, idle_seconds: float = 5.0) -> None:
        log.info("Worker started")
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Background work failed")
            stop.wait(idle_seconds)
        log.info("Worker stopped")


def attention(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """What the Owner should know about now (the home banner, and StudioHub's Needs attention)."""
    items: list[dict[str, str]] = []
    mail = stored.get_group(conn, "mail", stored.MailDomain)
    relay = stored.get_group(conn, "relay", stored.Relay)
    if not mail.domain:
        items.append(
            {"key": "domain", "text": "Choose your email domain", "link": "/settings/domain", "level": "high"}
        )
    if not relay.configured:
        items.append(
            {
                "key": "relay",
                "text": "Set up sending, so mail can go out",
                "link": "/settings/sending",
                "level": "high",
            }
        )
    for row in conn.execute(
        "SELECT local_part, delete_after FROM mailboxes WHERE status = 'forwarding' ORDER BY delete_after"
    ).fetchall():
        days = max((datetime.fromisoformat(row["delete_after"]) - datetime.now(UTC)).days, 0)
        plural = "s" if days != 1 else ""
        if days <= 7:
            items.append(
                {
                    "key": f"deleting-{row['local_part']}",
                    "text": f"{row['local_part']}@ will be deleted in {days} day{plural}",
                    "link": "/settings/mailboxes",
                    "level": "normal",
                }
            )
    return items
