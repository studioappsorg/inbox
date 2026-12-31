"""Inbox as the mail server's administrator: the server's own settings, domains, mailboxes,
shared mailboxes and the way out to the sending provider.

Everything here goes through Stalwart's JMAP management objects. Stalwart keeps them in its
data store, so they're in every backup of it, and needs telling to reload (`reload()`) after
most changes; its listeners need a restart (`StalwartProcess.restart`).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..config import Settings
from ..sieve import MAX_FORWARDS
from .client import ADMIN_USING, Jmap, JmapError, Login, as_list, as_set, set_result
from .process import admin_password, admin_username

log = logging.getLogger("inbox.stalwart")

GB = 1024**3


def admin(settings: Settings) -> Jmap:
    return Jmap(settings.jmap_url, Login(admin_username(settings), admin_password(settings)))


def _one(jmap: Jmap, method: str, args: dict[str, Any]) -> dict[str, Any]:
    return jmap.one(method, args, ADMIN_USING)


def reload(jmap: Jmap) -> None:
    """Apply changed settings. Stalwart checks the whole configuration first and refuses all of it
    if anything is wrong, naming what (raised as JmapError)."""
    answer = _one(jmap, "x:Action/set", {"create": {"r": {"@type": "ReloadSettings"}}})
    set_result(answer, "r")


# ---------------------------------------------------------------------------- the server


def _listener(
    name: str, port: int, protocol: str, *, implicit: bool, host: str = "0.0.0.0"
) -> dict[str, Any]:
    return {
        "name": name,
        "bind": as_set([f"{host}:{port}"]),
        "protocol": protocol,
        "useTls": True,
        "implicitTls": implicit,
    }


def wanted_listeners(settings: Settings) -> dict[str, dict[str, Any]]:
    """Inbox's listeners: every port above 1024, so the server runs without root. POP3 and
    ManageSieve aren't offered; Stalwart's own web API answers on 127.0.0.1 only."""
    p = settings.ports
    found = {
        "smtp": _listener("smtp", p.smtp, "smtp", implicit=False),
        "submission": _listener("submission", p.submission, "smtp", implicit=False),
        "submissions": _listener("submissions", p.submissions, "smtp", implicit=True),
        "imaps": _listener("imaps", p.imaps, "imap", implicit=True),
        "http": {**_listener("http", p.http, "http", implicit=False, host="127.0.0.1"), "useTls": False},
    }
    return found


def start_settings(settings: Settings, jmap: Jmap) -> bool:
    """What Stalwart reads only as it starts: its listeners and its log file. Done in recovery
    mode before the first real start (process.py), so it never tries the ports it would choose
    itself (25, 443, 8080...), which inside the container are Inbox's or need root.
    Returns True when anything changed."""
    changed = False
    listeners = _one(jmap, "x:NetworkListener/get", {"ids": None})["list"]
    wanted = wanted_listeners(settings)
    by_name = {item["name"]: item for item in listeners}
    changes: dict[str, Any] = {"create": {}, "update": {}, "destroy": []}
    for item in listeners:
        if item["name"] not in wanted:
            changes["destroy"].append(item["id"])
    for name, want in wanted.items():
        have = by_name.get(name)
        if have is None:
            changes["create"][name] = want
            continue
        delta = {k: v for k, v in want.items() if k != "name" and have.get(k) != v}
        if delta:
            changes["update"][have["id"]] = delta
    if changes["create"] or changes["update"] or changes["destroy"]:
        answer = _one(jmap, "x:NetworkListener/set", {k: v for k, v in changes.items() if v})
        for key in changes["create"]:
            set_result(answer, key)
        for key in changes["update"]:
            set_result(answer, key, action="updated")
        changed = True

    tracers = _one(jmap, "x:Tracer/get", {"ids": None})["list"]
    logs = str(settings.stalwart_dir / "logs")
    for tracer in tracers:
        if tracer.get("@type") == "Log" and tracer.get("path") != logs:
            _one(jmap, "x:Tracer/set", {"update": {tracer["id"]: {"path": logs}}})
            changed = True

    changed |= _no_downloads_at_start(settings, jmap)

    pyzor = _one(jmap, "x:SpamPyzor/get", {"ids": ["singleton"]})["list"][0]
    if bool(pyzor.get("enable")) != settings.spam_network_checks:
        _one(jmap, "x:SpamPyzor/set", {"update": {"singleton": {"enable": settings.spam_network_checks}}})
    return changed


EMPTY_ZIP = b"PK\x05\x06" + b"\x00" * 18
"""A zip archive with nothing in it."""


def _no_downloads_at_start(settings: Settings, jmap: Jmap) -> bool:
    """A new Stalwart fetches files from GitHub as it first starts, and waits for them: on a day
    GitHub was slow, a new install's mail server (and every test run) sat for minutes, or for
    good. Nothing it needs to start comes from outside now:

    - its own web interface (/admin, /account) is off, and read from an empty archive here:
      Inbox speaks to Stalwart through its API and never opens those pages;
    - the spam filter's rules are the copy in Inbox's image (Dockerfile: a pinned release,
      checked), not the latest from GitHub;
    - with spam network checks off (tests, development), the IP-location lists it uses for spam
      scoring are off too; installs keep them, refreshed in the background.
    """
    changed = False
    if not settings.stalwart_bin:
        return changed  # a Stalwart run by something else: its files and downloads are its own
    # Stalwart puts its web interface back if it's removed, and fetches it even when it's off:
    # so it stays, off, fetched from an empty archive here instead of from GitHub.
    nothing = settings.stalwart_dir / "no-web-interface.zip"
    if not nothing.exists():
        nothing.parent.mkdir(parents=True, exist_ok=True)
        nothing.write_bytes(EMPTY_ZIP)
    for app in _one(jmap, "x:Application/get", {"ids": None})["list"]:
        if (
            "stalwartlabs/webui" not in str(app.get("resourceUrl", ""))
            and app.get("resourceUrl") != f"file://{nothing}"
        ):
            continue
        want = {"enable": False, "resourceUrl": f"file://{nothing}"}
        delta = {k: v for k, v in want.items() if app.get(k) != v}
        if delta:
            answer = _one(jmap, "x:Application/set", {"update": {app["id"]: delta}})
            set_result(answer, app["id"], action="updated")
            changed = True
    rules = f"file://{settings.spam_rules}"
    spam = _one(jmap, "x:SpamSettings/get", {"ids": ["singleton"], "properties": ["spamFilterRulesUrl"]})
    if spam["list"] and spam["list"][0].get("spamFilterRulesUrl") != rules:
        answer = _one(jmap, "x:SpamSettings/set", {"update": {"singleton": {"spamFilterRulesUrl": rules}}})
        set_result(answer, "singleton", action="updated")
        changed = True
    if not settings.spam_network_checks:
        # Off by pointing the lists at an empty file: Stalwart puts back its own lists (GitHub,
        # hundreds of MB to fetch and parse) at the next start when set to Disabled.
        empty = settings.stalwart_dir / "no-ip-lists.csv"
        if not empty.exists():
            empty.write_text("")
        lists = {f"file://{empty}": True}
        asn = _one(jmap, "x:Asn/get", {"ids": ["singleton"]})["list"]
        if asn and (asn[0].get("asnUrls") != lists or asn[0].get("geoUrls") != lists):
            answer = _one(
                jmap, "x:Asn/set",
                {"update": {"singleton": {"@type": "Resource", "asnUrls": lists, "geoUrls": lists}}},
            )  # fmt: skip
            set_result(answer, "singleton", action="updated")
            changed = True
    return changed


# Stalwart's own rules tell mail from other servers (no sign-in, SPF/DKIM checks, strict EHLO)
# from phones' mail (sign-in required) by the port: 25. Inside the container that port is
# another (ports.smtp), so the rules are told so.
PORT_RULES = ("x:MtaStageAuth", "x:MtaStageData", "x:MtaStageEhlo", "x:SenderAuth")
_PORT_25 = re.compile(r"local_port (==|!=) \d+")


def smtp_port_rules(settings: Settings, jmap: Jmap) -> bool:
    changed = False
    for name in PORT_RULES:
        found = _one(jmap, f"{name}/get", {"ids": ["singleton"]})["list"]
        if not found:
            continue
        item = found[0]
        delta: dict[str, Any] = {}
        for key, value in item.items():
            if key == "id":
                continue
            text = json.dumps(value)
            fixed = _PORT_25.sub(lambda m: f"local_port {m.group(1)} {settings.ports.smtp}", text)
            if fixed != text:
                delta[key] = json.loads(fixed)
        if delta:
            answer = _one(jmap, f"{name}/set", {"update": {"singleton": delta}})
            set_result(answer, "singleton", action="updated")
            changed = True
    return changed


# ---------------------------------------------------------------------------- the biggest file

UPLOAD_DEFAULT = 50_000_000
UPLOAD_MIN = 1_000_000
UPLOAD_MAX = 5_000_000_000


def _upload_quota(size: int) -> int:
    """How much one mailbox may upload in an hour. An encrypted draft is uploaded whole each time it's
    saved, so one with a photo or two needs room (web/src/pages/Compose.tsx saves big ones less often)."""
    return max(4 * size, 1_000_000_000)


def upload_limit(jmap: Jmap) -> int:
    """The biggest file one can upload (Files, Save to Files, WebDAV), in bytes."""
    found = _one(jmap, "x:Jmap/get", {"ids": ["singleton"], "properties": ["maxUploadSize"]})["list"]
    return int((found[0] if found else {}).get("maxUploadSize") or UPLOAD_DEFAULT)


def set_upload_limit(jmap: Jmap, size: int) -> None:
    """One limit, everywhere a file comes in: JMAP uploads (the web app), the file store itself,
    and WebDAV (Finder, Explorer). Pending uploads may hold a few files that size at once."""
    size = max(UPLOAD_MIN, min(UPLOAD_MAX, int(size)))
    _one(jmap, "x:Jmap/set", {"update": {"singleton": {
        "maxUploadSize": size, "uploadQuota": _upload_quota(size),
    }}})  # fmt: skip
    _one(jmap, "x:FileStorage/set", {"update": {"singleton": {"maxSize": size}}})
    _one(jmap, "x:WebDav/set", {"update": {"singleton": {"maxRequestSize": size + 1_000_000}}})
    reload(jmap)


def _align_upload_limit(jmap: Jmap) -> None:
    """The file store's own limit starts lower (25 MiB) than uploads' (50 MB): make them one, at
    whatever uploads are set to."""
    size = upload_limit(jmap)
    store = _one(jmap, "x:FileStorage/get", {"ids": ["singleton"], "properties": ["maxSize"]})["list"]
    dav = _one(jmap, "x:WebDav/get", {"ids": ["singleton"], "properties": ["maxRequestSize"]})["list"]
    web = _one(jmap, "x:Jmap/get", {"ids": ["singleton"], "properties": ["uploadQuota"]})["list"]
    now = (
        web[0].get("uploadQuota") if web else _upload_quota(size),
        store[0].get("maxSize") if store else size,
        dav[0].get("maxRequestSize") if dav else size + 1_000_000,
    )
    if now != (_upload_quota(size), size, size + 1_000_000):
        set_upload_limit(jmap, size)


def configure_server(settings: Settings, jmap: Jmap) -> bool:
    """Bring the server's own settings to what Inbox needs. Safe to run on every start.
    Returns True when something changed that takes a restart to apply."""
    restart = start_settings(settings, jmap)
    smtp_port_rules(settings, jmap)  # applied by the reload below; no restart needed

    system = _one(jmap, "x:SystemSettings/get", {"ids": ["singleton"]})["list"][0]
    host = settings.mail_hostname
    if system.get("defaultHostname") != host:
        _one(jmap, "x:SystemSettings/set", {"update": {"singleton": {"defaultHostname": host}}})
    _align_upload_limit(jmap)
    _allow_sharing(jmap)
    _allow_forwards(jmap)
    reload(jmap)
    return restart


def _allow_forwards(jmap: Jmap) -> None:
    """How many addresses a person's script can send one message on to: Stalwart allows one, and
    counts out-of-office replies among the messages it sends."""
    want = {"maxRedirects": MAX_FORWARDS, "maxOutMessages": MAX_FORWARDS + 2}
    found = _one(jmap, "x:SieveUserInterpreter/get", {"ids": ["singleton"]})["list"]
    if found and any(int(found[0].get(k) or 0) < v for k, v in want.items()):
        answer = _one(jmap, "x:SieveUserInterpreter/set", {"update": {"singleton": want}})
        set_result(answer, "singleton", action="updated")


def _allow_sharing(jmap: Jmap) -> None:
    """People pick who to share a folder or calendar with from the server's list of mailboxes,
    which Stalwart 1.x keeps to itself unless told otherwise (0.16 always showed it)."""
    found = _one(jmap, "x:Sharing/get", {"ids": ["singleton"]})["list"]
    if found and not found[0].get("allowDirectoryQueries"):
        _one(jmap, "x:Sharing/set", {"update": {"singleton": {"allowDirectoryQueries": True}}})


# ---------------------------------------------------------------------------- certificates


def ensure_certificate(settings: Settings, jmap: Jmap, domain_id: str) -> None:
    """A Let's Encrypt certificate for the mail server's name (mail.<domain>), which phones check
    on 993 and 587. Stalwart gets and renews it itself (HTTP-01): Let's Encrypt asks
    http://mail.<domain>/.well-known/acme-challenge/…, which the server's Caddy passes to Inbox
    and Inbox to Stalwart (web.py)."""
    providers = _one(jmap, "x:AcmeProvider/get", {"ids": None})["list"]
    provider = next((p for p in providers if p.get("directory") == settings.acme_directory), None)
    if provider is None:
        new: dict[str, Any] = {"directory": settings.acme_directory, "challengeType": "Http01"}
        if settings.acme_email:
            new["contact"] = as_set([settings.acme_email])
        answer = _one(jmap, "x:AcmeProvider/set", {"create": {"p": new}})
        provider_id = set_result(answer, "p")["id"]
    else:
        provider_id = provider["id"]
    management = {
        "@type": "Automatic",
        "acmeProviderId": provider_id,
        "subjectAlternativeNames": as_set([settings.mail_hostname]),
    }
    _one(jmap, "x:Domain/set", {"update": {domain_id: {"certificateManagement": management}}})
    reload(jmap)


# ---------------------------------------------------------------------------- domains


def find_domain(jmap: Jmap, name: str) -> dict[str, Any] | None:
    for item in _one(jmap, "x:Domain/get", {"ids": None, "properties": ["name", "aliases"]})["list"]:
        if item.get("name") == name:
            found: dict[str, Any] = item
            return found
    return None


def ensure_domain(jmap: Jmap, name: str) -> str:
    """The domain's id, made if it's new. DKIM signing is off: mail leaves through the sending
    provider, which signs it. DNS stays Inbox's to look after (dns.py)."""
    found = find_domain(jmap, name)
    if found:
        return str(found["id"])
    answer = _one(
        jmap,
        "x:Domain/set",
        {
            "create": {
                "d": {
                    "name": name,
                    "dkimManagement": {"@type": "Manual"},
                    "dnsManagement": {"@type": "Manual"},
                    "certificateManagement": {"@type": "Manual"},
                }
            }
        },
    )
    domain_id = str(set_result(answer, "d")["id"])
    reload(jmap)
    return domain_id


