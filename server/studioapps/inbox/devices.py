"""Phones and mail apps (decided 10 Dec 2026: in v1, design §6a).

Phones connect straight to the mail server: IMAP on 993 to read, SMTP submission on 587 (or 465)
to send, through the same provider as web mail. They never use the StudioHub password: each
device gets its own app password, made by the mail server, shown once, and revocable on its own.

Setting one up:
- iPhone and Mac: a configuration profile (.mobileconfig) that fills in everything.
- Android and others: a QR code that opens a page on the phone with the settings, each with a
  copy button, or the same settings on screen.
- Most apps also find the settings themselves from the address (autoconfig and autodiscover,
  served from mail.<domain>, below).
"""

from __future__ import annotations

import html
import io
import plistlib
import secrets
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import segno

from . import mailboxes
from .config import Settings
from .db import now, transaction
from .errors import ProblemError, not_found
from .ids import new_id
from .server import MailServer
from .stalwart.client import JmapError, MailServerDown, set_result

KINDS = ("iphone", "android", "mac", "windows", "other")
SETUP_LIFETIME = 15 * 60  # seconds a set-up link (QR code, profile) works


@dataclass(frozen=True, slots=True)
class Setup:
    address: str
    name: str
    password: str
    expires: float
    business: str = ""


class SetupLinks:
    """One-time links for a phone being set up, kept in memory only: the app password never
    touches the disk, and a restart just means making the link again."""

    def __init__(self) -> None:
        self._items: dict[str, Setup] = {}
        self._lock = threading.Lock()

    def add(self, setup: Setup) -> str:
        token = secrets.token_urlsafe(24)
        with self._lock:
            moment = time.time()
            self._items = {k: v for k, v in self._items.items() if v.expires > moment}
            self._items[token] = setup
        return token

    def get(self, token: str) -> Setup | None:
        with self._lock:
            found = self._items.get(token)
            if found and found.expires > time.time():
                return found
            return None


def server_settings(settings: Settings, address: str) -> dict[str, Any]:
    host = settings.mail_hostname
    p = settings.ports
    return {
        "username": address,
        "incoming": {"protocol": "IMAP", "host": host, "port": p.public_imaps, "security": "SSL/TLS"},
        "outgoing": {"protocol": "SMTP", "host": host, "port": p.public_submission, "security": "STARTTLS"},
        "outgoing_alt": {
            "protocol": "SMTP",
            "host": host,
            "port": p.public_submissions,
            "security": "SSL/TLS",
        },
        # Through Inbox to the mail server (dav.py): files for Finder and Explorer, calendars and
        # address books for phones' own apps.
        "files": f"https://{host}/dav/file/{address}/",
        "calendars": f"https://{host}/dav/cal/{address}/",
        "contacts": f"https://{host}/dav/card/{address}/",
    }


def listed(conn: sqlite3.Connection, mailbox_id: str) -> list[dict[str, Any]]:
    return [
        {"id": r["id"], "label": r["label"], "kind": r["kind"], "created_at": r["created_at"]}
        for r in conn.execute(
            "SELECT * FROM devices WHERE mailbox_id = ? ORDER BY created_at DESC", (mailbox_id,)
        ).fetchall()
    ]


def create(
    server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, label: str, kind: str
) -> dict[str, Any]:
    """A new app password for one device. The password is in the answer once, never again."""
    if row["status"] != "active":
        raise ProblemError(409, "mailbox-off", "This mailbox is switched off", None)
    if kind not in KINDS:
        kind = "other"
    try:
        answer = mailboxes.login(server, conn, row).one(
            "x:AppPassword/set", {"create": {"p": {"description": label}}}
        )
        made = set_result(answer, "p")
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    device_id = new_id("device")
    with transaction(conn):
        conn.execute(
            "INSERT INTO devices (id, mailbox_id, server_id, label, kind, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (device_id, row["id"], str(made["id"]), label, kind, now()),
        )
    return {"id": device_id, "label": label, "kind": kind, "password": made["secret"]}


def revoke(server: MailServer, conn: sqlite3.Connection, row: sqlite3.Row, device_id: str) -> None:
    device = conn.execute(
        "SELECT * FROM devices WHERE id = ? AND mailbox_id = ?", (device_id, row["id"])
    ).fetchone()
    if device is None:
        raise not_found("Device", device_id)
    try:
        mailboxes.login(server, conn, row).one("x:AppPassword/set", {"destroy": [device["server_id"]]})
    except (JmapError, MailServerDown) as exc:
        raise mailboxes.problem_from(exc) from None
    with transaction(conn):
        conn.execute("DELETE FROM devices WHERE id = ?", (device_id,))


