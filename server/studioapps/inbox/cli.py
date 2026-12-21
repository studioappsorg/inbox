"""Command line: `inbox serve | migrate | backup | restore | reset-password | mail-log |
upgrade-mail-server`."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .config import Settings, account
from .db import connect, migrate, transaction


def _serve(args: argparse.Namespace) -> int:
    import logging

    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if os.environ.get("INBOX_WEB_WATCH") == "1":
        from .devweb import start_watch

        start_watch()
    if os.environ.get("INBOX_EXIT_WITH_LAUNCHER") == "1":
        _exit_with_launcher()
    trusted = os.environ.get("INBOX_TRUSTED_PROXIES", "127.0.0.1")
    uvicorn.run(
        "studioapps.inbox.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=trusted,
    )
    return 0


def _exit_with_launcher() -> None:
    """Shut down when the launcher that started us goes (scripts/dev.mjs, used by VS Code's F5)."""
    import _thread
    import signal
    import threading

    def watch() -> None:
        while sys.stdin.read(4096):
            pass
        _thread.interrupt_main(signal.SIGINT)

    threading.Thread(target=watch, name="exit-with-launcher", daemon=True).start()


def _migrate(_: argparse.Namespace) -> int:
    settings = Settings.from_env()
    if settings.hub:
        for name in settings.hub_accounts():
            with account(name):
                applied = migrate(settings)
            print(f"{name}: " + ("applied " + ", ".join(applied) if applied else "up to date"))
        return 0
    applied = migrate(settings)
    print("Applied: " + ", ".join(applied) if applied else "Database is up to date.")
    return 0


def _backup(args: argparse.Namespace) -> int:
    """Asks the running server to make the backup: only it can stop the mail server for the copy."""
    from .backup import token

    settings = Settings.from_env()
    port = int(os.environ.get("INBOX_PORT", "8080"))
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/internal/backup?keep={args.keep}",
        method="POST",
        headers={"X-Backup-Token": token(settings)},
    )
    try:
        with urllib.request.urlopen(request, timeout=3600) as response:  # our own server
            result = json.load(response)
    except (urllib.error.URLError, OSError) as exc:
        print(f"Inbox isn't answering on port {port}, so no backup was made ({exc}).", file=sys.stderr)
        return 1
    if not args.quiet:
        print(f"Backed up to {result['path']} (mail stopped for {result['mail_server_stopped_seconds']}s)")
    return 0


def _restore(args: argparse.Namespace) -> int:
    """Run with Inbox stopped: `inbox restore` on the server does this for you."""
    from .backup import restore
    from .sealed import SealedError

    settings = Settings.from_env()
    try:
        restore(settings, Path(args.file), Path(args.key) if args.key else None)
    except SealedError as exc:
        print(
            f"Couldn't open {args.file}: {exc}. On a new server, give the recovery key: --key FILE",
            file=sys.stderr,
        )
        return 1
    print("Restored. Start Inbox again.")
    return 0


def _reset_password(args: argparse.Namespace) -> int:
    import secrets

    from .accounts import end_other_sessions, hash_password
    from .schemas import normalise_email

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    password = secrets.token_urlsafe(12)
    with transaction(conn):
        row = conn.execute("SELECT id FROM users WHERE email = ?", (normalise_email(args.email),)).fetchone()
        if row:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), row["id"])
            )
            end_other_sessions(conn, row["id"], None)
    conn.close()
    if not row:
        print("No one signs in with that email address.", file=sys.stderr)
        return 1
    print(f"New password for {args.email}:\n\n    {password}\n\nThey've been signed out everywhere.")
    return 0


def _reset_two_step(args: argparse.Namespace) -> int:
    from .schemas import normalise_email
    from .signin import clear

    settings = Settings.from_env()
    migrate(settings)
    conn = connect(settings.database_path)
    with transaction(conn):
        row = conn.execute("SELECT id FROM users WHERE email = ?", (normalise_email(args.email),)).fetchone()
        gone = clear(conn, row["id"]) if row else 0
    conn.close()
    if not row:
        print("No one signs in with that email address.", file=sys.stderr)
        return 1
    print(f"Two-step sign-in is off for {args.email} ({gone} removed): their password alone signs in.")
    return 0


