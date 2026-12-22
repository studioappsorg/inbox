"""Inbox's own email to addresses outside it: invitations, password resets and the My Vault
export link. In the business's look (emaillook.py), from postmaster@ the business's domain,
through the business's sending: Inbox's relay (Settings > Sending) or, behind StudioHub, the hub's.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any

from studioapps.mail import Message

from . import emaillook
from .config import Settings
from .repositories import settings as stored

log = logging.getLogger("inbox")


@dataclass
class WithPictures(Message):
    """A message with pictures shown in its HTML (the logo), carried in the email itself."""

    pictures: tuple[Any, ...] = ()

    def to_email(self) -> EmailMessage:
        msg = super().to_email()
        add_pictures(msg, self.pictures)
        return msg


def add_pictures(msg: EmailMessage, pictures: tuple[Any, ...]) -> None:
    """Put each picture beside the HTML part (multipart/related), for cid: to find."""
    page = msg.get_body(preferencelist=("html",))
    if page is None:
        return
    for picture in pictures:
        main, _, sub = picture.mime.partition("/")
        page.add_related(
            picture.data, maintype=main, subtype=sub, cid=f"<{picture.cid}>", disposition="inline"
        )


def can_send(settings: Settings, conn: sqlite3.Connection) -> bool:
    """Whether email to outside addresses can go out at all."""
    if stored.get_group(conn, "relay", stored.Relay).configured:
        return True
    return bool(settings.hub and settings.hub_url and settings.app_credential)


def send(
    settings: Settings, conn: sqlite3.Connection, to: str, subject: str, text: str, *, button: str = "Open"
) -> bool:
    """Send one email in the plain look (a test of the sending settings). False (logged) when it
    couldn't be sent, or sending isn't set up. Inbox's own emails go through email_design.send."""
    look = emaillook.look(conn)
    return _send(
        settings,
        conn,
        to,
        subject,
        text,
        emaillook.page(look, text, button=button),
        look.name or "Inbox",
        None,
    )


def send_rendered(
    settings: Settings,
    conn: sqlite3.Connection,
    to: str,
    rendered: Any,
    *,
    from_name: str,
    reply_to: str | None,
) -> bool:
    """Send an email made from one of the owner's templates (email_design.Rendered)."""
    return _send(
        settings,
        conn,
        to,
        rendered.subject,
        rendered.text,
        rendered.html,
        from_name,
        reply_to,
        rendered.pictures,
    )


def _send(
    settings: Settings,
    conn: sqlite3.Connection,
    to: str,
    subject: str,
    text: str,
    page: str,
    from_name: str,
    reply_to: str | None,
    pictures: tuple[Any, ...] = (),
) -> bool:
    from studioapps.mail import HubSender, MailError, SmtpSender

    domain = stored.get_group(conn, "mail", stored.MailDomain).domain or "localhost"
    message = WithPictures(
        to=to, subject=subject, text=text, html=page,
        from_name=from_name, from_email=f"postmaster@{domain}", reply_to=reply_to or "",
        pictures=pictures,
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
