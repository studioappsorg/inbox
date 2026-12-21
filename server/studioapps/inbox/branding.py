"""Settings > Branding on its own install: the logo, accent colour, email footer and the business's
details that Inbox's emails show (emaillook.py). They're kept in the shared settings, the same
sections StudioHub's Business settings fill behind it, so the emails read them the same either way.

The logo is kept in the database (backups take it) and served at /p/logo/<name>, an address that
changes with the picture, so mail apps that keep a copy show the new one.
"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field
from studioapps.settings import Address, Branding, Profile, SettingsStore

from . import emaillook
from .config import Settings
from .db import now

LOGO_MAX = 1_000_000
_TYPES = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
)


class LogoProblem(ValueError):
    """Why a picture can't be the logo, in words."""


class BrandingIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    accent: Annotated[str, Field(max_length=7, pattern=r"^(#[0-9a-fA-F]{6})?$")] = ""
    email_footer: Annotated[str, Field(max_length=1000)] = ""
    trading_name: Annotated[str, Field(max_length=200)] = ""
    address: Address = Field(default_factory=Address)


def ready(conn: sqlite3.Connection) -> SettingsStore:
    """The shared settings, their tables made if need be. Outside a transaction: making them commits."""
    store = SettingsStore(conn)
    store.create()
    return store


def current(conn: sqlite3.Connection, settings: Settings) -> dict[str, Any]:
    store = ready(conn)
    brand: Branding = store.get("branding")
    profile: Profile = store.get("profile")
    return {
        "from_hub": settings.hub,
        "logo": brand.logo_light,
        "accent": brand.accent,
        "default_accent": emaillook.DEFAULT_ACCENT,
        "email_footer": brand.email_footer,
        "trading_name": profile.trading_name,
        "address": profile.address.model_dump(),
        "shown_name": emaillook.look(conn).name,
    }


def save(conn: sqlite3.Connection, body: BrandingIn) -> None:
    store = SettingsStore(conn)
    brand: Branding = store.get("branding")
    profile: Profile = store.get("profile")
    store.put(
        "branding",
        brand.model_copy(update={"accent": body.accent.lower(), "email_footer": body.email_footer}),
    )
    store.put(
        "profile", profile.model_copy(update={"trading_name": body.trading_name, "address": body.address})
    )


def _kind(data: bytes) -> tuple[str, str]:
    for magic, ext, mime in _TYPES:
        if data.startswith(magic):
            return ext, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise LogoProblem("Use a PNG, JPEG, GIF or WebP picture. (Most mail apps don't show SVG.)")


def set_logo(conn: sqlite3.Connection, settings: Settings, data: bytes) -> str:
    """Keep the picture and point the emails at it. Returns its address."""
    if len(data) > LOGO_MAX:
        raise LogoProblem("That picture is too big: keep the logo under 1 MB.")
    if not data:
        raise LogoProblem("That file is empty.")
    ext, mime = _kind(data)
    name = f"logo-{hashlib.sha256(data).hexdigest()[:12]}.{ext}"
    conn.execute("DELETE FROM brand_files")
    conn.execute(
        "INSERT INTO brand_files (name, type, data, created_at) VALUES (?, ?, ?, ?)",
        (name, mime, data, now()),
    )
    url = f"{settings.public_url}/p/logo/{name}"
    store = SettingsStore(conn)
    brand: Branding = store.get("branding")
    store.put("branding", brand.model_copy(update={"logo_light": url}))
    return url


def remove_logo(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM brand_files")
    store = SettingsStore(conn)
    brand: Branding = store.get("branding")
    store.put("branding", brand.model_copy(update={"logo_light": ""}))


def logo_file(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    found: sqlite3.Row | None = conn.execute(
        "SELECT type, data FROM brand_files WHERE name = ?", (name,)
    ).fetchone()
    return found
