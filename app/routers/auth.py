import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, current_user
from app.models import User, utcnow
from app.schemas import LoginIn, PasswordChange, TokenOut, UserOut
from app.security import create_token, hash_password, verify_password
from app.services import audit, security
from app.services.settings_service import get_setting

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
_failures: dict[str, list[float]] = defaultdict(list)


@router.post("/login", response_model=TokenOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    if security.is_blocked(db, "panel", ip):
        raise HTTPException(429, "Too many failed attempts from your network. Try again later.")
    key = f"{ip}:{body.username.lower()}"
    window = get_setting(db, "login_lockout_minutes") * 60
    max_attempts = get_setting(db, "login_max_attempts")
    _failures[key] = [t for t in _failures[key] if time.time() - t < window]
    if len(_failures[key]) >= max_attempts:
        raise HTTPException(429, "Too many failed attempts. Try again later.")
    user = db.query(User).filter(User.username == body.username).first()
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        _failures[key].append(time.time())
        audit.log(db, None, "auth.login_failed", body.username, ip=ip)
        security.admin_failure(db, ip, body.username[:64], locked=len(_failures[key]) >= max_attempts)
        raise HTTPException(401, "Invalid username or password")
    _failures.pop(key, None)
    user.last_login = utcnow()
    audit.log(db, user, "auth.login", user.username, ip=ip)
    return TokenOut(access_token=create_token(user.id, user.role, user.username), role=user.role, username=user.username)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/change-password")
def change_password(body: PasswordChange, request: Request, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    audit.log(db, user, "auth.change_password", user.username, ip=client_ip(request))
    return {"ok": True}
