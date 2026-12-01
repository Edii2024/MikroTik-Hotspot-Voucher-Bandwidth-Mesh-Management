"""Captive portal: theme designer (admin), public portal pages, router file export.

Two deployment modes (pick per site, both use the same theme):
  hosted   - download login.html and upload it to the router's /hotspot folder.
             Uses the router's own md5.js, so CHAP works out of the box.
  external - download a tiny redirect login.html for the router; clients land on
             /portal/<slug> on this server. Enable "HTTP PAP" on the hotspot
             server profile and add this server to the walled garden.
"""
import csv
import io
import time
import zipfile
from collections import defaultdict
from types import SimpleNamespace
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, require_role
from app.models import ConsentRecord, Plan, PortalTheme, Site, User, Voucher, utcnow
from app.schemas import (ConsentIn, PlanPortalIn, PortalThemeIn, PortalThemeOut, ReorderIn, VoucherStatusIn,
                         norm_mac)
from app.routers.uploads import local_upload_path
from app.security import ROLE_LEVEL, decode_token
from app.services import audit, capport, security
from app.services.settings_service import get_all, get_setting
from app.templating import fmt_bytes, fmt_minutes, templates

router = APIRouter(tags=["portal"])
_hits: dict[str, list[float]] = defaultdict(list)


def _theme(db: Session, site_id: int | None, create: bool = False) -> PortalTheme:
    t = db.query(PortalTheme).filter(PortalTheme.site_id == site_id).first()
    if t:
        return t
    if site_id is not None and not create:
        default = db.query(PortalTheme).filter(PortalTheme.site_id.is_(None)).first()
        if default:
            return default
    # Column defaults only apply on INSERT, so an unsaved theme must get them explicitly -
    # otherwise a fresh install renders the portal with title/colours/language = None.
    t = PortalTheme(site_id=site_id, **PortalThemeIn().model_dump())
    if create:
        db.add(t)
        db.commit()
    return t


def _site_by_slug(db: Session, slug: str) -> Site:
    s = db.query(Site).filter(Site.slug == slug).first()
    if not s:
        raise HTTPException(404, "Unknown site")
    return s


def _safe_url(u: str) -> str:
    p = urlparse(u or "")
    return u if p.scheme in ("http", "https") and p.netloc else ""


def portal_plans(db: Session, site_id: int | None) -> list[Plan]:
    """Packages shown on a site's portal, in the order the super admin set."""
    rows = (db.query(Plan).filter(Plan.is_active.is_(True), Plan.show_on_portal.is_(True))
            .order_by(Plan.sort_order, Plan.price, Plan.id).all())
    return [p for p in rows if p.on_portal_of(site_id)]


def _package(p: Plan, site_id: int | None) -> dict:
    return {"id": p.id, "name": p.name, "profile_name": p.profile_name, "price": p.price, "color": p.color,
            "description": p.description, "badge": p.badge, "sort_order": p.sort_order,
            "show_on_portal": p.show_on_portal, "is_active": p.is_active, "portal_site_ids": p.portal_site_ids or [],
            "download_kbps": p.download_kbps, "upload_kbps": p.upload_kbps, "validity_hours": p.validity_hours,
            "time_limit_minutes": p.time_limit_minutes, "data_limit_mb": p.data_limit_mb,
            "shared_users": p.shared_users, "visible": p.on_portal_of(site_id)}


def _ctx(db: Session, site: Site | None, mode: str, request: Request, **extra) -> dict:
    theme = _theme(db, site.id if site else None)
    plans = portal_plans(db, site.id if site else None)
    return {"t": theme, "site": site, "plans": plans, "s": get_all(db), "mode": mode,
            "api_base": (get_setting(db, "portal_public_base_url") or "").rstrip("/"), **extra}


