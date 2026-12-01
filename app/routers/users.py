from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, require_role
from app.models import User
from app.schemas import CreditTopup, UserIn, UserOut
from app.security import ROLE_LEVEL, hash_password
from app.services import audit

router = APIRouter(prefix="/api/v1/users", tags=["users"])


def _guard(actor: User, role: str) -> None:
    # admins may manage operators/resellers; only super admins may create admins
    if ROLE_LEVEL[role] >= ROLE_LEVEL[actor.role] and actor.role != "super_admin":
        raise HTTPException(403, "You cannot assign a role equal to or above your own")


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    return db.query(User).order_by(User.id).all()


@router.post("", response_model=UserOut, status_code=201)
def create_user(body: UserIn, request: Request, db: Session = Depends(get_db),
                actor: User = Depends(require_role("admin"))):
    _guard(actor, body.role)
    if not body.password:
        raise HTTPException(422, "Password is required")
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(409, "Username already exists")
    data = body.model_dump(exclude={"password"})
    user = User(**data, password_hash=hash_password(body.password))
    db.add(user)
    db.commit()
    audit.log(db, actor, "user.create", user.username, {"role": user.role}, client_ip(request))
    return user


@router.put("/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserIn, request: Request, db: Session = Depends(get_db),
                actor: User = Depends(require_role("admin"))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.role == "super_admin" and actor.role != "super_admin":
        raise HTTPException(403, "Cannot edit a super admin")
    _guard(actor, body.role)
    if user.id == actor.id and body.role != actor.role:
        raise HTTPException(400, "You cannot change your own role")
    for k, v in body.model_dump(exclude={"password"}).items():
        setattr(user, k, v)
    if body.password:
        user.password_hash = hash_password(body.password)
    db.commit()
    audit.log(db, actor, "user.update", user.username, ip=client_ip(request))
    return user


@router.delete("/{user_id}")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db),
                actor: User = Depends(require_role("admin"))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == actor.id:
        raise HTTPException(400, "You cannot delete yourself")
    if user.role == "super_admin" and actor.role != "super_admin":
        raise HTTPException(403, "Cannot delete a super admin")
    user.is_active = False  # soft delete keeps audit / batch history intact
    db.commit()
    audit.log(db, actor, "user.disable", user.username, ip=client_ip(request))
    return {"ok": True}


@router.post("/{user_id}/credit", response_model=UserOut)
def topup(user_id: int, body: CreditTopup, request: Request, db: Session = Depends(get_db),
          actor: User = Depends(require_role("admin"))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    user.credit = round(user.credit + body.amount, 2)
    db.commit()
    audit.log(db, actor, "user.credit", user.username, {"amount": body.amount, "balance": user.credit},
              client_ip(request))
    return user
