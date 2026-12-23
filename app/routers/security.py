"""Security centre: alerts (abnormalities / attacks), temporary blocks, per-site protection."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, require_role
from app.models import BlockedHost, Router, SecurityEvent, Site, User, utcnow
from app.schemas import BlockIn, ProtectionIn
from app.services import audit, security

router = APIRouter(prefix="/api/v1", tags=["security"])


def _scope(user: User, site_id: int | None = None) -> list[int] | None:
    """Site ids an operator limited to some sites may see (server-wide events, such as admin panel
    login attacks, have no site and are for unrestricted staff only); None = everything."""
    limited = user.role not in ("super_admin", "admin") and user.allowed_site_ids
    if site_id and limited and site_id not in user.allowed_site_ids:
        raise HTTPException(403, "No access to this site")
    return list(user.allowed_site_ids) if limited else None


def _event(e: SecurityEvent, sites: dict, routers: dict) -> dict:
    return {"id": e.id, "kind": e.kind, "label": security.label(e.kind), "severity": e.severity,
            "site_id": e.site_id, "site": sites.get(e.site_id, ""), "router": routers.get(e.router_id, ""),
            "ip": e.source_ip, "mac": e.mac_address, "user": e.username, "message": e.message,
            "action": e.action, "count": e.count, "status": e.status,
            "first_seen": e.first_seen.isoformat(), "last_seen": e.last_seen.isoformat()}


def _block(b: BlockedHost, sites: dict) -> dict:
    return {"id": b.id, "site_id": b.site_id, "site": sites.get(b.site_id, "All sites" if b.scope != "hotspot" else ""),
            "scope": b.scope, "mac": b.mac_address, "ip": b.ip_address, "reason": b.reason,
            "created_by": b.created_by, "active": b.active, "created_at": b.created_at.isoformat(),
            "expires_at": b.expires_at.isoformat() if b.expires_at else None}


@router.get("/security/summary")
def summary(db: Session = Depends(get_db), user: User = Depends(require_role("operator"))):
    sites = _scope(user)
    out = security.summary(db, sites)
    sq = db.query(Site).order_by(Site.name)
    if sites is not None:
        sq = sq.filter(Site.id.in_(sites))
    out["sites"] = [{"id": s.id, "name": s.name, "fair_share": s.fair_share, "anti_tether": s.anti_tether,
                     "security_monitoring": s.security_monitoring, "lan_subnet": s.lan_subnet,
                     "wan": [s.total_download_kbps, s.total_upload_kbps]}
                    for s in sq.all()]
    return out


@router.get("/security/events")
def events(status: str | None = "open", severity: str | None = None, kind: str | None = None,
           site_id: int | None = None, hide_info: bool = False, limit: int = 300,
           db: Session = Depends(get_db), user: User = Depends(require_role("operator"))):
    sites = _scope(user, site_id)
    q = db.query(SecurityEvent).order_by(SecurityEvent.last_seen.desc())
    if sites is not None:
        q = q.filter(SecurityEvent.site_id.in_(sites))
    if status:
        q = q.filter(SecurityEvent.status == status)
    if severity:
        q = q.filter(SecurityEvent.severity == severity)
    elif hide_info:
        q = q.filter(SecurityEvent.severity != "info")
    if kind:
        q = q.filter(SecurityEvent.kind == kind)
    if site_id:
        q = q.filter(SecurityEvent.site_id == site_id)
    sites = {s.id: s.name for s in db.query(Site).all()}
    routers = {r.id: r.name for r in db.query(Router).all()}
    return [_event(e, sites, routers) for e in q.limit(min(limit, 2000)).all()]


@router.post("/security/events/{event_id}/resolve")
def resolve(event_id: int, request: Request, db: Session = Depends(get_db),
            user: User = Depends(require_role("operator"))):
    e = db.get(SecurityEvent, event_id)
    if not e:
        raise HTTPException(404, "Event not found")
    sites = _scope(user)
    if sites is not None and e.site_id not in sites:
        raise HTTPException(403, "No access to this site")
    e.status = "resolved"
    db.commit()
    audit.log(db, user, "security.resolve", f"{e.kind} #{e.id}", ip=client_ip(request))
    return {"ok": True}


@router.post("/security/events/resolve-all")
def resolve_all(request: Request, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))):
    n = db.query(SecurityEvent).filter(SecurityEvent.status == "open").update({"status": "resolved"})
    db.commit()
    audit.log(db, user, "security.resolve_all", str(n), ip=client_ip(request))
    return {"resolved": n}


@router.get("/security/blocks")
def blocks(active: bool = True, db: Session = Depends(get_db), user: User = Depends(require_role("operator"))):
    scope = _scope(user)
    sites = {s.id: s.name for s in db.query(Site).all()}
    q = db.query(BlockedHost).order_by(BlockedHost.id.desc())
    if scope is not None:
        q = q.filter(BlockedHost.site_id.in_(scope))
    if active:
        q = q.filter(BlockedHost.active.is_(True))
    return [_block(b, sites) for b in q.limit(1000).all()]


@router.post("/security/blocks", status_code=201)
def add_block(body: BlockIn, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require_role("admin"))):
    if body.scope == "hotspot" and not (body.mac_address or body.ip_address):
        raise HTTPException(422, "Give a MAC address (or IP) to block on the hotspot")
    if body.scope != "hotspot" and not body.ip_address:
        raise HTTPException(422, "An IP address is required for this kind of block")
    if body.scope == "hotspot" and not body.site_id:
        raise HTTPException(422, "Choose the site")
    if body.site_id and not db.get(Site, body.site_id):
        raise HTTPException(404, "Site not found")
    b = security.new_block(db, body.site_id, body.scope, body.mac_address,
                           "" if body.scope == "hotspot" and body.mac_address else body.ip_address,
                           body.reason, minutes=body.minutes, by=user.username)
    db.commit()
    errors = security.apply_block(db, b)
    audit.log(db, user, "security.block", f"{b.scope} {b.mac_address or b.ip_address}", body.model_dump(),
              client_ip(request))
    return {"id": b.id, "errors": errors}


@router.delete("/security/blocks/{block_id}")
def remove_block(block_id: int, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_role("admin"))):
    b = db.get(BlockedHost, block_id)
    if not b:
        raise HTTPException(404, "Block not found")
    errors = security.lift_block(db, b)
    audit.log(db, user, "security.unblock", f"{b.scope} {b.mac_address or b.ip_address}", ip=client_ip(request))
    return {"ok": True, "errors": errors}


@router.post("/sites/{site_id}/protection")
def protection(site_id: int, body: ProtectionIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_role("admin"))):
    """Turn anti-tethering / monitoring on or off for a site and push the rules to its routers."""
    s = db.get(Site, site_id)
    if not s:
        raise HTTPException(404, "Site not found")
    s.anti_tether, s.security_monitoring = body.anti_tether, body.security_monitoring
    db.commit()
    results = security.push_site_rules(db, s)
    audit.log(db, user, "site.protection", s.slug, body.model_dump(), client_ip(request))
    return {"results": results}


@router.get("/security/timeline")
def timeline(hours: int = 24, db: Session = Depends(get_db), user: User = Depends(require_role("operator"))):
    """Event counts per hour (non-info), for the chart."""
    since = utcnow() - timedelta(hours=min(hours, 24 * 14))
    buckets: dict[str, dict[str, int]] = {}
    q = db.query(SecurityEvent).filter(SecurityEvent.last_seen >= since, SecurityEvent.severity != "info")
    sites = _scope(user)
    if sites is not None:
        q = q.filter(SecurityEvent.site_id.in_(sites))
    for e in q.all():
        key = e.last_seen.strftime("%Y-%m-%dT%H:00")
        b = buckets.setdefault(key, {"warning": 0, "critical": 0})
        b[e.severity] = b.get(e.severity, 0) + e.count
    return [{"hour": k, **v} for k, v in sorted(buckets.items())]
