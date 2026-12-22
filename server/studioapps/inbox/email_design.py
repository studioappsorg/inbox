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
import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

from studioapps.settings import Branding, SettingsStore

from . import emaillook
from .config import Settings
from .db import now, transaction
from .repositories import settings as stored

log = logging.getLogger("inbox")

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


def always_dark(conn: sqlite3.Connection) -> bool:
    return look_settings(conn).always_dark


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
    """For light backgrounds: the usual one."""
    footer: tuple[str, ...]
    site_url: str
    logo_dark: str = ""
    """For dark backgrounds: shown when the reader's mail app is dark."""


PALETTES = {
    "light": {"page": "#f4f4f7", "card": "#ffffff", "ink": "#1f2330", "muted": "#6b7080", "line": "#e5e6eb"},
    "dark": {"page": "#111318", "card": "#1c1f26", "ink": "#e8e9ee", "muted": "#9aa0ad", "line": "#2c303a"},
}
BAND = {"light": "#ffffff", "dark": "#1f2330"}
"""Behind a logo made for the other kind of background, when there's no logo for this one."""


def brand(conn: sqlite3.Connection, settings: Settings) -> Brand:
    look = emaillook.look(conn)
    sender = look_settings(conn).sender_name.strip()
    light, dark = _logos(conn)
    return Brand(
        name=sender or look.name or "Inbox",
        accent=look.accent,
        logo=light,
        footer=look.footer,
        site_url=settings.site_url or settings.public_url,
        logo_dark=dark,
    )


def _logos(conn: sqlite3.Connection) -> tuple[str, str]:
    """The logos for light and dark backgrounds, from Owner > Business or StudioHub's Business."""
    try:
        store = SettingsStore(conn)
        store.create()
        found: Branding = store.get("branding")
    except Exception:  # an install that's never had shared settings
        return "", ""
    return found.logo_light, found.logo_dark


def _header(b: Brand, scheme: str) -> str:
    """The top of the email for a light or a dark background: that background's logo, else the
    other one on a band of its own colour, else the name."""
    own, other = (b.logo, b.logo_dark) if scheme == "light" else (b.logo_dark, b.logo)
    ink = PALETTES[scheme]["ink"]
    if own:
        return f'<img src="{html.escape(own)}" alt="{html.escape(b.name)}" style="display:block;max-height:48px;max-width:240px;border:0">'
    if other:
        back = BAND["dark" if scheme == "light" else "light"]
        return (
            f'<div style="display:inline-block;padding:10px 14px;border-radius:8px;background:{back}">'
            f'<img src="{html.escape(other)}" alt="{html.escape(b.name)}" style="display:block;max-height:44px;max-width:220px;border:0"></div>'
        )
    return f'<span style="font-size:18px;font-weight:700;color:{ink}">{html.escape(b.name)}</span>'


