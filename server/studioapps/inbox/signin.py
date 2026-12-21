"""Signing in on its own, without StudioHub: what StudioHub does for Inbox behind it.

- **Invitations:** an Owner adds someone by an address outside Inbox; they get an email with a
  link to choose their own password. Their new mailbox address is what they sign in with, and the
  outside address is kept as their recovery address. The link works for 7 days, once.
- **Forgotten passwords:** a link by email to the person's recovery address (or their sign-in
  email, when that isn't a mailbox here: they can't read Inbox mail while they can't sign in).
  The link works for an hour, once; using it signs them out everywhere else.
- **Two-step sign-in:** an authenticator app (one per person) and any number of named passkeys,
  with ten recovery codes for when the phone is lost. After the right password, someone with one
  finishes with a code, a recovery code or a passkey. A passkey can also sign in on its own.
  The codes and WebAuthn checks are studioapps.auth's, the same as StudioHub's.

Behind StudioHub none of this is used: the hub signs people in.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from studioapps.auth import passkeys, recovery, totp

from . import accounts, domains, emaillook, outbound, secretbox
from .config import Settings
from .db import now, transaction
from .ids import new_id

LINK_LIFETIME = {"invite": timedelta(days=7), "reset": timedelta(hours=1)}
STEP_LIFETIME = timedelta(minutes=10)
MAX_ATTEMPTS = 5
UNUSABLE_PASSWORD = "!invited"
"""The password of someone invited who hasn't chosen theirs yet: matches nothing."""


class SignInProblem(Exception):
    """A step that can't go on; the message says why, in words."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _user(conn: sqlite3.Connection, user_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        raise SignInProblem("There's no such person")
    return row


def business(conn: sqlite3.Connection) -> str:
    return emaillook.look(conn).name or "your business"


# ------------------------------------------------------------------------------ one-off links


def make_link(conn: sqlite3.Connection, user_id: str, purpose: str) -> str:
    """A new link for this purpose; any earlier one for the same person and purpose stops working."""
    token = secrets.token_urlsafe(32)
    at = datetime.now(UTC)
    conn.execute("DELETE FROM user_links WHERE user_id = ? AND purpose = ?", (user_id, purpose))
    conn.execute(
        "INSERT INTO user_links (token_hash, user_id, purpose, created_at, expires_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (_hash(token), user_id, purpose, _iso(at), _iso(at + LINK_LIFETIME[purpose])),
    )
    return token


def link_url(settings: Settings, purpose: str, token: str) -> str:
    """The token goes after #, so it never reaches a server's logs."""
    page = "welcome" if purpose == "invite" else "reset-password"
    return f"{settings.public_url}/{page}#{token}"


def open_link(conn: sqlite3.Connection, token: str, purpose: str) -> sqlite3.Row:
    """The person a link is for, if it still works."""
    row: sqlite3.Row | None = conn.execute(
        "SELECT u.*, l.expires_at AS link_expires FROM user_links l JOIN users u ON u.id = l.user_id"
        " WHERE l.token_hash = ? AND l.purpose = ? AND l.used_at IS NULL",
        (_hash(token), purpose),
    ).fetchone()
    if row is None or row["link_expires"] < _iso(datetime.now(UTC)) or not row["active"]:
        raise SignInProblem(
            "This invitation has expired. Ask whoever invited you to send a new one."
            if purpose == "invite"
            else "This link has expired or has been used. Ask for a new one."
        )
    return row


def use_link(conn: sqlite3.Connection, token: str, purpose: str, password: str) -> str:
    """Set the person's password from the link, and sign them out everywhere else. Their user id."""
    row = open_link(conn, token, purpose)
    problem = accounts.password_problem(password, row["email"])
    if problem:
        raise SignInProblem(problem)
    conn.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?", (accounts.hash_password(password), row["id"])
    )
    conn.execute("UPDATE user_links SET used_at = ? WHERE token_hash = ?", (now(), _hash(token)))
    conn.execute("DELETE FROM user_links WHERE user_id = ? AND purpose = 'reset'", (row["id"],))
    accounts.end_other_sessions(conn, row["id"], None)
    return str(row["id"])


def is_ours(conn: sqlite3.Connection, email: str) -> bool:
    """An address on one of this Inbox's domains: no use for a reset, as it's the mail you can't read."""
    return domains.by_name(conn, email.rpartition("@")[2].lower()) is not None


def reset_address(conn: sqlite3.Connection, user: sqlite3.Row) -> str | None:
    if user["recovery_email"]:
        return str(user["recovery_email"])
    return None if is_ours(conn, user["email"]) else str(user["email"])


