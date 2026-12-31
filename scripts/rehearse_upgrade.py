"""Rehearse the mail server upgrade end to end: an install made by an older Inbox on Stalwart 0.16
(mail, a file, a calendar event, a second mailbox), then the current Inbox started on the same
data, which must move it to Stalwart 1.x by itself and show everything again.

    python scripts/rehearse_upgrade.py --old-src OLD/server --old-stalwart BIN \\
        --new-stalwart BIN --migrate BIN [--work DIR]

`--old-src` is the server folder of the older Inbox (e.g. a `git worktree` of v0.14.0); the
current Inbox is this checkout. Both run with this Python, which needs both's dependencies.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import smtplib
import subprocess
import sys
import tempfile
import time
from email.message import EmailMessage
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent.parent / "server"
PORT = 18090
PORTS = {
    "INBOX_SMTP_PORT": "42525",
    "INBOX_SUBMISSION_PORT": "45587",
    "INBOX_SUBMISSIONS_PORT": "44465",
    "INBOX_IMAPS_PORT": "49993",
    "INBOX_STALWART_HTTP_PORT": "48085",
}
OWNER = {
    "name": "Olive Owner",
    "email": "olive@owners.example",
    "password": "correct horse battery",
}
DOMAIN = "rehearsal-upgrade.test"


def start(
    src: Path, work: Path, stalwart: str, log: Path, **extra: str
) -> subprocess.Popen[bytes]:
    web = work / "web"
    web.mkdir(exist_ok=True)
    (web / "index.html").write_text("<!doctype html><title>Inbox</title>")
    env = {
        **os.environ,
        **PORTS,
        **extra,
        "INBOX_DATA_DIR": str(work / "data"),
        "INBOX_WEB_DIR": str(web),
        "INBOX_STALWART_BIN": stalwart,
        "INBOX_SPAM_NETWORK_CHECKS": "0",
        "INBOX_MAIL_HOST": f"mail.{DOMAIN}",
        "PYTHONPATH": str(src),
    }
    code = "import sys; from studioapps.inbox.cli import main; sys.exit(main(sys.argv[1:]))"
    return subprocess.Popen(
        [sys.executable, "-c", code, "serve", "--port", str(PORT)],
        cwd=src,
        env=env,
        stdout=log.open("ab"),
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def stop(proc: subprocess.Popen[bytes]) -> None:
    os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(60)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(10)


def client() -> httpx.Client:
    return httpx.Client(base_url=f"http://127.0.0.1:{PORT}/api/v1", timeout=30)


def wait_for(check, what: str, timeout: float = 240):  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    last: object = None
    while time.monotonic() < deadline:
        try:
            got = check()
            if got:
                return got
        except Exception as exc:  # keep trying until the deadline
            last = exc
        time.sleep(1)
    sys.exit(f"FAILED: {what} (last: {last})")


def signed_in() -> tuple[httpx.Client, dict[str, str]]:
    c = client()
    # The sign-in page's two steps (0.38.0): the user name, then the password with its token,
    # no sooner than a person could type it.
    start = c.post("/auth/login/start", json={"username": OWNER["email"]})
    start.raise_for_status()
    time.sleep(1.2)
    r = c.post(
        "/auth/login",
        json={"username": OWNER["email"], "password": OWNER["password"], "token": start.json()["token"]},
    )
    r.raise_for_status()
    return c, {"X-CSRF-Token": r.json()["csrf_token"]}


def mailbox(c: httpx.Client) -> dict:  # type: ignore[type-arg]
    return c.get("/mail").json()["data"][0]


def make_old_install(args: argparse.Namespace, work: Path) -> None:
    proc = start(Path(args.old_src), work, args.old_stalwart, work / "old.log")
    try:
        wait_for(
            lambda: client().get("/health").status_code == 200,
            "the old Inbox answering",
            60,
        )
        c = client()
        r = c.post("/auth/setup", json=OWNER)
        r.raise_for_status()
        h = {"X-CSRF-Token": r.json()["csrf_token"]}

        def choose() -> bool:
            r = c.put("/settings/domain", json={"domain": DOMAIN}, headers=h)
            if r.status_code != 200:
                raise RuntimeError(f"{r.status_code} {r.text[:300]}")
            return True

        wait_for(choose, "choosing the domain on the old Inbox")
        box = wait_for(lambda: mailbox(c), "the owner's mailbox on the old Inbox")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = (
            "friend@outside.test",
            box["address"],
            "Before the upgrade",
        )
        msg.set_content("Written while the mail server was 0.16.")

        def deliver() -> (
            bool
        ):  # once the mail server has its rules for port 25 (just after it starts)
            with smtplib.SMTP(
                "127.0.0.1", int(PORTS["INBOX_SMTP_PORT"]), timeout=30
            ) as smtp:
                smtp.send_message(msg)
            return True

        wait_for(deliver, "delivering a message to the old Inbox", 60)
        wait_for(lambda: c.get(f"/mail/{box['id']}/messages", params={"q": "upgrade"}).json()["data"],
                 "the message arriving on the old Inbox")  # fmt: skip
        space = c.get("/files/spaces").json()["data"][0]["id"]
        r = c.post("/files/upload", data={"folder": f"{space}.", "path": "", "on_clash": "ask"},
                   files={"file": ("timetable.txt", b"Mon 7am yoga", "text/plain")}, headers=h)  # fmt: skip
        assert r.status_code == 201, r.text
        cal = c.get("/calendar/calendars").json()["data"][0]["id"]
        event = {"calendar_id": cal, "title": "Studio open day", "start": "2027-01-09T10:00",
                 "end": "2027-01-09T12:00", "time_zone": "Australia/Perth"}  # fmt: skip
        r = c.post("/calendar/events", json=event, headers=h)
        assert r.status_code == 201, r.text
        print("Old install made: a message, a file and an event, on Stalwart 0.16")
    except BaseException:
        lines = (work / "old.log").read_text(errors="replace").splitlines()
        print("\n".join(line for line in lines if "HTTP/1.1" not in line)[-6000:])
        mail_log = work / "data" / "stalwart" / "logs" / "console.log"
        if mail_log.exists():
            print(mail_log.read_text(errors="replace")[-3000:])
        raise
    finally:
        stop(proc)


def upgrade_and_check(args: argparse.Namespace, work: Path) -> None:
    proc = start(
        HERE,
        work,
        args.new_stalwart,
        work / "new.log",
        INBOX_STALWART_MIGRATE_BIN=args.migrate,
    )
    try:
        wait_for(
            lambda: client().get("/health").status_code == 200,
            "the new Inbox answering",
            60,
        )
        c, _ = wait_for(signed_in, "signing in on the new Inbox")
        box = wait_for(lambda: mailbox(c), "the mailbox after the upgrade")
        found = wait_for(
            lambda: c.get(
                f"/mail/{box['id']}/messages", params={"q": "upgrade"}
            ).json()["data"],
            "the message from before the upgrade",
        )
        assert found[0]["subject"] == "Before the upgrade", found

        def answered(path: str, **params: str) -> list[dict]:
            # The mail server restarts once more, a second or so, as Inbox gives it its settings:
            # only that (a 503) is waited out. Anything else is a real failure.
            def ask() -> httpx.Response | None:
                r = c.get(path, params=params)
                return None if r.status_code == 503 else r

            r = wait_for(ask, f"{path} after the upgrade")
            assert r.status_code == 200, r.text
            return r.json()["data"]

        space = answered("/files/spaces")[0]["id"]
        names = [n["name"] for n in answered(f"/files/list/{space}.")]
        assert "timetable.txt" in names, names
        events = answered(
            "/calendar/events", start="2027-01-08", end="2027-01-10", tz="Australia/Perth"
        )
        assert [e["title"] for e in events] == ["Studio open day"], events
        stalwart = work / "data" / "stalwart"
        assert (stalwart / ".store-version").read_text().strip() == "1"
        assert (stalwart / "data-0.16" / "CURRENT").exists(), (
            "the old store wasn't kept"
        )
        print(
            "Upgraded: the message, the file and the event are all there on Stalwart 1.x"
        )
    finally:
        stop(proc)
        print((work / "new.log").read_text(errors="replace")[-3000:])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--old-src", required=True)
    parser.add_argument("--old-stalwart", required=True)
    parser.add_argument("--new-stalwart", required=True)
    parser.add_argument("--migrate", required=True)
    parser.add_argument("--work", default="")
    args = parser.parse_args()
    work = Path(args.work or tempfile.mkdtemp(prefix="inbox-upgrade-"))
    shutil.rmtree(work / "data", ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    make_old_install(args, work)
    upgrade_and_check(args, work)
    return 0


if __name__ == "__main__":
    sys.exit(main())
