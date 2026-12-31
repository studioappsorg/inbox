"""Notifications: noticing new mail and calendar reminders for whoever wants to be told (push.py).

For each person with a device that shows notifications, one connection to the mail server's event
stream, signed in as them, says when mail is delivered to their mailbox or a shared one, or their
calendar changes. Nobody else is watched. When something arrives:

- **Mail**: what's new since last time (`push_seen`), only what's unread in the Inbox folder (never
  Junk, nor what a rule put elsewhere), a few seconds later so several together make one
  notification.
- **Reminders**: worked out from their own and their teams' events, in the device's time zone, a day
  ahead, and again whenever the calendar changes. The mail server also emails each reminder: a device
  told about calendars isn't told about that email too.

Telling someone never touches their mail, and nothing is kept but how far each mailbox was looked at.
Only for Inbox on its own: behind StudioHub it isn't started.
"""

from __future__ import annotations

import json
import logging
import queue
import sqlite3
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from . import calendar, mail, privacy, push, secretbox
from .config import Settings
from .db import connect, now, transaction
from .errors import ProblemError
from .server import MailServer, NotReady
from .stalwart.client import Jmap, JmapError, MailServerDown

log = logging.getLogger("inbox")

What = Literal["mail", "calendar"]

TOGETHER = 5.0
"""Seconds to wait for more mail to arrive with the first."""
AFTER_CHANGE = 2.0
"""Seconds to wait for a calendar to finish changing."""
PLAN_EVERY = 3600.0
AHEAD = timedelta(hours=26)
"""How far ahead reminders are worked out: a little more than a day, planned again every hour."""
LONGEST_REMINDER = timedelta(days=28)
STILL_NEW = timedelta(hours=1)
"""Mail older than this isn't news (Inbox was off, or a mail app filed it)."""
LATE = timedelta(minutes=10)
"""A reminder missed while Inbox restarted is still given, this late."""
REMINDER_SENDER = "calendar-notification"
"""The mail server's address for reminders by email."""

TROUBLE = (JmapError, MailServerDown, NotReady, ProblemError, OSError, ValueError)


@dataclass(frozen=True, slots=True)
class Device:
    id: str
    sub: push.Subscription
    time_zone: str
    mail: bool
    calendar: bool
    private: bool
    shared: frozenset[str]


@dataclass(frozen=True, slots=True)
class Reminder:
    at: datetime
    key: str
    time_zone: str
    title: str
    body: str
    link: str


def devices(settings: Settings, conn: sqlite3.Connection, user_id: str) -> list[Device]:
    """The person's devices, while they're still signed in there and have a mailbox."""
    rows = conn.execute(
        "SELECT d.* FROM push_devices d JOIN sessions s ON s.token_hash = d.session_hash"
        " JOIN users u ON u.id = d.user_id"
        " JOIN mailboxes m ON m.user_id = d.user_id AND m.kind = 'person' AND m.status = 'active'"
        " WHERE d.user_id = ? AND s.expires_at > ? AND u.active = 1",
        (user_id, now()),
    ).fetchall()
    return [
        Device(
            id=r["id"],
            sub=push.Subscription(**json.loads(secretbox.unseal(settings.secrets_dir, r["sealed"]))),
            time_zone=r["time_zone"],
            mail=bool(r["mail"]),
            calendar=bool(r["calendar"]),
            private=bool(r["private"]),
            shared=frozenset(json.loads(r["shared"])),
        )
        for r in rows
    ]


def deliver(settings: Settings, conn: sqlite3.Connection, device: Device, body: bytes) -> bool:
    """Send it to one device; one that no longer wants any is forgotten."""
    try:
        push.send(settings, device.sub, body)
        return True
    except push.Gone:
        with transaction(conn):
            conn.execute("DELETE FROM push_devices WHERE id = ?", (device.id,))
    except push.NotSent as exc:
        log.warning("A notification wasn't sent: %s", exc)
    return False


# ---------------------------------------------------------------------------- mail


def _changed(b: mail.Box, since: str) -> tuple[list[str], str]:
    """(ids of emails new since then, the state now). Too long ago to say: nothing, and now's."""
    found: list[str] = []
    for _ in range(20):
        try:
            answer = b.jmap.one("Email/changes", {"accountId": b.account, "sinceState": since})
        except JmapError as exc:
            if exc.kind in ("cannotCalculateChanges", "invalidArguments"):
                return [], _state(b)
            raise
        found += answer.get("created") or []
        since = str(answer["newState"])
        if not answer.get("hasMoreChanges"):
            return found, since
    return [], _state(b)


def _state(b: mail.Box) -> str:
    return str(b.jmap.one("Email/get", {"accountId": b.account, "ids": []})["state"])


