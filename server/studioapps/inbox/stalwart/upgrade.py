"""Moving the mail server's data from Stalwart 0.16 to 1.x.

Stalwart 1.0 keeps its data in a new layout, so a 0.16 store can't simply be opened by 1.x.
Stalwart's own tool, stalwart-migrate (bundled in the image, unmodified), copies a 0.16 store into
a new, empty 1.x one and checks the copy. Inbox runs it once, before the mail server starts:

1. checks there's room for a second copy of the mail;
2. lets the tool read the 0.16 settings and accepts its recommended answer to every question;
3. copies everything (mail, calendars, contacts, files, settings) into `data-v1`, with the
   mail server stopped, and has the tool verify the copy;
4. swaps the folders: the old store is kept, untouched, as `data-0.16`, and the new one becomes
   `data`; `.store-version` says which layout `data` holds.

The old store is never written to, so going back is putting `data-0.16` back as `data` and
running the earlier Inbox (0.14) again. `inbox upgrade-mail-server --remove-old` deletes it
once the new one is known to work. Mailboxes that encrypt their mail get their settings put back
as Inbox wants them on the first start afterwards (see server.py).
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings

log = logging.getLogger("inbox.upgrade")

STORE_VERSION = "1"
MIGRATE_BIN = "/usr/local/bin/stalwart-migrate"


class UpgradeProblem(RuntimeError):
    """The data couldn't be moved; nothing was changed in the old store."""


@dataclass(frozen=True)
class Paths:
    folder: Path

    @property
    def data(self) -> Path:
        return self.folder / "data"

    @property
    def new(self) -> Path:
        return self.folder / "data-v1"

    @property
    def old(self) -> Path:
        return self.folder / "data-0.16"

    @property
    def marker(self) -> Path:
        return self.folder / ".store-version"

    @property
    def state(self) -> Path:
        return self.folder / "upgrade-state"

    @property
    def target_config(self) -> Path:
        return self.folder / "config-v1.json"

    @property
    def reapply(self) -> Path:
        """Left for the first start on 1.x: put encryption settings back as Inbox wants them."""
        return self.folder / ".reapply-encryption"


def paths(settings: Settings) -> Paths:
    return Paths(settings.stalwart_dir)


def migrate_bin() -> str:
    return os.environ.get("INBOX_STALWART_MIGRATE_BIN", "").strip() or MIGRATE_BIN


def _has_store(folder: Path) -> bool:
    return folder.is_dir() and (folder / "CURRENT").exists()  # RocksDB's own file


def needed(settings: Settings) -> bool:
    """True when `data` holds a store from before 1.x: there is one, and no marker says it's 1.x."""
    p = paths(settings)
    if not _has_store(p.data):
        return False
    return not p.marker.exists() or p.marker.read_text().strip() != STORE_VERSION


def mark_new(settings: Settings) -> None:
    """A store made by 1.x (a new install): never to be migrated."""
    p = paths(settings)
    if not p.marker.exists() and not _has_store(p.data):
        p.folder.mkdir(parents=True, exist_ok=True)
        p.marker.write_text(STORE_VERSION + "\n")


def _size(folder: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            with contextlib.suppress(OSError):
                total += (Path(root) / name).stat().st_size
    return total


def room(settings: Settings) -> tuple[int, int]:
    """(bytes the copy needs, bytes free) on the disk the mail is on."""
    p = paths(settings)
    need = int(_size(p.data) * 1.2) + 100_000_000
    if p.new.exists():
        need = max(0, need - _size(p.new))  # an interrupted copy carries on
    return need, shutil.disk_usage(p.folder).free


def _tool(*args: str, timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [migrate_bin(), "--log-format", "text", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        stdin=subprocess.DEVNULL,
    )


def accept_recommended(answers: Path) -> None:
    """`prepare --non-interactive` writes every open question as a commented-out table holding
    the recommended answer; uncommenting it accepts that answer."""
    out: list[str] = []
    accepting = False
    for line in answers.read_text().splitlines():
        if line.startswith("# Not answered yet"):
            accepting = True
            out.append(line)
            continue
        if accepting and line.startswith("# "):
            out.append(line[2:])
            continue
        accepting = False
        out.append(line)
    answers.write_text("\n".join(out) + "\n")


def _tail(result: subprocess.CompletedProcess[str], lines: int = 12) -> str:
    return "\n".join((result.stdout + result.stderr).strip().splitlines()[-lines:])


def run(settings: Settings, *, say=log.info) -> Path:  # type: ignore[no-untyped-def]
    """Move a 0.16 store to 1.x. The mail server must be stopped. Returns the tool's final report."""
    p = paths(settings)
    if not needed(settings):
        raise UpgradeProblem("The mail server's data is already in the new layout")
    if not Path(migrate_bin()).exists() and shutil.which(migrate_bin()) is None:
        raise UpgradeProblem(f"The upgrade tool isn't installed ({migrate_bin()})")
    need, free = room(settings)
    if free < need:
        raise UpgradeProblem(
            f"Not enough disk space to upgrade the mail server: it needs {need // 1_000_000} MB free "
            f"for a second copy of the mail, and there's {free // 1_000_000} MB. Free some space and "
            "start Inbox again."
        )
    source = settings.stalwart_dir / "config.json"
    source.write_text(json.dumps({"@type": "RocksDb", "path": str(p.data)}))
    p.target_config.write_text(json.dumps({"@type": "RocksDb", "path": str(p.new)}))
    p.state.mkdir(parents=True, exist_ok=True)
    common = ("--source", str(source), "--state", str(p.state))

    say("Upgrading the mail server's data to Stalwart 1.x: reading its settings …")
    answers = p.state / "answers.toml"
    if not answers.exists() or "# Not answered yet" in answers.read_text():
        _tool("prepare", "--non-interactive", *common, timeout=600)
        if not answers.exists():
            raise UpgradeProblem("The upgrade tool couldn't read the mail server's settings")
        accept_recommended(answers)
    checked = _tool("prepare", "--non-interactive", *common, timeout=600)
    if checked.returncode != 0:
        raise UpgradeProblem("The upgrade tool has questions it can't answer by itself:\n" + _tail(checked))

    say("Copying the mail, calendars, contacts and files (the mail server is stopped) …")
    started = time.monotonic()
    copied = _tool("run", "--final", "--yes", *common, "--target", str(p.target_config), timeout=24 * 3600)
    if copied.returncode != 0:
        raise UpgradeProblem(
            "Copying the mail server's data didn't finish. The old data is untouched and Inbox "
            "will try again when it next starts.\n" + _tail(copied)
        )
    say(f"Copied and checked in {time.monotonic() - started:.0f}s")

    old = p.old
    if old.exists():  # kept from an earlier upgrade (an old backup was restored since)
        old = old.with_name(f"{old.name}-{time.strftime('%Y%m%d-%H%M%S')}")
    p.data.rename(old)
    p.new.rename(p.data)
    p.marker.write_text(STORE_VERSION + "\n")
    p.reapply.write_text("pending\n")
    source.write_text(json.dumps({"@type": "RocksDb", "path": str(p.data)}))
    p.target_config.unlink(missing_ok=True)
    report = p.state / "final-report.txt"
    say(f"The mail server's data is upgraded. The old copy is kept in {old}; report: {report}")
    return report


def remove_old(settings: Settings) -> bool:
    """Delete the 0.16 copies kept after an upgrade (and the tool's working files)."""
    p = paths(settings)
    found = sorted(p.folder.glob(p.old.name + "*"))
    for old in found:
        shutil.rmtree(old)
    shutil.rmtree(p.state, ignore_errors=True)
    return bool(found)