def render_parts(
    subject: str, body: str, values: dict[str, str], b: Brand, dark: bool = False, *, both: bool = False
) -> Rendered:
    """The email. `dark`: drawn for a dark background (the dark preview). `both`: for sending,
    light as written, and dark where the reader's mail app is dark (prefers-color-scheme), each
    with its own logo. Mail apps that don't follow it (Gmail) show the light one."""
    # Classes the reader recolours (Mail.tsx): a dark-only email stays dark in a light reader.
    page_class = "sa-page sa-always-dark" if dark else "sa-page"
    scheme = "dark" if dark else "light"
    colours = PALETTES[scheme]
    accent = b.accent
    light_accent = emaillook.ink(accent) != "#ffffff"
    dark_link = emaillook.on_dark(accent, PALETTES["dark"]["card"])
    link_colour = dark_link if dark else colours["ink"] if light_accent else accent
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
        html_blocks.append(f'<p class="sa-text" style="margin:0 0 16px">{joined}</p>')
        text_blocks.append("\n".join(_inline_text(line, found) for line in lines))

    subject_marked, subject_found = _marked(subject, values)
    filled_subject = " ".join(_unmark(subject_marked, subject_found, False).split())
    header = _header(b, scheme)
    style = ""
    if both:
        d = PALETTES["dark"]
        header = (
            f'<div class="sa-light">{header}</div>'
            f'<div class="sa-dark" style="display:none;max-height:0;overflow:hidden;mso-hide:all">{_header(b, "dark")}</div>'
        )
        style = (
            "<style>:root{color-scheme:light dark;supported-color-schemes:light dark}"
            "@media (prefers-color-scheme: dark){"
            f".sa-page{{background:{d['page']}!important}}"
            f".sa-card{{background:{d['card']}!important;"
            f"border-color:{accent} {d['line']} {d['line']}!important}}"
            f".sa-body,.sa-text,.sa-text strong{{color:{d['ink']}!important}}"
            f".sa-text a{{color:{dark_link}!important}}"
            f".sa-foot,.sa-foot a{{color:{d['muted']}!important;border-color:{d['line']}!important}}"
            ".sa-light{display:none!important}"
            ".sa-dark{display:block!important;max-height:none!important;overflow:visible!important}"
            "}</style>"
        )
    footer_html = "<br>".join(_inline_html(line, [], colours["muted"]) for line in b.footer)
    footer_html += ("<br>" if footer_html else "") + (
        f'<a href="{html.escape(b.site_url)}" style="color:{colours["muted"]}">{html.escape(b.site_url)}</a>'
    )
    font = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
    schemes = "light dark" if both else scheme
    document = (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        f'<meta name="color-scheme" content="{schemes}"><meta name="supported-color-schemes" content="{schemes}">'
        f"<title>{html.escape(filled_subject)}</title>{style}</head>"
        f'<body class="{page_class}" style="margin:0;padding:0;background:{colours["page"]}">'
        f'<table role="presentation" class="{page_class}" width="100%" cellpadding="0" cellspacing="0" style="background:{colours["page"]}">'
        '<tr><td align="center" style="padding:24px 12px">'
        '<table role="presentation" class="sa-card" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;'
        f'background:{colours["card"]};border:1px solid {colours["line"]};border-top:4px solid {accent};border-radius:12px">'
        f'<tr><td style="padding:24px 28px 8px;font-family:{font}">{header}</td></tr>'
        f'<tr><td class="sa-body" style="padding:12px 28px 8px;font:16px/1.55 {font};color:{colours["ink"]}">'
        f"{''.join(html_blocks)}</td></tr>"
        f'<tr><td class="sa-foot" style="padding:16px 28px 24px;border-top:1px solid {colours["line"]};font:13px/1.5 {font};'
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

    `carry_logo`, for an email that goes out: light and dark in one email, and the logos inside
    it (cid:), so they show straight away: most mail apps, Inbox's own among them, hold back
    pictures fetched from elsewhere until asked. A logo that can't be carried is left out (the
    business's name shows instead), never linked."""
    found = template(conn, key)
    b = brand(conn, settings)
    filled = {"site": b.name, **values}
    words = (
        subject if subject is not None else found["subject"],
        body if body is not None else found["body"],
    )
    return (
        _to_send(conn, settings, *words, filled, b) if carry_logo else render_parts(*words, filled, b, dark)
    )


def _to_send(
    conn: sqlite3.Connection, settings: Settings, subject: str, body: str, values: dict[str, str], b: Brand
) -> Rendered:
    """An email that goes out: the logos inside it, in light and dark, or only dark when the owner
    has it so (Owner > Email designs)."""
    dark = always_dark(conn)
    pictures: list[Picture] = []
    carried: dict[str, str] = {}
    for field_name in ("logo", "logo_dark"):
        url = getattr(b, field_name)
        # Only dark: just the logo it shows, not one more that some mail apps list as an attachment.
        unused = dark and field_name == "logo" and b.logo_dark
        picture = _logo_picture(conn, settings, url) if url and not unused else None
        if picture:
            pictures.append(picture)
        carried[field_name] = f"cid:{picture.cid}" if picture else ""
    if dark and b.logo and b.logo_dark and not carried["logo_dark"]:
        # The dark logo couldn't be read: the light one, on its band.
        picture = _logo_picture(conn, settings, b.logo)
        if picture:
            pictures.append(picture)
            carried["logo"] = f"cid:{picture.cid}"
    b = dataclasses.replace(b, logo=carried["logo"], logo_dark=carried["logo_dark"])
    rendered = render_parts(subject, body, values, b, dark, both=not dark)
    return dataclasses.replace(rendered, pictures=tuple(pictures))


LOGO_FETCH_MAX = 2 * 1024 * 1024


def _logo_picture(conn: sqlite3.Connection, settings: Settings, url: str) -> Picture | None:
    """The logo's picture: one kept here (Owner > Business), or StudioHub's, fetched from the hub
    once and kept (its name changes with the file). An SVG is drawn as a PNG, as mail apps don't
    show SVG. None when it can't be had."""
    from . import branding

    if "/p/logo/" in url:
        name = url.rsplit("/p/logo/", 1)[-1]
        row = branding.logo_file(conn, name)
    elif "/_hub/brand/" in url and settings.hub:
        name = "hub-" + url.rsplit("/", 1)[-1]
        row = branding.logo_file(conn, name)
        if row is None:
            data = _fetch_hub_logo(settings, url)
            if data is None:
                return None
            mime = _mime_of(data, url)
            with transaction(conn):
                conn.execute(
                    "INSERT OR IGNORE INTO brand_files (name, type, data, created_at) VALUES (?, ?, ?, ?)",
                    (name, mime, data, now()),
                )
            row = branding.logo_file(conn, name)
    else:
        return None
    if row is None:
        return None
    data, mime = bytes(row["data"]), str(row["type"])
    if mime == "image/svg+xml":
        drawn = _svg_to_png(data)
        if drawn is None:
            return None
        data, mime = drawn, "image/png"
        name = name.rsplit(".", 1)[0] + ".png"
    return Picture(f"logo.{name}@inbox".replace("_", "-"), data, mime)


def _fetch_hub_logo(settings: Settings, url: str) -> bytes | None:
    """A logo from StudioHub's /_hub/brand/…, asked of the hub directly (inside the server)."""
    import urllib.request
    from urllib.parse import urlsplit

    path = urlsplit(url).path
    base = settings.hub_url or ""
    if not base or "/_hub/brand/" not in path:
        return None
    address = base.rstrip("/") + path[path.index("/_hub/brand/") :]
    try:
        with urllib.request.urlopen(address, timeout=8) as reply:
            data: bytes = reply.read(LOGO_FETCH_MAX + 1)
    except (OSError, ValueError) as exc:
        log.warning("Couldn't fetch the logo from StudioHub (%s): %s", address, exc)
        return None
    return data if 0 < len(data) <= LOGO_FETCH_MAX else None


def _mime_of(data: bytes, url: str) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if url.lower().endswith(".svg") or b"<svg" in data[:2000]:
        return "image/svg+xml"
    return "application/octet-stream"


def _svg_to_png(data: bytes) -> bytes | None:
    """An SVG logo as a PNG, about twice the size it's shown, for sharp screens."""
    try:
        import resvg_py

        return bytes(resvg_py.svg_to_bytes(svg_string=data.decode("utf-8"), height=96))
    except Exception as exc:  # a malformed SVG, or the drawing library missing
        log.warning("Couldn't draw the SVG logo as a picture: %s", exc)
        return None


def send_words(settings: Settings, conn: sqlite3.Connection, to: str, subject: str, words: str) -> bool:
    """Send a few words that aren't one of the owner's templates (a test of the sending settings),
    in the same look."""
    return _send(settings, conn, to, _to_send(conn, settings, subject, words, {}, brand(conn, settings)))


def send(settings: Settings, conn: sqlite3.Connection, key: str, to: str, values: dict[str, str]) -> bool:
    """Email `key`'s email to an address outside Inbox. False (logged) when it couldn't go."""
    return _send(settings, conn, to, render(conn, settings, key, values, carry_logo=True))


def _send(settings: Settings, conn: sqlite3.Connection, to: str, rendered: Rendered) -> bool:
    from . import outbound

    look = look_settings(conn)
    return outbound.send_rendered(
        settings, conn, to, rendered, from_name=brand(conn, settings).name, reply_to=look.reply_to or None
    )
