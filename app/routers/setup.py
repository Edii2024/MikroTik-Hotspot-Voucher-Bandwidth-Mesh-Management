"""Automatic router setup (panel page "Router Setup")."""
import ipaddress
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, require_role
from app.models import DevicePolicy, Plan, Router, Site, User, Voucher
from app.security import encrypt_secret
from app.services import audit, security, sync
from app.services import router_setup as rs
from app.services.mikrotik import RouterError, open_direct, open_router

router = APIRouter(prefix="/api/v1/setup", tags=["router setup"])
TIMEOUT = 20  # backups and Wi-Fi changes are slower than the normal calls


class Login(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=8728, ge=1, le=65535)
    use_ssl: bool = False
    username: str = Field(default="admin", min_length=1, max_length=64)
    password: str = ""
    guest_address: str = "10.5.50.1/22"

    @field_validator("host")
    @classmethod
    def strip_host(cls, v: str) -> str:
        return v.strip()

    @field_validator("guest_address")
    @classmethod
    def check_guest(cls, v: str) -> str:
        try:
            i = ipaddress.IPv4Interface(v.strip())
        except ValueError:
            raise ValueError("Use the router's guest address with its size, e.g. 10.5.50.1/22")
        if not i.network.is_private or not 16 <= i.network.prefixlen <= 28 \
                or i.ip in (i.network.network_address, i.network.broadcast_address):
            raise ValueError("Use a private address between /16 and /28, e.g. 10.5.50.1/22")
        return str(i)


class MainIn(Login):
    site_id: int | None = None
    site_name: str = Field(default="", max_length=100)
    router_name: str = Field(default="GW-Main", min_length=1, max_length=100)
    ssid: str = Field(default="MyHotspot", min_length=1, max_length=32, pattern=r"^[ -~]+$")
    country: str = Field(default="", max_length=60)
    channel: int = Field(default=5180, ge=0, le=7125)
    dns_name: str = Field(default="login.myhotspot.lan", pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")
    guest_portal: bool = False
    portal_port: int = Field(default=8000, ge=1, le=65535)


class NodeIn(BaseModel):
    site_id: int
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,39}$")
    wireless: bool = False
    channel: int = Field(default=5220, ge=0, le=7125)
    admin_password: str = Field(min_length=8, max_length=64, pattern=r"^[ -~]+$")


class NodeFinishIn(BaseModel):
    site_id: int
    name: str


def _open(b: Login, timeout: int = TIMEOUT):
    return open_direct(b.host, b.port, b.username, b.password, b.use_ssl, timeout)


def _site(db: Session, site_id: int) -> Site:
    s = db.get(Site, site_id)
    if not s:
        raise HTTPException(404, "Site not found")
    return s


def _gateway(db: Session, site_id: int) -> Router:
    _site(db, site_id)
    g = next(iter(sync.hotspot_routers(db, site_id)), None)
    if not g:
        raise HTTPException(409, "Set up this site's main router first")
    return g


@router.post("/check")
def check(body: Login, _: User = Depends(require_role("admin"))):
    """Read-only: what the setup would do and what stands in its way."""
    try:
        with _open(body) as api:
            return rs.check(api, rs.seen_ip(api, body.username, body.host), body.guest_address)
    except RouterError as e:
        raise HTTPException(502, str(e))


@router.post("/unlock")
def unlock(body: Login, request: Request, db: Session = Depends(get_db),
           user: User = Depends(require_role("admin"))):
    """Ask the router to allow the hotspot feature; it only takes effect after a power cycle."""
    try:
        with _open(body, 6) as api:
            rs.unlock(api)
    except RouterError as e:
        raise HTTPException(502, str(e))
    audit.log(db, user, "setup.unlock", body.host, ip=client_ip(request))
    return {"ok": True}


def _new_site(db: Session, name: str, subnet: str) -> Site:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "site"
    if len(base) < 2:
        base = f"site-{base}"
    slug, n = base, 2
    while db.query(Site.id).filter(Site.slug == slug).first():
        slug, n = f"{base}-{n}", n + 1
    s = Site(name=name, slug=slug, lan_subnet=subnet)
    db.add(s)
    db.flush()
    return s


