"""Runtime configuration.

Every setting has a working default so `docker run` needs no environment variables. Override
with INBOX_* variables where needed.

On its own, an install is one business: its database and backups are in the data folder. Behind
StudioHub (STUDIO_HUB=on) the data folder is the hub's, and each account the hub names has its
own folder in it, `<data>/<account>/inbox/`, holding that account's database and backups. The
account is the one the current request (or the worker's current pass) is for, so
`database_path`, `backup_dir` and `public_url` follow it: code that uses them needs no account of
its own.

The mail server (Stalwart) is different: there is one for the whole install, serving every
account's domain, and its data lives in `<data>/stalwart/` (`stalwart_dir`). That's the "one
shared Stalwart serving many domains" of the design (§9).
"""

from __future__ import annotations

import contextvars
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

# In a source checkout the built web app sits at web/dist; the Docker image copies it to /app/web.
_REPO_WEB = Path(__file__).resolve().parents[3] / "web" / "dist"
APP_FOLDER = "inbox"

ACCOUNT_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
"""A hub account's username: lower case and DNS-safe, and its folder's name."""

CURRENT_ACCOUNT: contextvars.ContextVar[str | None] = contextvars.ContextVar("inbox_account", default=None)
"""Behind StudioHub: the account the current request or worker pass is for."""


class NoAccount(LookupError):
    """Behind StudioHub, something needed an account's data with no account named."""


@contextmanager
def account(name: str) -> Iterator[None]:
    """Work as `name` (behind StudioHub) until the block ends."""
    if not ACCOUNT_NAME.match(name):
        raise ValueError(f"Not an account name: {name!r}")
    token = CURRENT_ACCOUNT.set(name)
    try:
        yield
    finally:
        CURRENT_ACCOUNT.reset(token)


def _flag(name: str, default: str = "") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def _port(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True, slots=True)
class MailPorts:
    """Where the mail services listen inside the container, and the ports people's phones and
    other mail servers use from outside (the installer, or StudioHub, publishes one to the other).
    Inside, every port is above 1024, so the server never needs to run as root."""

    smtp: int = 2525
    """Mail from other servers. Published as 25."""
    submission: int = 5587
    """Phones and mail apps sending (STARTTLS). Published as 587."""
    submissions: int = 4465
    """Phones and mail apps sending (TLS from the start). Published as 465."""
    imaps: int = 9993
    """Phones and mail apps reading. Published as 993."""
    http: int = 8085
    """Stalwart's own web API, on 127.0.0.1 only: just Inbox talks to it."""

    public_smtp: int = 25
    public_submission: int = 587
    public_submissions: int = 465
    public_imaps: int = 993


