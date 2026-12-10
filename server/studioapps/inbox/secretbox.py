"""The secrets Inbox keeps: mailbox credentials, the mail server's admin password, the relay's
password.

People never see a mailbox password: Inbox signs in to the mail server for them, with a long
random password it made when the mailbox was. Those passwords are kept encrypted in the database
(Fernet: AES with an HMAC), with the key in a file of its own beside the data, never in the
database. A copied database alone opens nothing.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_lock = threading.Lock()
_cache: dict[str, Fernet] = {}


def _private_file(path: Path, content: bytes) -> None:
    """Write `content` readable by this user only, without a moment where it isn't."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        path.parent.chmod(0o700)
    temp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content)
    finally:
        os.close(fd)
    os.replace(temp, path)


def read_or_make(path: Path, make: bytes | None = None) -> bytes:
    """The file's content, made (once, safely between threads) when it doesn't exist."""
    with _lock:
        if not path.exists():
            _private_file(path, make if make is not None else secrets.token_urlsafe(32).encode())
        return path.read_bytes().strip()


def box(secrets_dir: Path) -> Fernet:
    key_file = secrets_dir / "credentials.key"
    cached = _cache.get(str(key_file))
    if cached is None:
        cached = Fernet(read_or_make(key_file, Fernet.generate_key()))
        _cache[str(key_file)] = cached
    return cached


def seal(secrets_dir: Path, value: str) -> str:
    return box(secrets_dir).encrypt(value.encode()).decode()


class Unreadable(ValueError):
    """A sealed value this install's key can't open (the key file was replaced)."""


def unseal(secrets_dir: Path, sealed: str) -> str:
    try:
        return box(secrets_dir).decrypt(sealed.encode()).decode()
    except InvalidToken:
        raise Unreadable("This install's credentials key can't read that value") from None


def new_password() -> str:
    """A mailbox password nobody types: long, random, and safe in any protocol."""
    return "ib_" + secrets.token_urlsafe(30)
