"""Inbox's own email to addresses outside it: invitations, password resets and the My Vault
export link. In the business's look (emaillook.py), from postmaster@ the business's domain,
through the business's sending: Inbox's relay (Settings > Sending) or, behind StudioHub, the hub's.
"""

from __future__ import annotations

import logging
import sqlite3

from . import emaillook
from .config import Settings
from .repositories import settings as stored

log = logging.getLogger("inbox")


def can_send(settings: Settings, conn: sqlite3.Connection) -> bool:
    """Whether email to outside addresses can go out at all."""
    if stored.get_group(conn, "relay", stored.Relay).configured:
        return True
    return bool(settings.hub and settings.hub_url and settings.app_credential)


def send(
    settings: Settings, conn: sqlite3.Connection, to: str, subject: str, text: str, *, button: str = "Open"
) -> bool:
    """Send one email. False (logged) when it couldn't be sent, or sending isn't set up."""
    from studioapps.mail import HubSender, MailError, Message, SmtpSender

    look = emaillook.look(conn)
    domain = stored.get_group(conn, "mail", stored.MailDomain).domain or "localhost"
    business = look.name or "Inbox"
    message = Message(
        to=to, subject=subject, text=text, html=emaillook.page(look, text, button=button),
        from_name=f"{business} Inbox", from_email=f"postmaster@{domain}",
    )  # fmt: skip
    relay = stored.get_group(conn, "relay", stored.Relay)
    try:
        if relay.configured:
            SmtpSender(relay.host, relay.port, relay.security, relay.username, relay.password).send(message)
        elif settings.hub and settings.hub_url and settings.app_credential:
            HubSender(settings.hub_url, "inbox", settings.account_name or "", settings.app_credential).send(
                message
            )
        else:
            log.warning("Couldn't send %r to %s: sending isn't set up", subject, to)
            return False
    except MailError as exc:
        log.warning("Couldn't send %r to %s: %s", subject, to, exc)
        return False
    return True