def set_catch_all(jmap: Jmap, domain_id: str, address: str | None) -> None:
    """Mail to an address nobody has on the domain goes to `address` (None: it's refused)."""
    answer = _one(jmap, "x:Domain/set", {"update": {domain_id: {"catchAllAddress": address}}})
    set_result(answer, domain_id, action="updated")
    reload(jmap)


def destroy_domain(jmap: Jmap, domain_id: str) -> None:
    answer = _one(jmap, "x:Domain/set", {"destroy": [domain_id]})
    if domain_id not in (answer.get("destroyed") or []):
        failed = (answer.get("notDestroyed") or {}).get(domain_id) or {}
        if failed.get("type") != "notFound":
            raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")))
    reload(jmap)


# ---------------------------------------------------------------------------- mailboxes


LOCAL_PART = re.compile(r"^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?$")


@dataclass(frozen=True, slots=True)
class Quota:
    gigabytes: float

    def as_bytes(self) -> int:
        return int(self.gigabytes * GB)


def create_user(jmap: Jmap, domain_id: str, local: str, description: str, password: str, quota: Quota) -> str:
    answer = _one(
        jmap,
        "x:Account/set",
        {
            "create": {
                "u": {
                    "@type": "User",
                    "name": local,
                    "domainId": domain_id,
                    "description": description,
                    "credentials": as_list([{"@type": "Password", "secret": password}]),
                    "quotas": {"maxDiskQuota": quota.as_bytes()},
                }
            }
        },
    )
    return str(set_result(answer, "u")["id"])


