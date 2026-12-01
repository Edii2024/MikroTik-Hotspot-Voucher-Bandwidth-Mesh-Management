import csv
import io
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import check_site_access, client_ip, current_user, require_role
from app.models import Plan, Site, User, Voucher, VoucherBatch, utcnow
from app.schemas import BatchOut, BulkAction, VoucherGenerate, VoucherOut, VoucherUpdate
from app.security import decode_token
from app.services import audit, sync
from app.services.mikrotik import RouterError, open_router
from app.services.settings_service import get_all, get_setting
from app.services.vouchers import generate_batch
from app.templating import templates

router = APIRouter(prefix="/api/v1/vouchers", tags=["vouchers"])


def _scope(q, user: User):
    if user.role not in ("super_admin", "admin") and user.allowed_site_ids:
        q = q.filter(Voucher.site_id.in_(user.allowed_site_ids))
    if user.role == "reseller":
        q = q.join(VoucherBatch, Voucher.batch_id == VoucherBatch.id).filter(VoucherBatch.created_by == user.id)
    return q


def _get(db: Session, user: User, vid: int) -> Voucher:
    v = _scope(db.query(Voucher), user).filter(Voucher.id == vid).first()
    if not v:
        raise HTTPException(404, "Voucher not found")
    return v


@router.post("/generate", status_code=201)
def generate(body: VoucherGenerate, request: Request, db: Session = Depends(get_db),
             user: User = Depends(require_role("reseller"))):
    check_site_access(user, body.site_id)
    site, plan = db.get(Site, body.site_id), db.get(Plan, body.plan_id)
    if not site or not plan or not plan.is_active:
        raise HTTPException(404, "Site or active plan not found")
    batch, vouchers = generate_batch(db, user, site, plan, body.quantity, body.note, body.prefix,
                                     body.code_length, body.same_password)
    sync_res = sync.sync_vouchers(db, vouchers) if get_setting(db, "auto_sync_on_create") else None
    audit.log(db, user, "voucher.generate", f"batch {batch.id}",
              {"qty": body.quantity, "plan": plan.name, "site": site.slug, "sync": sync_res}, client_ip(request))
    return {"batch": BatchOut.model_validate(batch), "sync": sync_res,
            "vouchers": [VoucherOut.model_validate(v) for v in vouchers]}