# ---------------------------------------------------------------------------- iPhone and Mac


def mobileconfig(settings: Settings, address: str, name: str, password: str, business: str) -> bytes:
    """An Apple configuration profile with the mail account, the calendars (CalDAV) and the
    contacts (CardDAV), both through Inbox's /dav/ (dav.py), in it, password included, so the phone needs nothing typed. Unsigned:
    the phone says "Not verified", which is normal for profiles like this."""
    host = settings.mail_hostname
    p = settings.ports
    account = {
        "PayloadType": "com.apple.mail.managed",
        "PayloadVersion": 1,
        "PayloadIdentifier": f"inbox.{host}.mail.{uuid.uuid4()}",
        "PayloadUUID": str(uuid.uuid4()).upper(),
        "PayloadDisplayName": address,
        "EmailAccountDescription": f"{business or 'Work'} email",
        "EmailAccountName": name or address,
        "EmailAccountType": "EmailTypeIMAP",
        "EmailAddress": address,
        "IncomingMailServerAuthentication": "EmailAuthPassword",
        "IncomingMailServerHostName": host,
        "IncomingMailServerPortNumber": p.public_imaps,
        "IncomingMailServerUseSSL": True,
        "IncomingMailServerUsername": address,
        "IncomingPassword": password,
        "OutgoingMailServerAuthentication": "EmailAuthPassword",
        "OutgoingMailServerHostName": host,
        "OutgoingMailServerPortNumber": p.public_submission,
        "OutgoingMailServerUseSSL": True,
        "OutgoingMailServerUsername": address,
        "OutgoingPassword": password,
        "OutgoingPasswordSameAsIncomingPassword": True,
        "SMIMEEnabled": False,
        "allowMailDrop": True,
    }
    calendars = {
        "PayloadType": "com.apple.caldav.account",
        "PayloadVersion": 1,
        "PayloadIdentifier": f"inbox.{host}.caldav.{uuid.uuid4()}",
        "PayloadUUID": str(uuid.uuid4()).upper(),
        "PayloadDisplayName": f"{business or 'Work'} calendars",
        "CalDAVAccountDescription": f"{business or 'Work'} calendars",
        "CalDAVHostName": host,
        "CalDAVPort": 443,
        "CalDAVUseSSL": True,
        "CalDAVUsername": address,
        "CalDAVPassword": password,
        "CalDAVPrincipalURL": f"https://{host}/dav/pal/{quote(address)}/",
    }
    contacts = {
        "PayloadType": "com.apple.carddav.account",
        "PayloadVersion": 1,
        "PayloadIdentifier": f"inbox.{host}.carddav.{uuid.uuid4()}",
        "PayloadUUID": str(uuid.uuid4()).upper(),
        "PayloadDisplayName": f"{business or 'Work'} contacts",
        "CardDAVAccountDescription": f"{business or 'Work'} contacts",
        "CardDAVHostName": host,
        "CardDAVPort": 443,
        "CardDAVUseSSL": True,
        "CardDAVUsername": address,
        "CardDAVPassword": password,
        "CardDAVPrincipalURL": f"https://{host}/dav/pal/{quote(address)}/",
    }
    profile = {
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": f"inbox.{host}.{uuid.uuid4()}",
        "PayloadUUID": str(uuid.uuid4()).upper(),
        "PayloadDisplayName": f"{business or 'Work'} email: {address}",
        "PayloadDescription": "Adds your work email to Mail, your calendars to Calendar, and your contacts to Contacts.",
        "PayloadOrganization": business or host,
        "PayloadRemovalDisallowed": False,
        "PayloadContent": [account, calendars, contacts],
    }
    return plistlib.dumps(profile)


def qr_svg(text: str) -> str:
    out = io.BytesIO()
    segno.make(text, error="m").save(out, kind="svg", scale=5, border=2, dark="#1d2433", light="#ffffff")
    return out.getvalue().decode()


