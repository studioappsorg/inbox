"""
Inbox ·
scripts/dev_setup.py

Get a source checkout ready to run, and do nothing if it already is.

VS Code runs this before every F5 (the "setup: if needed" task), so the first press makes the
Python environment in .venv and installs the web app's packages, and later presses take about
a second. It reinstalls only when server/pyproject.toml or web/package-lock.json has changed.

Run it by hand with:  python3 scripts/dev_setup.py   (Windows: py -3 scripts\\dev_setup.py)

Copyright (c) 2026 Gavin Melhuish
MIT License; see LICENSE in the project root.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import hashlib
import io
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
WINDOWS = sys.platform == "win32"
PYTHON = VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stale(stamp: Path, source: Path) -> bool:
    return not stamp.exists() or stamp.read_text().strip() != digest(source)


def run(cmd: list[str], cwd: Path) -> None:
    print("  $", " ".join(cmd), flush=True)
    if subprocess.call(cmd, cwd=cwd) != 0:
        sys.exit("\nSetup stopped: that command failed (see above).")


def python() -> None:
    if sys.version_info < (3, 12):
        sys.exit(
            f"Inbox needs Python 3.12 or newer; this is {sys.version.split()[0]}.\n"
            "Install it from python.org (on Windows, tick 'Add python.exe to PATH') and press F5 again."
        )
    if not PYTHON.exists():
        print("Making the Python environment in .venv …", flush=True)
        venv.EnvBuilder(with_pip=True).create(VENV)
    stamp = VENV / ".inbox-installed"
    pyproject = ROOT / "server" / "pyproject.toml"
    if stale(stamp, pyproject):
        print("Installing the server and its development tools …", flush=True)
        run([str(PYTHON), "-m", "pip", "install", "--upgrade", "--quiet", "pip"], ROOT)
        run([str(PYTHON), "-m", "pip", "install", "--quiet", "-e", "server[dev]"], ROOT)
        stamp.write_text(digest(pyproject))


def web() -> None:
    npm = shutil.which("npm")
    if not npm:
        sys.exit("Node.js isn't installed (npm wasn't found). Install Node 22 or newer from nodejs.org and press F5 again.")
    stamp = ROOT / "web" / "node_modules" / ".inbox-installed"
    lock = ROOT / "web" / "package-lock.json"
    if stale(stamp, lock):
        print("Installing the web app's packages …", flush=True)
        run([npm, "ci", "--no-audit", "--no-fund"], ROOT / "web")
        stamp.write_text(digest(lock))


# The mail server Inbox runs beside it, as in the Docker image: the same version, checked.
STALWART_VERSION = "0.16.27"
STALWART_BUILDS = {
    ("darwin", "arm64"): ("aarch64-apple-darwin.tar.gz", "08d47f26619b7a251b1d364bb639eff705bff24f916531a1ebdb1ba23d2e475a"),
    ("darwin", "x86_64"): ("x86_64-apple-darwin.tar.gz", "5b55fceea663ab5a3d08bf580bd5328a8c7ea8cf83623d7b4758d3f43c5b45a2"),
    ("linux", "x86_64"): ("x86_64-unknown-linux-gnu.tar.gz", "3d4548053e7130cdc6288134e28aecc5004f22549cc52a1dbda0ca48ff0b301a"),
    ("linux", "aarch64"): ("aarch64-unknown-linux-gnu.tar.gz", "215301c8449e3bf8efd4c39cd557dc65dc37ec5bedab47f15c22ef24631100d7"),
    ("win32", "amd64"): ("x86_64-pc-windows-msvc.zip", "481cb39ca977c3f61bb11d1f1cfee936f8b690454327df5cd2dfe2503a384625"),
}
STALWART = ROOT / "stalwart-bin" / ("stalwart.exe" if WINDOWS else "stalwart")


def stalwart() -> None:
    stamp = ROOT / "stalwart-bin" / ".version"
    if STALWART.exists() and stamp.exists() and stamp.read_text().strip() == STALWART_VERSION:
        return
    key = (sys.platform, platform.machine().lower())
    if key not in STALWART_BUILDS:
        sys.exit(f"No Stalwart build for {key}; set INBOX_STALWART_BIN to one you have.")
    name, wanted = STALWART_BUILDS[key]
    url = f"https://github.com/stalwartlabs/stalwart/releases/download/v{STALWART_VERSION}/stalwart-{name}"
    print(f"Downloading the mail server (Stalwart {STALWART_VERSION}) …", flush=True)
    with urllib.request.urlopen(url, timeout=300) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != wanted:
        sys.exit("The downloaded Stalwart isn't the one expected (checksum differs). Nothing was changed.")
    STALWART.parent.mkdir(exist_ok=True)
    member = STALWART.name
    if name.endswith(".zip"):
        STALWART.write_bytes(zipfile.ZipFile(io.BytesIO(data)).read(member))
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            found = archive.extractfile(member)
            assert found is not None
            STALWART.write_bytes(found.read())
    STALWART.chmod(0o755)
    stamp.write_text(STALWART_VERSION)


if __name__ == "__main__":
    python()
    web()
    stalwart()
    print("Ready. The server builds the web app as it starts.", flush=True)
