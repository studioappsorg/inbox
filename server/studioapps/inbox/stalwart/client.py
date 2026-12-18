"""Talking to Stalwart over JMAP (RFC 8620), its only API since 0.16.

Two kinds of caller use this:

- **Inbox itself**, as the mail server's administrator, to manage domains, mailboxes and server
  settings through Stalwart's management objects (`x:Domain`, `x:Account`, ... with the
  `urn:stalwart:jmap` capability).
- **A person's mailbox**, signed in with the credential Inbox keeps for it, to read and send mail
  (`Mailbox`, `Email`, `EmailSubmission`, ...).

Stalwart answers every method in a request, each with its own result or error. `call` raises
`JmapError` for the first method-level error so callers don't have to look, unless they ask for
the raw answers.
"""

from __future__ import annotations

import base64
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, BinaryIO

CORE = "urn:ietf:params:jmap:core"
MAIL = "urn:ietf:params:jmap:mail"
SUBMISSION = "urn:ietf:params:jmap:submission"
VACATION = "urn:ietf:params:jmap:vacationresponse"
SIEVE = "urn:ietf:params:jmap:sieve"
QUOTA = "urn:ietf:params:jmap:quota"
BLOB = "urn:ietf:params:jmap:blob"
MANAGE = "urn:stalwart:jmap"

USER_USING = (CORE, MAIL, SUBMISSION, VACATION, SIEVE, QUOTA, MANAGE)
ADMIN_USING = (CORE, MANAGE, MAIL)

Call = tuple[str, dict[str, Any], str]


class MailServerDown(RuntimeError):
    """Stalwart didn't answer (stopped, starting, or restarting for a backup)."""


class JmapError(RuntimeError):
    """Stalwart refused something. `kind` is JMAP's error type, e.g. invalidProperties."""

    def __init__(self, kind: str, description: str = "", status: int = 0, detail: Any = None) -> None:
        super().__init__(f"{kind}: {description}" if description else kind)
        self.kind = kind
        self.description = description
        self.status = status
        self.detail = detail


class BadLogin(JmapError):
    """The mailbox's credential was refused."""


@dataclass(frozen=True, slots=True)
class Login:
    username: str
    password: str

    @property
    def header(self) -> str:
        raw = f"{self.username}:{self.password}".encode()
        return "Basic " + base64.b64encode(raw).decode()


def _quote(part: str) -> str:
    return urllib.parse.quote(part, safe="")


