import base64
import hashlib
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.fernet import Fernet

from app.config import get_config

cfg = get_config()
ALGO = "HS256"

ROLE_LEVEL = {"reseller": 1, "operator": 2, "admin": 3, "super_admin": 4}


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode()[:72], hashed.encode())
    except ValueError:
        return False


def create_token(user_id: int, role: str, username: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "usr": username, "role": role, "iat": now,
               "exp": now + timedelta(minutes=cfg.JWT_EXPIRE_MINUTES)}
    return jwt.encode(payload, cfg.SECRET_KEY, algorithm=ALGO)


def decode_token(token: str) -> dict:
    return jwt.decode(token, cfg.SECRET_KEY, algorithms=[ALGO])


def user_from_token(db, token: str):
    """The User a token belongs to, or None. Raises on a bad/expired token.

    The username must match as well as the id: after a backup restore the same id can
    belong to a different account, and an old token must not carry over to it.
    """
    from app.models import User

    payload = decode_token(token)
    user = db.get(User, int(payload["sub"]))
    if not user or payload.get("usr") != user.username:
        return None
    return user


def _fernet() -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(cfg.SECRET_KEY.encode()).digest())
    return Fernet(key)


def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt_secret(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()