# ---------------- admin: theme designer
@router.get("/api/v1/portal/themes", response_model=list[PortalThemeOut])
def list_themes(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    _theme(db, None, create=True)
    return db.query(PortalTheme).order_by(PortalTheme.id).all()


@router.get("/api/v1/portal/themes/{site_id}", response_model=PortalThemeOut)
def get_theme(site_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    """site_id = 0 is the default theme used by sites without their own."""
    sid = site_id or None
    if sid and not db.get(Site, sid):
        raise HTTPException(404, "Site not found")
    existing = db.query(PortalTheme).filter(PortalTheme.site_id == sid).first()
    if existing:
        return existing
    base = _theme(db, None, create=True)
    if sid is None:
        return base
    clone = PortalTheme(site_id=sid, **PortalThemeIn.model_validate(base, from_attributes=True).model_dump())
    db.add(clone)
    db.commit()
    return clone


@router.put("/api/v1/portal/themes/{site_id}", response_model=PortalThemeOut)
def save_theme(site_id: int, body: PortalThemeIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_role("super_admin"))):
    sid = site_id or None
    t = _theme(db, sid, create=True) if sid is None else (
        db.query(PortalTheme).filter(PortalTheme.site_id == sid).first() or PortalTheme(site_id=sid))
    for k, v in body.model_dump().items():
        setattr(t, k, v)
    db.add(t)
    db.commit()
    audit.log(db, user, "portal.theme_save", f"site {site_id}", ip=client_ip(request))
    return t


# ---------------- admin: packages shown on the portal
@router.get("/api/v1/portal/packages")
def list_packages(site_id: int = 0, db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    """Every package with its portal settings; `visible` = shown on this site's portal (0 = any site)."""
    rows = db.query(Plan).order_by(Plan.is_active.desc(), Plan.sort_order, Plan.price, Plan.id).all()
    return [_package(p, site_id or None) for p in rows]


@router.patch("/api/v1/portal/packages/{plan_id}")
def update_package(plan_id: int, body: PlanPortalIn, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_role("super_admin"))):
    p = db.get(Plan, plan_id)
    if not p:
        raise HTTPException(404, "Package not found")
    changes = body.model_dump(exclude_none=True)
    if "portal_site_ids" in changes:
        known = {s.id for s in db.query(Site.id).all()}
        bad = [i for i in changes["portal_site_ids"] if i not in known]
        if bad:
            raise HTTPException(422, f"Unknown site id(s): {bad}")
    for k, v in changes.items():
        setattr(p, k, v.strip() if isinstance(v, str) else v)
    db.commit()
    audit.log(db, user, "portal.package_update", p.name, changes, client_ip(request))
    return _package(p, None)


@router.post("/api/v1/portal/packages/reorder")
def reorder_packages(body: ReorderIn, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(require_role("super_admin"))):
    plans = {p.id: p for p in db.query(Plan).filter(Plan.id.in_(body.ids)).all()}
    if len(plans) != len(set(body.ids)):
        raise HTTPException(404, "Unknown package in the list")
    for i, pid in enumerate(body.ids):
        plans[pid].sort_order = (i + 1) * 10
    db.commit()
    audit.log(db, user, "portal.package_reorder", ",".join(map(str, body.ids))[:200], ip=client_ip(request))
    return {"ok": True}


@router.get("/api/v1/portal/{site_id}/router-files.zip")
def router_files(site_id: int, request: Request, mode: str = "hosted", db: Session = Depends(get_db),
                 _: User = Depends(require_role("admin"))):
    site = db.get(Site, site_id)
    if not site:
        raise HTTPException(404, "Site not found")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if mode == "external":
            base = (get_setting(db, "portal_public_base_url") or str(request.base_url)).rstrip("/")
            html = templates.get_template("portal/redirect.html").render(base=base, site=site,
                                                                         t=_theme(db, site.id))
            z.writestr("login.html", html)
        else:
            ctx = _ctx(db, site, "hosted", request)
            # Pages are served by the router, so uploaded images ship in the zip (hotspot/img/...)
            # instead of pointing at this server, which clients can't reach before login.
            theme = PortalThemeOut.model_validate(ctx["t"]).model_dump()
            for key in ("logo_url", "background_url"):
                path = local_upload_path(theme[key])
                if path:
                    z.write(path, f"img/{path.name}")
                    theme[key] = f"img/{path.name}"
            ctx["t"] = SimpleNamespace(**theme)
            z.writestr("login.html", templates.get_template("portal/login.html").render(**ctx))
            z.writestr("status.html", templates.get_template("portal/status.html").render(**ctx))
            z.writestr("alogin.html", templates.get_template("portal/status.html").render(**ctx))
        z.writestr("README.txt", templates.get_template("portal/README.txt").render(
            site=site, mode=mode, capport_url=capport.api_url(db, site)))
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename=hotspot-{site.slug}-{mode}.zip"})


# ---------------- public portal
@router.get("/portal/{slug}", response_class=HTMLResponse, include_in_schema=False)
def portal_page(slug: str, request: Request, db: Session = Depends(get_db)):
    site = _site_by_slug(db, slug)
    q = request.query_params
    # Opened directly (e.g. from the RFC 8908 user-portal-url) there are no router parameters:
    # sign in against the site's router login address instead of showing a disabled form.
    link_login = _safe_url(q.get("link-login-only", "")) or ("" if q.get("preview") == "1" else site.hotspot_login_url)
    return templates.TemplateResponse(request, "portal/login.html", _ctx(
        db, site, "external", request,
        link_login=link_login, link_orig=_safe_url(q.get("link-orig", "")),
        mac=norm_mac(q.get("mac", "")), ip=q.get("ip", "")[:64], error=q.get("error", "")[:200],
        preview=q.get("preview") == "1"))


@router.get("/capport/{slug}", include_in_schema=True, tags=["portal"])
def capport_api(slug: str, request: Request, db: Session = Depends(get_db)):
    """RFC 8908 Captive Portal API. Announced to clients by DHCP option 114 (RFC 8910)."""
    site = _site_by_slug(db, slug)
    body = capport.status(db, site, client_ip(request))
    return JSONResponse(body, media_type="application/captive+json",
                        headers={"Cache-Control": "private, no-store"})


@router.post("/api/v1/public/{slug}/consent", status_code=204)
def record_consent(slug: str, body: ConsentIn, request: Request, db: Session = Depends(get_db)):
    """The portal calls this when someone accepts the terms, just before signing in."""
    ip = client_ip(request)
    if _rate_limited(f"consent|{ip}|{norm_mac(body.mac)}", 30):
        raise HTTPException(429, "Too many requests, slow down")
    site = _site_by_slug(db, slug)
    theme = _theme(db, site.id)
    db.add(ConsentRecord(site_id=site.id, mac_address=norm_mac(body.mac), client_ip=body.ip.strip()[:64],
                         seen_ip=ip, username=body.username.strip()[:64],
                         terms_version=(body.terms_version or theme.terms_version or "")[:20],
                         language=(body.language or theme.language or "")[:10]))
    db.commit()
    return Response(status_code=204)


def _consent_query(db: Session, site_id: int | None, search: str):
    q = db.query(ConsentRecord)
    if site_id:
        q = q.filter(ConsentRecord.site_id == site_id)
    if search:
        like = f"%{search.strip()}%"
        q = q.filter(ConsentRecord.mac_address.ilike(like) | ConsentRecord.username.ilike(like) |
                     ConsentRecord.client_ip.ilike(like))
    return q.order_by(ConsentRecord.accepted_at.desc())


@router.get("/api/v1/portal/consents")
def list_consents(site_id: int | None = None, search: str = "", page: int = 1, db: Session = Depends(get_db),
                  _: User = Depends(require_role("admin"))):
    q = _consent_query(db, site_id, search)
    total, size = q.count(), 50
    rows = q.offset((max(page, 1) - 1) * size).limit(size).all()
    return {"total": total, "page": page, "items": [
        {"id": r.id, "site_id": r.site_id, "mac": r.mac_address, "ip": r.client_ip, "seen_ip": r.seen_ip,
         "username": r.username, "terms_version": r.terms_version, "language": r.language,
         "accepted_at": r.accepted_at} for r in rows]}


@router.get("/api/v1/portal/consents.csv")
def export_consents(token: str, site_id: int | None = None, search: str = "", db: Session = Depends(get_db)):
    """CSV of terms acceptances. Token in the query string so the browser can download it directly."""
    try:
        user = db.get(User, int(decode_token(token)["sub"]))
    except Exception:
        raise HTTPException(401, "Invalid token")
    if not user or not user.is_active or ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL["admin"]:
        raise HTTPException(403, "Requires role 'admin' or higher")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["accepted_at_utc", "site_id", "mac", "client_ip", "seen_ip", "username", "terms_version", "language"])
    for r in _consent_query(db, site_id, search).all():
        w.writerow([r.accepted_at, r.site_id, r.mac_address, r.client_ip, r.seen_ip, r.username,
                    r.terms_version, r.language])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=portal-consents.csv"})


