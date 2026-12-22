"""Inbox's emails, each a template the owner can change (Owner > Email designs), as in
AstrologyStudio: a subject and a body in a small markup,

    Paragraphs, separated by a blank line.   **bold**   *italic*   [link text](https://…)
    [[Button text|{link}]]   (a button, on a line of its own)

and {placeholders}, filled in when the email goes. Values are escaped, and markup in a value
does nothing, so a name like "<b>Ann</b>" or "[[x|https://evil]]" is just text. Every email is
HTML (table-based, inline CSS, 600 px wide) with a plain-text version alongside.

The look every email shares: the logo and accent colour (Owner > Business), and the sender's
name, reply-to address and footer (Owner > Email designs), with the business's name and address
under the footer. No row in email_templates means the built-in wording, so upgrades can improve it.

Sent emails go out through the business's sending (outbound.py); notices to someone here are
placed straight in their Inbox (notices.py).
"""

# ruff: noqa: E501  (the email's HTML reads best a tag to a line)
from __future__ import annotations

import dataclasses
import html
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from studioapps.settings import Branding, SettingsStore

from . import emaillook
from .config import Settings
from .db import now
from .repositories import settings as stored

SUBJECT_MAX = 150
BODY_MAX = 5000


@dataclass(frozen=True, slots=True)
class Template:
    key: str
    label: str
    placeholders: tuple[str, ...]
    required: tuple[str, ...]
    subject: str
    body: str
    to: str
    """Who gets it, in words, for the list."""


TEMPLATES: dict[str, Template] = {
    t.key: t
    for t in (
        Template(
            "invite",
            "Invitation to a new address",
            ("name", "address", "link", "expires", "site"),
            ("link",),
            "Your new email address at {site}",
            "Hello {name},\n\nYou've been given an email address at {site}: **{address}**.\n\nChoose a"
            " password to start using it:\n\n[[Choose my password|{link}]]\n\nThen sign in with {address}"
            " and that password. The link works once, until {expires}.",
            "Someone invited, at their address outside Inbox",
        ),
        Template(
            "password_reset",
            "Reset your password",
            ("name", "email", "link", "expires", "site"),
            ("link",),
            "Reset your {site} password",
            "Hello {name},\n\nSomeone (probably you) asked to reset the password for {email}. To choose a"
            " new one:\n\n[[Choose a new password|{link}]]\n\nThe link works once, until {expires}. If this"
            " wasn't you, ignore this email: your password stays as it is.",
            "The person, at their recovery address",
        ),
        Template(
            "vault_export",
            "Take your passwords with you",
            ("name", "link", "until", "site"),
            ("link",),
            "Take your passwords with you",
            "Hello {name},\n\nYour mailbox at {site} is closing on {until}. The passwords you kept in"
            " My Vault go with it, so here's a one-off link to take them with you:\n\n[[Take my passwords|{link}]]\n\n"
            "Open it and enter your My Vault passphrase: your passwords are opened on your own device and"
            " saved as a file you can import into another password manager. Nobody at {site} can open"
            " them.\n\nThe link works once, until your mailbox closes.",
            "Someone leaving, at their address outside Inbox",
        ),
        Template(
            "mailbox_full",
            "Your mailbox is nearly full",
            ("name", "percent", "size", "site"),
            (),
            "Your mailbox is {percent}% full",
            "Hello {name},\n\nYour mailbox is {percent}% full ({size}). When it's full, new mail can't"
            " arrive.\n\nEmpty Deleted and Junk, or delete old mail with big attachments. If you need more"
            " room, ask an owner.",
            "The person, in their own Inbox",
        ),
        Template(
            "mailbox_deleting",
            "A leaver's mailbox will be deleted",
            ("address", "date", "site"),
            ("address",),
            "{address} will be deleted on {date}",
            "The mailbox **{address}** belonged to someone who has left. Its new mail is being forwarded,"
            " and it will be deleted, with all its mail, on {date}.\n\nTo keep a copy, open Owner >"
            " Mailboxes and press Export. To keep the mailbox longer, press Keep longer.",
            "Owners, in their own Inbox",
        ),
    )
}

