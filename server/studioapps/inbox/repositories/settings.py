"""Install-wide (or account-wide) settings, stored as one JSON value per group."""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from ..db import now

DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class Business(BaseModel):
    name: str = Field(default="", max_length=200)


class MailDomain(BaseModel):
    """The business's email domain: what comes after the @ in everyone's address."""

    domain: str = Field(default="", max_length=253, examples=["yourbakery.com.au"])
    server_domain_id: str = Field(default="", max_length=60)
    """The mail server's id for it, once it's been added there."""

    @field_validator("domain")
    @classmethod
    def _domain(cls, value: str) -> str:
        value = value.strip().lower().removeprefix("@")
        if value and not DOMAIN.match(value):
            raise ValueError("Use just the domain, like yourbakery.com.au")
        return value


class Relay(BaseModel):
    """The sending provider's SMTP server, which all mail leaves through (Inbox never sends
    straight to other servers). Behind StudioHub this comes from the hub's Business settings
    when it sends them; here it can always be set too, so Inbox also runs on its own."""

    host: str = Field(default="", max_length=253)
    port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "tls", "none"] = "starttls"
    username: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=500)
    from_hub: bool = False
    """True when StudioHub's Business settings supplied it (shown locked)."""

    @property
    def configured(self) -> bool:
        return bool(self.host)


class Mailboxes(BaseModel):
    default_quota_gb: float = Field(default=5, ge=0.5, le=1000)
    """5 GB by default (design §5); the Owner can change it, and any one mailbox's."""
    forward_days: int = Field(default=90, ge=1, le=3650)
    """How long a deleted person's mail is forwarded before their mailbox goes."""
    phones: bool = True
    """Phones and mail apps (IMAP and SMTP submission). On by default (design §6a)."""


class DnsProvider(BaseModel):
    """Optional: lets Inbox add the DNS records itself (Cloudflare's API)."""

    cloudflare_token: str = Field(default="", max_length=200)

    @property
    def configured(self) -> bool:
        return bool(self.cloudflare_token)


class Legal(BaseModel):
    """Where the sign-in page's Terms and Privacy policy links go. Empty: the website's /terms and
    /privacy when Inbox serves one (website.py), else no link."""

    terms_url: str = Field(default="", max_length=500, pattern=r"^(https?://\S+)?$")
    privacy_url: str = Field(default="", max_length=500, pattern=r"^(https?://\S+)?$")


class EmailLook(BaseModel):
    """Who Inbox's emails are from (the business's name, or this), and where replies go
    (Owner > Email designs)."""

    sender_name: str = Field(default="", max_length=100)
    reply_to: str = Field(default="", max_length=320)
    always_dark: bool = False
    """Every email goes out dark, whatever the reader's mail app is set to. Off: each comes in
    light and dark, and the mail app picks."""


GROUPS: dict[str, type[BaseModel]] = {
    "business": Business,
    "mail": MailDomain,
    "relay": Relay,
    "mailboxes": Mailboxes,
    "dns": DnsProvider,
    "legal": Legal,
    "email_look": EmailLook,
}

SECRETS: dict[str, tuple[str, ...]] = {"relay": ("password",), "dns": ("cloudflare_token",)}
"""Fields never sent back to the browser; it's told only whether each one is set."""


def get_group[M: BaseModel](conn: sqlite3.Connection, key: str, model: type[M]) -> M:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return model.model_validate(json.loads(row["value"])) if row else model()


def put_group(conn: sqlite3.Connection, key: str, value: BaseModel) -> None:
    _put(conn, key, value.model_dump(mode="json"))


def _put(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, json.dumps(value), now()),
    )


def get_value(conn: sqlite3.Connection, key: str) -> Any:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else None


def put_value(conn: sqlite3.Connection, key: str, value: Any) -> None:
    _put(conn, key, value)


def public(key: str, value: BaseModel) -> dict[str, Any]:
    """A group as the browser may see it: secrets replaced by whether they're set."""
    data = value.model_dump(mode="json")
    for name in SECRETS.get(key, ()):
        data[f"{name}_set"] = bool(data.get(name))
        data.pop(name, None)
    return data


def event(conn: sqlite3.Connection, kind: str, text: str) -> None:
    """Something the Owner may want to look back on (Settings > Activity)."""
    conn.execute("INSERT INTO events (kind, text, created_at) VALUES (?, ?, ?)", (kind, text, now()))
