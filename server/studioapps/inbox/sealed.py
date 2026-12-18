"""Encrypted backups (design §8.1; Inbox 0.12).

Every backup is one file, `inbox-<time>.tar.gz.age`: the databases, the mail server's data and the
secrets, zipped, then encrypted with age (X25519) to two keys:

- the **install's backup key**, `<data>/backup-keys/backup.key` (outside every backup), so this
  server opens its own backups (`inbox restore` uses it);
- the **recovery key**, which the owner downloads once (Settings > Backups) and keeps somewhere
  safe. Only its public half stays here. It opens any backup on a new server when this one is gone:
  `inbox restore FILE --key recovery-key.txt`, or the age tool (`age -d -i recovery-key.txt FILE`).

Until the owner says they've kept it, the recovery key's secret half waits in
`backup-keys/recovery.pending`, so it can still be downloaded; then it's deleted.

A backup copied anywhere (another disk, a USB stick, cloud storage) shows nothing without a key.
"""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import pyrage  # type: ignore[import-untyped]
from pyrage import x25519

from .config import Settings

SUFFIX = ".tar.gz.age"


class SealedError(Exception):
    """Couldn't open a backup: the wrong key, or not one of ours."""


def keys_dir(settings: Settings) -> Path:
    return settings.install_dir / "backup-keys"


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)


def _new_recovery(settings: Settings) -> None:
    identity = x25519.Identity.generate()
    made = datetime.now(UTC).strftime("%Y-%m-%d")
    _write_private(
        keys_dir(settings) / "recovery.pending",
        f"# Inbox recovery key, made {made} for {settings.base_url}\n"
        f"# Opens every backup of this Inbox. Keep it somewhere safe, away from the server: anyone\n"
        f"# with it and a backup can read all the mail.\n"
        f"# public key: {identity.to_public()}\n{identity}\n",
    )
    _write_private(keys_dir(settings) / "recovery.pub", f"{identity.to_public()}\n")


def ensure(settings: Settings) -> None:
    folder = keys_dir(settings)
    if not (folder / "backup.key").exists():
        _write_private(folder / "backup.key", f"{x25519.Identity.generate()}\n")
    if not (folder / "recovery.pub").exists():
        _new_recovery(settings)


def _identity(path: Path) -> x25519.Identity:
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("AGE-SECRET-KEY-"):
            try:
                return x25519.Identity.from_str(line)
            except pyrage.IdentityError as exc:
                raise SealedError(f"{path.name} isn't a key") from exc
    raise SealedError(f"{path.name} has no key in it")


def recipients(settings: Settings) -> list[x25519.Recipient]:
    ensure(settings)
    folder = keys_dir(settings)
    public = (folder / "recovery.pub").read_text(encoding="utf-8").strip()
    return [_identity(folder / "backup.key").to_public(), x25519.Recipient.from_str(public)]


def recovery(settings: Settings) -> dict[str, object]:
    ensure(settings)
    folder = keys_dir(settings)
    return {
        "waiting": (folder / "recovery.pending").exists(),
        "public": (folder / "recovery.pub").read_text(encoding="utf-8").strip(),
    }


def recovery_text(settings: Settings) -> str | None:
    ensure(settings)
    pending = keys_dir(settings) / "recovery.pending"
    return pending.read_text(encoding="utf-8") if pending.exists() else None


def recovery_kept(settings: Settings) -> None:
    (keys_dir(settings) / "recovery.pending").unlink(missing_ok=True)


def recovery_replace(settings: Settings) -> None:
    ensure(settings)
    _new_recovery(settings)


def seal_file(settings: Settings, plain: Path, target: Path) -> None:
    pyrage.encrypt_file(str(plain), str(target), recipients(settings))
    target.chmod(0o600)


def open_file(settings: Settings, sealed: Path, key_file: Path | None = None) -> Path:
    """Decrypt a backup to a plain .tar.gz beside it (the caller deletes it), with the install's
    backup key, or a recovery key file."""
    identity = _identity(key_file or keys_dir(settings) / "backup.key")
    with tempfile.NamedTemporaryFile(dir=sealed.parent, suffix=".tar.gz", delete=False) as out:
        plain = Path(out.name)
    try:
        pyrage.decrypt_file(str(sealed), str(plain), [identity])
    except pyrage.DecryptError as exc:
        plain.unlink(missing_ok=True)
        raise SealedError("That key doesn't open this backup") from exc
    return plain
