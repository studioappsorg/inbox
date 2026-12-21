"""/api/v1/auth: first-run setup, login, logout, and the current user."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import EmailStr, Field

from .. import accounts, mailboxes, signin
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


class Login(Strict):
    email: EmailStr
    password: Password


class PasswordChange(Strict):
    current_password: Password
    new_password: Password


def _set_cookie(response: Response, request: Request, token: str) -> None:
    app: Settings = request.app.state.settings
    response.set_cookie(
        accounts.SESSION_COOKIE,
        token,
        max_age=int(accounts.SESSION_LIFETIME.total_seconds()),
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


@router.post("/login", summary="Log in")
def login(body: Login, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    email = normalise_email(body.email)
    keys = (f"email:{email}", f"ip:{request.client.host if request.client else '-'}")
    if throttle.blocked(*keys):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    user = accounts.authenticate_password(conn, email, body.password)
    if user is None:
        throttle.failed(*keys)
        raise ProblemError(401, "bad-login", "Wrong email or password", None)
    throttle.succeeded(keys[0])
    return after_password(conn, request, response, user["id"])


def signed_in(conn: Db, request: Request, response: Response, user_id: str) -> dict[str, Any]:
    """Start a session for someone who's finished signing in."""
    with transaction(conn):
        token = accounts.start_session(conn, user_id)
    _set_cookie(response, request, token)
    session = accounts.load_session(conn, token)
    assert session is not None
    return _me(conn, user_id, session.csrf_token)


def after_password(conn: Db, request: Request, response: Response, user_id: str) -> dict[str, Any]:
    """The password was right: signed in, or, for someone with two-step sign-in, a token for the
    second step (`two_step`), and no session until it's done."""
    if signin.has_factor(conn, user_id):
        with transaction(conn):
            token = signin.start_step(conn, user_id, "second")
        return {"two_step": {"token": token, "methods": signin.methods(conn, user_id)}}
    return signed_in(conn, request, response, user_id)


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