SAMPLE = {
    "name": "Ruby Walsh",
    "address": "ruby@example.com",
    "email": "ruby@example.com",
    "link": "https://inbox.example.com/welcome#sample",
    "expires": "29 Dec 2026, 10:30 UTC",
    "until": "22 Mar 2027",
    "percent": "85",
    "size": "5 GB",
    "date": "22 Mar 2027",
}

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


# ---------------------------------------------------------------------------
# The look and the stored templates


def look_settings(conn: sqlite3.Connection) -> stored.EmailLook:
    return stored.get_group(conn, "email_look", stored.EmailLook)


def template(conn: sqlite3.Connection, key: str) -> dict[str, Any]:
    base = TEMPLATES[key]
    row = conn.execute("SELECT * FROM email_templates WHERE key = ?", (key,)).fetchone()
    return {
        "key": key,
        "label": base.label,
        "to": base.to,
        "placeholders": list(base.placeholders),
        "required": list(base.required),
        "subject": row["subject"] if row else base.subject,
        "body": row["body"] if row else base.body,
        "customised": row is not None,
        "updated_at": row["updated_at"] if row else None,
    }


def problems(key: str, subject: str, body: str) -> list[str]:
    """What's wrong with a template, in words (empty: it's fine)."""
    base = TEMPLATES[key]
    found: list[str] = []
    if not subject.strip():
        found.append("The subject can't be empty.")
    if len(subject) > SUBJECT_MAX:
        found.append(f"The subject can be at most {SUBJECT_MAX} characters.")
    if "\n" in subject:
        found.append("The subject must be one line.")
    if not body.strip():
        found.append("The body can't be empty.")
    if len(body) > BODY_MAX:
        found.append(f"The body can be at most {BODY_MAX:,} characters.")
    used = set(_PLACEHOLDER.findall(subject + "\n" + body))
    unknown = sorted(used - set(base.placeholders))
    if unknown:
        valid = ", ".join("{" + p + "}" for p in base.placeholders)
        found.append(f"Unknown: {', '.join('{' + u + '}' for u in unknown)}. This email can use {valid}.")
    missing = [p for p in base.required if p not in used]
    if missing:
        found.append(f"It must include {', '.join('{' + p + '}' for p in missing)}.")
    if re.search(r"<[a-zA-Z/!]", body):
        found.append(
            "HTML isn't allowed in the body: use **bold**, *italic*, [text](link) and [[Button|link]]."
        )
    return found


def save_template(conn: sqlite3.Connection, key: str, subject: str, body: str) -> None:
    conn.execute(
        "INSERT INTO email_templates (key, subject, body, updated_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (key) DO UPDATE SET subject = excluded.subject, body = excluded.body,"
        " updated_at = excluded.updated_at",
        (key, subject, body, now()),
    )


def reset_template(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM email_templates WHERE key = ?", (key,))


# ---------------------------------------------------------------------------
# Rendering


def _marked(text: str, values: dict[str, str]) -> tuple[str, list[str]]:
    """Placeholders swapped for markers that markup can't touch; the values, in order."""
    found: list[str] = []

    def swap(match: re.Match[str]) -> str:
        found.append(values.get(match.group(1), ""))
        return f"\x00{len(found) - 1}\x00"

    return _PLACEHOLDER.sub(swap, text), found


def _unmark(text: str, found: list[str], escape: bool) -> str:
    return re.sub(
        "\x00(\\d+)\x00",
        lambda m: html.escape(found[int(m.group(1))]) if escape else found[int(m.group(1))],
        text,
    )


def _safe_url(url: str) -> str | None:
    url = url.strip()
    return url if re.match(r"https?://", url) or url.startswith("mailto:") else None


def _inline_html(text: str, found: list[str], link_colour: str) -> str:
    """One paragraph's text: escaped, then **bold**, *italic* and [text](url)."""
    out = html.escape(text, quote=False)

    def link(m: re.Match[str]) -> str:
        url = _safe_url(_unmark(html.unescape(m.group(2)), found, False))
        label = m.group(1)
        if url is None:
            return label
        return (
            f'<a href="{html.escape(url)}" style="color:{link_colour};text-decoration:underline">{label}</a>'
        )

    out = re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", link, out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"<em>\1</em>", out)
    return _unmark(out, found, True)


def _inline_text(text: str, found: list[str]) -> str:
    out = re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", lambda m: f"{m.group(1)} ({m.group(2)})", text)
    out = re.sub(r"\*\*(.+?)\*\*", r"\1", out)
    out = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"\1", out)
    return _unmark(out, found, False)


