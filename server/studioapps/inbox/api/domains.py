"""/api/v1/domains: the domains the business receives mail for (docs/Domains-Design.md).

The primary (default) domain is where new people get their address. Under StudioHub it's the
hub's, set in its Business settings, and can't be changed here; other domains are Inbox's own.
Every domain's mail comes in through the same mail server, mail.<primary domain>.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Request, Response
from pydantic import Field

from .. import dns, domains
from ..db import transaction
from ..deps import AppSettings, Db, OwnerPrincipal, UserPrincipal
from ..errors import ProblemError
from ..repositories import settings as stored
from ..schemas import Strict
from .settings import server_ip

router = APIRouter(prefix="/domains", tags=["Domains"])


def _list(conn: Db, settings: AppSettings) -> dict[str, Any]:
    return {
        "data": [domains.public(conn, r) for r in domains.all_rows(conn)],
        "primary_from_hub": domains.primary_from_hub(conn),
        "mail_host": settings.mail_hostname,
    }


@router.get("", summary="Every domain, the primary first")
def list_domains(conn: Db, settings: AppSettings, _: UserPrincipal) -> dict[str, Any]:
    return _list(conn, settings)


class DomainIn(Strict):
    name: Annotated[str, Field(min_length=3, max_length=253)]


@router.post("", status_code=201, summary="Add a domain")
def add_domain(
    body: DomainIn, request: Request, conn: Db, settings: AppSettings, _: OwnerPrincipal
) -> dict[str, Any]:
    domain_id = domains.add(request.app.state.mail, conn, body.name)
    return domains.public(conn, domains.get(conn, domain_id))


@router.post("/{domain_id}/primary", summary="Make it the primary domain (new people's addresses)")
def make_primary(domain_id: str, conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    if domains.primary_from_hub(conn):
        raise ProblemError(
            409, "from-studiohub", "Set in StudioHub", "The primary domain is StudioHub's. Change it there."
        )
    domains.make_default(conn, domain_id)
    return _list(conn, settings)


class CatchAllIn(Strict):
    mailbox_id: str | None = None
    """Where mail to unknown addresses goes; null: it's refused (the usual)."""


@router.put("/{domain_id}/catch-all", summary="Where mail to unknown addresses goes")
def put_catch_all(
    domain_id: str, body: CatchAllIn, request: Request, conn: Db, _: OwnerPrincipal
) -> dict[str, Any]:
    domains.set_catch_all(request.app.state.mail, conn, domain_id, body.mailbox_id or None)
    return domains.public(conn, domains.get(conn, domain_id))


@router.get("/{domain_id}/dns-check", summary="Are the domain's DNS records right?")
def dns_check(domain_id: str, conn: Db, settings: AppSettings, _: UserPrincipal) -> dict[str, Any]:
    row = domains.get(conn, domain_id)
    records = dns.check(settings, row["name"], server_ip(), primary=bool(row["is_default"]))
    return {"records": records, "ok": all(r["ok"] for r in records if not r.get("advice_only"))}


@router.post("/{domain_id}/dns-apply", summary="Add the domain's DNS records through Cloudflare")
def dns_apply(domain_id: str, conn: Db, settings: AppSettings, _: OwnerPrincipal) -> dict[str, Any]:
    row = domains.get(conn, domain_id)
    provider = stored.get_group(conn, "dns", stored.DnsProvider)
    if not provider.configured:
        raise ProblemError(409, "no-dns-provider", "Add a Cloudflare token first", None)
    try:
        done = dns.cloudflare_apply(
            provider.cloudflare_token, settings, row["name"], server_ip(), primary=bool(row["is_default"])
        )
    except dns.DnsApiError as exc:
        raise ProblemError(502, "dns-provider", "Cloudflare refused that", str(exc)) from None
    with transaction(conn):
        stored.event(
            conn, "dns.applied", f"{row['name']}: " + ("; ".join(done) or "DNS records already right")
        )
    return {"done": done}


@router.delete("/{domain_id}", status_code=204, summary="Remove a domain no address uses")
def remove_domain(domain_id: str, request: Request, conn: Db, _: OwnerPrincipal) -> Response:
    domains.remove(request.app.state.mail, conn, domain_id)
    return Response(status_code=204)
