"""Passwords: sign in with Inbox, the endpoints (passwords_sso.py has the why).

- `GET /api/v1/passwords/sso/authorize`: the person's browser, with their Inbox session.
- `/_passwords_sso/<account>/...`: Vaultwarden, from inside the container: discovery, keys, token,
  userinfo.
"""

from __future__ import annotations

import base64
import contextlib
import time
from collections.abc import Iterator
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Cookie, Form, Header, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from .. import mailboxes, passwords, passwords_sso
from ..accounts import SESSION_COOKIE, load_session
from ..config import account
from ..db import connect
from ..errors import ProblemError
from ..repositories import settings as stored

router = APIRouter(prefix="/passwords/sso", tags=["passwords"])
internal = APIRouter(prefix=f"{passwords_sso.INTERNAL}/{{name}}", include_in_schema=False)

FRAMED = {"X-Frame-Options": "SAMEORIGIN", "Content-Security-Policy": "frame-ancestors 'self'"}
"""The vault is shown inside Inbox's Passwords screen, so each step of signing in may be too."""


def _back(redirect_uri: str, state: str, **found: str) -> RedirectResponse:
    query = urlencode({**found, "state": state})
    return RedirectResponse(f"{redirect_uri}?{query}", status_code=302, headers=FRAMED)


@router.get("/authorize", summary="Sign in to Passwords with Inbox (Vaultwarden sends the browser here)")
def authorize(
    request: Request,
    client_id: str = "",
    redirect_uri: str = "",
    response_type: str = "",
    state: str = "",
    nonce: str = "",
    code_challenge: str = "",
    code_challenge_method: str = "",
    ib_session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
) -> Response:
    settings = request.app.state.settings
    if client_id != passwords_sso.CLIENT_ID or redirect_uri != passwords_sso.vault_callback(settings):
        # Not our vault asking: say so here, and send the browser nowhere.
        raise ProblemError(400, "not-our-vault", "This sign-in isn't for this Inbox's Passwords", None)
    if response_type != "code" or not state or (code_challenge and code_challenge_method != "S256"):
        return _back(redirect_uri, state, error="invalid_request", error_description="Unsupported request")
    conn = connect(settings.database_path)
    try:
        session = load_session(conn, ib_session) if ib_session else None
        if session is None:
            if settings.hub:  # StudioHub signs people in: opening Inbox from it brings them back
                return _back(
                    redirect_uri, state, error="login_required", error_description="Sign in to Inbox first"
                )
            here = f"{settings.base_path}/api/v1/passwords/sso/authorize?{request.url.query}"
            return RedirectResponse(
                f"{settings.public_url}/?then={quote(here, safe='')}", 302, headers=FRAMED
            )
        chosen = stored.get_group(conn, "passwords", stored.Passwords)
        own = mailboxes.of_user(conn, session.user_id)
        address = mailboxes.address_of(conn, own) if own else ""
    finally:
        conn.close()
    if not (
        chosen.enabled and address and chosen.for_address(address) and passwords.VAULTS.available(settings)
    ):
        return _back(
            redirect_uri, state, error="access_denied",
            error_description="Passwords isn't on for you. Ask an owner of Inbox.",
        )  # fmt: skip
    grant = passwords_sso.Grant(
        account=passwords_sso.account_key(settings), sub=session.user_id, email=address.lower(),
        name=session.name or address, nonce=nonce, challenge=code_challenge, redirect_uri=redirect_uri,
        expires=time.time() + passwords_sso.CODE_SECONDS,
    )  # fmt: skip
    return _back(redirect_uri, state, code=passwords_sso.CODES.issue(grant))


# ---------------------------------------------------------------------------- Vaultwarden's calls


@contextlib.contextmanager
def _in(request: Request, name: str) -> Iterator[None]:
    """Work for the account the path names (behind StudioHub), or this install's own."""
    settings = request.app.state.settings
    if not passwords_sso.ACCOUNT.match(name):
        raise ProblemError(404, "not-found", "Not found", None)
    if not settings.hub:
        if name != "install":
            raise ProblemError(404, "not-found", "Not found", None)
        yield
        return
    if name not in settings.hub_accounts():
        raise ProblemError(404, "not-found", "Not found", None)
    with account(name):
        yield


@internal.get("/.well-known/openid-configuration")
def discovery(request: Request, name: str) -> dict[str, Any]:
    with _in(request, name):
        return passwords_sso.discovery(request.app.state.settings)


@internal.get("/jwks")
def jwks(request: Request, name: str) -> dict[str, Any]:
    with _in(request, name):
        return passwords_sso.jwks(request.app.state.settings)


def _oauth_error(error: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error}, status_code=status, headers={"Cache-Control": "no-store"})


@internal.post("/token")
def token(
    request: Request,
    name: str,
    grant_type: Annotated[str, Form()] = "",
    code: Annotated[str, Form()] = "",
    redirect_uri: Annotated[str, Form()] = "",
    client_id: Annotated[str, Form()] = "",
    client_secret: Annotated[str, Form()] = "",
    code_verifier: Annotated[str | None, Form()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    with _in(request, name):
        settings = request.app.state.settings
        if authorization and authorization.lower().startswith("basic "):
            try:
                given_id, _, given_secret = base64.b64decode(authorization[6:]).decode().partition(":")
            except ValueError:
                return _oauth_error("invalid_client", 401)
            from urllib.parse import unquote_plus

            client_id, client_secret = unquote_plus(given_id), unquote_plus(given_secret)
        if client_id != passwords_sso.CLIENT_ID or not passwords_sso.secret_ok(settings, client_secret):
            return _oauth_error("invalid_client", 401)
        if grant_type != "authorization_code":
            return _oauth_error("unsupported_grant_type")
        grant = passwords_sso.CODES.redeem(code)
        if (
            grant is None
            or grant.account != passwords_sso.account_key(settings)
            or grant.redirect_uri != redirect_uri
            or not passwords_sso.pkce_ok(grant.challenge, code_verifier)
        ):
            return _oauth_error("invalid_grant")
        return JSONResponse(
            {
                "access_token": passwords_sso.CODES.token(grant),
                "token_type": "Bearer",
                "expires_in": passwords_sso.TOKEN_SECONDS,
                "id_token": passwords_sso.id_token(settings, grant),
                "scope": "openid email profile",
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )


@internal.api_route("/userinfo", methods=["GET", "POST"])
def userinfo(request: Request, name: str, authorization: Annotated[str | None, Header()] = None) -> Response:
    with _in(request, name):
        settings = request.app.state.settings
        bearer = (authorization or "")[7:] if (authorization or "").lower().startswith("bearer ") else ""
        grant = passwords_sso.CODES.holder(bearer)
        if grant is None or grant.account != passwords_sso.account_key(settings):
            return _oauth_error("invalid_token", 401)
        return JSONResponse(passwords_sso.claims(grant))