def send_invitation(settings: Settings, conn: sqlite3.Connection, user_id: str, to: str, address: str) -> str:
    """Email an invitation, and return its link (shown to the Owner when sending isn't set up).
    Outside a transaction: it makes its own, and sends once that's done."""
    user = _user(conn, user_id)
    with transaction(conn):
        token = make_link(conn, user_id, "invite")
    url = link_url(settings, "invite", token)
    who = business(conn)
    text = (
        f"Hi {user['name'] or 'there'},\n\n"
        f"You've been given an email address at {who}: {address}.\n\n"
        "Choose a password to start using it:\n\n"
        f"{url}\n\n"
        f"Then sign in with {address} and that password. The link works once, for 7 days."
    )
    outbound.send(settings, conn, to, f"Your new email address at {who}", text, button="Choose my password")
    return url


def request_reset(settings: Settings, conn: sqlite3.Connection, email: str) -> None:
    """Email a reset link if this is someone here with somewhere to send it. Says nothing either
    way, so the page can't be used to find out who has an account. Outside a transaction."""
    user = conn.execute(
        "SELECT * FROM users WHERE (email = ? OR recovery_email = ?) AND active = 1 AND hub_user_id IS NULL",
        (email, email),
    ).fetchone()
    if user is None:
        return
    to = reset_address(conn, user)
    if to is None:
        return
    with transaction(conn):
        token = make_link(conn, user["id"], "reset")
    text = (
        f"Someone asked to reset the password for {user['email']} at {business(conn)}.\n\n"
        "If it was you, choose a new one here:\n\n"
        f"{link_url(settings, 'reset', token)}\n\n"
        "The link works once, for an hour. If it wasn't you, ignore this email: your password stays as it is."
    )
    outbound.send(settings, conn, to, "Reset your Inbox password", text, button="Choose a new password")


# ------------------------------------------------------------------------------ two-step: who has what


@dataclass(frozen=True)
class Relying:
    """Who passkeys are for: the address people use for Inbox."""

    rp_id: str
    origin: str


def relying(settings: Settings) -> Relying:
    parts = urlsplit(settings.public_url)
    return Relying(parts.hostname or "localhost", f"{parts.scheme}://{parts.netloc}")


def factors(conn: sqlite3.Connection, user_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM mfa_factors WHERE user_id = ? ORDER BY kind DESC, created_at", (user_id,)
    ).fetchall()


def has_factor(conn: sqlite3.Connection, user_id: str) -> bool:
    found = conn.execute("SELECT 1 FROM mfa_factors WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
    return found is not None


def methods(conn: sqlite3.Connection, user_id: str) -> list[str]:
    """How this person can do the second step."""
    kinds = {r["kind"] for r in factors(conn, user_id)}
    found = ["authenticator"] if "totp" in kinds else []
    if "passkey" in kinds:
        found.append("passkey")
    if conn.execute(
        "SELECT 1 FROM recovery_codes WHERE user_id = ? AND used_at IS NULL", (user_id,)
    ).fetchone():
        found.append("recovery")
    return found


def status(conn: sqlite3.Connection, user: sqlite3.Row) -> dict[str, Any]:
    rows = factors(conn, user["id"])
    left = conn.execute(
        "SELECT COUNT(*) FROM recovery_codes WHERE user_id = ? AND used_at IS NULL", (user["id"],)
    ).fetchone()[0]
    return {
        "authenticator": next(
            (
                {"id": r["id"], "added_at": r["created_at"], "last_used_at": r["last_used_at"]}
                for r in rows
                if r["kind"] == "totp"
            ),
            None,
        ),
        "passkeys": [
            {"id": r["id"], "name": r["name"], "added_at": r["created_at"], "last_used_at": r["last_used_at"]}
            for r in rows
            if r["kind"] == "passkey"
        ],
        "recovery_codes_left": int(left),
        "recovery_email": user["recovery_email"],
        "reset_goes_to": reset_address(conn, user),
    }


# ------------------------------------------------------------------------------ half-done sign-ins


def start_step(conn: sqlite3.Connection, user_id: str | None, purpose: str, challenge: str = "") -> str:
    token = secrets.token_urlsafe(32)
    at = datetime.now(UTC)
    conn.execute("DELETE FROM login_steps WHERE expires_at < ?", (_iso(at),))
    conn.execute(
        "INSERT INTO login_steps (token_hash, user_id, purpose, challenge, created_at, expires_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (_hash(token), user_id, purpose, challenge, _iso(at), _iso(at + STEP_LIFETIME)),
    )
    return token


def load_step(conn: sqlite3.Connection, token: str, *purposes: str) -> sqlite3.Row:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM login_steps WHERE token_hash = ?", (_hash(token),)
    ).fetchone()
    if row is None or row["purpose"] not in purposes or row["expires_at"] < _iso(datetime.now(UTC)):
        raise SignInProblem("That sign-in has expired. Start again with your password.")
    if row["attempts"] >= MAX_ATTEMPTS:
        raise SignInProblem("Too many wrong codes. Start again with your password.")
    return row