def new_mail(b: mail.Box, ids: list[str], inbox: str) -> list[dict[str, Any]]:
    """Of these, the ones to tell someone about, oldest first."""
    if not ids:
        return []
    got = b.jmap.one(
        "Email/get",
        {
            "accountId": b.account,
            "ids": ids[-100:],
            "properties": ["id", "mailboxIds", "keywords", "from", "subject", "receivedAt"],
        },
    )["list"]
    oldest = datetime.now(UTC) - STILL_NEW
    out = [
        e
        for e in got
        if inbox in (e.get("mailboxIds") or {})
        and not {"$seen", "$draft"} & set(e.get("keywords") or {})
        and datetime.fromisoformat(e["receivedAt"]) > oldest
    ]
    return sorted(out, key=lambda e: str(e["receivedAt"]))


def _sender(e: dict[str, Any]) -> str:
    who = (e.get("from") or [{}])[0]
    return str(who.get("name") or who.get("email") or "Someone").strip()


def _is_reminder(e: dict[str, Any], domain: str) -> bool:
    who = (e.get("from") or [{}])[0]
    return str(who.get("email") or "").lower() == f"{REMINDER_SENDER}@{domain}"


def mail_message(
    settings: Settings, b: mail.Box, emails: list[dict[str, Any]], *, private: bool, unread: int | None
) -> bytes:
    box = f"{settings.public_url}/mail/{b.mailbox_id}"
    link = f"{box}?message={emails[0]['id']}" if len(emails) == 1 else box
    where = f" · {b.address}" if b.shared else ""
    if len(emails) > 1:
        title = f"{len(emails)} new emails{where}"
        names = list(dict.fromkeys(_sender(e) for e in reversed(emails)))
        body = "" if private else ", ".join(names[:3]) + (" and others" if len(names) > 3 else "")
    elif private:
        title, body = f"New email{where}", ""
    else:
        title, body = f"{_sender(emails[0])}{where}", str(emails[0].get("subject") or "(no subject)")
    return push.message(title, body, link, tag=f"mail-{emails[-1]['id']}", badge=unread)


def tell_mail(settings: Settings, server: MailServer, conn: sqlite3.Connection, user_id: str) -> int:
    """Look at the person's mailboxes and tell their devices what's new. Returns how many were sent."""
    mine = [d for d in devices(settings, conn, user_id) if d.mail]
    if not mine:
        return 0
    boxes = mail.boxes(server, conn, user_id)
    unread: int | None = None
    sent = 0
    for b in boxes:
        wanting = [d for d in mine if not b.shared or b.mailbox_id in d.shared]
        key = (user_id, b.mailbox_id)
        if not wanting:
            with transaction(conn):
                conn.execute("DELETE FROM push_seen WHERE user_id = ? AND mailbox_id = ?", key)
            continue
        seen = conn.execute(
            "SELECT state FROM push_seen WHERE user_id = ? AND mailbox_id = ?", key
        ).fetchone()
        ids, state = _changed(b, seen["state"]) if seen else ([], _state(b))
        if seen is None or state != seen["state"]:
            with transaction(conn):
                conn.execute(
                    "INSERT INTO push_seen (user_id, mailbox_id, state) VALUES (?, ?, ?)"
                    " ON CONFLICT (user_id, mailbox_id) DO UPDATE SET state = excluded.state",
                    (*key, state),
                )
        if not ids:
            continue
        folder = next(f for f in mail.folders(b) if f["role"] == "inbox")
        emails = new_mail(b, ids, folder["id"])
        if not b.shared:
            unread = int(folder["unread"])
        elif unread is None:
            unread = int(next(f for f in mail.folders(boxes[0]) if f["role"] == "inbox")["unread"])
        sealed = privacy.encrypting(conn, b.mailbox_id) is not None
        domain = boxes[0].address.rsplit("@", 1)[-1].lower()
        for d in wanting:
            theirs = [e for e in emails if not (d.calendar and _is_reminder(e, domain))]
            if theirs:
                body = mail_message(settings, b, theirs, private=d.private or sealed, unread=unread)
                sent += deliver(settings, conn, d, body)
    return sent


# ---------------------------------------------------------------------------- reminders


def _clock(moment: datetime) -> str:
    return moment.strftime("%I:%M %p").lstrip("0").lower()


def _when(start: datetime, today: date, all_day: bool) -> str:
    days = (start.date() - today).days
    day = "Today" if days == 0 else "Tomorrow" if days == 1 else f"{start:%a} {start.day} {start:%b}"
    return day if all_day else _clock(start) if days == 0 else f"{day}, {_clock(start)}"