_BUTTON = re.compile(r"^\[\[([^|\]]+)\|([^\]]+)\]\]$")


@dataclass(frozen=True, slots=True)
class Picture:
    """A picture carried in the email itself, shown where the HTML says cid:<cid>."""

    cid: str
    data: bytes
    mime: str


@dataclass(frozen=True, slots=True)
class Rendered:
    subject: str
    text: str
    html: str
    pictures: tuple[Picture, ...] = ()


@dataclass(frozen=True, slots=True)
class Brand:
    name: str
    accent: str
    logo: str
    footer: tuple[str, ...]
    site_url: str
    logo_dark: str = ""
    """For dark backgrounds: shown in the dark preview (mail apps get the light one)."""


def _palette(dark: bool) -> dict[str, str]:
    if dark:
        return {"page": "#111318", "card": "#1c1f26", "ink": "#e8e9ee", "muted": "#9aa0ad", "line": "#2c303a"}
    return {"page": "#f4f4f7", "card": "#ffffff", "ink": "#1f2330", "muted": "#6b7080", "line": "#e5e6eb"}


def brand(conn: sqlite3.Connection, settings: Settings) -> Brand:
    look = emaillook.look(conn)
    sender = look_settings(conn).sender_name.strip()
    return Brand(
        name=sender or look.name or "Inbox",
        accent=look.accent,
        logo=look.logo,
        footer=look.footer,
        site_url=settings.site_url or settings.public_url,
        logo_dark=_dark_logo(conn),
    )


def _dark_logo(conn: sqlite3.Connection) -> str:
    try:
        store = SettingsStore(conn)
        store.create()
        found: Branding = store.get("branding")
    except Exception:  # an install that's never had shared settings
        return ""
    return "" if found.logo_dark.lower().endswith(".svg") else found.logo_dark


def render_parts(subject: str, body: str, values: dict[str, str], b: Brand, dark: bool = False) -> Rendered:
    colours = _palette(dark)
    accent = b.accent
    light_accent = emaillook.ink(accent) != "#ffffff"
    link_colour = (colours["ink"] if not dark else accent) if light_accent else accent
    marked, found = _marked(body.replace("\r\n", "\n"), values)
    blocks = [x.strip() for x in re.split(r"\n\s*\n", marked) if x.strip()]
    html_blocks: list[str] = []
    text_blocks: list[str] = []
    for block in blocks:
        button = _BUTTON.match(block)
        if button:
            label_html = _inline_html(button.group(1), found, link_colour)
            url = _safe_url(_unmark(button.group(2), found, False))
            label_text = _inline_text(button.group(1), found)
            if url is None:
                html_blocks.append(f'<p style="margin:0 0 16px">{label_html}</p>')
                text_blocks.append(label_text)
                continue
            html_blocks.append(
                '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 20px"><tr>'
                f'<td style="border-radius:8px;background:{accent}">'
                f'<a href="{html.escape(url)}" style="display:inline-block;padding:12px 22px;'
                f'color:{emaillook.ink(accent)};font-weight:600;text-decoration:none;border-radius:8px">'
                f"{label_html}</a></td></tr></table>"
            )
            text_blocks.append(f"{label_text}: {url}")
            continue
        lines = block.split("\n")
        joined = "<br>".join(_inline_html(line, found, link_colour) for line in lines)
        html_blocks.append(f'<p style="margin:0 0 16px">{joined}</p>')
        text_blocks.append("\n".join(_inline_text(line, found) for line in lines))

    subject_marked, subject_found = _marked(subject, values)
    filled_subject = " ".join(_unmark(subject_marked, subject_found, False).split())
    logo = (b.logo_dark or b.logo) if dark else b.logo
    # Only a logo for dark backgrounds: shown on a dark band, so the email still has the logo.
    band = ""
    if not logo and b.logo_dark:
        logo, band = b.logo_dark, ";background:#1f2330;border-radius:8px 8px 0 0"
    header = (
        f'<img src="{html.escape(logo)}" alt="{html.escape(b.name)}" style="max-height:48px;max-width:240px;border:0">'
        if logo
        else f'<span style="font-size:18px;font-weight:700;color:{colours["ink"]}">{html.escape(b.name)}</span>'
    )
    footer_html = "<br>".join(_inline_html(line, [], colours["muted"]) for line in b.footer)
    footer_html += ("<br>" if footer_html else "") + (
        f'<a href="{html.escape(b.site_url)}" style="color:{colours["muted"]}">{html.escape(b.site_url)}</a>'
    )
    font = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
    document = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f'<meta name="color-scheme" content="{"dark" if dark else "light"}"><title>{html.escape(filled_subject)}</title></head>'
        f'<body style="margin:0;padding:0;background:{colours["page"]}">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{colours["page"]}">'
        '<tr><td align="center" style="padding:24px 12px">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;'
        f'background:{colours["card"]};border:1px solid {colours["line"]};border-top:4px solid {accent};border-radius:12px">'
        f'<tr><td style="padding:24px 28px {"20px" if band else "8px"};font-family:{font}{band}">{header}</td></tr>'
        f'<tr><td style="padding:12px 28px 8px;font:16px/1.55 {font};color:{colours["ink"]}">'
        f"{''.join(html_blocks)}</td></tr>"
        f'<tr><td style="padding:16px 28px 24px;border-top:1px solid {colours["line"]};font:13px/1.5 {font};'
        f'color:{colours["muted"]}">{footer_html}</td></tr>'
        "</table></td></tr></table></body></html>"
    )
    text = "\n\n".join(text_blocks)
    footer_plain = "\n".join(_inline_text(line, []) for line in b.footer)
    text += "\n\n--\n" + (footer_plain + "\n" if footer_plain else "") + b.site_url + "\n"
    return Rendered(filled_subject, text, document)


