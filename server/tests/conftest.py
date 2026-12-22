"""Shared fixtures.

Most tests talk to a real Stalwart: one for the whole test run, started by Inbox's own
`MailServer` exactly as in the Docker image (recovery-mode first run, then a real start), on
ports out of everyone's way. Each test then has a fresh Inbox (its own data folder and
database) using a domain of its own on that server, plus an SMTP server standing in for the
sending provider.

Point INBOX_TEST_STALWART_BIN at a Stalwart binary to run them (CI downloads one); without it,
they're skipped and only the tests that need no mail server run.
"""

from __future__ import annotations

import itertools
import os
import smtplib
import threading
import time
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from studioapps.inbox.app import create_app
from studioapps.inbox.config import MailPorts, Settings
from studioapps.inbox.server import MailServer
from studioapps.inbox.stalwart.process import admin_password


@pytest.fixture(scope="session", autouse=True)
def _quick_dns_check() -> Iterator[None]:
    """Each time Stalwart builds its settings it checks the DNS resolver can validate DNSSEC.
    Where the resolver doesn't answer those queries (GitHub's runners), the check waits out
    Stalwart's default timeouts, about 15s, at every start and every reload: set-up then misses
    its deadlines. The tests need no outside DNS, so every mail server they start gives up fast."""
    from studioapps.inbox.stalwart import admin as server_admin

    real = server_admin.start_settings

    def start_settings(settings: Settings, jmap: Any) -> bool:
        changed = real(settings, jmap)
        quick = {"timeout": 500, "attempts": 1, "tcpOnError": False}
        have = server_admin._one(jmap, "x:DnsResolver/get", {"ids": ["singleton"]})["list"]
        if have and any(have[0].get(k) != v for k, v in quick.items()):
            server_admin._one(jmap, "x:DnsResolver/set", {"update": {"singleton": quick}})
            changed = True
        return changed

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server_admin, "start_settings", start_settings)
        yield


OWNER = {"name": "Olive Owner", "email": "olive@owners.example", "password": "correct horse battery"}
PORTS = MailPorts(smtp=22525, submission=25587, submissions=24465, imaps=29993, http=28085)
SINK_PORT = 22600

_DEFAULT_BIN = Path("/opt/stalwart-test/stalwart")
STALWART_BIN = os.environ.get("INBOX_TEST_STALWART_BIN") or (
    str(_DEFAULT_BIN) if _DEFAULT_BIN.exists() else ""
)
_domains = itertools.count(1)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if STALWART_BIN:
        return
    skip = pytest.mark.skip(reason="no Stalwart binary (set INBOX_TEST_STALWART_BIN)")
    for item in items:
        if "stalwart" in item.keywords:
            item.add_marker(skip)


# ---------------------------------------------------------------------------- the sending provider


class Sink:
    """An SMTP server standing in for the sending provider: keeps what it's sent."""

    def __init__(self, port: int) -> None:
        from aiosmtpd.controller import Controller
        from aiosmtpd.smtp import AuthResult

        self.messages: list[dict[str, Any]] = []
        sink = self

        class Handler:
            async def handle_DATA(self, server: Any, session: Any, envelope: Any) -> str:
                sink.messages.append(
                    {
                        "from": envelope.mail_from,
                        "to": list(envelope.rcpt_tos),
                        "data": envelope.content.decode(errors="replace"),
                        "login": session.authenticated,
                    }
                )
                return "250 OK"

        self.controller = Controller(
            Handler(),
            hostname="127.0.0.1",
            port=port,
            auth_require_tls=False,
            authenticator=lambda *a: AuthResult(success=True),
        )
        self.controller.start()

    def wait_for(self, subject: str, timeout: float = 20) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for m in self.messages:
                if f"Subject: {subject}" in m["data"]:
                    return m
            time.sleep(0.3)
        raise AssertionError(f"The provider never got {subject!r}: {[m['data'][:80] for m in self.messages]}")


@pytest.fixture(scope="session")
def sink() -> Iterator[Sink]:
    found = Sink(SINK_PORT)
    yield found
    found.controller.stop()


# ---------------------------------------------------------------------------- the mail server


@pytest.fixture(scope="session")
def mail_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[MailServer]:
    if not STALWART_BIN:
        pytest.skip("no Stalwart binary")
    root = tmp_path_factory.mktemp("mailserver")
    settings = Settings(
        data_dir=root,
        base_url="https://inbox.example.test",
        stalwart_bin=STALWART_BIN,
        ports=PORTS,
        spam_network_checks=False,
        mail_host="mail.example.test",
    )
    server = MailServer(settings)
    server.start()
    global _SHARED_LOGS
    _SHARED_LOGS = settings.stalwart_dir / "logs"
    assert server.configured, server.last_error
    # Test mail comes from 127.0.0.1 with no SPF or DKIM: Stalwart's spam filter would (rightly)
    # put much of it in Junk. These tests are about Inbox, so it's off for them.
    from studioapps.inbox.stalwart import admin as server_admin

    server_admin._one(server.admin(), "x:SpamSettings/set", {"update": {"singleton": {"enable": False}}})
    server_admin.reload(server.admin())
    yield server
    server.stop()


@pytest.fixture
def settings(tmp_path: Path, mail_server: MailServer) -> Settings:
    """A fresh Inbox using the shared mail server from outside (as if run by something else)."""
    shared = mail_server.settings
    return Settings(
        data_dir=tmp_path / "data",
        base_url="https://inbox.example.test",
        ports=PORTS,
        spam_network_checks=False,
        mail_host="mail.example.test",
        stalwart_url=shared.jmap_url,
        stalwart_admin=f"admin:{admin_password(shared)}",
    )