def set_challenge(conn: sqlite3.Connection, step: sqlite3.Row, challenge: str) -> None:
    conn.execute("UPDATE login_steps SET challenge = ? WHERE token_hash = ?", (challenge, step["token_hash"]))


def failed(conn: sqlite3.Connection, step: sqlite3.Row) -> None:
    conn.execute("UPDATE login_steps SET attempts = attempts + 1 WHERE token_hash = ?", (step["token_hash"],))


def finish_step(conn: sqlite3.Connection, step: sqlite3.Row) -> None:
    conn.execute("DELETE FROM login_steps WHERE token_hash = ?", (step["token_hash"],))


# ------------------------------------------------------------------------------ codes


def _secret(settings: Settings, row: sqlite3.Row) -> str:
    return secretbox.unseal(settings.secrets_dir, row["secret"])


def check_code(settings: Settings, conn: sqlite3.Connection, user_id: str, code: str) -> str | None:
    """'authenticator' or 'recovery' if the code is right (and uses it up), else None."""
    for row in factors(conn, user_id):
        if row["kind"] != "totp":
            continue
        step = totp.verify(_secret(settings, row), code, last_step=row["last_step"])
        if step is not None:
            conn.execute(
                "UPDATE mfa_factors SET last_step = ?, last_used_at = ? WHERE id = ?",
                (step, now(), row["id"]),
            )
            return "authenticator"
    unused = conn.execute(
        "SELECT code_hash FROM recovery_codes WHERE user_id = ? AND used_at IS NULL", (user_id,)
    ).fetchall()
    hashes = [r["code_hash"] for r in unused]
    found = recovery.match(code, hashes)
    if found is not None:
        conn.execute(
            "UPDATE recovery_codes SET used_at = ? WHERE user_id = ? AND code_hash = ?",
            (now(), user_id, hashes[found]),
        )
        return "recovery"
    return None


def new_recovery_codes(conn: sqlite3.Connection, user_id: str) -> list[str]:
    """Ten new codes, to show once. The old ones stop working."""
    codes = recovery.generate()
    conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
    for code in codes:
        conn.execute(
            "INSERT INTO recovery_codes (user_id, code_hash, created_at) VALUES (?, ?, ?)",
            (user_id, recovery.hash_code(code), now()),
        )
    return codes


