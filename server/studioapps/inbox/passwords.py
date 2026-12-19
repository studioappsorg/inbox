"""Passwords: Vaultwarden, unmodified, beside the mail server (docs/Notes-and-Passwords-Design.md §2).

Vaultwarden (AGPL-3.0, github.com/dani-garcia/vaultwarden) is a server the official Bitwarden
apps and browser extensions talk to. Every password is encrypted on the person's own device with
a key made from their master password, which never leaves it: the server, and so Inbox, only ever
holds encrypted data. Inbox runs one Vaultwarden per business (per account behind StudioHub),
started the first time it's needed once the owner has turned Passwords on, and reaches it at
`<Inbox's address>/passwords` (passwords_proxy.py).

Locked down:

- only people with a mailbox here can make a vault: sign-up is limited to the business's email
  domain and needs the address confirmed by email, and that email can only be read in Inbox
  (Vaultwarden's mail goes to Inbox, which puts it straight into the person's mailbox, and
  sends nothing elsewhere: passwords_mail.py);
- no admin panel (no ADMIN_TOKEN); no invitations to outside addresses; no changing the
  account's email address; no password hints;
- website icons are never fetched by the server (closing the server-side request bugs reported
  in 2026), and sign-ins are rate limited by the visitor's real address.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings

log = logging.getLogger("inbox.passwords")

FIRST_PORT = 8095
"""Vaultwarden's port inside the container, on 127.0.0.1 only; behind StudioHub each account's
gets the next free one (and its mail bridge the one after)."""


def vault_dir(settings: Settings) -> Path:
    return settings.folder / "passwords"


@dataclass
class Ports:
    web: int
    mail: int


def _ports(settings: Settings) -> Ports:
    """This account's two ports, kept so they stay the same from start to start."""
    if not settings.hub:
        return Ports(FIRST_PORT, FIRST_PORT + 1)
    book = settings.data_dir / "passwords-ports.json"
    try:
        known: dict[str, int] = json.loads(book.read_text()) if book.exists() else {}
    except (OSError, ValueError):
        known = {}
    name = settings.account_name or ""
    if name not in known:
        known[name] = FIRST_PORT + 2 * len(known)
        book.write_text(json.dumps(known))
    return Ports(known[name], known[name] + 1)


def environment(settings: Settings, ports: Ports, domain: str, business: str) -> dict[str, str]:
    """Vaultwarden's settings: everything above, by its own environment variables."""
    folder = vault_dir(settings)
    return {
        "DATA_FOLDER": str(folder),
        "DATABASE_URL": f"sqlite://{folder / 'db.sqlite3'}",
        "WEB_VAULT_FOLDER": settings.vaultwarden_web,
        "WEB_VAULT_ENABLED": "true",
        "ROCKET_ADDRESS": "127.0.0.1",
        "ROCKET_PORT": str(ports.web),
        "DOMAIN": f"{settings.public_url}/passwords",
        # Who can make a vault: people with a mailbox here, once they've confirmed it by email.
        "SIGNUPS_ALLOWED": "true",
        "SIGNUPS_VERIFY": "true",
        "SIGNUPS_DOMAINS_WHITELIST": domain,
        "INVITATIONS_ALLOWED": "false",
        "EMAIL_CHANGE_ALLOWED": "false",
        "PASSWORD_HINTS_ALLOWED": "false",
        "SHOW_PASSWORD_HINT": "false",
        # No admin panel at all: it's only there with an ADMIN_TOKEN, and there's none.
        # The server never fetches anything a vault names.
        "DISABLE_ICON_DOWNLOAD": "true",
        "ICON_SERVICE": "internal",
        "HTTP_REQUEST_BLOCK_NON_GLOBAL_IPS": "true",
        # Its mail goes to Inbox, which delivers it to people's mailboxes here.
        "SMTP_HOST": "127.0.0.1",
        "SMTP_PORT": str(ports.mail),
        "SMTP_SECURITY": "off",
        "SMTP_FROM": f"passwords@{domain}",
        "SMTP_FROM_NAME": f"{business} Passwords" if business else "Passwords",
        "SMTP_TIMEOUT": "15",
        # The visitor's own address (Inbox passes it on), for the sign-in limits and the log.
        "IP_HEADER": "X-Real-IP",
        "LOGIN_RATELIMIT_SECONDS": "60",
        "LOGIN_RATELIMIT_MAX_BURST": "10",
        "ORG_EVENTS_ENABLED": "true",
        "EMERGENCY_ACCESS_ALLOWED": "true",
        "TRASH_AUTO_DELETE_DAYS": "30",
        "LOG_LEVEL": "warn",
        "LOG_FILE": str(folder / "vaultwarden.log"),
        "EXTENDED_LOGGING": "true",
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "TZ": os.environ.get("TZ", "UTC"),
    }


