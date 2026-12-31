"""My Vault (vault.py): the person's own passwords. Only ever their own: there's no way here for
anyone else, owners included, to reach someone's vault.

- `GET /me/vault`: set up yet, and the locked keys for the browser to unlock.
- `PUT /me/vault/keys`: set it up, or lock it again with a new passphrase.
- `GET /me/vault/items`, `PUT /me/vault/items` (several), `DELETE /me/vault/items/{id}`.
- `POST /me/vault/start-again`: delete everything, for a lost passphrase and recovery code.

And reached without signing in (`public_router`), for someone who has left:
- `GET /p/vault/{token}`: the one-off export page; `GET …/data`: its locked vault;
  `POST …/done`: the download happened, so the link stops working.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import vault
from ..deps import AppSettings, Db, UserPrincipal
from ..errors import ProblemError

router = APIRouter(prefix="/me/vault", tags=["My Vault"])
public_router = APIRouter(include_in_schema=False)


class ItemsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: Annotated[dict[str, vault.Item], Field(max_length=vault.MAX_ITEMS)]
    as_of: dict[str, str] = Field(default_factory=dict, max_length=vault.MAX_ITEMS)


class StartAgain(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: str


@router.get("", summary="My Vault: set up yet, and its locked keys")
def status(settings: AppSettings, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    box = vault.own_mailbox(conn, person.id)
    found = vault.keys(settings, conn, box["id"])
    return {"set_up": found is not None, "keys": found}


@router.put("/keys", summary="Set up My Vault, or lock it again with a new passphrase")
def put_keys(body: vault.Keys, settings: AppSettings, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    box = vault.own_mailbox(conn, person.id)
    first = vault.keys(settings, conn, box["id"]) is None
    vault.set_keys(settings, conn, box["id"], body, first=first)
    return {"set_up": True, "keys": body.model_dump()}


@router.get("/items", summary="Everything in My Vault (all but names still locked)")
def list_items(settings: AppSettings, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    box = vault.own_mailbox(conn, person.id)
    return {"data": vault.items(settings, conn, box["id"])}


@router.put("/items", summary="Add or change items (an import too)")
def put_items(body: ItemsIn, settings: AppSettings, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    box = vault.own_mailbox(conn, person.id)
    return {"saved": vault.put_items(settings, conn, box["id"], body.items, body.as_of)}


@router.delete("/items/{item_id}", status_code=204, summary="Delete an item")
def delete_item(item_id: str, conn: Db, person: UserPrincipal) -> Response:
    box = vault.own_mailbox(conn, person.id)
    vault.delete_item(conn, box["id"], item_id)
    return Response(status_code=204)


@router.post("/start-again", summary="Delete everything in My Vault and start again")
def start_again(body: StartAgain, conn: Db, person: UserPrincipal) -> dict[str, Any]:
    if body.confirm != "delete my vault":
        raise ProblemError(422, "confirm", 'Type "delete my vault" to confirm')
    box = vault.own_mailbox(conn, person.id)
    return {"deleted": vault.start_again(conn, box["id"])}


# ---------------------------------------------------------------------------- after leaving

_GONE = (
    "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
    "<title>Link used or expired</title><p style='font:16px system-ui;margin:2em;max-width:36em'>"
    "This link has been used, or has expired. It works once, until the mailbox it came with closes.</p>"
)
_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
_PAGE_POLICY = (
    "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'unsafe-inline'; connect-src 'self'; "
    "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
"""The one-off export page: its own script, its passphrase field, nothing else."""

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Take your passwords with you</title>
<style>
body{margin:0;background:#f3f4f6;color:#1f2933;font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:520px;margin:40px auto;padding:28px 30px;background:#fff;border-radius:12px;border-top:4px solid #2f5fd0}
h1{font-size:21px;margin:0 0 8px}p{margin:8px 0}.muted{color:#6b7280;font-size:13px}
input{width:100%;box-sizing:border-box;font:inherit;padding:9px 11px;border:1px solid #cbd2dc;border-radius:9px;margin:10px 0}
button{font:inherit;font-weight:600;padding:9px 16px;border:0;border-radius:9px;background:#2f5fd0;color:#fff;cursor:pointer}
button[disabled]{opacity:.6}.error{color:#b42318}
</style></head>
<body><main id="export" data-base="__BASE__">
<h1>Take your passwords with you</h1>
<p>Enter your <b>My Vault passphrase</b>. Your passwords are opened here, on your own device, and saved as a
file you can import into another password manager. Nobody at your old workplace can open them.</p>
<form><input type="password" name="passphrase" autocomplete="off" placeholder="My Vault passphrase" required autofocus>
<button type="submit">Open and download</button></form>
<p class="error" role="alert"></p>
<p class="muted">The file isn't encrypted: keep it safe, import it, then delete it. This link works once.</p>
</main><script type="module" src="__BASE__/p/vault/export.js"></script></body></html>
"""


def _token_ok(token: str) -> bool:
    return 30 <= len(token) <= 60 and all(c.isalnum() or c in "-_" for c in token)


@public_router.get("/p/vault/export.js")
def export_script(settings: AppSettings) -> Response:
    path: Path = settings.web_dir / "vault-export.js"
    if not path.exists():
        return Response(status_code=404)
    return FileResponse(path, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@public_router.get("/p/vault/{token}")
def export_page(token: str, settings: AppSettings, conn: Db) -> Response:
    if not _token_ok(token) or vault.export_for(settings, conn, token, use=False) is None:
        return HTMLResponse(_GONE, status_code=404, headers=_NO_STORE)
    return HTMLResponse(
        _PAGE.replace("__BASE__", settings.base_path),
        headers={**_NO_STORE, "Content-Security-Policy": _PAGE_POLICY},
    )


@public_router.get("/p/vault/{token}/data")
def export_data(token: str, settings: AppSettings, conn: Db) -> Response:
    found = vault.export_for(settings, conn, token, use=False) if _token_ok(token) else None
    if found is None:
        return JSONResponse({"error": "gone"}, status_code=404, headers=_NO_STORE)
    return JSONResponse(found, headers=_NO_STORE)


@public_router.post("/p/vault/{token}/done", status_code=204)
def export_done(token: str, request: Request, settings: AppSettings, conn: Db) -> Response:
    if _token_ok(token):
        vault.export_for(settings, conn, token, use=True)
    return Response(status_code=204, headers=_NO_STORE)
