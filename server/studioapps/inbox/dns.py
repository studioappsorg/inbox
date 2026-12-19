"""The DNS records mail needs, checked from the Owner's settings page and added through
Cloudflare's API when there's a token (design §4).

Records for receiving and for phones:

| Record                                   | Points to             | For                        |
| ---------------------------------------- | --------------------- | -------------------------- |
| MX  <domain>                             | mail.<domain>         | other servers' mail        |
| A   mail.<domain>                        | this server           | MX, phones, the certificate |
| CNAME autoconfig.<domain>, autodiscover.  | mail.<domain>         | mail apps setting themselves up |
| SRV _imaps._tcp, _submission._tcp        | mail.<domain>         | the same, the standard way |

Other domains (domains.py) use the same mail server: MX and the SRV records, plus
`_autodiscover._tcp` pointing at Inbox's own address for Outlook, instead of autoconfig. and
autodiscover. host names, which would each need a site and certificate of their own.

SPF and DKIM stay as the sending provider requires (it sends; Inbox doesn't), so they're only
checked, never written.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import dns.exception
import dns.resolver

from .config import Settings


@dataclass(frozen=True, slots=True)
class Record:
    kind: str
    name: str
    value: str
    priority: int | None = None
    port: int | None = None
    why: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "type": self.kind,
            "name": self.name,
            "value": self.value,
            "priority": self.priority,
            "port": self.port,
            "why": self.why,
        }


def wanted(settings: Settings, domain: str, server_ip: str, *, primary: bool = True) -> list[Record]:
    host = settings.mail_hostname
    p = settings.ports
    if not primary:
        web = urlsplit(settings.public_url).hostname or host
        return [
            Record("MX", domain, host, priority=10, why="Mail for these addresses comes here"),
            Record("SRV", f"_imaps._tcp.{domain}", host, priority=0, port=p.public_imaps,
                   why="Phones find where to read mail"),
            Record("SRV", f"_submission._tcp.{domain}", host, priority=0, port=p.public_submission,
                   why="Phones find where to send"),
            Record("SRV", f"_autodiscover._tcp.{domain}", web, priority=0, port=443,
                   why="Outlook finds its settings"),
        ]  # fmt: skip
    found = [
        Record("MX", domain, host, priority=10, why="Mail for your addresses comes here"),
        Record("A", host, server_ip or "(this server's IP address)", why="Where the mail server is"),
        Record("CNAME", f"autoconfig.{domain}", host, why="Mail apps find their settings"),
        Record("CNAME", f"autodiscover.{domain}", host, why="Outlook finds its settings"),
        Record(
            "SRV",
            f"_imaps._tcp.{domain}",
            host,
            priority=0,
            port=p.public_imaps,
            why="Phones find where to read mail",
        ),
        Record(
            "SRV",
            f"_submission._tcp.{domain}",
            host,
            priority=0,
            port=p.public_submission,
            why="Phones find where to send",
        ),
    ]
    if host.endswith("." + domain) or host == domain:
        return found
    # A shared mail server (hosted): the A record and certificate are the server's, not yours.
    return [r for r in found if r.kind != "A"]


def _resolver() -> dns.resolver.Resolver:
    resolver = dns.resolver.Resolver()
    resolver.lifetime = 5
    return resolver


def _answers(name: str, kind: str) -> list[str]:
    try:
        return [str(a).rstrip(".").lower() for a in _resolver().resolve(name, kind)]
    except (dns.exception.DNSException, OSError):
        return []


def check(settings: Settings, domain: str, server_ip: str, *, primary: bool = True) -> list[dict[str, Any]]:
    """Each wanted record, with whether it's right now and what was found instead."""
    results = []
    host = settings.mail_hostname
    for record in wanted(settings, domain, server_ip, primary=primary):
        found: list[str] = []
        ok = False
        if record.kind == "MX":
            found = [a.split()[-1] for a in _answers(record.name, "MX")]
            ok = host in found
        elif record.kind == "A":
            found = _answers(record.name, "A")
            ok = bool(found) and (not server_ip or server_ip in found)
        elif record.kind == "CNAME":
            found = _answers(record.name, "CNAME") or _answers(record.name, "A")
            ok = host in found or (bool(found) and set(found) <= set(_answers(host, "A")))
        elif record.kind == "SRV":
            raw = _answers(record.name, "SRV")
            found = raw
            ok = any(
                a.split()[-1] == record.value and a.split()[-2] == str(record.port)
                for a in raw
                if len(a.split()) == 4
            )
        results.append({**record.as_dict(), "ok": ok, "found": found})
    spf = [t for t in _answers(domain, "TXT") if "v=spf1" in t]
    results.append(
        {
            "type": "TXT",
            "name": domain,
            "value": "v=spf1 … (from your sending provider)",
            "why": "Your sending provider's SPF record, so your mail isn't marked as spam",
            "ok": bool(spf),
            "found": spf,
            "advice_only": True,
        }
    )
    return results


# ---------------------------------------------------------------------------- Cloudflare


class DnsApiError(RuntimeError):
    pass


def _cloudflare(token: str, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    request = urllib.request.Request(
        "https://api.cloudflare.com/client/v4" + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # a fixed address
            data: dict[str, Any] = json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            data = json.load(exc)
        except ValueError:
            raise DnsApiError(f"Cloudflare answered {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise DnsApiError(f"Couldn't reach Cloudflare ({exc})") from None
    if not data.get("success"):
        errors = "; ".join(str(e.get("message")) for e in data.get("errors", [])) or "unknown error"
        raise DnsApiError(f"Cloudflare said: {errors}")
    return data


def cloudflare_apply(
    token: str, settings: Settings, domain: str, server_ip: str, *, primary: bool = True
) -> list[str]:
    """Add (or correct) the records in the domain's Cloudflare zone. Returns what was done.
    Never touches SPF, DKIM or anything else that's there."""
    zones = _cloudflare(token, "GET", f"/zones?name={domain}")["result"]
    if not zones:
        raise DnsApiError(f"{domain} isn't in this Cloudflare account (or the token can't see it)")
    zone = zones[0]["id"]
    done = []
    for record in wanted(settings, domain, server_ip, primary=primary):
        if record.kind == "A" and not server_ip:
            continue
        existing = _cloudflare(
            token, "GET", f"/zones/{zone}/dns_records?type={record.kind}&name={record.name}"
        )["result"]
        body: dict[str, Any] = {"type": record.kind, "name": record.name, "ttl": 1}
        if record.kind == "SRV":
            body["data"] = {
                "priority": record.priority or 0,
                "weight": 1,
                "port": record.port,
                "target": record.value,
            }
        else:
            body["content"] = record.value
            if record.priority is not None:
                body["priority"] = record.priority
        if record.kind in ("A", "CNAME"):
            body["proxied"] = False  # mail and phones need the real address, not Cloudflare's proxy
        same = [
            r
            for r in existing
            if (r.get("content") == record.value or (r.get("data") or {}).get("target") == record.value)
        ]
        if same:
            continue
        if record.kind == "MX" or not existing:
            _cloudflare(token, "POST", f"/zones/{zone}/dns_records", body)
            done.append(f"Added {record.kind} {record.name}")
        else:
            _cloudflare(token, "PUT", f"/zones/{zone}/dns_records/{existing[0]['id']}", body)
            done.append(f"Corrected {record.kind} {record.name}")
    return done