class Jmap:
    """One login's view of the server: its session (accounts, capabilities), method calls,
    uploads and downloads."""

    def __init__(self, base_url: str, login: Login, timeout: float = 30) -> None:
        self.base_url = base_url.rstrip("/")
        self.login = login
        self.timeout = timeout
        self._session: dict[str, Any] | None = None
        self._session_at = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ HTTP

    def _request(
        self, method: str, path: str, body: bytes | None = None, content_type: str = "application/json"
    ) -> tuple[int, bytes, dict[str, str]]:
        request = urllib.request.Request(
            self.base_url + path,
            data=body,
            method=method,
            headers={"Authorization": self.login.header, "Content-Type": content_type, "Accept": "*/*"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # our own server
                return int(response.status), response.read(), dict(response.headers.items())
        except urllib.error.HTTPError as exc:
            data = exc.read()
            if exc.code == 401:
                raise BadLogin(
                    "unauthorized", "The mail server refused this mailbox's sign-in", 401
                ) from None
            return int(exc.code), data, dict(exc.headers.items()) if exc.headers else {}
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            raise MailServerDown(f"The mail server isn't answering ({exc})") from None

    # ------------------------------------------------------------------ session

    def session(self, refresh: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._session is None or refresh or time.monotonic() - self._session_at > 300:
                status, body, _ = self._request("GET", "/jmap/session")
                if status != 200:
                    raise JmapError("session", body.decode(errors="replace")[:300], status)
                self._session = json.loads(body)
                self._session_at = time.monotonic()
            return self._session

    @property
    def account_id(self) -> str:
        """The login's own (personal) account."""
        primary: dict[str, str] = self.session().get("primaryAccounts", {})
        found = primary.get(MAIL) or primary.get(MANAGE) or primary.get(CORE)
        if not found:
            raise JmapError("no-account", "The mail server gave this login no account")
        return found

    def accounts(self) -> dict[str, dict[str, Any]]:
        """Every account this login may open: its own, and shared mailboxes it belongs to."""
        found: dict[str, dict[str, Any]] = self.session().get("accounts", {})
        return found

    # ------------------------------------------------------------------ calls

    def call(
        self, calls: Sequence[Call], using: Sequence[str] = USER_USING, *, raw: bool = False
    ) -> list[tuple[str, dict[str, Any], str]]:
        body = json.dumps({"using": list(using), "methodCalls": [list(c) for c in calls]}).encode()
        status, data, _ = self._request("POST", "/jmap/", body)
        if status != 200:
            try:
                problem = json.loads(data)
            except ValueError:
                problem = {"detail": data.decode(errors="replace")[:300]}
            raise JmapError(
                str(problem.get("type", "request")).rsplit(":", 1)[-1],
                str(problem.get("detail", "")),
                status,
                problem,
            )
        answers: list[tuple[str, dict[str, Any], str]] = [
            (str(name), args, str(tag)) for name, args, tag in json.loads(data)["methodResponses"]
        ]
        if not raw:
            for name, args, _tag in answers:
                if name == "error":
                    raise JmapError(str(args.get("type", "error")), str(args.get("description", "")), 0, args)
        return answers

    def one(self, method: str, args: dict[str, Any], using: Sequence[str] = USER_USING) -> dict[str, Any]:
        """One method's result."""
        return self.call([(method, args, "0")], using)[0][1]

    # ------------------------------------------------------------------ blobs

    def upload(
        self, account_id: str, data: bytes | BinaryIO, content_type: str, size: int | None = None
    ) -> dict[str, Any]:
        """A blob, from bytes or (for big files) streamed from an open file of `size` bytes."""
        if isinstance(data, bytes):
            status, body, _ = self._request(
                "POST",
                f"/jmap/upload/{_quote(account_id)}/",
                data,
                content_type or "application/octet-stream",
            )
        else:
            status, body = self._stream_up(
                f"/jmap/upload/{_quote(account_id)}/", data, size or 0, content_type
            )
        if status not in (200, 201):
            raise JmapError("upload", body.decode(errors="replace")[:300], status)
        result: dict[str, Any] = json.loads(body)
        return result

    def _stream_up(self, path: str, data: BinaryIO, size: int, content_type: str) -> tuple[int, bytes]:
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method="POST",
            headers={
                "Authorization": self.login.header,
                "Content-Type": content_type or "application/octet-stream",
                "Content-Length": str(size),
                "Accept": "*/*",
            },
        )
        try:
            # Big files take a while, even to our own server.
            with urllib.request.urlopen(request, timeout=max(self.timeout, 900)) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise BadLogin(
                    "unauthorized", "The mail server refused this mailbox's sign-in", 401
                ) from None
            return int(exc.code), exc.read()
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            raise MailServerDown(f"The mail server isn't answering ({exc})") from None

    def open_download(self, account_id: str, blob_id: str, name: str = "file") -> Any:
        """A blob as a response to read a piece at a time (the caller closes it): big files
        aren't held in memory."""
        request = urllib.request.Request(
            f"{self.base_url}/jmap/download/{_quote(account_id)}/{_quote(blob_id)}/{_quote(name or 'file')}",
            headers={"Authorization": self.login.header, "Accept": "*/*"},
        )
        try:
            return urllib.request.urlopen(request, timeout=max(self.timeout, 900))
        except urllib.error.HTTPError as exc:
            raise JmapError("download", f"Couldn't fetch that file ({exc.code})", exc.code) from None
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            raise MailServerDown(f"The mail server isn't answering ({exc})") from None

    def download(self, account_id: str, blob_id: str, name: str = "file", accept: str = "") -> bytes:
        query = f"?accept={_quote(accept)}" if accept else ""
        status, body, _ = self._request(
            "GET", f"/jmap/download/{_quote(account_id)}/{_quote(blob_id)}/{_quote(name or 'file')}{query}"
        )
        if status != 200:
            raise JmapError("download", f"Couldn't fetch that file ({status})", status)
        return body


def set_result(answer: dict[str, Any], key: str, *, action: str = "created") -> dict[str, Any]:
    """The created/updated entry for `key` in an /set answer, or raise its notCreated reason."""
    done: dict[str, Any] = answer.get(action) or {}
    if key in done:
        return done[key] or {}
    failed = (answer.get("not" + action[0].upper() + action[1:]) or {}).get(key)
    if failed:
        raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")), 0, failed)
    raise JmapError("missing", f"The mail server didn't say what happened to {key}")


def as_set(values: Sequence[str]) -> dict[str, bool]:
    """A JMAP set: {"a": true, "b": true}."""
    return {v: True for v in values}


def as_list(values: Sequence[Any]) -> dict[str, Any]:
    """Stalwart's management lists: {"0": first, "1": second}."""
    return {str(i): v for i, v in enumerate(values)}