@pytest.fixture
def server(settings: Settings) -> MailServer:
    return MailServer(settings)


@pytest.fixture
def client(settings: Settings, server: MailServer) -> Iterator[TestClient]:
    app = create_app(settings, server)
    with TestClient(app, base_url="https://inbox.example.test") as test_client:
        # The app starts the mail server's set-up in a thread; wait for it.
        deadline = time.monotonic() + 30
        while not server.configured and time.monotonic() < deadline:
            time.sleep(0.1)
        assert server.configured, _why_not_configured(server)
        yield test_client


def _why_not_configured(server: MailServer) -> str:
    """Where the mail server's set-up is, and what the shared Stalwart last said: so a CI run
    that stalls here says why."""
    import sys
    import traceback

    lines = [f"last_error={server.last_error!r}"]
    for thread in threading.enumerate():
        if thread.name == "mail-server-start" and thread.ident in sys._current_frames():
            stack = traceback.format_stack(sys._current_frames()[thread.ident])
            lines.append("mail-server-start is at:\n" + "".join(stack[-6:]))
    try:
        started = time.monotonic()
        with urllib.request.urlopen(f"{server.settings.jmap_url}/jmap/session", timeout=10) as answer:
            lines.append(f"Stalwart answered {answer.status} in {time.monotonic() - started:.1f}s")
    except Exception as exc:
        lines.append(f"Stalwart didn't answer: {exc!r}")
    if _SHARED_LOGS is not None:
        for log in sorted(_SHARED_LOGS.glob("*"))[-2:]:
            tail = log.read_text(errors="replace").splitlines()[-25:]
            lines.append(f"--- {log.name}\n" + "\n".join(tail))
    return "\n".join(lines)


_SHARED_LOGS: Path | None = None


class Browser:
    """A signed-in person: the session cookie plus the CSRF header on every change."""

    def __init__(self, client: TestClient, csrf: str) -> None:
        self.client = client
        self.csrf = csrf

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf, **(extra or {})}

    def get(self, path: str, **kw: Any) -> Any:
        return self.client.get(f"/api/v1{path}", **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> Any:
        return self.client.post(f"/api/v1{path}", json=json, headers=self._headers(), **kw)

    def patch(self, path: str, json: Any = None) -> Any:
        return self.client.patch(f"/api/v1{path}", json=json, headers=self._headers())

    def put(self, path: str, json: Any = None) -> Any:
        return self.client.put(f"/api/v1{path}", json=json, headers=self._headers())

    def delete(self, path: str) -> Any:
        return self.client.request("DELETE", f"/api/v1{path}", headers=self._headers())


def login(client: TestClient, username: str, password: str, *, remember: bool = True) -> Any:
    """The sign-in page's two steps: the user name, then the password with the first step's token."""
    token = client.post("/api/v1/auth/login/start", json={"username": username}).json()["token"]
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "token": token, "remember": remember},
    )


@pytest.fixture(autouse=True)
def _quick_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests sign in faster than a person could; test_signin.py checks the wait itself."""
    from studioapps.inbox.api import auth

    monkeypatch.setattr(auth, "STEP_MIN_SECONDS", 0.0)


def sign_in(client: TestClient, email: str, password: str) -> Browser:
    client.cookies.clear()
    response = login(client, email, password)
    assert response.status_code == 200, response.text
    return Browser(client, response.json()["csrf_token"])


@pytest.fixture
def domain() -> str:
    return f"shop{next(_domains)}-{os.getpid()}-inbox-tests.net"


@pytest.fixture
def owner(client: TestClient, domain: str) -> Browser:
    """The first owner, with the domain chosen (and so their mailbox made)."""
    response = client.post("/api/v1/auth/setup", json=OWNER)
    assert response.status_code == 200, response.text
    browser = Browser(client, response.json()["csrf_token"])
    response = browser.put("/settings/domain", {"domain": domain})
    assert response.status_code == 200, response.text
    return browser


@pytest.fixture
def relay(owner: Browser, sink: Sink) -> Sink:
    """Sending set up, through the stand-in provider."""
    response = owner.put(
        "/settings/sending",
        {
            "host": "127.0.0.1",
            "port": SINK_PORT,
            "security": "none",
            "username": "apikey",
            "password": "s3cret",
        },
    )
    assert response.status_code == 200, response.text
    return sink


def deliver(
    to: str,
    subject: str,
    body: str = "Hello",
    sender: str = "someone@outside-inbox-tests.net",
    html: str = "",
) -> None:
    """Mail from another server, arriving on port 25 (here, the test's port for it)."""
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    if html:
        message.add_alternative(html, subtype="html")
    with smtplib.SMTP("127.0.0.1", PORTS.smtp, timeout=20) as smtp:
        smtp.sendmail(sender, [to], message.as_bytes())


def wait_for_message(
    browser: Browser, box: str, subject: str, folder: str = "", timeout: float = 20
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        query = f"?q={subject}" + (f"&folder={folder}" if folder else "")
        found = browser.get(f"/mail/{box}/messages{query}").json()
        for item in found.get("data", []):
            if item["subject"] == subject:
                return dict(item)
        time.sleep(0.4)
    raise AssertionError(f"{subject!r} never arrived in {box}")


def folder_id(browser: Browser, box: str, role: str) -> str:
    for f in browser.get(f"/mail/{box}/folders").json()["data"]:
        if f["role"] == role:
            return str(f["id"])
    raise AssertionError(f"No {role} folder")


def my_box(browser: Browser) -> str:
    return str(browser.get("/mail").json()["data"][0]["id"])


def hub_settings(settings: Settings, **changes: Any) -> Settings:
    return replace(settings, **changes)