def create_group(jmap: Jmap, domain_id: str, local: str, description: str, quota: Quota) -> str:
    answer = _one(
        jmap,
        "x:Account/set",
        {
            "create": {
                "g": {
                    "@type": "Group",
                    "name": local,
                    "domainId": domain_id,
                    "description": description,
                    "quotas": {"maxDiskQuota": quota.as_bytes()},
                }
            }
        },
    )
    return str(set_result(answer, "g")["id"])


def get_account(jmap: Jmap, account_id: str) -> dict[str, Any] | None:
    found = _one(jmap, "x:Account/get", {"ids": [account_id]})["list"]
    return found[0] if found else None


def update_account(jmap: Jmap, account_id: str, changes: dict[str, Any]) -> None:
    answer = _one(jmap, "x:Account/set", {"update": {account_id: changes}})
    set_result(answer, account_id, action="updated")


def set_password(jmap: Jmap, account_id: str, password: str) -> None:
    update_account(jmap, account_id, {"credentials": as_list([{"@type": "Password", "secret": password}])})


def set_quota(jmap: Jmap, account_id: str, quota: Quota) -> None:
    update_account(jmap, account_id, {"quotas": {"maxDiskQuota": quota.as_bytes()}})


def set_aliases(jmap: Jmap, account_id: str, wanted: Iterable[tuple[str, str]]) -> None:
    """Every alias of the account: (local part, the server's id for its domain)."""
    aliases = [{"name": name, "domainId": domain_id, "enable": True} for name, domain_id in wanted]
    update_account(jmap, account_id, {"aliases": as_list(aliases)})