def render(
    conn: sqlite3.Connection,
    settings: Settings,
    key: str,
    values: dict[str, str],
    *,
    dark: bool = False,
    subject: str | None = None,
    body: str | None = None,
    carry_logo: bool = False,
) -> Rendered:
    """`key`'s email with these values (or with a subject and body being tried out).

    `carry_logo`: the logo goes in the email itself (cid:), so it shows straight away: most mail
    apps, Inbox's own among them, hold back pictures fetched from elsewhere until asked."""
    found = template(conn, key)
    b = brand(conn, settings)
    filled = {"site": b.name, **values}
    pictures: tuple[Picture, ...] = ()
    if carry_logo:
        picture = _logo_picture(conn, b.logo or b.logo_dark)
        if picture:
            carried = f"cid:{picture.cid}"
            b = dataclasses.replace(b, logo=carried) if b.logo else dataclasses.replace(b, logo_dark=carried)
            pictures = (picture,)
    rendered = render_parts(
        subject if subject is not None else found["subject"],
        body if body is not None else found["body"],
        filled,
        b,
        dark,
    )
    return dataclasses.replace(rendered, pictures=pictures)


def _logo_picture(conn: sqlite3.Connection, url: str) -> Picture | None:
    """The logo's picture, when it's one kept here (Owner > Business), not one elsewhere."""
    from . import branding

    name = url.rsplit("/p/logo/", 1)[-1] if "/p/logo/" in url else ""
    row = branding.logo_file(conn, name) if name else None
    if row is None:
        return None
    return Picture(f"logo.{name}@inbox", bytes(row["data"]), str(row["type"]))


def send(settings: Settings, conn: sqlite3.Connection, key: str, to: str, values: dict[str, str]) -> bool:
    """Email `key`'s email to an address outside Inbox. False (logged) when it couldn't go."""
    from . import outbound

    # The logo travels in the email when Inbox sends it itself; through StudioHub's sending it's a link.
    own = stored.get_group(conn, "relay", stored.Relay).configured
    rendered = render(conn, settings, key, values, carry_logo=own)
    look = look_settings(conn)
    return outbound.send_rendered(
        settings, conn, to, rendered, from_name=brand(conn, settings).name, reply_to=look.reply_to or None
    )
