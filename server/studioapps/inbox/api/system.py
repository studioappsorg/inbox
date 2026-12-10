"""/api/v1/health"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .. import __version__
from ..config import CURRENT_ACCOUNT, Settings
from ..db import connect

router = APIRouter(tags=["System"])


@router.get("/health", summary="Health check")
def health(request: Request) -> dict[str, Any]:
    """Unauthenticated. Used by Docker and uptime monitors. Says whether the mail server is
    answering too, but stays 200 while it starts, so Docker doesn't restart Inbox for it."""
    settings: Settings = request.app.state.settings
    if settings.hub and CURRENT_ACCOUNT.get() is None:
        settings.install_dir.mkdir(parents=True, exist_ok=True)
    else:
        conn = connect(settings.database_path)
        try:
            conn.execute("SELECT 1").fetchone()
        finally:
            conn.close()
    mail = request.app.state.mail
    return {
        "status": "ok",
        "version": __version__,
        "mail_server": "running" if (not mail.process.managed or mail.process.running()) else "stopped",
    }


@router.post("/internal/backup", include_in_schema=False)
def internal_backup(request: Request, keep: int = 0) -> dict[str, Any]:
    """For `inbox backup` on the server itself: only from 127.0.0.1, with the backup token."""
    import hmac

    from .. import backup

    settings: Settings = request.app.state.settings
    given = request.headers.get("x-backup-token", "")
    if (request.client is None or request.client.host not in ("127.0.0.1", "::1")) or not hmac.compare_digest(
        given, backup.token(settings)
    ):
        from ..errors import ProblemError

        raise ProblemError(403, "forbidden", "Not allowed", None)
    path, stopped = backup.make(settings, request.app.state.mail)
    removed = backup.keep_newest(settings, keep) if keep > 0 else 0
    return {"path": str(path), "mail_server_stopped_seconds": round(stopped, 1), "removed": removed}
