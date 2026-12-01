from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, current_user, require_role
from app.models import Plan, User, Voucher
from app.schemas import PlanIn, PlanOut
from app.services import audit, sync

router = APIRouter(prefix="/api/v1/plans", tags=["plans"])


def _out(p: Plan) -> PlanOut:
    o = PlanOut.model_validate(p)
    o.rate_limit = sync.build_rate_limit(p)
    return o


@router.get("", response_model=list[PlanOut])
def list_plans(active_only: bool = False, db: Session = Depends(get_db), _: User = Depends(current_user)):
    q = db.query(Plan).order_by(Plan.sort_order, Plan.price, Plan.id)
    if active_only:
        q = q.filter(Plan.is_active.is_(True))
    return [_out(p) for p in q.all()]


@router.post("", response_model=PlanOut, status_code=201)
def create_plan(body: PlanIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("admin"))):
    if db.query(Plan).filter(Plan.profile_name == body.profile_name).first():
        raise HTTPException(409, "Profile name already used")
    p = Plan(**body.model_dump())
    db.add(p)
    db.commit()
    res = sync.sync_plan(db, p)
    audit.log(db, user, "plan.create", p.name, {"rate_limit": sync.build_rate_limit(p), "sync": res},
              client_ip(request))
    return _out(p)


@router.put("/{plan_id}", response_model=PlanOut)
def update_plan(plan_id: int, body: PlanIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("admin"))):
    p = db.get(Plan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    if body.profile_name != p.profile_name:
        raise HTTPException(400, "profile_name cannot change once created (vouchers reference it on routers)")
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    db.commit()
    res = sync.sync_plan(db, p)  # new speeds apply on next login of each user
    audit.log(db, user, "plan.update", p.name, {"sync": res}, client_ip(request))
    return _out(p)


@router.delete("/{plan_id}")
def delete_plan(plan_id: int, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("admin"))):
    p = db.get(Plan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    if db.query(Voucher.id).filter(Voucher.plan_id == plan_id).first():
        p.is_active = False  # keep history, just hide it
        db.commit()
        audit.log(db, user, "plan.archive", p.name, ip=client_ip(request))
        return {"ok": True, "archived": True}
    db.delete(p)
    db.commit()
    audit.log(db, user, "plan.delete", p.name, ip=client_ip(request))
    return {"ok": True, "archived": False}


@router.post("/{plan_id}/sync")
def resync_plan(plan_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    p = db.get(Plan, plan_id)
    if not p:
        raise HTTPException(404, "Plan not found")
    return sync.sync_plan(db, p)
