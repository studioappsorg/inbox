"""/api/v1/auth/… and /api/v1/me/security: signing in on its own, without StudioHub (signin.py).

- The second step after the password: a code (authenticator or recovery) or a passkey; or a
  passkey alone, without the password.
- Forgotten passwords, and invitations: a one-off link by email to choose a password.
- My settings > Sign-in: the password, the recovery address, the authenticator app, passkeys and
  recovery codes.

Behind StudioHub these answer 409: the hub signs people in.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import EmailStr, Field

from .. import accounts, secretbox, signin
from ..db import transaction
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict, normalise_email
from .auth import after_password, signed_in

router = APIRouter(tags=["Login"])
Token = Annotated[str, Field(min_length=10, max_length=100)]
Code = Annotated[str, Field(min_length=1, max_length=40)]
Purpose = Literal["invite", "reset"]


class Step(Strict):
    token: Token


class MaybeStep(Strict):
    token: Token | None = None
    remember: bool = True
    """For a passkey alone (no token): Keep me signed in."""


class CodeAnswer(Step):
    code: Code


class PasskeyAnswer(Step):
    answer: dict[str, Any]
    name: Annotated[str, Field(max_length=60)] = ""


class Forgot(Strict):
    email: EmailStr


class LinkOpen(Strict):
    purpose: Purpose
    token: Token


class LinkUse(LinkOpen):
    password: Annotated[str, Field(min_length=1, max_length=200)]


class RecoveryEmail(Strict):
    email: EmailStr | Literal[""] = ""


class Rename(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]


SECOND = ("second", "second-brief")
"""A sign-in waiting for its second step; "-brief" without Keep me signed in."""


def _remember(step: Any) -> bool:
    return not str(step["purpose"]).endswith("-brief")


def _alone(request: Request) -> None:
    if request.app.state.settings.hub:
        raise ProblemError(409, "managed-by-studiohub", "Managed in StudioHub", "Sign-in is StudioHub's.")


def _problem(exc: signin.SignInProblem) -> ProblemError:
    return ProblemError(422, "sign-in", str(exc), None)


def _throttle(request: Request, key: str) -> None:
    throttle: accounts.LoginThrottle = request.app.state.login_throttle
    keys = (key, f"ip:{request.client.host if request.client else '-'}")
    if throttle.blocked(*keys):
        raise ProblemError(429, "too-many-attempts", "Too many attempts", "Wait 15 minutes and try again.")
    throttle.failed(*keys)  # every ask counts: links and codes aren't something to try many of


# ------------------------------------------------------------------------------ the second step


@router.post("/auth/login/code", summary="Finish signing in with a code from the app, or a recovery code")
def login_code(
    body: CodeAnswer, request: Request, response: Response, conn: Db, settings: AppSettings
) -> dict[str, Any]:
    _alone(request)
    with transaction(conn):
        try:
            step = signin.load_step(conn, body.token, *SECOND)
        except signin.SignInProblem as exc:
            raise _problem(exc) from exc
        used = signin.check_code(settings, conn, step["user_id"], body.code)
        if used is None:
            signin.failed(conn, step)  # kept: the attempt counts even though the code was wrong
        else:
            signin.finish_step(conn, step)
    if used is None:
        raise ProblemError(422, "wrong-code", "That code isn't right", "Try the newest code in your app.")
    return signed_in(conn, request, response, step["user_id"], remember=_remember(step))


@router.post("/auth/login/passkey/options", summary="Ask the device for a passkey to sign in with")
def login_passkey_options(
    body: MaybeStep, request: Request, conn: Db, settings: AppSettings
) -> dict[str, Any]:
    """With the token from the password step, only that person's passkeys; without, any passkey
    here (signing in with a passkey alone)."""
    _alone(request)
    with transaction(conn):
        try:
            if body.token:
                step = signin.load_step(conn, body.token, *SECOND)
                options = signin.sign_in_options(settings, conn, step["user_id"])
                signin.set_challenge(conn, step, options.challenge)
                token = body.token
            else:
                options = signin.sign_in_options(settings, conn, None)
                token = signin.start_step(
                    conn, None, "passkey" if body.remember else "passkey-brief", options.challenge
                )
        except signin.SignInProblem as exc:
            raise _problem(exc) from exc
    return {"options": options.json, "token": token}


@router.post("/auth/login/passkey", summary="Sign in with the passkey the device gave")
def login_passkey(
    body: PasskeyAnswer, request: Request, response: Response, conn: Db, settings: AppSettings
) -> dict[str, Any]:
    _alone(request)
    with transaction(conn):
        try:
            step = signin.load_step(conn, body.token, *SECOND, "passkey", "passkey-brief")
            if not step["challenge"]:
                raise signin.SignInProblem("Ask for the passkey first")
            user_id = signin.check_passkey(settings, conn, step["challenge"], body.answer, step["user_id"])
        except signin.SignInProblem as exc:
            raise _problem(exc) from exc
        signin.finish_step(conn, step)
    return signed_in(conn, request, response, user_id, remember=_remember(step))


# ------------------------------------------------------------------------------ links by email


@router.post("/auth/forgot", status_code=204, summary="Email a link to choose a new password")
def forgot(body: Forgot, request: Request, conn: Db, settings: AppSettings) -> None:
    """Answers the same whether or not there's such a person, so it can't be used to find out."""
    _alone(request)
    email = normalise_email(body.email)
    _throttle(request, f"forgot:{email}")
    signin.request_reset(settings, conn, email)


@router.post("/auth/link", summary="Who a link is for, to show before they choose a password")
def open_link(body: LinkOpen, request: Request, conn: Db) -> dict[str, Any]:
    _alone(request)
    try:
        row = signin.open_link(conn, body.token, body.purpose)
    except signin.SignInProblem as exc:
        raise _problem(exc) from exc
    return {"name": row["name"], "email": row["email"], "business": signin.business(conn)}


@router.post("/auth/link/password", summary="Choose a password from a link, and sign in")
def use_link(body: LinkUse, request: Request, response: Response, conn: Db) -> dict[str, Any]:
    _alone(request)
    _throttle(request, f"link:{body.token[:12]}")
    try:
        with transaction(conn):
            user_id = signin.use_link(conn, body.token, body.purpose, body.password)
    except signin.SignInProblem as exc:
        raise _problem(exc) from exc
    return after_password(conn, request, response, user_id)


# ------------------------------------------------------------------------------ My settings > Sign-in


def _me(conn: Db, person: UserPrincipal) -> Any:
    return conn.execute("SELECT * FROM users WHERE id = ?", (person.id,)).fetchone()


@router.get("/me/security", summary="My sign-in: two-step, passkeys, recovery codes and address")
def security(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(request)
    return signin.status(conn, _me(conn, person))


@router.put("/me/security/recovery-email", summary="Where a password reset link goes")
def set_recovery_email(
    body: RecoveryEmail, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    _alone(request)
    email = normalise_email(str(body.email)) if body.email else ""
    if email and signin.is_ours(conn, email):
        raise ProblemError(
            422, "inside", "Use an address outside Inbox",
            "When you can't sign in, you can't read your Inbox mail either.",
        )  # fmt: skip
    with transaction(conn):
        conn.execute("UPDATE users SET recovery_email = ? WHERE id = ?", (email, person.id))
    return signin.status(conn, _me(conn, person))


@router.post("/me/security/authenticator", summary="Start adding an authenticator app: its QR code")
def authenticator_offer(
    request: Request, conn: Db, settings: AppSettings, person: UserPrincipal
) -> dict[str, Any]:
    _alone(request)
    offer = signin.authenticator_offer(conn, _me(conn, person))
    with transaction(conn):
        # The secret waits, sealed, beside a token until the first code from the app proves it's set up.
        token = signin.start_step(
            conn, person.id, "authenticator", secretbox.seal(settings.secrets_dir, offer["secret"])
        )
    return {**offer, "token": token}


@router.post("/me/security/authenticator/confirm", summary="Keep the authenticator app, with its first code")
def authenticator_confirm(
    body: CodeAnswer, request: Request, conn: Db, settings: AppSettings, person: UserPrincipal
) -> dict[str, Any]:
    _alone(request)
    try:
        with transaction(conn):
            step = signin.load_step(conn, body.token, "authenticator")
            if step["user_id"] != person.id:
                raise signin.SignInProblem("Start adding the app again")
            secret = secretbox.unseal(settings.secrets_dir, step["challenge"])
            codes = signin.add_authenticator(settings, conn, person.id, secret, body.code)
            signin.finish_step(conn, step)
    except signin.SignInProblem as exc:
        raise _problem(exc) from exc
    return {"status": signin.status(conn, _me(conn, person)), "recovery_codes": codes}


@router.post("/me/security/passkeys/options", summary="Ask the device for a new passkey")
def passkey_options(
    request: Request, conn: Db, settings: AppSettings, person: UserPrincipal
) -> dict[str, Any]:
    _alone(request)
    options = signin.passkey_options(settings, conn, _me(conn, person))
    with transaction(conn):
        token = signin.start_step(conn, person.id, "add-passkey", options.challenge)
    return {"options": options.json, "token": token}


@router.post("/me/security/passkeys", summary="Keep the new passkey")
def passkey_add(
    body: PasskeyAnswer, request: Request, conn: Db, settings: AppSettings, person: UserPrincipal
) -> dict[str, Any]:
    _alone(request)
    try:
        with transaction(conn):
            step = signin.load_step(conn, body.token, "add-passkey")
            if step["user_id"] != person.id:
                raise signin.SignInProblem("Start adding the passkey again")
            codes = signin.add_passkey(settings, conn, person.id, step["challenge"], body.answer, body.name)
            signin.finish_step(conn, step)
    except signin.SignInProblem as exc:
        raise _problem(exc) from exc
    return {"status": signin.status(conn, _me(conn, person)), "recovery_codes": codes}


@router.patch("/me/security/factors/{factor_id}", summary="Rename a passkey")
def rename_factor(
    factor_id: str, body: Rename, request: Request, conn: Db, person: UserPrincipal
) -> dict[str, Any]:
    _alone(request)
    try:
        with transaction(conn):
            signin.rename_passkey(conn, person.id, factor_id, body.name)
    except signin.SignInProblem as exc:
        raise _problem(exc) from exc
    return signin.status(conn, _me(conn, person))


@router.delete("/me/security/factors/{factor_id}", summary="Remove the authenticator app or a passkey")
def remove_factor(factor_id: str, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(request)
    try:
        with transaction(conn):
            signin.remove_factor(conn, person.id, factor_id)
    except signin.SignInProblem as exc:
        raise _problem(exc) from exc
    return signin.status(conn, _me(conn, person))


@router.post("/me/security/recovery-codes", summary="Ten new recovery codes (the old ones stop working)")
def recovery_codes(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(request)
    if not signin.has_factor(conn, person.id):
        raise ProblemError(409, "no-two-step", "Turn on two-step sign-in first", None)
    with transaction(conn):
        codes = signin.new_recovery_codes(conn, person.id)
    return {"status": signin.status(conn, _me(conn, person)), "recovery_codes": codes}