@dataclass
class Vault:
    """One business's Vaultwarden."""

    key: str
    ports: Ports
    proc: subprocess.Popen[bytes] | None = None
    started_at: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.ports.web}"


class Vaults:
    """Every business's Vaultwarden in this Inbox, started when first needed."""

    def __init__(self) -> None:
        self._vaults: dict[str, Vault] = {}
        self._lock = threading.Lock()

    def available(self, settings: Settings) -> bool:
        return bool(settings.vaultwarden_bin) and Path(settings.vaultwarden_bin).exists()

    def ensure(self, settings: Settings, domain: str, business: str) -> Vault:
        """This account's Vaultwarden, running (started now if it wasn't)."""
        key = settings.account_name or "install"
        with self._lock:
            vault = self._vaults.get(key)
            if vault is None:
                vault = self._vaults[key] = Vault(key, _ports(settings))
        with vault.lock:
            if vault.running():
                return vault
            if not self.available(settings):
                raise PasswordsUnavailable("Passwords isn't installed on this server")
            from . import passwords_mail

            passwords_mail.listen(settings, vault.ports.mail)
            folder = vault_dir(settings)
            folder.mkdir(parents=True, exist_ok=True)
            os.chmod(folder, 0o700)
            out = open(folder / "console.log", "ab")  # noqa: SIM115
            vault.proc = subprocess.Popen(
                [settings.vaultwarden_bin],
                env=environment(settings, vault.ports, domain, business),
                cwd=folder,
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",
            )
            out.close()
            vault.started_at = time.monotonic()
            log.info("Passwords started for %s (pid %s, port %s)", key, vault.proc.pid, vault.ports.web)
        if not wait_until_ready(vault, settings):
            raise PasswordsUnavailable("Passwords didn't start. See passwords/console.log on the server.")
        return vault

    def stop(self, settings: Settings | None = None) -> None:
        """One account's (or, with none, every) Vaultwarden stopped."""
        with self._lock:
            chosen = (
                list(self._vaults.values())
                if settings is None
                else [v for k, v in self._vaults.items() if k == (settings.account_name or "install")]
            )
        for vault in chosen:
            with vault.lock:
                proc = vault.proc
                if proc is None or proc.poll() is not None:
                    continue
                try:
                    os.killpg(proc.pid, signal.SIGTERM) if os.name != "nt" else proc.terminate()
                    proc.wait(20)
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    proc.kill()


class PasswordsUnavailable(RuntimeError):
    """Passwords can't be used: not installed, not turned on, or it didn't start."""


def wait_until_ready(vault: Vault, settings: Settings, timeout: float = 30) -> bool:
    deadline = time.monotonic() + timeout
    url = f"{vault.base}{settings.base_path}/passwords/alive"
    while time.monotonic() < deadline:
        if not vault.running():
            return False
        try:
            urllib.request.urlopen(url, timeout=2)  # our own server
            return True
        except urllib.error.HTTPError:
            return True
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.3)
    return False
