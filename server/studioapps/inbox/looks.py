"""Each person's own look on its own install: what StudioHub's Appearance does behind it.

Only the choices are kept here. The colours they lead to are worked out in the browser by
web/src/look.js, the same script StudioHub serves as /_hub/look.js (kept in step with it).
"""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from pydantic import Field

from .db import now
from .schemas import Strict


class Look(Strict):
    mode: Literal["light", "dark", "system"] = "system"
    light: Literal["linen", "white", "mist"] = "linen"
    dark: Literal["navy", "charcoal", "black"] = "navy"
    accent: Annotated[str, Field(pattern=r"^(app|[0-9a-f]{6})$")] = "app"
    """Six lower-case hex digits, or "app" for Inbox's own colour."""
    buttons: Literal["left", "right"] = "left"


def get(conn: sqlite3.Connection, user_id: str) -> dict[str, str] | None:
    row = conn.execute(
        "SELECT mode, light, dark, accent, buttons FROM looks WHERE user_id = ?", (user_id,)
    ).fetchone()
    return dict(row) if row else None


def save(conn: sqlite3.Connection, user_id: str, look: Look) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO looks (user_id, mode, light, dark, accent, buttons, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (user_id, look.mode, look.light, look.dark, look.accent, look.buttons, now()),
    )


def save_mode(conn: sqlite3.Connection, user_id: str, mode: str) -> None:
    """Just light or dark, from Inbox's own switch, leaving the other choices alone."""
    conn.execute("UPDATE looks SET mode = ?, updated_at = ? WHERE user_id = ?", (mode, now(), user_id))


def clear(conn: sqlite3.Connection, user_id: str) -> None:
    conn.execute("DELETE FROM looks WHERE user_id = ?", (user_id,))