def reminders(
    settings: Settings, v: calendar.Viewer, time_zone: str, moment: datetime, late: timedelta
) -> list[Reminder]:
    """The person's reminders from `late` ago until AHEAD, from their own and their teams' calendars
    (not other people's, shared with them), leaving out what's cancelled or they've declined."""
    zone = calendar.zone(time_zone)
    today = moment.astimezone(zone).date()
    ours = {c["id"] for c in calendar.calendars(v) if c["owner"] is None or c["team"]}
    last = (moment + AHEAD + LONGEST_REMINDER).astimezone(zone).date()
    out = []
    for e in calendar.events(v, today - timedelta(days=1), last, time_zone):
        if not e["reminders"] or e["calendar_id"] not in ours:
            continue
        if e["cancelled"] or e["my_status"] == "declined":
            continue
        start = datetime.fromisoformat(e["start"]).replace(tzinfo=zone)
        for minutes in e["reminders"]:
            at = start.astimezone(UTC) - timedelta(minutes=minutes)
            if not moment - late <= at <= moment + AHEAD:
                continue
            said = _when(start, at.astimezone(zone).date(), e["all_day"])
            out.append(
                Reminder(
                    at=at,
                    key=f"{e['uid'] or e['series_id']}|{e['start']}|{minutes}",
                    time_zone=time_zone,
                    title=e["title"],
                    body=f"{said} · {e['location']}" if e["location"] else said,
                    link=f"{settings.public_url}/calendar?view=day&date={start:%Y-%m-%d}",
                )
            )
    return sorted(out, key=lambda r: r.at)


def tell_reminder(settings: Settings, conn: sqlite3.Connection, user_id: str, r: Reminder) -> int:
    sent = 0
    for d in devices(settings, conn, user_id):
        if not d.calendar or d.time_zone != r.time_zone:
            continue
        with transaction(conn):
            first = conn.execute(
                "INSERT OR IGNORE INTO push_reminders (device_id, reminder, given_at) VALUES (?, ?, ?)",
                (d.id, r.key, now()),
            ).rowcount
        if first:
            title = "Calendar reminder" if d.private else r.title
            body = push.message(title, "" if d.private else r.body, r.link, tag=f"event-{r.key}")
            sent += deliver(settings, conn, d, body)
    return sent


# ---------------------------------------------------------------------------- watching


class Listener(threading.Thread):
    """One person's connection to the mail server's event stream."""

    def __init__(self, notifier: Notifier, user_id: str) -> None:
        super().__init__(name=f"notify-{user_id}", daemon=True)
        self.notifier = notifier
        self.user_id = user_id
        self.ended = threading.Event()

    def _login(self) -> Jmap:
        with closing(connect(self.notifier.settings.database_path)) as conn:
            return mail.boxes(self.notifier.server, conn, self.user_id)[0].jmap

    def _listen(self) -> None:
        jmap = self._login()
        request = urllib.request.Request(
            f"{jmap.base_url}/jmap/eventsource/"
            "?types=EmailDelivery,Calendar,CalendarEvent&closeafter=no&ping=30",
            headers={"Authorization": jmap.login.header, "Accept": "text/event-stream"},
        )
        with urllib.request.urlopen(request, timeout=75) as stream:  # our own mail server
            # What came while not listening.
            self.notifier.noticed(self.user_id, "mail", 0)
            self.notifier.noticed(self.user_id, "calendar", 0)
            for line in stream:
                if self.ended.is_set():
                    return
                if not line.startswith(b"data:"):
                    continue
                changed = json.loads(line[5:]).get("changed") or {}
                kinds = {kind for types in changed.values() for kind in types}
                if "EmailDelivery" in kinds:
                    self.notifier.noticed(self.user_id, "mail", TOGETHER)
                if kinds & {"Calendar", "CalendarEvent"}:
                    self.notifier.noticed(self.user_id, "calendar", AFTER_CHANGE)

    def run(self) -> None:
        wait = 1.0
        while not self.ended.is_set():
            started = time.monotonic()
            try:
                self._listen()
            except TROUBLE as exc:
                log.info("Notifications: the mail server isn't answering yet (%s)", exc)
            except Exception:
                log.exception("Notifications stopped listening for a moment")
            wait = 1.0 if time.monotonic() - started > 60 else min(wait * 2, 60)
            self.ended.wait(wait)


