"""The business's look for Inbox's emails (email_design.py draws them) and sign-in page: its name,
accent colour, logo, and the footer, business name and address, from Owner > Business or, behind
StudioHub, its Business > Branding and Profile.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from studioapps.settings import Branding, Profile, SettingsStore

from .repositories import settings as stored

DEFAULT_ACCENT = "#1f3a5f"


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


def on_dark(colour: str, back: str) -> str:
    """The colour, lightened only as far as words in it need to be read on a dark `back` (4.5:1)."""

    def bright(rgb: list[float]) -> float:
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    try:
        start, behind = ([int(c[i : i + 2], 16) / 255 for i in (1, 3, 5)] for c in (colour, back))
    except ValueError:
        return "#ffffff"
    mixed = start
    for step in range(21):
        mixed = [c + (1 - c) * step / 20 for c in start]
        if (bright(mixed) + 0.05) / (bright(behind) + 0.05) >= 4.5:
            break
    return "#" + "".join(f"{round(c * 255):02x}" for c in mixed)
