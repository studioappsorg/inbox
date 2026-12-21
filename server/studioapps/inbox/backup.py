"""Backups: Inbox's databases and the mail server's data, in one encrypted file (sealed.py):
`inbox-<time>.tar.gz.age`.

Stalwart's store (RocksDB) has no live backup, so the mail server is stopped for the moment its
folder is copied, then started again (design §7): seconds on a small business's server. Mail
that arrives meanwhile is retried by the sending server, so none is lost. The databases are
copied with SQLite's online backup, without stopping anything.

Only the server process can stop and start the mail server, so `inbox backup` (the command)
asks it to, over 127.0.0.1 with a token from the secrets folder.
"""

from __future__ import annotations

import logging
import secrets
import shutil
import sqlite3
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from .config import Settings
from .db import connect
from .sealed import SUFFIX, open_file, seal_file
from .secretbox import read_or_make
from .server import MailServer

log = logging.getLogger("inbox")


def token(settings: Settings) -> str:
    return read_or_make(settings.secrets_dir / "backup.token", secrets.token_urlsafe(32).encode()).decode()


def _databases(settings: Settings) -> list[Path]:
    if settings.hub:
        return sorted(settings.data_dir.glob("*/inbox/inbox.db"))
    return [settings.database_path] if settings.database_path.exists() else []


def make(settings: Settings, server: MailServer, target: Path | None = None) -> tuple[Path, float]:
    """Write the backup and return (its path, seconds the mail server was stopped)."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%d-%H%M%S")
    folder = settings.install_dir / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = target or folder / f"inbox-{stamp}{SUFFIX}"
    with tempfile.TemporaryDirectory(dir=settings.install_dir, prefix=".backup-") as work:
        staging = Path(work)
        for db in _databases(settings):
            copy = staging / "databases" / db.relative_to(settings.data_dir)
            copy.parent.mkdir(parents=True, exist_ok=True)
            source = connect(db)
            destination = sqlite3.connect(copy)
            try:
                source.backup(destination)
            finally:
                destination.close()
                source.close()
        stalwart = settings.stalwart_dir
        stopped = 0.0
        if stalwart.exists():
            started = time.monotonic()
            with server.process.paused():
                shutil.copytree(stalwart / "data", staging / "stalwart" / "data", dirs_exist_ok=True)
                stopped = time.monotonic() - started
            for name in ("config.json", ".store-version"):  # which Stalwart layout the data is in
                if (stalwart / name).exists():
                    shutil.copy2(stalwart / name, staging / "stalwart" / name)
        for folder in _password_folders(settings):
            _passwords_into(folder, staging / "passwords" / folder.relative_to(settings.data_dir))
        secrets_dir = settings.secrets_dir
        if secrets_dir.exists():
            # Without the key, the mailbox credentials in the databases can't be read.
            shutil.copytree(secrets_dir, staging / "secrets", dirs_exist_ok=True)
        plain = Path(work).with_suffix(".tar.gz")
        try:
            with tarfile.open(plain, "w:gz") as archive:
                for item in sorted(staging.iterdir()):
                    archive.add(item, arcname=item.name)
            seal_file(settings, plain, target)
        finally:
            plain.unlink(missing_ok=True)
    log.info("Backup written to %s (mail server stopped %.1fs)", target, stopped)
    return target, stopped


def _password_folders(settings: Settings) -> list[Path]:
    if settings.hub:
        return sorted(p for p in settings.data_dir.glob("*/inbox/passwords") if p.is_dir())
    folder = settings.data_dir / "passwords"
    return [folder] if folder.is_dir() else []


def _passwords_into(source: Path, target: Path) -> None:
    """The vault data kept from when Inbox had Passwords (up to 0.30): still backed up and
    restored as it is, so nobody's saved passwords are lost. Its database is copied with SQLite's
    own backup; every password in it was encrypted on the person's own device."""
    if not source.exists():
        return
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        if item.name.startswith("db.sqlite3") or item.suffix == ".log":
            continue
        if item.is_dir():
            shutil.copytree(item, target / item.name, dirs_exist_ok=True)
        elif item.is_file():
            shutil.copy2(item, target / item.name)
    database = source / "db.sqlite3"
    if database.exists():
        source_db = sqlite3.connect(database)
        copy = sqlite3.connect(target / "db.sqlite3")
        try:
            source_db.backup(copy)
        finally:
            copy.close()
            source_db.close()


def keep_newest(settings: Settings, keep: int) -> int:
    folder = settings.install_dir / "backups"
    found = sorted(
        [*folder.glob("inbox-*.tar.gz"), *folder.glob(f"inbox-*{SUFFIX}")], key=lambda p: p.name, reverse=True
    )
    for old in found[keep:]:
        old.unlink(missing_ok=True)
    return max(0, len(found) - keep)


def restore(settings: Settings, archive: Path, key_file: Path | None = None) -> None:
    """Put a backup back. Run with Inbox stopped (the `inbox` host command does that). An
    encrypted one opens with this install's backup key, or `key_file` (the recovery key) on a new
    server; older, plain .tar.gz backups still restore."""
    plain = open_file(settings, archive, key_file) if archive.name.endswith(".age") else None
    try:
        _restore(settings, plain or archive)
    finally:
        if plain is not None:
            plain.unlink(missing_ok=True)


def _restore(settings: Settings, archive: Path) -> None:
    with tempfile.TemporaryDirectory(dir=settings.install_dir, prefix=".restore-") as work:
        staging = Path(work)
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(staging, filter="data")
        for db in (staging / "databases").rglob("inbox.db") if (staging / "databases").exists() else []:
            place = settings.data_dir / db.relative_to(staging / "databases")
            place.parent.mkdir(parents=True, exist_ok=True)
            for suffix in ("", "-wal", "-shm"):
                Path(str(place) + suffix).unlink(missing_ok=True)
            shutil.copy2(db, place)
        if (staging / "stalwart" / "data").exists():
            shutil.rmtree(settings.stalwart_dir / "data", ignore_errors=True)
            shutil.copytree(staging / "stalwart" / "data", settings.stalwart_dir / "data")
            # A backup from before Inbox 0.15 holds Stalwart 0.16's data, which is moved to the
            # new layout on the next start (stalwart/upgrade.py); a newer one says it's already 1.x.
            marker = settings.stalwart_dir / ".store-version"
            if (staging / "stalwart" / ".store-version").exists():
                shutil.copy2(staging / "stalwart" / ".store-version", marker)
            else:
                marker.unlink(missing_ok=True)
        if (staging / "secrets").exists():
            shutil.copytree(staging / "secrets", settings.secrets_dir, dirs_exist_ok=True)
        if (staging / "passwords").exists():
            for kept in [p for p in (staging / "passwords").rglob("passwords") if p.is_dir()] or [
                staging / "passwords" / "passwords"
            ]:
                place = settings.data_dir / kept.relative_to(staging / "passwords")
                if kept.exists():
                    shutil.rmtree(place, ignore_errors=True)
                    shutil.copytree(kept, place)