def move(jmap: Jmap, account_id: str, local: str, domain_id: str) -> None:
    """A new address on another domain."""
    update_account(jmap, account_id, {"name": local, "domainId": domain_id})


def set_groups(jmap: Jmap, account_id: str, group_ids: Iterable[str]) -> None:
    update_account(jmap, account_id, {"memberGroupIds": as_set(list(group_ids))})


def rename(jmap: Jmap, account_id: str, local: str) -> None:
    update_account(jmap, account_id, {"name": local})


def destroy_account(jmap: Jmap, account_id: str) -> None:
    answer = _one(jmap, "x:Account/set", {"destroy": [account_id]})
    if account_id not in (answer.get("destroyed") or []):
        failed = (answer.get("notDestroyed") or {}).get(account_id) or {}
        if failed.get("type") != "notFound":
            raise JmapError(str(failed.get("type", "invalid")), str(failed.get("description", "")))


def used_bytes(jmap: Jmap, account_ids: list[str]) -> dict[str, int]:
    if not account_ids:
        return {}
    found = _one(jmap, "x:Account/get", {"ids": account_ids, "properties": ["usedDiskQuota"]})["list"]
    return {str(a["id"]): int(a.get("usedDiskQuota") or 0) for a in found}


# ---------------------------------------------------------------------------- the way out


