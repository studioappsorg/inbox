"""Settings > Branding on its own install: the logo, accent colour, email footer and the business's
details that Inbox's emails show (emaillook.py). They're kept in the shared settings, the same
sections StudioHub's Business settings fill behind it, so the emails read them the same either way.

The logo is kept in the database (backups take it) and served at /p/logo/<name>, an address that
changes with the picture, so mail apps that keep a copy show the new one.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field
from studioapps.settings import Address, Branding, Profile, SettingsStore

from . import __version__, emaillook
from .config import Settings
from .db import now
from .repositories import settings as stored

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
    terms_url: Annotated[str, Field(max_length=500, pattern=r"^(https?://\S+)?$")] = ""
    privacy_url: Annotated[str, Field(max_length=500, pattern=r"^(https?://\S+)?$")] = ""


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
        "logo_dark": brand.logo_dark,
        "accent": brand.accent,
        "emails_dark": stored.get_group(conn, "email_look", stored.EmailLook).always_dark,
        "default_accent": emaillook.DEFAULT_ACCENT,
        "email_footer": brand.email_footer,
        "trading_name": profile.trading_name,
        "address": profile.address.model_dump(),
        "shown_name": emaillook.look(conn).name,
        "terms_url": stored.get_group(conn, "legal", stored.Legal).terms_url,
        "privacy_url": stored.get_group(conn, "legal", stored.Legal).privacy_url,
        "site_url": settings.site_url,
        "website_folder": (
            (f"{settings.host_data_dir}/website" if settings.host_data_dir else str(settings.website_dir))
            if settings.site_hosts
            else ""
        ),
    }


def legal_links(conn: sqlite3.Connection, settings: Settings) -> tuple[str, str]:
    """Where the sign-in page's Terms and Privacy policy links go: the Owner's addresses, or the
    website's own pages when Inbox serves one (website.py), or nowhere."""
    legal = stored.get_group(conn, "legal", stored.Legal)
    site = settings.site_url
    return (
        legal.terms_url or (f"{site}/terms" if site else ""),
        legal.privacy_url or (f"{site}/privacy" if site else ""),
    )


def look_for_sign_in(conn: sqlite3.Connection, settings: Settings) -> dict[str, Any]:
    """What the sign-in page shows before anyone's signed in: public by nature."""
    look = emaillook.look(conn)
    terms, privacy = legal_links(conn, settings)
    brand: Branding = SettingsStore(conn).get("branding")
    return {
        "name": look.name,
        "logo": look.logo,
        "logo_dark": "" if brand.logo_dark.lower().endswith(".svg") else brand.logo_dark,
        "accent": look.accent,
        "accent_ink": emaillook.ink(look.accent),
        "terms_url": terms,
        "privacy_url": privacy,
        "site_url": settings.site_url,
        "version": __version__,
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
    stored.put_group(conn, "legal", stored.Legal(terms_url=body.terms_url, privacy_url=body.privacy_url))


def _kind(data: bytes) -> tuple[str, str]:
    for magic, ext, mime in _TYPES:
        if data.startswith(magic):
            return ext, mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    raise LogoProblem("Use a PNG, JPEG, GIF or WebP picture. (Most mail apps don't show SVG.)")


def _field(kind: str) -> str:
    return "logo_dark" if kind == "dark" else "logo_light"


def set_logo(conn: sqlite3.Connection, settings: Settings, data: bytes, kind: str = "light") -> str:
    """Keep the picture and point the emails (light) or the sign-in page in dark mode (dark) at it.
    Returns its address."""
    if len(data) > LOGO_MAX:
        raise LogoProblem("That picture is too big: keep the logo under 1 MB.")
    if not data:
        raise LogoProblem("That file is empty.")
    ext, mime = _kind(data)
    prefix = "logo-dark" if kind == "dark" else "logo"
    name = f"{prefix}-{hashlib.sha256(data).hexdigest()[:12]}.{ext}"
    _forget(conn, kind)
    conn.execute(
        "INSERT INTO brand_files (name, type, data, created_at) VALUES (?, ?, ?, ?)",
        (name, mime, data, now()),
    )
    url = f"{settings.public_url}/p/logo/{name}"
    store = SettingsStore(conn)
    brand: Branding = store.get("branding")
    store.put("branding", brand.model_copy(update={_field(kind): url}))
    return url


def _forget(conn: sqlite3.Connection, kind: str) -> None:
    if kind == "dark":
        conn.execute("DELETE FROM brand_files WHERE name LIKE 'logo-dark-%'")
    else:
        conn.execute("DELETE FROM brand_files WHERE name NOT LIKE 'logo-dark-%'")


def remove_logo(conn: sqlite3.Connection, kind: str = "light") -> None:
    _forget(conn, kind)
    store = SettingsStore(conn)
    brand: Branding = store.get("branding")
    store.put("branding", brand.model_copy(update={_field(kind): ""}))


_LOGO_NAME = re.compile(r"logo(-dark)?-[0-9a-f]{12}\.(png|jpg|gif|webp)")


def own_logo(conn: sqlite3.Connection, settings: Settings, url: str) -> str | None:
    """For a picture an email links to: where to show it from when it's this install's own logo
    (Inbox's emails before 0.40 linked to it), so it isn't held back as another website's. One
    that's since been changed shows as the logo now. None: it isn't ours."""
    here = settings.public_url
    if url.startswith(f"{here}/p/logo/"):
        found = _LOGO_NAME.fullmatch(url.removeprefix(f"{here}/p/logo/"))
        if not found:
            return None
        if logo_file(conn, found.group(0)):
            return url
        brand: Branding = ready(conn).get("branding")
        return (brand.logo_dark if found.group(1) else brand.logo_light) or None
    if settings.hub:  # StudioHub's logo, on the same address
        parts = urlsplit(here)
        hubs = re.escape(f"{parts.scheme}://{parts.netloc}/_hub/brand/")
        if re.fullmatch(hubs + r"(?:[A-Za-z0-9_-]+/)?[A-Za-z0-9_-]+\.[a-z]+", url):
            return url
    return None


def logo_file(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    found: sqlite3.Row | None = conn.execute(
        "SELECT type, data FROM brand_files WHERE name = ?", (name,)
    ).fetchone()
    return found
