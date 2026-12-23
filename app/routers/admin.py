"""Live sessions, dashboard analytics, dynamic settings, audit log, enforcement."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, current_user, require_role
from app.models import AuditLog, DevicePolicy, Plan, Router, Site, User, Voucher, utcnow
from app.services import audit, security, sync
from app.services.mikrotik import RouterError, open_router
from app.services.settings_service import SETTINGS_SCHEMA, get_all, get_setting, update_many

router = APIRouter(prefix="/api/v1", tags=["admin"])


# ---------------- sessions
@router.get("/sessions")
def sessions(site_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(require_role("operator"))):
    site_ids = [site_id] if site_id else [s.id for s in db.query(Site).all()]
    if user.role not in ("super_admin", "admin") and user.allowed_site_ids:
        site_ids = [s for s in site_ids if s in user.allowed_site_ids]
    rows = sync.list_active_sessions(db, site_ids)
    codes = {r["user"] for r in rows}
    vmap = {v.code: v for v in db.query(Voucher).filter(Voucher.code.in_(codes)).all()} if codes else {}
    for r in rows:
        v = vmap.get(r["user"])
        r["plan"] = v.plan.name if v else None
        r["expires_at"] = v.expires_at.isoformat() if v and v.expires_at else None
        r["voucher_id"] = v.id if v else None
    return rows


@router.post("/sessions/{router_id}/{session_id}/kick")
def kick(router_id: int, session_id: str, request: Request, db: Session = Depends(get_db),
         user: User = Depends(require_role("operator"))):
    r = db.get(Router, router_id)
    if not r:
        raise HTTPException(404, "Router not found")
    try:
        with open_router(r, get_setting(db, "router_timeout_s")) as api:
            api.remove(sync.HOTSPOT_ACTIVE, session_id)
    except RouterError as e:
        raise HTTPException(502, str(e))
    audit.log(db, user, "session.kick", f"{r.name}/{session_id}", ip=client_ip(request))
    return {"ok": True}


# ---------------- dashboard
@router.get("/dashboard")
def dashboard(days: int = 14, db: Session = Depends(get_db), user: User = Depends(current_user)):
    vq = db.query(Voucher)
    if user.role not in ("super_admin", "admin") and user.allowed_site_ids:
        vq = vq.filter(Voucher.site_id.in_(user.allowed_site_ids))
    by_status = dict(vq.with_entities(Voucher.status, func.count()).group_by(Voucher.status).all())
    since = utcnow() - timedelta(days=days)
    day = func.date(Voucher.activated_at)
    sales = (vq.filter(Voucher.activated_at >= since)
             .with_entities(day, func.count(), func.coalesce(func.sum(Voucher.price), 0))
             .group_by(day).order_by(day).all())
    by_plan = (vq.filter(Voucher.activated_at.is_not(None)).join(Plan, Voucher.plan_id == Plan.id)
               .with_entities(Plan.name, func.count(), func.coalesce(func.sum(Voucher.price), 0))
               .group_by(Plan.name).all())
    usage = vq.with_entities(func.coalesce(func.sum(Voucher.bytes_in), 0),
                             func.coalesce(func.sum(Voucher.bytes_out), 0)).first()
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    revenue_today = vq.filter(Voucher.activated_at >= today).with_entities(
        func.coalesce(func.sum(Voucher.price), 0)).scalar()
    revenue_total = vq.filter(Voucher.activated_at.is_not(None)).with_entities(
        func.coalesce(func.sum(Voucher.price), 0)).scalar()
    routers = db.query(Router).all()
    return {
        "currency": get_setting(db, "currency"),
        "vouchers": {s: by_status.get(s, 0) for s in ("unused", "active", "expired", "disabled")},
        "unsynced": vq.filter(Voucher.synced.is_(False)).count(),
        "revenue_today": float(revenue_today or 0),
        "revenue_total": float(revenue_total or 0),
        "sales_by_day": [{"day": str(d), "count": c, "revenue": float(r)} for d, c, r in sales],
        "sales_by_plan": [{"plan": n, "count": c, "revenue": float(r)} for n, c, r in by_plan],
        "bytes_in": int(usage[0]), "bytes_out": int(usage[1]),
        "routers": {"total": len(routers), "online": sum(r.status == "online" for r in routers),
                    "offline": sum(r.status == "offline" for r in routers)},
        "router_list": [{"id": r.id, "name": r.name, "role": r.role, "status": r.status, "cpu": r.cpu_load,
                         "uptime": r.uptime, "site_id": r.site_id} for r in routers],
        "sites": db.query(Site).count(),
        "devices": db.query(DevicePolicy).count(),
        "plans": db.query(Plan).filter(Plan.is_active.is_(True)).count(),
    }


@router.post("/enforce")
def enforce_now(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    """Run the activation/expiry engine immediately (it also runs in the background)."""
    return sync.enforce_all(db)


# ---------------- settings (super admin)
@router.get("/settings")
def read_settings(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    return {"schema": SETTINGS_SCHEMA, "values": get_all(db)}


@router.put("/settings")
def write_settings(values: dict, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_role("super_admin"))):
    before = {k: get_setting(db, k) for k in security.RULE_SETTINGS}
    try:
        out = update_many(db, values)
    except ValueError as e:
        raise HTTPException(422, e.args[0])
    audit.log(db, user, "settings.update", ",".join(values.keys())[:200], values, client_ip(request))
    if any(out[k] != v for k, v in before.items()):  # these are written into the router rules
        for site in db.query(Site).filter(Site.security_monitoring.is_(True)).all():
            security.push_site_rules(db, site)
    return out


@router.get("/public-settings")
def public_settings(db: Session = Depends(get_db)):
    s = get_all(db)
    return {k: s[k] for k in ("company_name", "company_logo_url", "currency", "panel_skin")}


# ---------------- audit
@router.get("/audit")
def audit_logs(limit: int = 200, action: str | None = None, db: Session = Depends(get_db),
               _: User = Depends(require_role("admin"))):
    q = db.query(AuditLog).order_by(AuditLog.id.desc())
    if action:
        q = q.filter(AuditLog.action.like(f"{action}%"))
    return [{"id": a.id, "username": a.username, "action": a.action, "target": a.target, "details": a.details,
             "ip": a.ip, "created_at": a.created_at.isoformat()} for a in q.limit(min(limit, 2000)).all()]