def _mail_log(args: argparse.Namespace) -> int:
    settings = Settings.from_env()
    logs = sorted((settings.stalwart_dir / "logs").glob("stalwart.log*"))
    if not logs:
        print("No mail server log yet.", file=sys.stderr)
        return 1
    lines = logs[-1].read_text(errors="replace").splitlines()[-args.lines :]
    print("\n".join(lines))
    return 0


def _upgrade_mail_server(args: argparse.Namespace) -> int:
    """Inbox does this itself when it starts; this is for doing it by hand (Inbox stopped), seeing
    where it stands, or deleting the old copy once the new one works."""
    from .stalwart import upgrade

    settings = Settings.from_env()
    p = upgrade.paths(settings)
    if args.remove_old:
        print("Old copy deleted." if upgrade.remove_old(settings) else "There's no old copy to delete.")
        return 0
    if not upgrade.needed(settings):
        kept = sorted(p.folder.glob(p.old.name + "*"))
        print("The mail server's data is in the new layout (Stalwart 1.x); nothing to do.")
        if kept:
            print(f"The copy from before the upgrade is kept in {kept[-1]}.")
            print("Once mail works, delete it: inbox upgrade-mail-server --remove-old")
        return 0
    need, free = upgrade.room(settings)
    print(
        "The mail server's data needs moving to Stalwart 1.x "
        f"({need // 1_000_000} MB needed, {free // 1_000_000} MB free)."
    )
    if args.check:
        return 0
    try:
        upgrade.run(settings, say=print)
    except upgrade.UpgradeProblem as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="inbox", description="Inbox server")
    commands = parser.add_subparsers(dest="command", required=True)

    serve = commands.add_parser("serve", help="Run the web server, the mail server and the background worker")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    serve.set_defaults(run=_serve)

    commands.add_parser("migrate", help="Apply database migrations").set_defaults(run=_migrate)

    backup = commands.add_parser(
        "backup", help="Back up the databases and the mail (the server must be running)"
    )
    backup.add_argument("--keep", type=int, default=0, help="Keep only this many backups (0: keep all)")
    backup.add_argument("--quiet", action="store_true")
    backup.set_defaults(run=_backup)

    restore = commands.add_parser("restore", help="Put a backup back (with Inbox stopped)")
    restore.add_argument("file")
    restore.add_argument("--key", help="The recovery key file, for a backup from another server")
    restore.set_defaults(run=_restore)

    reset = commands.add_parser("reset-password", help="Set a new random password for someone locked out")
    reset.add_argument("--email", required=True)
    reset.add_argument(
        "--account", default=os.environ.get("INBOX_ACCOUNT", ""), help="Behind StudioHub: the account"
    )
    reset.set_defaults(run=_reset_password)

    two = commands.add_parser(
        "reset-two-step", help="Turn off two-step sign-in for someone who's lost their phone and codes"
    )
    two.add_argument("--email", required=True)
    two.set_defaults(run=_reset_two_step)

    mail_log = commands.add_parser("mail-log", help="The end of the mail server's log")
    mail_log.add_argument("--lines", type=int, default=200)
    mail_log.set_defaults(run=_mail_log)

    up = commands.add_parser(
        "upgrade-mail-server",
        help="Move the mail server's data to Stalwart 1.x (Inbox does this when it starts)",
    )
    up.add_argument("--check", action="store_true", help="Only say whether it's needed")
    up.add_argument("--remove-old", action="store_true", help="Delete the copy kept from before the upgrade")
    up.set_defaults(run=_upgrade_mail_server)

    args = parser.parse_args(argv)
    name = getattr(args, "account", "")
    if Settings.from_env().hub and args.command == "reset-password":
        if not name:
            print("Behind StudioHub, say which account with --account NAME.", file=sys.stderr)
            return 2
        with account(name):
            result: int = args.run(args)
        return result
    outcome: int = args.run(args)
    return outcome


if __name__ == "__main__":
    sys.exit(main())