@dataclass(frozen=True, slots=True)
class Relay:
    """The sending provider's SMTP server. Every provider offers one (design: mail goes out by
    SMTP even when SES or an API is behind it)."""

    host: str
    port: int = 587
    security: str = "starttls"  # starttls | tls | none
    username: str = ""
    password: str = ""


def route_name(key: str) -> str:
    return "relay-" + re.sub(r"[^a-z0-9-]", "-", key.lower())[:40]


def _relay_auth(relay: Relay) -> dict[str, Any]:
    if not (relay.username and relay.password):
        return {"@type": "None"}
    secret = {"@type": "Value", "secret": relay.password}
    return {"@type": "Basic", "username": relay.username, "secret": secret}


def set_relay(jmap: Jmap, key: str, relay: Relay | None) -> None:
    """The route for one account's (or the install's) outgoing mail, made, changed or removed."""
    name = route_name(key)
    routes = _one(jmap, "x:MtaRoute/get", {"ids": None})["list"]
    have = next((r for r in routes if r.get("name") == name), None)
    if relay is None:
        if have:
            _one(jmap, "x:MtaRoute/set", {"destroy": [have["id"]]})
        return
    body: dict[str, Any] = {
        "host": relay.host,
        "port": relay.port,
        "protocol": "smtp",
        "implicitTls": relay.security == "tls",
        "allowInvalidCerts": False,
        "auth": _relay_auth(relay),
    }
    if have:
        answer = _one(jmap, "x:MtaRoute/set", {"update": {have["id"]: body}})
        set_result(answer, have["id"], action="updated")
    else:
        answer = _one(jmap, "x:MtaRoute/set", {"create": {"r": {"@type": "Relay", "name": name, **body}}})
        set_result(answer, "r")


def set_routing(jmap: Jmap, domains: dict[str, str]) -> None:
    """Which route each sender's domain leaves by: {domain: route key}. Mail for the server's
    own mailboxes stays on it. Mail from a domain with no route isn't sent at all (it comes back
    to the sender saying so), because Inbox never sends straight to other servers (design §2)."""
    match: dict[str, Any] = {"0": {"if": "is_local_domain(rcpt_domain)", "then": "'local'"}}
    for i, (domain, key) in enumerate(sorted(domains.items()), start=1):
        if not re.fullmatch(r"[a-z0-9.-]+", domain):
            continue
        match[str(i)] = {"if": f"sender_domain == '{domain}'", "then": f"'{route_name(key)}'"}
    _one(
        jmap,
        "x:MtaOutboundStrategy/set",
        {"update": {"singleton": {"route": {"match": match, "else": "'local'"}}}},
    )
    reload(jmap)


def queue_size(jmap: Jmap) -> int:
    return len(_one(jmap, "x:QueuedMessage/query", {})["ids"])