@router.get("/api/v1/public/{slug}/plans")
def public_plans(slug: str, db: Session = Depends(get_db)):
    site = _site_by_slug(db, slug)
    cur = get_setting(db, "currency")
    return [{"name": p.name, "price": p.price, "currency": cur, "download_kbps": p.download_kbps,
             "upload_kbps": p.upload_kbps, "time": fmt_minutes(p.time_limit_minutes),
             "data": fmt_bytes(p.data_limit_mb * 1048576) if p.data_limit_mb else "Unlimited",
             "validity_hours": p.validity_hours, "devices": p.shared_users, "color": p.color,
             "badge": p.badge, "description": p.description}
            for p in portal_plans(db, site.id)]


def _rate_limited(key: str, limit: int) -> bool:
    now = time.time()
    _hits[key] = [t for t in _hits[key] if now - t < 60]
    if len(_hits[key]) >= limit:
        return True
    _hits[key].append(now)
    return False


@router.post("/api/v1/public/{slug}/voucher-status")
def voucher_status(slug: str, body: VoucherStatusIn, request: Request, db: Session = Depends(get_db)):
    ip, mac = client_ip(request), norm_mac(body.mac)
    if security.is_portal_blocked(db, ip, mac):
        raise HTTPException(429, "Too many unknown codes. Try again later.")
    # Per device, plus a looser ceiling per IP: a whole site behind NAT shares one public IP.
    limit = get_setting(db, "portal_rate_limit_per_min")
    if _rate_limited(f"{ip}|{mac or security.NO_MAC}", limit) or _rate_limited(ip, limit * 20):
        raise HTTPException(429, "Too many requests, slow down")
    site = _site_by_slug(db, slug)
    v = db.query(Voucher).filter(Voucher.site_id == site.id, Voucher.code == body.code.strip()).first()
    if not v:
        security.portal_failure(db, ip, site, body.code.strip(), mac)  # guessing codes -> temporary ban
        raise HTTPException(404, "Voucher not found")
    p = v.plan
    remaining_s = None
    if v.expires_at and v.status == "active":
        remaining_s = max(0, int((v.expires_at - utcnow()).total_seconds()))
    time_left = None
    if p.time_limit_minutes:
        time_left = max(0, p.time_limit_minutes * 60 - v.uptime_seconds)
    data_left = None
    if p.data_limit_mb:
        data_left = max(0, p.data_limit_mb * 1048576 - v.bytes_in - v.bytes_out)
    return {"status": v.status, "plan": p.name, "activated_at": v.activated_at, "expires_at": v.expires_at,
            "validity_seconds_left": remaining_s, "online_seconds_left": time_left,
            "data_left": fmt_bytes(data_left) if data_left is not None else "Unlimited",
            "used": fmt_bytes(v.bytes_in + v.bytes_out),
            "speed": f"{p.download_kbps}/{p.upload_kbps} kbps"}
