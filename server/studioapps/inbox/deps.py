"""Request-level plumbing shared by every endpoint: the database connection and who is asking.

Inbox has no API keys: everything is done by a signed-in person, through the web app (or, for
the Owner's scripts, the `inbox` command on the server)."""

from __future__ import annotations

import hmac
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Cookie, Depends, Header, Request

from .accounts import SESSION_COOKIE, load_session
from .config import Settings
from .db import connect
from .errors import ProblemError


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    settings: Settings = request.app.state.settings
    conn = connect(settings.database_path)
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(get_db)]


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


AppSettings = Annotated[Settings, Depends(get_settings)]


@dataclass(frozen=True, slots=True)
class Person:
    """The signed-in person."""

    id: str
    name: str
    email: str
    role: str  # owner | user
    csrf_token: str

    @property
    def owner(self) -> bool:
        return self.role == "owner"


_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def require_user(
    request: Request,
    conn: Db,
    ib_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    x_csrf_token: Annotated[str | None, Header()] = None,
) -> Person:
    """The signed-in person. Changes made with the session cookie must also carry the session's
    CSRF token, so other websites can't act on someone's behalf."""
    session = load_session(conn, ib_session) if ib_session else None
    if session is None:
        raise ProblemError(401, "unauthorized", "Please sign in", None)
    if request.method not in _SAFE_METHODS and not (
        x_csrf_token and hmac.compare_digest(x_csrf_token, session.csrf_token)
    ):
        raise ProblemError(403, "csrf", "Missing security token", "Reload the page and try again.")
    return Person(session.user_id, session.name, session.email, session.role, session.csrf_token)


UserPrincipal = Annotated[Person, Depends(require_user)]


def require_owner(person: UserPrincipal) -> Person:
    """Mailboxes, the domain, sending and DNS: only owners (design: "settings are available only
    to those able to change critical settings")."""
    if not person.owner:
        raise ProblemError(403, "owner-only", "Owners only", "Ask an owner to do this.")
    return person


OwnerPrincipal = Annotated[Person, Depends(require_owner)]
