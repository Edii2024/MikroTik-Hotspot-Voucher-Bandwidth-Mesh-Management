import ipaddress

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import get_config
from app.database import get_db
from app.models import User
from app.security import ROLE_LEVEL, decode_token

bearer = HTTPBearer(auto_error=False)


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
                 db: Session = Depends(get_db)) -> User:
    if not creds:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        payload = decode_token(creds.credentials)
    except Exception:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    user = db.get(User, int(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User disabled")
    return user


def require_role(min_role: str):
    def checker(user: User = Depends(current_user)) -> User:
        if ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL[min_role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role '{min_role}' or higher")
        return user
    return checker


def check_site_access(user: User, site_id: int) -> None:
    if user.role in ("super_admin", "admin"):
        return
    if user.allowed_site_ids and site_id not in user.allowed_site_ids:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No access to this site")


def _trusted_networks() -> list:
    nets = []
    for p in get_config().TRUSTED_PROXIES:
        try:
            nets.append(ipaddress.ip_network(p, strict=False))
        except ValueError:
            pass
    return nets


def is_trusted_proxy(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in n for n in _trusted_networks())


def client_ip(request: Request) -> str:
    """The real client address. X-Forwarded-For is only believed when the request comes from a
    trusted reverse proxy; then the chain is walked from the right, skipping our own proxies, so a
    client can't inject a fake address at the left of the header."""
    peer = request.client.host if request.client else ""
    fwd = request.headers.get("x-forwarded-for")
    if not fwd or not is_trusted_proxy(peer):
        return peer
    hops = [h.strip() for h in fwd.split(",") if h.strip()]
    for hop in reversed(hops):
        if not is_trusted_proxy(hop):
            return hop
    return hops[0] if hops else peer


def is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    peer = request.client.host if request.client else ""
    return is_trusted_proxy(peer) and request.headers.get("x-forwarded-proto", "").lower() == "https"