@dataclass(frozen=True, slots=True)
class Settings:
    data_dir: Path
    """Holds the database and backups (behind StudioHub: every account's folder) and the mail
    server's data. Mounted as a volume in Docker."""

    base_url: str = "http://localhost:8080"
    spam_rules: str = "/usr/share/inbox/spam-filter-rules.json.gz"
    """The spam filter's rules, shipped in the image (INBOX_SPAM_RULES): Stalwart reads them from
    here rather than fetching the latest from GitHub as it starts (stalwart/admin.py)."""
    """Public address of this install. Behind StudioHub it includes the path (/inbox), and on a
    hosted hub holds {account}."""

    web_dir: Path = field(default=_REPO_WEB)
    """The built web app (`web/dist`)."""

    run_worker: bool = False
    """Run the background worker (forwarding ends, reminders, health checks) in the web process."""

    hub: bool = False
    """Behind StudioHub: it signs people in and names the account on every request (hub.py)."""

    base_path: str = ""
    """Where the app lives under its address: "" on its own, "/inbox" behind StudioHub."""

    gateway_ips: tuple[str, ...] = ()
    """Behind StudioHub: the gateway's addresses, the only ones whose X-Studio-* headers count."""

    hub_url: str = ""
    """Behind StudioHub: its internal address, for its keys and its list of people."""

    app_credential: str = ""
    """Behind StudioHub: this install's credential for the hub's API."""

    site_hosts: tuple[str, ...] = ()
    """On its own: the root domain (and www.) when Inbox is on a subdomain of it, e.g.
    ("wickedmail.email", "www.wickedmail.email") for inbox.wickedmail.email. Inbox serves a simple
    website there (website.py), from the `website` folder, until the owner puts their own in it."""

    host_data_dir: str = ""
    """Where `data_dir` is on the server, outside the container (INBOX_HOST_DATA_DIR, set by the
    installer): only to tell the owner where to put their website's files."""

    mail_host: str = ""
    """The mail server's name, e.g. mail.yourbusiness.com: what MX records, phones and
    certificates use. Empty: mail.<the domain of base_url>."""

    stalwart_bin: str = ""
    """The Stalwart program. Set (as in the Docker image): Inbox starts it, watches it, and stops
    it for backups. Empty: Stalwart is run by something else at `stalwart_url`."""

    stalwart_url: str = ""
    """Stalwart's own API. Empty: http://127.0.0.1:<ports.http>."""

    stalwart_admin: str = ""
    """`admin:<password>` for an external Stalwart. A managed one gets its own, kept in
    stalwart_dir/admin.secret."""

    ports: MailPorts = field(default_factory=MailPorts)

    spam_network_checks: bool = True
    """Let the spam filter ask public services (Pyzor, DNS block lists). Off for tests and
    servers with no outside DNS."""

    acme_email: str = ""
    """For Let's Encrypt's notices about the mail server's certificate."""

    acme_directory: str = "https://acme-v02.api.letsencrypt.org/directory"

    @property
    def secure_cookies(self) -> bool:
        return self.base_url.startswith("https://")

    @property
    def account_name(self) -> str | None:
        """The account being worked for: None on its own install."""
        if not self.hub:
            return None
        name = CURRENT_ACCOUNT.get()
        if name is None:
            raise NoAccount("No StudioHub account named for this work")
        return name

    def account_dir(self, name: str) -> Path:
        return self.data_dir / name / APP_FOLDER

    @property
    def folder(self) -> Path:
        """This account's (or this install's) folder: its database and backups."""
        name = self.account_name
        return self.data_dir if name is None else self.account_dir(name)

    @property
    def database_path(self) -> Path:
        return self.folder / "inbox.db"

    @property
    def backup_dir(self) -> Path:
        return self.folder / "backups"

    @property
    def website_dir(self) -> Path:
        """The root domain's website (`site_hosts`): the owner's own files go here."""
        return self.folder / "website"

    @property
    def site_url(self) -> str:
        """The website's address, or "" when there isn't one."""
        return f"https://{self.site_hosts[0]}" if self.site_hosts else ""

    @property
    def exports_dir(self) -> Path:
        """Mailbox exports (.zip of .mbox files) waiting to be downloaded."""
        return self.folder / "exports"

    @property
    def install_dir(self) -> Path:
        """What belongs to the whole install rather than one account: the data folder on its own,
        and `<data>/_apps/inbox/` behind StudioHub, the one folder outside the accounts' that the
        hub gives Inbox (the data folder's top level is the hub's, and Inbox can't write there)."""
        return self.data_dir / "_apps" / APP_FOLDER if self.hub else self.data_dir

    @property
    def stalwart_dir(self) -> Path:
        """The mail server's own folder: its config.json, data (RocksDB) and logs. One for the
        whole install, behind StudioHub too."""
        return self.install_dir / "stalwart"

    @property
    def secrets_dir(self) -> Path:
        """The key that encrypts mailbox credentials, and the mail server's admin password.
        Never inside a database, so a copied database alone opens nothing."""
        return self.install_dir / "secrets"

    @property
    def jmap_url(self) -> str:
        return (self.stalwart_url or f"http://127.0.0.1:{self.ports.http}").rstrip("/")

    @property
    def mail_hostname(self) -> str:
        if self.mail_host:
            return self.mail_host
        host = (urlsplit(self.base_url.replace("{account}", "x")).hostname or "localhost").lower()
        parts = host.split(".")
        if len(parts) > 2 and not host.replace(".", "").isdigit():
            parts = parts[1:]  # inbox.acme.com → acme.com
        return "mail." + ".".join(parts) if len(parts) > 1 else host

    @property
    def public_url(self) -> str:
        """The address people use for this account (or install), path included, no trailing
        slash: links in emails, the phone set-up profile."""
        if not self.hub:
            return self.base_url + self.base_path
        address = self.base_url.replace("{account}", self.account_name or "")
        return address if address.endswith(self.base_path) else address + self.base_path

    def hub_accounts(self) -> list[str]:
        """Behind StudioHub: every account with an Inbox folder."""
        if not self.data_dir.exists():
            return []
        return sorted(
            p.parent.parent.name
            for p in self.data_dir.glob(f"*/{APP_FOLDER}/inbox.db")
            if ACCOUNT_NAME.match(p.parent.parent.name)
        )

    @classmethod
    def from_env(cls) -> Settings:
        hub = _flag("STUDIO_HUB")
        base_path = os.environ.get("STUDIO_BASE_PATH", "/inbox") if hub else ""
        base_path = base_path.strip().rstrip("/")
        if base_path and not base_path.startswith("/"):
            base_path = "/" + base_path
        ports = MailPorts(
            smtp=_port("INBOX_SMTP_PORT", 2525),
            submission=_port("INBOX_SUBMISSION_PORT", 5587),
            submissions=_port("INBOX_SUBMISSIONS_PORT", 4465),
            imaps=_port("INBOX_IMAPS_PORT", 9993),
            http=_port("INBOX_STALWART_HTTP_PORT", 8085),
            public_smtp=_port("INBOX_PUBLIC_SMTP_PORT", 25),
            public_submission=_port("INBOX_PUBLIC_SUBMISSION_PORT", 587),
            public_submissions=_port("INBOX_PUBLIC_SUBMISSIONS_PORT", 465),
            public_imaps=_port("INBOX_PUBLIC_IMAPS_PORT", 993),
        )
        return cls(
            data_dir=Path(os.environ.get("INBOX_DATA_DIR", "./data")).resolve(),
            base_url=os.environ.get("INBOX_BASE_URL", "http://localhost:8080").rstrip("/"),
            web_dir=Path(os.environ.get("INBOX_WEB_DIR", str(_REPO_WEB))).resolve(),
            run_worker=os.environ.get("INBOX_WORKER", "1") == "1",
            hub=hub,
            base_path=base_path,
            gateway_ips=tuple(
                ip.strip() for ip in os.environ.get("STUDIO_GATEWAY_IPS", "").split(",") if ip.strip()
            ),
            hub_url=os.environ.get("STUDIO_HUB_URL", "").strip().rstrip("/"),
            app_credential=os.environ.get("STUDIO_APP_CREDENTIAL", "").strip(),
            host_data_dir=os.environ.get("INBOX_HOST_DATA_DIR", "").strip().rstrip("/"),
            mail_host=os.environ.get("INBOX_MAIL_HOST", "").strip().lower(),
            site_hosts=()
            if hub
            else tuple(
                h.strip().lower().rstrip(".")
                for h in os.environ.get("INBOX_SITE_HOSTS", "").split(",")
                if h.strip()
            ),
            stalwart_bin=os.environ.get("INBOX_STALWART_BIN", "").strip(),
            stalwart_url=os.environ.get("INBOX_STALWART_URL", "").strip(),
            stalwart_admin=os.environ.get("INBOX_STALWART_ADMIN", "").strip(),
            spam_rules=os.environ.get("INBOX_SPAM_RULES", "/usr/share/inbox/spam-filter-rules.json.gz"),
            ports=ports,
            spam_network_checks=_flag("INBOX_SPAM_NETWORK_CHECKS", "1"),
            acme_email=os.environ.get("INBOX_ACME_EMAIL", "").strip(),
            acme_directory=os.environ.get(
                "INBOX_ACME_DIRECTORY", "https://acme-v02.api.letsencrypt.org/directory"
            ).strip(),
        )