@router.get("")
def list_vouchers(site_id: int | None = None, plan_id: int | None = None, batch_id: int | None = None,
                  status: str | None = None, search: str | None = None, synced: bool | None = None,
                  page: int = Query(1, ge=1), per_page: int = Query(50, ge=1, le=1000),
                  db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = _scope(db.query(Voucher), user)
    if site_id:
        q = q.filter(Voucher.site_id == site_id)
    if plan_id:
        q = q.filter(Voucher.plan_id == plan_id)
    if batch_id:
        q = q.filter(Voucher.batch_id == batch_id)
    if status:
        q = q.filter(Voucher.status == status)
    if synced is not None:
        q = q.filter(Voucher.synced.is_(synced))
    if search:
        s = f"%{search.strip()}%"
        q = q.filter(or_(Voucher.code.ilike(s), Voucher.mac_address.ilike(s), Voucher.last_ip.ilike(s)))
    total = q.count()
    items = q.order_by(Voucher.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    return {"total": total, "page": page, "per_page": per_page,
            "items": [VoucherOut.model_validate(v) for v in items]}


@router.get("/batches", response_model=list[BatchOut])
def list_batches(db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = db.query(VoucherBatch).order_by(VoucherBatch.id.desc())
    if user.role == "reseller":
        q = q.filter(VoucherBatch.created_by == user.id)
    return q.limit(500).all()


@router.get("/export.csv")
def export_csv(batch_id: int | None = None, status: str | None = None, db: Session = Depends(get_db),
               user: User = Depends(require_role("operator"))):
    q = _scope(db.query(Voucher), user)
    if batch_id:
        q = q.filter(Voucher.batch_id == batch_id)
    if status:
        q = q.filter(Voucher.status == status)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["code", "password", "plan", "site", "status", "price", "mac", "created_at", "activated_at",
                "expires_at", "bytes_in", "bytes_out", "uptime_seconds"])
    for v in q.order_by(Voucher.id).all():
        w.writerow([v.code, v.password, v.plan.name, v.site.slug, v.status, v.price, v.mac_address, v.created_at,
                    v.activated_at, v.expires_at, v.bytes_in, v.bytes_out, v.uptime_seconds])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=vouchers.csv"})


@router.get("/print", response_class=HTMLResponse)
def print_tickets(request: Request, batch_id: int, token: str, db: Session = Depends(get_db)):
    """Printable ticket sheet. Token is passed as a query param so it opens in a new tab."""
    try:
        user = db.get(User, int(decode_token(token)["sub"]))
    except Exception:
        raise HTTPException(401, "Invalid token")
    batch = db.get(VoucherBatch, batch_id)
    if not user or not batch or (user.role == "reseller" and batch.created_by != user.id):
        raise HTTPException(404, "Batch not found")
    vouchers = db.query(Voucher).filter(Voucher.batch_id == batch_id).order_by(Voucher.id).all()
    return templates.TemplateResponse(request, "admin/print.html", {
        "vouchers": vouchers, "plan": db.get(Plan, batch.plan_id), "site": db.get(Site, batch.site_id),
        "s": get_all(db), "batch": batch})


@router.get("/{voucher_id}", response_model=VoucherOut)
def get_voucher(voucher_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    return _get(db, user, voucher_id)


@router.patch("/{voucher_id}", response_model=VoucherOut)
def update_voucher(voucher_id: int, body: VoucherUpdate, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_role("operator"))):
    v = _get(db, user, voucher_id)
    changes = body.model_dump(exclude_none=True)
    if body.extend_hours:
        base = v.expires_at if v.expires_at and v.expires_at > utcnow() else utcnow()
        v.expires_at = base + timedelta(hours=body.extend_hours)
        if v.status == "expired":
            v.status = "active"
    if body.mac_address is not None:
        v.mac_address = body.mac_address.upper()
    if body.status:
        v.status = body.status
    db.commit()
    if v.status == "expired":
        sync.expire_voucher(db, v, "manual")
        db.commit()
    else:
        sync.sync_vouchers(db, [v])
    audit.log(db, user, "voucher.update", v.code, changes, client_ip(request))
    return v


@router.delete("/{voucher_id}")
def delete_voucher(voucher_id: int, request: Request, db: Session = Depends(get_db),
                   user: User = Depends(require_role("admin"))):
    v = _get(db, user, voucher_id)
    sync.unsync_voucher(db, v)
    db.delete(v)
    db.commit()
    audit.log(db, user, "voucher.delete", v.code, ip=client_ip(request))
    return {"ok": True}


@router.post("/bulk")
def bulk(body: BulkAction, request: Request, db: Session = Depends(get_db),
         user: User = Depends(require_role("operator"))):
    if body.action == "delete" and user.role not in ("admin", "super_admin"):
        raise HTTPException(403, "Only admins can delete vouchers")
    vs = _scope(db.query(Voucher), user).filter(Voucher.id.in_(body.ids)).all()
    if body.action == "delete":
        for v in vs:
            sync.unsync_voucher(db, v)
            db.delete(v)
        db.commit()
    else:
        for v in vs:
            if body.action == "disable":
                v.status = "disabled"
            elif body.action == "enable" and v.status == "disabled":
                v.status = "active" if v.activated_at else "unused"
            elif body.action == "reset_mac":
                v.mac_address = ""
        db.commit()
        if body.action == "disable":
            for v in vs:
                for r in sync.hotspot_routers(db, v.site_id):
                    try:
                        with open_router(r, get_setting(db, "router_timeout_s")) as api:
                            sync.kick_user(api, v.code)
                    except RouterError:
                        pass
        sync.sync_vouchers(db, vs)
    audit.log(db, user, f"voucher.bulk_{body.action}", f"{len(vs)} vouchers", {"ids": body.ids[:200]},
              client_ip(request))
    return {"ok": True, "affected": len(vs)}
