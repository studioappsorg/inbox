"""A new mail server starts without GitHub (stalwart/admin.py, stalwart/process.py).

A new Stalwart fetches files from GitHub as it first starts, and waits for them: when GitHub was
slow, new installs' mail servers, and test runs, sat for minutes or for good. Here GitHub is as
slow as it gets: every connection through the proxy is accepted and never answered.
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from studioapps.inbox.config import MailPorts, Settings
from studioapps.inbox.server import MailServer
from studioapps.inbox.stalwart import admin as server_admin

from .conftest import STALWART_BIN

pytestmark = pytest.mark.stalwart

OWN_PORTS = MailPorts(smtp=32525, submission=35587, submissions=34465, imaps=39993, http=38085)


@pytest.fixture
def github_stalls(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[bytes]]:
    """A proxy that takes every connection and never answers, as the only way out."""
    asked: list[bytes] = []
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(50)
    held: list[socket.socket] = []

    def serve() -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            held.append(conn)
            with contextlib.suppress(OSError):
                asked.append(conn.recv(4096).split(b"\r\n")[0])

    threading.Thread(target=serve, daemon=True).start()
    proxy = f"http://127.0.0.1:{listener.getsockname()[1]}"
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.setenv(name, proxy)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    yield asked
    listener.close()
    for conn in held:
        conn.close()


def test_an_install_whose_password_looked_hashed_recovers(tmp_path: Path) -> None:
    """Until 0.42.2 the administrator's password could start with `_`, one time in 64. Stalwart takes
    that for a hash and refuses it, so the mail server was never set up, however often it started."""
    settings = Settings(
        data_dir=tmp_path / "data",
        base_url="https://inbox.example.test",
        stalwart_bin=STALWART_BIN,
        ports=OWN_PORTS,
        spam_network_checks=False,
        mail_host="mail.example.test",
    )
    secret = settings.secrets_dir / "mailserver-admin.secret"
    secret.parent.mkdir(parents=True)
    secret.write_text("_9mXhBqk2VtR7cJwLp4sYd8nZg3fTa6u")
    server = MailServer(settings)
    try:
        server.start()
        assert server.configured, server.last_error
        assert secret.read_text().isalnum()
    finally:
        server.stop()


def test_a_new_mail_server_starts_while_github_stalls(tmp_path: Path, github_stalls: list[bytes]) -> None:
    rules = tmp_path / "spam-filter-rules.json.gz"
    rules.write_bytes(b"")  # the image's copy; its contents don't matter here
    settings = Settings(
        data_dir=tmp_path / "data",
        base_url="https://inbox.example.test",
        stalwart_bin=STALWART_BIN,
        ports=OWN_PORTS,
        spam_network_checks=False,
        spam_rules=str(rules),
        mail_host="mail.example.test",
    )
    server = MailServer(settings)
    started = time.monotonic()
    try:
        server.start()
        assert server.configured, server.last_error
        assert time.monotonic() - started < 30
        jmap = server.admin()
        apps = server_admin._one(jmap, "x:Application/get", {"ids": None})["list"]
        assert apps and all(not a["enable"] and a["resourceUrl"].startswith("file://") for a in apps)
        spam = server_admin._one(jmap, "x:SpamSettings/get", {"ids": ["singleton"]})["list"][0]
        assert spam["spamFilterRulesUrl"] == f"file://{rules}"
        asn = server_admin._one(jmap, "x:Asn/get", {"ids": ["singleton"]})["list"][0]
        assert all(u.startswith("file://") for u in [*asn["asnUrls"], *asn["geoUrls"]])
        # And again, as after an update: still nothing to wait for.
        server.stop()
        again = time.monotonic()
        server.start()
        assert server.configured, server.last_error
        assert time.monotonic() - again < 30
    finally:
        server.stop()