class Notifier:
    """Everyone's listeners, and what's due to be told when."""

    def __init__(self, settings: Settings, server: MailServer) -> None:
        self.settings = settings
        self.server = server
        self._listeners: dict[str, Listener] = {}
        self._due: dict[tuple[str, What], float] = {}
        self._plans: dict[str, list[Reminder]] = {}
        self._planned: dict[str, float] = {}
        self._inbox: queue.SimpleQueue[tuple[str, What, float] | None] = queue.SimpleQueue()
        self._busy: set[str] = set()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._pool = ThreadPoolExecutor(4, thread_name_prefix="notify")
        self._thread = threading.Thread(target=self._run, name="notifier", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._inbox.put(None)
        for listener in self._listeners.values():
            listener.ended.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def changed(self, user_id: str) -> None:
        """Someone turned notifications on or off, or changed what they're told."""
        self.noticed(user_id, "mail", 0)
        self.noticed(user_id, "calendar", 0)

    def noticed(self, user_id: str, what: What, wait: float) -> None:
        self._inbox.put((user_id, what, wait))

    # ------------------------------------------------------------------ the loop

    def _people(self) -> set[str]:
        if not self.settings.database_path.exists():
            return set()
        with closing(connect(self.settings.database_path)) as conn:
            return {
                str(r["user_id"])
                for r in conn.execute(
                    "SELECT DISTINCT d.user_id FROM push_devices d"
                    " JOIN sessions s ON s.token_hash = d.session_hash WHERE s.expires_at > ?",
                    (now(),),
                )
            }

    def _reconcile(self) -> None:
        wanted = self._people()
        for user_id in set(self._listeners) - wanted:
            self._listeners.pop(user_id).ended.set()
            self._plans.pop(user_id, None)
            self._planned.pop(user_id, None)
        for user_id in wanted - set(self._listeners):
            listener = self._listeners[user_id] = Listener(self, user_id)
            listener.start()

    def _run(self) -> None:
        looked = 0.0
        while not self._stop.is_set():
            try:
                self._take()
                if time.monotonic() - looked > 30:
                    looked = time.monotonic()
                    self._reconcile()
                self._give()
            except Exception:
                log.exception("Notifications failed for a moment")
                self._stop.wait(5)

    def _take(self) -> None:
        """What's been noticed, waiting a second for something."""
        try:
            item = self._inbox.get(timeout=1)
        except queue.Empty:
            return
        while item is not None:
            user_id, what, wait = item
            if user_id not in self._listeners:
                self._reconcile()
            # The first to arrive sets the time: more arriving can't keep putting it off.
            self._due.setdefault((user_id, what), time.monotonic() + wait)
            try:
                item = self._inbox.get_nowait()
            except queue.Empty:
                return

    def _give(self) -> None:
        moment = time.monotonic()
        for user_id in self._listeners:
            if moment - self._planned.get(user_id, moment) > PLAN_EVERY:
                self._due.setdefault((user_id, "calendar"), moment)
        for key, at in list(self._due.items()):
            user_id, what = key
            if at > moment or user_id not in self._listeners:
                if user_id not in self._listeners:
                    del self._due[key]
                continue
            if self._claim(f"{user_id}-{what}"):
                del self._due[key]
                self._pool.submit(self._work, user_id, what)
        clock = datetime.now(UTC)
        for user_id, plan in list(self._plans.items()):
            while plan and plan[0].at <= clock:
                self._pool.submit(self._remind, user_id, plan.pop(0))

    def _claim(self, name: str) -> bool:
        """One look at a time for each person, so nothing is told twice."""
        with self._lock:
            if name in self._busy:
                return False
            self._busy.add(name)
            return True

    def _work(self, user_id: str, what: What) -> None:
        try:
            with closing(connect(self.settings.database_path)) as conn:
                if what == "mail":
                    tell_mail(self.settings, self.server, conn, user_id)
                else:
                    self._plan(conn, user_id)
        except TROUBLE as exc:
            log.info("Notifications: trying again shortly (%s)", exc)
            self.noticed(user_id, what, 30)
        except Exception:
            log.exception("Notifications failed for someone")
        finally:
            with self._lock:
                self._busy.discard(f"{user_id}-{what}")

    def _plan(self, conn: sqlite3.Connection, user_id: str) -> None:
        zones = {d.time_zone for d in devices(self.settings, conn, user_id) if d.calendar}
        plan: list[Reminder] = []
        if zones:
            v = calendar.viewer_for(self.server, conn, user_id)
            # A new event whose reminder time has already gone by isn't announced; one missed while
            # Inbox was restarting is.
            late = LATE if user_id not in self._planned else timedelta(seconds=30)
            for zone in zones:
                plan += reminders(self.settings, v, zone, datetime.now(UTC), late)
        self._plans[user_id] = sorted(plan, key=lambda r: r.at)
        self._planned[user_id] = time.monotonic()
        with transaction(conn):
            old = (datetime.now(UTC) - timedelta(days=2)).isoformat(timespec="milliseconds")
            conn.execute("DELETE FROM push_reminders WHERE given_at < ?", (old.replace("+00:00", "Z"),))

    def _remind(self, user_id: str, r: Reminder) -> None:
        try:
            with closing(connect(self.settings.database_path)) as conn:
                tell_reminder(self.settings, conn, user_id, r)
        except Exception:
            log.exception("A calendar reminder failed")