@router.post("/main")
def setup_main(body: MainIn, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_role("admin"))):
    """Configure the main router and add it to the panel."""
    site = _site(db, body.site_id) if body.site_id else None
    if not site and not body.site_name.strip():
        raise HTTPException(422, "Choose a site or give the new one a name")
    password = rs.new_password()
    try:
        with _open(body) as api:
            info = rs.check(api, rs.seen_ip(api, body.username, body.host), body.guest_address)
            if info["problems"]:
                raise HTTPException(409, " ".join(info["problems"]))
            steps = rs.setup_main(api, server_ip=info["server_ip"], guest=body.guest_address, ssid=body.ssid,
                                  country=body.country.strip(), channel=body.channel, dns_name=body.dns_name,
                                  api_password=password, portal_port=body.portal_port if body.guest_portal else 0)
    except RouterError as e:
        raise HTTPException(502, str(e))
    ok = all(s["ok"] for s in steps)
    audit.log(db, user, "setup.main", body.host, {"ok": ok, "steps": len(steps)}, client_ip(request))
    if not ok:
        return {"ok": False, "steps": steps, "backup": f"{rs.BACKUP}.backup"}

    if site:
        site.lan_subnet = info["guest_subnet"]
    else:
        site = _new_site(db, body.site_name.strip(), info["guest_subnet"])
    r = db.query(Router).filter(Router.site_id == site.id, Router.host == body.host).first()
    if not r:
        r = Router(site_id=site.id, host=body.host)
        db.add(r)
    r.name, r.port, r.use_ssl, r.username = body.router_name, body.port, body.use_ssl, rs.API_USER
    r.password_enc, r.role, r.hotspot_enabled, r.is_active = encrypt_secret(password), "gateway", True, True
    db.commit()
    test = sync.refresh_router(db, r)
    steps.append({"step": "Add the router to this panel and sign in with the new login", "ok": test["ok"],
                  **({} if test["ok"] else {"error": test["error"]})})
    if test["ok"]:
        security.push_site_rules(db, site)
        for p in db.query(Plan).filter(Plan.is_active.is_(True)).all():
            sync.sync_plan(db, p)
        live = db.query(Voucher).filter(Voucher.site_id == site.id,
                                        Voucher.status.in_(("unused", "active", "disabled"))).all()
        if live:
            sync.sync_vouchers(db, live)
    return {"ok": test["ok"], "steps": steps, "backup": f"{rs.BACKUP}.backup", "site_id": site.id,
            "router_id": r.id, "warnings": info["warnings"]}


@router.post("/node", response_class=PlainTextResponse)
def node(body: NodeIn, request: Request, db: Session = Depends(get_db),
         user: User = Depends(require_role("admin"))):
    """The script that turns a wiped unit into a node of this site."""
    gw = _gateway(db, body.site_id)
    row = db.query(Router).filter(Router.site_id == body.site_id, Router.name == body.name).first()
    if row and (row.is_active or row.role != "node"):
        raise HTTPException(409, "A router with this name already exists. Choose another name")
    password = rs.new_password()
    try:
        with open_router(gw, TIMEOUT) as api:
            info = rs.gateway_info(api, gw.username, gw.host)
            if not info["ssid"]:
                raise RouterError("the main router has no guest Wi-Fi to copy. Set the node up by hand (User Guide, step F)")
            link = rs.ensure_link(api, info) if body.wireless else None
    except RouterError as e:
        raise HTTPException(502, str(e))
    script = rs.node_script(name=body.name, admin_password=body.admin_password, api_password=password, info=info,
                            channel=body.channel, link=link)
    if not row:  # switched off until the node is found on the network
        row = Router(site_id=body.site_id, name=body.name, host="pending", username=rs.API_USER)
        db.add(row)
    row.role, row.hotspot_enabled, row.is_active = "node", False, False
    row.password_enc = encrypt_secret(password)
    db.commit()
    audit.log(db, user, "setup.node_script", body.name, {"wireless": body.wireless}, client_ip(request))
    return PlainTextResponse(script, headers={"Cache-Control": "no-store",
                             "Content-Disposition": f'attachment; filename="{body.name}.rsc"'})


@router.post("/node/finish")
def node_finish(body: NodeFinishIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("admin"))):
    """Find the node on the main router, let it through the login page and start monitoring it."""
    gw = _gateway(db, body.site_id)
    row = db.query(Router).filter(Router.site_id == body.site_id, Router.name == body.name,
                                  Router.role == "node").first()
    if not row:
        raise HTTPException(404, "Create this node's setup file first")
    try:
        with open_router(gw, TIMEOUT) as api:
            ip, mac = rs.find_node(api, body.name)
    except RouterError as e:
        raise HTTPException(502, str(e))
    d = db.query(DevicePolicy).filter(DevicePolicy.site_id == body.site_id, DevicePolicy.mac_address == mac).first()
    if not d:
        d = DevicePolicy(site_id=body.site_id, mac_address=mac)
        db.add(d)
    d.label, d.device_type, d.action, d.is_active = body.name, "ap", "allow", True
    d.download_kbps = d.upload_kbps = 0
    row.host, row.mac_address, row.is_active = ip, mac, True
    db.commit()
    sync.sync_device(db, d)
    test = sync.refresh_router(db, row)
    warning = d.sync_error
    if test["ok"]:
        try:  # last step of the guide: no more WinBox by MAC address for guests
            with open_router(row, TIMEOUT) as api:
                api.command("/tool/mac-server/mac-winbox/set", **{"allowed-interface-list": "none"})
        except RouterError as e:
            warning = f"{warning} {e}".strip()
        if row.site.security_monitoring:
            security.push_site_rules(db, row.site)
    audit.log(db, user, "setup.node", body.name, {"ok": test["ok"], "ip": ip}, client_ip(request))
    return {"ok": test["ok"], "ip": ip, "mac": mac, "error": test.get("error", ""), "warning": warning}
