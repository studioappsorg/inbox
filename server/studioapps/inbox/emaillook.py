"""Inbox's own notices (notices.py) in the business's look: the same layout as StudioHub's
email (studio_hub emailbrand.py) and Campaign's Notifications. A white card with the accent
colour along the top, the logo (or the business's name), the words, and the email footer,
business name and address underneath, from Business > Branding and Profile in StudioHub.
"""

from __future__ import annotations

import html
import re
import sqlite3
from dataclasses import dataclass

from studioapps.settings import Branding, Profile, SettingsStore

from .repositories import settings as stored

DEFAULT_ACCENT = "#1f3a5f"
_LINK = re.compile(r"^https?://\S+$")
_URL = re.compile(r"(https?://[^\s<]+)")


@dataclass(frozen=True, slots=True)
class Look:
    name: str
    accent: str = DEFAULT_ACCENT
    logo: str = ""
    footer: tuple[str, ...] = ()


def look(conn: sqlite3.Connection) -> Look:
    """From the hub's Business > Branding and Profile (shared settings), or, on its own, the
    business name from Inbox's Settings."""
    try:
        store = SettingsStore(conn)
        store.create()
        branding: Branding = store.get("branding")
        profile: Profile = store.get("profile")
    except Exception:  # an install that's never had shared settings
        branding, profile = Branding(), Profile()
    name = stored.get_group(conn, "business", stored.Business).name
    shown = profile.trading_name or profile.business_name or name
    a = profile.address
    place = ", ".join(p for p in (a.city, a.region, a.postcode) if p)
    lines = [branding.email_footer, shown, a.line1, a.line2, place]
    return Look(
        name=shown,
        accent=branding.accent or DEFAULT_ACCENT,
        # Most mail apps don't show SVG pictures: the name stands in for an SVG logo.
        logo="" if branding.logo_light.lower().endswith(".svg") else branding.logo_light,
        footer=tuple(line.strip() for line in "\n".join(lines).splitlines() if line.strip()),
    )


def _light(colour: str) -> bool:
    """Whether a colour is too light for white words on it, or for words in it on white."""
    try:
        r, g, b = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    except ValueError:
        return False
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2] > 0.4


def ink(colour: str) -> str:
    """The words' colour on a button of this colour."""
    return "#111827" if _light(colour) else "#ffffff"


def page(look: Look, text: str, body_html: str | None = None, button: str = "Open") -> str:
    """The HTML for an email: `body_html` when the sender wrote some, else made from `text`."""
    accent = html.escape(look.accent, quote=True)
    name_colour = "#1f2933" if _light(look.accent) else accent
    body = body_html or "".join(
        _paragraph(part, accent, button) for part in re.split(r"\n\s*\n", text.strip()) if part
    )
    top = (
        f'<img src="{html.escape(look.logo, quote=True)}" alt="{html.escape(look.name, quote=True)}"'
        ' style="max-width:180px;max-height:60px;display:block;margin:0 0 24px;border:0">'
        if look.logo
        else f'<p style="margin:0 0 24px;font-size:18px;font-weight:700;color:{name_colour}">'
        f"{html.escape(look.name)}</p>"
        if look.name
        else ""
    )
    footer = "<br>".join(html.escape(line) for line in look.footer)
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
        '<body style="margin:0;padding:24px 12px;background:#f3f4f6">'
        '<div style="max-width:560px;margin:0 auto;padding:32px;background:#ffffff;color:#1f2933;'
        f"border-radius:10px;border-top:4px solid {accent};"
        'font-family:Helvetica,Arial,sans-serif;font-size:15px;line-height:1.55">'
        f"{top}{body}</div>"
        + (
            '<p style="max-width:560px;margin:16px auto 0;padding:0 32px;'
            "font-family:Helvetica,Arial,sans-serif;"
            f'font-size:12px;line-height:1.5;color:#6b7280">{footer}</p>'
            if footer
            else ""
        )
        + "</body></html>"
    )


def _paragraph(part: str, accent: str, button: str) -> str:
    stripped = part.strip()
    if _LINK.match(stripped):
        url = html.escape(stripped, quote=True)
        return (
            '<p style="margin:22px 0">'
            f'<a href="{url}" style="display:inline-block;padding:11px 22px;'
            f"background:{accent};color:{ink(accent)};"
            f'text-decoration:none;border-radius:8px;font-weight:600">{html.escape(button)}</a></p>'
            '<p style="margin:0 0 16px;font-size:12px;color:#6b7280;word-break:break-all">'
            f"{html.escape(stripped)}</p>"
        )
    words = html.escape(stripped).replace("\n", "<br>")
    link = "#1f2933" if _light(accent) else accent
    words = _URL.sub(lambda m: f'<a href="{m.group(1)}" style="color:{link}">{m.group(1)}</a>', words)
    return f'<p style="margin:0 0 16px">{words}</p>'