def phone_page(settings: Settings, setup: Setup, profile_url: str) -> str:
    """What the QR code opens on the phone: the settings with copy buttons, and the iPhone
    profile. Plain HTML, no scripts from anywhere else."""
    s = server_settings(settings, setup.address)

    def row(label: str, value: str) -> str:
        v = html.escape(value)
        return (
            f'<div class="r"><span>{html.escape(label)}</span><code>{v}</code>'
            f"<button onclick=\"navigator.clipboard.writeText('{v}');this.textContent='Copied'\">Copy</button></div>"
        )

    rows = "".join(
        [
            row("Email address", setup.address),
            row("Password", setup.password),
            row("Incoming (IMAP) server", s["incoming"]["host"]),
            row("Incoming port", f"{s['incoming']['port']} (SSL/TLS)"),
            row("Outgoing (SMTP) server", s["outgoing"]["host"]),
            row("Outgoing port", f"{s['outgoing']['port']} (STARTTLS)"),
            row("Username (both)", setup.address),
            row("Calendars (CalDAV) address", s["calendars"]),
        ]
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Set up your email</title>
<style>body{{font:16px system-ui,sans-serif;margin:0;padding:20px;background:#f6f3ec;color:#1d2433}}
h1{{font-size:22px}}.r{{display:grid;grid-template-columns:1fr auto;gap:2px 8px;padding:10px 0;border-bottom:1px solid #ddd}}
.r span{{grid-column:1/3;font-size:13px;color:#555}}code{{font-size:15px;word-break:break-all}}
button,.b{{font:inherit;padding:6px 12px;border-radius:8px;border:1px solid #2f5d8a;background:#fff;color:#2f5d8a}}
.b{{display:block;text-align:center;background:#2f5d8a;color:#fff;text-decoration:none;padding:12px;margin:16px 0}}
@media(prefers-color-scheme:dark){{body{{background:#141b2b;color:#e8ecf3}}.r span{{color:#aab}}button{{background:#141b2b}}}}</style>
</head><body><h1>Set up {html.escape(setup.address)}</h1>
<p><strong>iPhone or iPad:</strong> tap below, then open Settings and tap <em>Profile Downloaded</em>, then Install.</p>
<a class="b" href="{html.escape(profile_url)}">Add to iPhone</a>
<p><strong>Android and other phones:</strong> in your mail app choose <em>Add account</em>, then <em>Other</em> or
<em>IMAP</em>, and use these. For calendars, add a CalDAV account (on Android, with the free
DAVx⁵ app) with the same address and password and the calendars address.</p>{rows}
<p style="font-size:13px;color:#777">This page stops working 15 minutes after it was made.</p></body></html>"""


# ---------------------------------------------------------------------------- autoconfig


def thunderbird_autoconfig(settings: Settings, domain: str) -> str:
    """Thunderbird's (and many others') autoconfig, at
    https://autoconfig.<domain>/mail/config-v1.1.xml."""
    host = html.escape(settings.mail_hostname)
    p = settings.ports
    d = html.escape(domain)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<clientConfig version="1.1">
  <emailProvider id="{d}">
    <domain>{d}</domain>
    <displayName>{d} email</displayName>
    <incomingServer type="imap">
      <hostname>{host}</hostname><port>{p.public_imaps}</port><socketType>SSL</socketType>
      <authentication>password-cleartext</authentication><username>%EMAILADDRESS%</username>
    </incomingServer>
    <outgoingServer type="smtp">
      <hostname>{host}</hostname><port>{p.public_submission}</port><socketType>STARTTLS</socketType>
      <authentication>password-cleartext</authentication><username>%EMAILADDRESS%</username>
    </outgoingServer>
  </emailProvider>
</clientConfig>
"""


def outlook_autodiscover(settings: Settings, address: str) -> str:
    """Outlook's autodiscover answer (POX), at https://autodiscover.<domain>/autodiscover/autodiscover.xml."""
    host = html.escape(settings.mail_hostname)
    p = settings.ports
    a = html.escape(address)
    return f"""<?xml version="1.0" encoding="utf-8"?>
<Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006">
  <Response xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a">
    <Account>
      <AccountType>email</AccountType><Action>settings</Action>
      <Protocol><Type>IMAP</Type><Server>{host}</Server><Port>{p.public_imaps}</Port><SSL>on</SSL><LoginName>{a}</LoginName><SPA>off</SPA><AuthRequired>on</AuthRequired></Protocol>
      <Protocol><Type>SMTP</Type><Server>{host}</Server><Port>{p.public_submission}</Port><Encryption>TLS</Encryption><LoginName>{a}</LoginName><SPA>off</SPA><AuthRequired>on</AuthRequired></Protocol>
    </Account>
  </Response>
</Autodiscover>
"""
