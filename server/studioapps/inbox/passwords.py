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
- its admin pages answer only Inbox, on 127.0.0.1, with a key only Inbox holds (the proxy never
  passes them on): Inbox uses them for one thing, switching a vault off when its person leaves
  or is taken off Passwords (and back on if they return); no invitations to outside addresses;
  no changing the account's email address; no password hints;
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

import httpx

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
    # Behind StudioHub the data folder's top level is the hub's: Inbox may only write in its own.
    book = settings.install_dir / "passwords-ports.json"
    book.parent.mkdir(parents=True, exist_ok=True)
    try:
        known: dict[str, int] = json.loads(book.read_text()) if book.exists() else {}
    except (OSError, ValueError):
        known = {}
    name = settings.account_name or ""
    if name not in known:
        known[name] = FIRST_PORT + 2 * len(known)
        book.write_text(json.dumps(known))
    return Ports(known[name], known[name] + 1)


def _all_domains(settings: Settings) -> list[str]:
    """Every domain here (domains.py): people's mailboxes can be on any of them."""
    import sqlite3

    from .db import connect

    try:
        conn = connect(settings.database_path)
    except sqlite3.Error:
        return []
    try:
        return [str(r["name"]) for r in conn.execute("SELECT name FROM domains ORDER BY name")]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def domains_changed(settings: Settings) -> None:
    """A domain was added or removed: the vault starts again with the new list when next used."""
    VAULTS.stop(settings)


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
        "SIGNUPS_DOMAINS_WHITELIST": ",".join(dict.fromkeys([domain, *_all_domains(settings)])),
        "INVITATIONS_ALLOWED": "false",
        "EMAIL_CHANGE_ALLOWED": "false",
        "PASSWORD_HINTS_ALLOWED": "false",
        "SHOW_PASSWORD_HINT": "false",
        # The admin pages: for Inbox only (see `revoke`), with a key it alone holds.
        "ADMIN_TOKEN": admin_hash(settings),
        "ADMIN_SESSION_LIFETIME": "5",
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


def admin_key(settings: Settings) -> str:
    from .secretbox import read_or_make

    folder = vault_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    return read_or_make(folder / "admin.secret").decode()


def admin_hash(settings: Settings) -> str:
    """Vaultwarden is given only a hash of the key (Argon2id)."""
    from argon2 import PasswordHasher

    return PasswordHasher().hash(admin_key(settings))


VAULTS = Vaults()
"""The one set of Vaultwardens in this Inbox (app.state.vaults)."""


def _admin(settings: Settings, vault: Vault) -> httpx.Client:
    client = httpx.Client(base_url=f"{vault.base}{settings.base_path}/passwords/admin", timeout=20)
    answer = client.post("/", data={"token": admin_key(settings)})
    if "VW_ADMIN" not in client.cookies:
        client.close()
        raise PasswordsUnavailable(f"Passwords' admin pages refused Inbox ({answer.status_code})")
    return client


def set_access(settings: Settings, vault: Vault, address: str, allowed: bool) -> bool:
    """The vault for this address switched on or off (off: signed out everywhere at once).
    False when there's no vault for it."""
    client = _admin(settings, vault)
    try:
        found = client.get(f"/users/by-mail/{address.lower()}")
        if found.status_code == 404:
            return False
        found.raise_for_status()
        user = found.json()
        if bool(user.get("userEnabled", True)) == allowed:
            return True
        uid = user["id"]
        if allowed:
            client.post(f"/users/{uid}/enable", json={}).raise_for_status()
        else:
            client.post(f"/users/{uid}/disable", json={}).raise_for_status()
            client.post(f"/users/{uid}/deauth", json={}).raise_for_status()
        log.info("Passwords %s for %s", "back on" if allowed else "off", address)
        return True
    finally:
        client.close()


def review(settings: Settings, addresses: dict[str, bool]) -> None:
    """Vaults switched on or off to match who Passwords is for (best effort; logged)."""
    import sqlite3

    from .db import connect
    from .repositories import settings as stored

    conn = connect(settings.database_path)
    try:
        chosen = stored.get_group(conn, "passwords", stored.Passwords)
        domain = stored.get_group(conn, "mail", stored.MailDomain).domain
        business = stored.get_group(conn, "business", stored.Business).name
    except sqlite3.Error:
        return
    finally:
        conn.close()
    if not chosen.enabled or not domain or not VAULTS.available(settings):
        return
    try:
        vault = VAULTS.ensure(settings, domain, business)
        for address, allowed in addresses.items():
            set_access(settings, vault, address, allowed)
    except (PasswordsUnavailable, httpx.HTTPError) as exc:
        log.warning("Couldn't update who can use Passwords: %s", exc)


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
