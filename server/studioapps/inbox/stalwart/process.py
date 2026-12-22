"""Running Stalwart beside Inbox, in the same container.

StudioHub runs one container per app, and the standalone installer one per app too, so the
mail server goes in Inbox's: unmodified (it's AGPL; its licence and source address are in the
image at /usr/share/doc/stalwart). Inbox starts it, restarts it if it stops, and stops it for a
moment for backups, because its data store (RocksDB) can only be copied safely while stopped.

Its local file, config.json, only says where its data is; everything else is kept in that data
and set through its API (see server.py). The administrator's password is Inbox's own, made once
and kept in the secrets folder, and given to Stalwart as its recovery administrator.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ..config import Settings
from ..secretbox import read_or_make

log = logging.getLogger("inbox.stalwart")


LOOKS_HASHED = ("_", "$", "{")
"""Stalwart takes a password starting with one of these for one already hashed (crypt's `_`, `$6$`,
LDAP's `{SSHA}`), and then no sign-in matches it."""


def admin_password(settings: Settings) -> str:
    """Made once, of letters and digits only. Until 0.42.2 it could start with `_`, one time in 64,
    and that install's mail server could never be set up: such a one is replaced here, which is
    safe, as Stalwart is only ever told it as it starts and doesn't keep it."""
    if settings.stalwart_admin:
        return settings.stalwart_admin.partition(":")[2]
    file = settings.secrets_dir / "mailserver-admin.secret"
    found = read_or_make(file, secrets.token_hex(32).encode()).decode()
    if found.startswith(LOOKS_HASHED):
        log.info("The mail server's administrator password was one it can't use: made a new one")
        file.unlink(missing_ok=True)
        found = read_or_make(file, secrets.token_hex(32).encode()).decode()
    return found


def admin_username(settings: Settings) -> str:
    if settings.stalwart_admin:
        return settings.stalwart_admin.partition(":")[0] or "admin"
    return "admin"


def write_config(settings: Settings) -> Path:
    """config.json: RocksDB, Stalwart's own recommended store for one server (design §10.5)."""
    folder = settings.stalwart_dir
    (folder / "data").mkdir(parents=True, exist_ok=True)
    (folder / "logs").mkdir(parents=True, exist_ok=True)
    config = folder / "config.json"
    wanted = {"@type": "RocksDb", "path": str(folder / "data")}
    if not config.exists() or json.loads(config.read_text() or "{}") != wanted:
        config.write_text(json.dumps(wanted))
    return config


class StalwartProcess:
    """Starts Stalwart, keeps it running, and can stop it for a while (`paused()`)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = threading.RLock()
        self._wanted = False
        self._paused = 0
        self._watcher: threading.Thread | None = None
        self.started_at = 0.0
        self.restarts = 0

    @property
    def managed(self) -> bool:
        return bool(self.settings.stalwart_bin)

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["STALWART_RECOVERY_ADMIN"] = f"{admin_username(self.settings)}:{admin_password(self.settings)}"
        env["STALWART_RECOVERY_MODE_PORT"] = str(self.settings.ports.http)
        env["STALWART_RECOVERY_MODE_BIND"] = "127.0.0.1"
        for name in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
            # Stalwart reads the system's certificate authorities; a path it can't read stops it.
            if env.get(name) and not os.access(env[name], os.R_OK):
                env.pop(name)
        return env

    def _spawn(self, recovery: bool = False) -> None:
        config = write_config(self.settings)
        env = self._env()
        if recovery:
            env["STALWART_RECOVERY_MODE"] = "1"
            # A new Stalwart fetches its web interface from GitHub before it opens even recovery
            # mode's port, and waits for it: on a day GitHub is slow, for minutes or for good.
            # Recovery mode needs nothing from outside, so here every such fetch fails at once
            # (a closed port as its proxy), and prepare() then removes what would be fetched at
            # the real start (admin.start_settings).
            nowhere = "http://127.0.0.1:9"
            env.update(HTTPS_PROXY=nowhere, https_proxy=nowhere, HTTP_PROXY=nowhere, http_proxy=nowhere,
                       ALL_PROXY=nowhere, all_proxy=nowhere, NO_PROXY="127.0.0.1,localhost,::1",
                       no_proxy="127.0.0.1,localhost,::1")  # fmt: skip
        out = open(self.settings.stalwart_dir / "logs" / "console.log", "ab")  # noqa: SIM115
        self._proc = subprocess.Popen(
            [self.settings.stalwart_bin, "--config", str(config)],
            stdout=out,
            stderr=subprocess.STDOUT,
            env=env,
            cwd=self.settings.stalwart_dir,
            start_new_session=os.name != "nt",
        )
        out.close()
        self.started_at = time.monotonic()
        log.info("Mail server started (pid %s)", self._proc.pid)

    @property
    def _marker(self) -> Path:
        return self.settings.stalwart_dir / ".inbox-start-settings"

    def first_run(self, prepare: Callable[[], object]) -> None:
        """Before Stalwart's first real start: start it in recovery mode (only its API, on
        127.0.0.1's port) and let `prepare` set its listeners and log, then stop it. Once done,
        never again (a marker file says so)."""
        if not self.managed or self._marker.exists():
            return
        with self._lock:
            self._spawn(recovery=True)
        try:
            if not wait_until_ready(self.settings):
                raise RuntimeError("The mail server didn't start in recovery mode")
            prepare()
            self._marker.write_text("done\n")
        finally:
            with self._lock:
                self._terminate()

    def start(self) -> None:
        if not self.managed:
            return
        with self._lock:
            self._wanted = True
            if not self.running():
                self._spawn()
            if self._watcher is None or not self._watcher.is_alive():
                self._watcher = threading.Thread(target=self._watch, name="stalwart-watch", daemon=True)
                self._watcher.start()

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _terminate(self, timeout: float = 30) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        windows = os.name == "nt"  # no process groups there: just the one process
        try:
            proc.terminate() if windows else os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            log.warning("Mail server didn't stop in %ss; killing it", timeout)
            proc.kill() if windows else os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(10)

    def stop(self) -> None:
        with self._lock:
            self._wanted = False
            self._terminate()
            log.info("Mail server stopped")

    def restart(self) -> None:
        """For settings Stalwart reads only when it starts (its listeners)."""
        if not self.managed:
            return
        with self._lock:
            self._terminate()
            if self._wanted and not self._paused:
                self._spawn()
        wait_until_ready(self.settings)

    class _Paused:
        def __init__(self, owner: StalwartProcess) -> None:
            self.owner = owner

        def __enter__(self) -> None:
            with self.owner._lock:
                self.owner._paused += 1
                self.owner._terminate()

        def __exit__(self, *_: object) -> None:
            with self.owner._lock:
                self.owner._paused -= 1
                if not self.owner._paused and self.owner._wanted and not self.owner.running():
                    self.owner._spawn()
            wait_until_ready(self.owner.settings, quiet=True)

    def paused(self) -> StalwartProcess._Paused:
        """`with process.paused(): copy the data`: stopped inside the block, started after.
        Mail that arrives meanwhile is retried by the sending server, so none is lost."""
        return StalwartProcess._Paused(self)

    def _watch(self) -> None:
        while True:
            time.sleep(2)
            with self._lock:
                if not self._wanted:
                    return
                if self._paused or self.running():
                    continue
                code = self._proc.returncode if self._proc else None
                log.error("Mail server stopped unexpectedly (exit %s); starting it again", code)
                self.restarts += 1
                if time.monotonic() - self.started_at < 10:
                    time.sleep(5)  # don't spin if it can't start at all
                self._spawn()


def wait_until_ready(settings: Settings, timeout: float = 60, quiet: bool = False) -> bool:
    """True once Stalwart's API answers (it takes a second or two to start)."""
    deadline = time.monotonic() + timeout
    url = f"{settings.jmap_url}/jmap/session"
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=3)  # our own server
            return True
        except urllib.error.HTTPError:
            return True  # it answered (401 without a login): it's up
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.5)
    if not quiet:
        log.warning("The mail server didn't answer within %ss", timeout)
    return False
