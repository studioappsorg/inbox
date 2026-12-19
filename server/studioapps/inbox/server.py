"""The mail server as the rest of Inbox sees it: started, set up, and reachable as its
administrator or as any mailbox.

One `MailServer` lives in the app (app.state.mail). It runs Stalwart when this install manages
it (the Docker image does), brings Stalwart's own settings to what Inbox needs on every start,
and keeps one signed-in connection per mailbox so reading mail doesn't sign in on every click.
"""

from __future__ import annotations

import logging
import sqlite3
import subprocess
import threading
from typing import Any

from . import secretbox
from .config import Settings, account
from .db import connect, transaction
from .repositories import settings as stored
from .stalwart import admin as server_admin
from .stalwart import upgrade
from .stalwart.client import Jmap, JmapError, Login, MailServerDown
from .stalwart.process import StalwartProcess, wait_until_ready

log = logging.getLogger("inbox")


class NotReady(RuntimeError):
    """The mail server can't be used yet: no domain, or it isn't answering."""


class MailServer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.process = StalwartProcess(settings)
        self._admin: Jmap | None = None
        self._logins: dict[tuple[str, str], Jmap] = {}
        self._lock = threading.Lock()
        self.configured = False
        self.last_error = ""
        self.upgrading = False

    # ------------------------------------------------------------------ start

    def start(self, *, wait: bool = True) -> None:
        """Start (when managed) and configure the server. Problems are logged and kept in
        `last_error` for the Owner's status page rather than stopping Inbox from starting."""
        if self.process.managed:
            upgrade.mark_new(self.settings)
            if upgrade.needed(self.settings):
                self.upgrading = True
                try:
                    upgrade.run(self.settings)
                except (upgrade.UpgradeProblem, OSError, subprocess.SubprocessError) as exc:
                    # Never start the new mail server on data it can't read: stay stopped, say why.
                    self.last_error = f"Upgrading the mail server's data failed: {exc}"
                    log.error(self.last_error)
                    return
                finally:
                    self.upgrading = False
        try:
            self.process.first_run(lambda: server_admin.start_settings(self.settings, self.admin()))
        except (RuntimeError, JmapError, MailServerDown) as exc:
            self.last_error = f"Preparing the mail server failed: {exc}"
            log.error(self.last_error)
        self.process.start()
        if not wait:
            return
        if not wait_until_ready(self.settings):
            self.last_error = "The mail server didn't start. See its log: inbox logs mail"
            return
        self.configure()

    def configure(self) -> bool:
        try:
            if server_admin.configure_server(self.settings, self.admin()) and self.process.managed:
                log.info("Mail server listeners changed; restarting it")
                self.process.restart()
            self.apply_routing()
            self._after_upgrade()
            self.configured = True
            self.last_error = ""
        except (JmapError, MailServerDown) as exc:
            self.last_error = f"Setting up the mail server failed: {exc}"
            log.error(self.last_error)
            return False
        return True

    def _after_upgrade(self) -> None:
        """The first start after the data moved to a new Stalwart: encryption settings put back
        as Inbox sets them, for every account."""
        flag = upgrade.paths(self.settings).reapply
        if not flag.exists():
            return
        from . import privacy  # privacy needs mail, which needs this module

        done = 0
        for conn in self._databases():
            try:
                done += privacy.reapply(conn, self.admin())
            finally:
                conn.close()
        flag.unlink(missing_ok=True)
        log.info("Encryption settings put back for %d mailbox(es) after the upgrade", done)

    def _databases(self) -> list[sqlite3.Connection]:
        if self.settings.hub:
            out = []
            for name in self.settings.hub_accounts():
                with account(name):
                    if self.settings.database_path.exists():
                        out.append(connect(self.settings.database_path))
            return out
        return [connect(self.settings.database_path)] if self.settings.database_path.exists() else []

    def stop(self) -> None:
        self.process.stop()

    # ------------------------------------------------------------------ connections

    def admin(self) -> Jmap:
        if self._admin is None:
            self._admin = server_admin.admin(self.settings)
        return self._admin

    def login(self, address: str, sealed_credential: str) -> Jmap:
        """A mailbox's connection, signed in with the credential Inbox keeps for it."""
        key = (address, sealed_credential)
        with self._lock:
            found = self._logins.get(key)
            if found is None:
                password = secretbox.unseal(self.settings.secrets_dir, sealed_credential)
                found = Jmap(self.settings.jmap_url, Login(address, password))
                self._logins = {k: v for k, v in self._logins.items() if k[0] != address}
                self._logins[key] = found
            return found

    def forget(self, address: str) -> None:
        with self._lock:
            self._logins = {k: v for k, v in self._logins.items() if k[0] != address}

    # ------------------------------------------------------------------ domains and routing

    def domain_for(self, conn: sqlite3.Connection, domain_id: str | None = None) -> tuple[str, str]:
        """(domain, the server's id for it): the one given, or the current install's (or
        account's) default domain. Adds it to the mail server the first time."""
        if domain_id:
            row = conn.execute("SELECT * FROM domains WHERE id = ?", (domain_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM domains WHERE is_default = 1").fetchone()
        if row is None:
            raise NotReady("Choose your email domain first (Settings > Domains)")
        if row["server_id"] and self._domain_exists(row["server_id"], row["name"]):
            return str(row["name"]), str(row["server_id"])
        server_id = server_admin.ensure_domain(self.admin(), row["name"])
        with transaction(conn):
            conn.execute("UPDATE domains SET server_id = ? WHERE id = ?", (server_id, row["id"]))
            if row["is_default"]:
                stored.put_group(
                    conn, "mail", stored.MailDomain(domain=row["name"], server_domain_id=server_id)
                )
        return str(row["name"]), server_id

    def _domain_exists(self, domain_id: str, name: str) -> bool:
        found = server_admin.find_domain(self.admin(), name)
        return bool(found and str(found["id"]) == domain_id)

    def route_key(self) -> str:
        return self.settings.account_name or "install"

    def apply_relay(self, conn: sqlite3.Connection) -> None:
        """The current install's (or account's) way out, from its Relay settings."""
        relay = stored.get_group(conn, "relay", stored.Relay)
        server_admin.set_relay(
            self.admin(),
            self.route_key(),
            server_admin.Relay(relay.host, relay.port, relay.security, relay.username, relay.password)
            if relay.configured
            else None,
        )
        self.apply_routing()

    def apply_routing(self) -> None:
        """Every domain's way out, for every account on this install."""
        domains: dict[str, str] = {}

        def add(conn: sqlite3.Connection, key: str) -> None:
            relay = stored.get_group(conn, "relay", stored.Relay)
            if relay.configured:
                for row in conn.execute("SELECT name FROM domains"):
                    domains[str(row["name"])] = key

        if self.settings.hub:
            for name in self.settings.hub_accounts():
                with account(name):
                    conn = connect(self.settings.database_path)
                    try:
                        add(conn, name)
                    finally:
                        conn.close()
        elif self.settings.database_path.exists():
            conn = connect(self.settings.database_path)
            try:
                add(conn, "install")
            finally:
                conn.close()
        server_admin.set_routing(self.admin(), domains)

    # ------------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        """For the Owner's Server tab and StudioHub's health page."""
        found: dict[str, Any] = {
            "managed": self.process.managed,
            "running": self.process.running() if self.process.managed else None,
            "restarts": self.process.restarts,
            "configured": self.configured,
            "upgrading": self.upgrading,
            "problem": self.last_error,
            "hostname": self.settings.mail_hostname,
            "queue": None,
        }
        try:
            found["queue"] = server_admin.queue_size(self.admin())
            found["answering"] = True
        except (JmapError, MailServerDown) as exc:
            found["answering"] = False
            found["problem"] = found["problem"] or str(exc)
        return found