def _first_factor(conn: sqlite3.Connection, user_id: str) -> list[str] | None:
    """Recovery codes come with the first way of doing the second step."""
    has_codes = conn.execute("SELECT 1 FROM recovery_codes WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
    return None if has_codes else new_recovery_codes(conn, user_id)


def authenticator_offer(
    conn: sqlite3.Connection, user: sqlite3.Row, secret: str | None = None
) -> dict[str, str]:
    secret = secret or totp.new_secret()
    address = totp.address(secret, user["email"], f"{business(conn)} Inbox")
    return {"secret": secret, "grouped": totp.grouped(secret), "qr_svg": totp.qr_svg(address)}


def add_authenticator(
    settings: Settings, conn: sqlite3.Connection, user_id: str, secret: str, code: str
) -> list[str] | None:
    """Keep the authenticator once its first code is right. New recovery codes if it's the first."""
    step = totp.verify(secret, code)
    if step is None:
        raise SignInProblem("That code isn't right. Check the time on your phone and try the next one.")
    conn.execute("DELETE FROM mfa_factors WHERE user_id = ? AND kind = 'totp'", (user_id,))
    conn.execute(
        "INSERT INTO mfa_factors (id, user_id, kind, name, secret, last_step, created_at, last_used_at)"
        " VALUES (?, ?, 'totp', 'Authenticator app', ?, ?, ?, ?)",
        (new_id("factor"), user_id, secretbox.seal(settings.secrets_dir, secret), step, now(), now()),
    )
    return _first_factor(conn, user_id)


# ------------------------------------------------------------------------------ passkeys


def passkey_options(settings: Settings, conn: sqlite3.Connection, user: sqlite3.Row) -> passkeys.Options:
    existing = [r["credential_id"] for r in factors(conn, user["id"]) if r["kind"] == "passkey"]
    return passkeys.registration_options(
        rp_id=relying(settings).rp_id, rp_name=f"{business(conn)} Inbox", user_id=user["id"],
        user_name=user["email"], display_name=user["name"] or user["email"], existing=existing,
    )  # fmt: skip


def add_passkey(
    settings: Settings,
    conn: sqlite3.Connection,
    user_id: str,
    challenge: str,
    answer: dict[str, Any],
    name: str,
) -> list[str] | None:
    rp = relying(settings)
    try:
        made = passkeys.verify_registration(
            answer=answer, challenge=challenge, rp_id=rp.rp_id, origin=rp.origin
        )
    except passkeys.PasskeyError as exc:
        raise SignInProblem(str(exc)) from exc
    if conn.execute("SELECT 1 FROM mfa_factors WHERE credential_id = ?", (made.credential_id,)).fetchone():
        raise SignInProblem("That passkey is already added")
    count = conn.execute(
        "SELECT COUNT(*) FROM mfa_factors WHERE user_id = ? AND kind = 'passkey'", (user_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO mfa_factors (id, user_id, kind, name, credential_id, public_key, sign_count, created_at)"
        " VALUES (?, ?, 'passkey', ?, ?, ?, ?, ?)",
        (
            new_id("factor"), user_id, (name.strip() or f"Passkey {count + 1}")[:60], made.credential_id,
            made.public_key, made.sign_count, now(),
        ),
    )  # fmt: skip
    return _first_factor(conn, user_id)


def sign_in_options(settings: Settings, conn: sqlite3.Connection, user_id: str | None) -> passkeys.Options:
    """With a person (the second step), only their passkeys; without (a passkey alone), any here."""
    allowed = (
        [r["credential_id"] for r in factors(conn, user_id) if r["kind"] == "passkey"] if user_id else None
    )
    return passkeys.authentication_options(rp_id=relying(settings).rp_id, allowed=allowed)


def check_passkey(
    settings: Settings, conn: sqlite3.Connection, challenge: str, answer: dict[str, Any], user_id: str | None
) -> str:
    """Whose passkey answered (their user id), after checking it."""
    try:
        credential = passkeys.credential_of(answer)
    except passkeys.PasskeyError as exc:
        raise SignInProblem(str(exc)) from exc
    row = conn.execute(
        "SELECT f.* FROM mfa_factors f JOIN users u ON u.id = f.user_id"
        " WHERE f.kind = 'passkey' AND f.credential_id = ? AND u.active = 1",
        (credential,),
    ).fetchone()
    if row is None or (user_id is not None and row["user_id"] != user_id):
        raise SignInProblem("That passkey isn't one of yours here")
    rp = relying(settings)
    try:
        count = passkeys.verify_authentication(
            answer=answer, challenge=challenge, rp_id=rp.rp_id, origin=rp.origin,
            passkey=passkeys.Passkey(row["credential_id"], row["public_key"], row["sign_count"]),
        )  # fmt: skip
    except passkeys.PasskeyError as exc:
        raise SignInProblem(str(exc)) from exc
    conn.execute(
        "UPDATE mfa_factors SET sign_count = ?, last_used_at = ? WHERE id = ?", (count, now(), row["id"])
    )
    return str(row["user_id"])


# ------------------------------------------------------------------------------ taking away


def rename_passkey(conn: sqlite3.Connection, user_id: str, factor_id: str, name: str) -> None:
    changed = conn.execute(
        "UPDATE mfa_factors SET name = ? WHERE id = ? AND user_id = ? AND kind = 'passkey'",
        (name.strip()[:60], factor_id, user_id),
    ).rowcount
    if not changed:
        raise SignInProblem("There's no such passkey")


def remove_factor(conn: sqlite3.Connection, user_id: str, factor_id: str) -> None:
    gone = conn.execute("DELETE FROM mfa_factors WHERE id = ? AND user_id = ?", (factor_id, user_id)).rowcount
    if not gone:
        raise SignInProblem("There's no such sign-in method")
    if not has_factor(conn, user_id):
        conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))


def clear(conn: sqlite3.Connection, user_id: str) -> int:
    """Every second step and recovery code: an Owner helping someone locked out, or
    `inbox reset-two-step <email>` on the server. Returns how many went."""
    gone = conn.execute("DELETE FROM mfa_factors WHERE user_id = ?", (user_id,)).rowcount
    conn.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
    conn.execute("DELETE FROM login_steps WHERE user_id = ?", (user_id,))
    return int(gone)
