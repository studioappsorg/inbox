"""/api/v1/email: Owner > Email designs, as in AstrologyStudio: who the emails are from, and each
email's wording, with a preview (light, dark, plain text), a test and a way back to the original."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .. import email_design, emaillook, mailboxes, notices
from ..db import transaction
from ..deps import AppSettings, Db, OwnerPrincipal
from ..errors import ProblemError
from ..repositories import settings as stored

router = APIRouter(prefix="/email", tags=["Email designs"])


class Draft(BaseModel):
    subject: str = Field(max_length=email_design.SUBJECT_MAX * 2)
    body: str = Field(max_length=email_design.BODY_MAX * 2)


def _known(key: str) -> None:
    if key not in email_design.TEMPLATES:
        raise ProblemError(404, "no-such-email", "There's no email by that name", None)


def _checked(key: str, draft: Draft) -> None:
    found = email_design.problems(key, draft.subject, draft.body)
    if found:
        raise ProblemError(422, "email-template", "This email can't be used yet", " ".join(found))


def _look(conn: Db, settings: AppSettings) -> dict[str, Any]:
    chosen = email_design.look_settings(conn)
    b = email_design.brand(conn, settings)
    return {
        **chosen.model_dump(),
        "business_name": emaillook.look(conn).name,
        "logo": b.logo,
        "logo_dark": b.logo_dark,
        "accent": b.accent,
        "footer": list(b.footer),
        "from_hub": settings.hub,
        # Whether each logo can go inside the emails (else the name shows instead).
        "logos": {
            kind: (None if not url else email_design._logo_picture(conn, settings, url) is not None)
            for kind, url in (("light", b.logo), ("dark", b.logo_dark))
        },
    }


@router.get("/look", summary="Who the emails are from, and the look they share")
def get_look(conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    return _look(conn, settings)


@router.put("/look", summary="The sender's name, the reply-to address, and always dark")
def put_look(body: stored.EmailLook, conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    reply = body.reply_to.strip()
    if reply and ("@" not in reply or " " in reply):
        raise ProblemError(422, "bad-reply-to", "That reply-to address doesn't look right", None)
    with transaction(conn):
        stored.put_group(
            conn,
            "email_look",
            stored.EmailLook(
                sender_name=body.sender_name.strip(), reply_to=reply, always_dark=body.always_dark
            ),
        )
        stored.event(conn, "email.look", "Changed who emails are from")
    return _look(conn, settings)


@router.get("/templates", summary="Every email, with its wording")
def templates(conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    return {"data": [email_design.template(conn, key) for key in email_design.TEMPLATES]}


@router.put("/templates/{key}", summary="Change an email's wording")
def put_template(key: str, body: Draft, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    _known(key)
    _checked(key, body)
    with transaction(conn):
        email_design.save_template(conn, key, body.subject.strip(), body.body.strip())
        stored.event(conn, "email.template", f"Changed the email “{email_design.TEMPLATES[key].label}”")
    return email_design.template(conn, key)


@router.delete("/templates/{key}", summary="Put an email back to the original")
def reset_template(key: str, conn: Db, _: OwnerPrincipal) -> dict[str, Any]:
    _known(key)
    with transaction(conn):
        email_design.reset_template(conn, key)
        stored.event(conn, "email.template", f"Put the email “{email_design.TEMPLATES[key].label}” back")
    return email_design.template(conn, key)


@router.post("/templates/{key}/preview", summary="How an email looks, with sample values")
def preview(key: str, body: Draft, conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    _known(key)
    _checked(key, body)
    light = email_design.render(
        conn, settings, key, email_design.SAMPLE, subject=body.subject, body=body.body
    )
    dark = email_design.render(
        conn, settings, key, email_design.SAMPLE, subject=body.subject, body=body.body, dark=True
    )
    return {
        "subject": light.subject,
        "text": light.text,
        "html": light.html,
        "html_dark": dark.html,
        "always_dark": email_design.look_settings(conn).always_dark,
    }


@router.post("/templates/{key}/test", summary="Put a test of an email in your own Inbox")
def test(
    key: str, body: Draft, conn: Db, settings: AppSettings, request: Request, person: OwnerPrincipal
) -> dict[str, Any]:
    """In your own Inbox rather than sent, so it works before sending is set up."""
    _known(key)
    _checked(key, body)
    row = conn.execute(
        "SELECT * FROM mailboxes WHERE user_id = ? AND kind = 'person' AND status = 'active'", (person.id,)
    ).fetchone()
    if row is None:
        raise ProblemError(
            409, "no-mailbox", "You don't have a mailbox here", "A test goes to your own Inbox."
        )
    rendered = email_design.render(
        conn,
        settings,
        key,
        {**email_design.SAMPLE, "name": person.name or "there"},
        subject=body.subject,
        body=body.body,
        carry_logo=True,
    )
    if not notices.place(request.app.state.mail, conn, row, rendered):
        raise ProblemError(
            503, "not-placed", "The test couldn't be put in your Inbox", "Try again in a minute."
        )
    return {"to": mailboxes.address_of(conn, row)}
