"""/api/v1/auth: first-run setup, login, logout, and the current user."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import EmailStr, Field

from .. import accounts, domains, mailboxes, signin
from ..config import Settings
from ..db import transaction
from ..deps import Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict, normalise_email

router = APIRouter(prefix="/auth", tags=["Login"])
Password = Annotated[str, Field(min_length=1, max_length=200)]
SessionCookie = Annotated[str | None, Cookie(alias=accounts.SESSION_COOKIE)]


class Setup(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    email: EmailStr
    password: Password


class LoginStart(Strict):
    username: Annotated[str, Field(min_length=1, max_length=320)]


class Login(Strict):
    """The second half of signing in, after `/auth/login/start` (the sign-in page's two steps)."""

    username: Annotated[str, Field(min_length=1, max_length=320)]
    """The email or user name typed in the first step."""
    password: Password
    token: Annotated[str, Field(min_length=10, max_length=200)]
    """From `/auth/login/start`, for the same user name."""
    remember: bool = True
    """Keep me signed in: 30 days. Off: until the browser closes, or 12 hours without use."""


class PasswordChange(Strict):
    current_password: Password
    new_password: Password


def _set_cookie(response: Response, request: Request, token: str, remember: bool = True) -> None:
    app: Settings = request.app.state.settings
    response.set_cookie(
        accounts.SESSION_COOKIE,
        token,
        # Without "Keep me signed in", no expiry: the browser forgets it when it closes.
        max_age=int(accounts.SESSION_LIFETIME.total_seconds()) if remember else None,
        httponly=True,
        secure=app.secure_cookies,
        samesite="lax",
        path="/",
    )


def _me(conn: Db, user_id: str, csrf_token: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    mine = mailboxes.of_user(conn, user_id)
    mailbox = None
    if mine is not None:
        mailbox = {"id": mine["id"], "address": mailboxes.address_of(conn, mine), "status": mine["status"]}
    return {"user": accounts.public_user(row), "csrf_token": csrf_token, "mailbox": mailbox}


@router.get("/status", summary="Is setup needed, and who is logged in?")
def status(conn: Db, request: Request, ib_session: SessionCookie = None) -> dict[str, Any]:
    """Public. The web app calls this first to choose between the setup, login and main screens."""
    session = accounts.load_session(conn, ib_session) if ib_session else None
    app: Settings = request.app.state.settings
    return {
        "setup_required": accounts.user_count(conn) == 0 and not app.hub,
        "hub": app.hub,
        "user": _me(conn, session.user_id, session.csrf_token) if session else None,
    }


@router.post("/setup", summary="Create the first account")
def setup(body: Setup, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    """Only works while the install has no accounts at all."""
    email = normalise_email(body.email)
    problem = accounts.password_problem(body.password, email)
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    with transaction(conn):
        if accounts.user_count(conn):
            raise ProblemError(
                409, "already-set-up", "Already set up", "This install already has an account."
            )
        user_id = accounts.create_user(
            conn, email=email, name=body.name, password=body.password, role="owner"
        )
        token = accounts.start_session(conn, user_id)
    _set_cookie(response, request, token)
    session = accounts.load_session(conn, token)
    assert session is not None
    return _me(conn, user_id, session.csrf_token)


# The sign-in page asks for the user name first, then the password: a bot has to take both steps,
# in order and not faster than a person, with the token the first step gives.
STEP_MIN_SECONDS = 1.0
STEP_MAX_SECONDS = 15 * 60


def _step_key(request: Request) -> bytes:
    key: bytes = request.app.state.login_key
    return key


def _step_token(request: Request, username: str, issued: float) -> str:
    mac = hmac.new(_step_key(request), f"{issued:.3f}|{username}".encode(), hashlib.sha256).hexdigest()
    return f"{issued:.3f}~{mac}"


def _step_ok(request: Request, username: str, token: str) -> bool:
    issued_text, _, _ = token.partition("~")
    try:
        issued = float(issued_text)
    except ValueError:
        return False
    age = time.time() - issued
    expected = _step_token(request, username, issued)
    return STEP_MIN_SECONDS <= age <= STEP_MAX_SECONDS and hmac.compare_digest(expected, token)


def resolve_username(conn: Db, typed: str) -> str:
    """What someone signs in with: their sign-in email, or their mailbox's address, or just the
    part before the @ of an address on the primary domain ("ruby" for ruby@wickedmail.email)."""
    name = typed.strip().lower()
    if "@" not in name:
        primary = domains.default(conn)
        if primary is None:
            return name
        name = f"{name}@{primary['name']}"
    if conn.execute("SELECT 1 FROM users WHERE email = ?", (name,)).fetchone():
        return name
    local, _, domain = name.partition("@")
    found = domains.by_name(conn, domain)
    if found is None:
        return name
    default_id = domains.default_id(conn)
    row = conn.execute(
        "SELECT u.email FROM mailboxes m JOIN users u ON u.id = m.user_id WHERE m.kind = 'person'"
        " AND m.local_part = ? AND (m.domain_id = ? OR (m.domain_id IS NULL AND ? = ?))",
        (local, found["id"], found["id"], default_id),
    ).fetchone()
    return str(row["email"]) if row else name


@router.get("/look", summary="The sign-in page's look: name, logo, colour, Terms and Privacy links")
def look(conn: Db, request: Request) -> dict[str, Any]:
    """Public: shown before anyone signs in."""
    from .. import branding

    branding.ready(conn)
    return branding.look_for_sign_in(conn, request.app.state.settings)


@router.post("/login/start", summary="Sign-in's first step: the user name")
def login_start(body: LoginStart, request: Request) -> dict[str, Any]:
    """Says nothing about whether there's such a person: every user name gets a token."""
    username = body.username.strip().lower()
    return {"token": _step_token(request, username, time.time())}


@router.post("/login", summary="Sign-in's second step: the password")
def login(body: Login, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    typed = body.username.strip().lower()
    email = resolve_username(conn, typed)
    keys = (f"email:{email}", f"ip:{request.client.host if request.client else '-'}")
    if throttle.blocked(*keys):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    if not _step_ok(request, typed, body.token):
        throttle.failed(*keys)
        raise ProblemError(
            422,
            "sign-in-expired",
            "Start again",
            "That sign-in took too long or skipped a step. Enter your user name again.",
        )
    user = accounts.authenticate_password(conn, email, body.password)
    if user is None:
        throttle.failed(*keys)
        raise ProblemError(401, "bad-login", "Wrong user name or password", None)
    throttle.succeeded(keys[0])
    return after_password(conn, request, response, user["id"], remember=body.remember)


def signed_in(
    conn: Db, request: Request, response: Response, user_id: str, *, remember: bool = True
) -> dict[str, Any]:
    """Start a session for someone who's finished signing in."""
    with transaction(conn):
        token = accounts.start_session(conn, user_id, remember=remember)
    _set_cookie(response, request, token, remember)
    session = accounts.load_session(conn, token)
    assert session is not None
    return _me(conn, user_id, session.csrf_token)


def after_password(
    conn: Db, request: Request, response: Response, user_id: str, *, remember: bool = True
) -> dict[str, Any]:
    """The password was right: signed in, or, for someone with two-step sign-in, a token for the
    second step (`two_step`), and no session until it's done."""
    if signin.has_factor(conn, user_id):
        with transaction(conn):
            token = signin.start_step(conn, user_id, "second" if remember else "second-brief")
        return {"two_step": {"token": token, "methods": signin.methods(conn, user_id)}}
    return signed_in(conn, request, response, user_id, remember=remember)


@router.post("/logout", status_code=204, summary="Log out")
def logout(
    request: Request, response: Response, conn: Db, _: UserPrincipal, ib_session: SessionCookie = None
) -> None:
    if ib_session:
        with transaction(conn):
            accounts.end_session(conn, ib_session)
    response.delete_cookie(accounts.SESSION_COOKIE, path="/")


@router.get("/me", summary="The logged-in user")
def me(conn: Db, person: UserPrincipal) -> dict[str, Any]:
    assert person.csrf_token is not None
    return _me(conn, person.id, person.csrf_token)


@router.post("/password", status_code=204, summary="Change your password")
def change_password(
    body: PasswordChange, conn: Db, person: UserPrincipal, ib_session: SessionCookie = None
) -> None:
    """Also logs out every other session of this account."""
    row = conn.execute("SELECT email, password_hash FROM users WHERE id = ?", (person.id,)).fetchone()
    if not accounts.check_password(body.current_password, row["password_hash"]):
        raise ProblemError(422, "bad-password", "Current password is wrong", None)
    problem = accounts.password_problem(body.new_password, row["email"])
    if problem:
        raise ProblemError(422, "weak-password", "Choose a stronger password", problem)
    with transaction(conn):
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (accounts.hash_password(body.new_password), person.id),
        )
        accounts.end_other_sessions(conn, person.id, ib_session)
