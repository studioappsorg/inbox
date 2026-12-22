"""/api/v1/me/look: how the signed-in person likes Inbox to look, on its own install.
Behind StudioHub these answer 409: Appearance is the hub's."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request

from .. import looks
from ..db import transaction
from ..deps import Db, UserPrincipal
from ..errors import ProblemError
from ..schemas import Strict

router = APIRouter(prefix="/me/look", tags=["Appearance"])


class Mode(Strict):
    mode: Literal["light", "dark"]


def _alone(request: Request) -> None:
    if request.app.state.settings.hub:
        raise ProblemError(409, "managed-by-studiohub", "Set in StudioHub", "Appearance is StudioHub's.")


@router.get("", summary="Your look (null: the standard one)")
def get_look(request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(request)
    return {"look": looks.get(conn, person.id)}


@router.put("", summary="Change your look")
def put_look(body: looks.Look, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(request)
    with transaction(conn):
        looks.save(conn, person.id, body)
    return {"look": looks.get(conn, person.id)}


@router.patch("", summary="Switch between light and dark")
def patch_look(body: Mode, request: Request, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    _alone(request)
    with transaction(conn):
        looks.save_mode(conn, person.id, body.mode)
    return {"look": looks.get(conn, person.id)}


@router.delete("", status_code=204, summary="Go back to the standard look")
def delete_look(request: Request, conn: Db, person: UserPrincipal) -> None:
    _alone(request)
    with transaction(conn):
        looks.clear(conn, person.id)
