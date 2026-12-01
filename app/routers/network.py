"""Sites (mesh networks) and their MikroTik routers."""
from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, current_user, require_role
from app.models import DevicePolicy, Plan, Router, Site, User, Voucher
from app.schemas import PCQIn, RouterIn, RouterOut, SiteIn, SiteOut
from app.security import encrypt_secret
from app.services import audit, capport, discovery, security, sync
from app.services.mikrotik import RouterError, open_router
from app.services.settings_service import get_setting

router = APIRouter(prefix="/api/v1", tags=["network"])


def _site(db: Session, site_id: int) -> Site:
    s = db.get(Site, site_id)
    if not s:
        raise HTTPException(404, "Site not found")
    return s


def _router(db: Session, router_id: int) -> Router:
    r = db.get(Router, router_id)
    if not r:
        raise HTTPException(404, "Router not found")
    return r


# ---------------- sites
@router.get("/sites", response_model=list[SiteOut])
def list_sites(db: Session = Depends(get_db), user: User = Depends(current_user)):
    q = db.query(Site).order_by(Site.name)
    if user.role not in ("super_admin", "admin") and user.allowed_site_ids:
        q = q.filter(Site.id.in_(user.allowed_site_ids))
    return q.all()


@router.post("/sites", response_model=SiteOut, status_code=201)
def create_site(body: SiteIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("admin"))):
    if db.query(Site).filter(Site.slug == body.slug).first():
        raise HTTPException(409, "Slug already used")
    s = Site(**body.model_dump())
    db.add(s)
    db.commit()
    audit.log(db, user, "site.create", s.slug, ip=client_ip(request))
    return s


@router.post("/sites/{site_id}/protection/apply")
def push_protection(site_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    """Re-push the anti-tethering / detection rules (e.g. after adding a router)."""
    return {"results": security.push_site_rules(db, _site(db, site_id))}


@router.put("/sites/{site_id}", response_model=SiteOut)
def update_site(site_id: int, body: SiteIn, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("admin"))):
    s = _site(db, site_id)
    clash = db.query(Site).filter(Site.slug == body.slug, Site.id != site_id).first()
    if clash:
        raise HTTPException(409, "Slug already used")
    before = (s.anti_tether, s.security_monitoring, s.lan_subnet)
    cp_before = (s.capport_enabled, s.hotspot_login_url, s.lan_subnet, s.slug)
    old = SimpleNamespace(lan_subnet=s.lan_subnet)  # to withdraw option 114 from the old DHCP network
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    db.commit()
    if (s.anti_tether, s.security_monitoring, s.lan_subnet) != before:
        security.push_site_rules(db, s)  # protection rules reference the LAN subnet
    if (s.capport_enabled, s.hotspot_login_url, s.lan_subnet, s.slug) != cp_before:
        if old.lan_subnet != s.lan_subnet and cp_before[0]:
            for r in sync.hotspot_routers(db, s.id):
                try:
                    with open_router(r, get_setting(db, "router_timeout_s")) as api:
                        capport.remove(api, old)
                except RouterError:
                    pass
        capport.push_site(db, s)
    audit.log(db, user, "site.update", s.slug, ip=client_ip(request))
    return s


@router.post("/sites/{site_id}/capport")
def push_capport(site_id: int, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_role("admin"))):
    """Announce (or withdraw, when disabled) the RFC 8908 Captive Portal API via DHCP option 114."""
    site = _site(db, site_id)
    res = capport.push_site(db, site)
    audit.log(db, user, "site.capport", site.slug, {"enabled": site.capport_enabled, "ok": res["ok"]},
              client_ip(request))
    return res


@router.delete("/sites/{site_id}")
def delete_site(site_id: int, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("super_admin"))):
    s = _site(db, site_id)
    if db.query(Voucher.id).filter(Voucher.site_id == site_id).first():
        raise HTTPException(409, "Site has vouchers - delete or move them first")
    db.query(DevicePolicy).filter(DevicePolicy.site_id == site_id).delete()
    db.delete(s)
    db.commit()
    audit.log(db, user, "site.delete", s.slug, ip=client_ip(request))
    return {"ok": True}


@router.post("/sites/{site_id}/sync")
def full_sync(site_id: int, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require_role("admin"))):
    """Push all plans, live vouchers and device policies of a site to its routers."""
    site = _site(db, site_id)
    for p in db.query(Plan).filter(Plan.is_active.is_(True)).all():
        sync.sync_plan(db, p)
    vouchers = db.query(Voucher).filter(Voucher.site_id == site_id,
                                        Voucher.status.in_(("unused", "active", "disabled"))).all()
    res = sync.sync_vouchers(db, vouchers)
    devs = db.query(DevicePolicy).filter(DevicePolicy.site_id == site_id).all()
    for d in devs:
        sync.sync_device(db, d)
    rules = security.push_site_rules(db, site)
    cp = capport.push_site(db, site) if site.capport_enabled else None
    audit.log(db, user, "site.full_sync", site.slug, res, client_ip(request))
    return {"vouchers": res, "devices": len(devs), "protection": rules, "capport": cp}


@router.post("/sites/{site_id}/pcq")
def apply_pcq(site_id: int, body: PCQIn, request: Request, db: Session = Depends(get_db),
              user: User = Depends(require_role("admin"))):
    """Fair-share bandwidth for the whole site. With nest_plans (smart fair-share) every plan queue
    borrows from the site total: nothing is reserved for idle users and a full link is split evenly."""
    site = _site(db, site_id)
    site.total_download_kbps, site.total_upload_kbps = body.total_download_kbps, body.total_upload_kbps
    site.fair_share = body.nest_plans
    plans = db.query(Plan).filter(Plan.is_active.is_(True)).all()
    results = []
    for r in sync.hotspot_routers(db, site_id):
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                sync.apply_pcq(api, site, body.total_download_kbps, body.total_upload_kbps,
                               body.per_user_download_kbps, body.per_user_upload_kbps,
                               nest=body.nest_plans, plans=plans)
            results.append({"router": r.name, "ok": True})
        except RouterError as e:
            results.append({"router": r.name, "ok": False, "error": str(e)})
    db.commit()
    audit.log(db, user, "site.pcq", site.slug, body.model_dump(), client_ip(request))
    return {"results": results}


@router.delete("/sites/{site_id}/pcq")
def remove_pcq(site_id: int, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_role("admin"))):
    """Turn fair-share off: plan queues are detached and the site queues removed."""
    site = _site(db, site_id)
    site.fair_share = False
    plans = db.query(Plan).filter(Plan.is_active.is_(True)).all()
    results = []
    for r in sync.hotspot_routers(db, site_id):
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                sync.remove_pcq(api, plans)
            results.append({"router": r.name, "ok": True})
        except RouterError as e:
            results.append({"router": r.name, "ok": False, "error": str(e)})
    db.commit()
    audit.log(db, user, "site.pcq_off", site.slug, ip=client_ip(request))
    return {"results": results}


@router.get("/sites/{site_id}/mesh")
def mesh_topology(site_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("operator"))):
    """Nodes + links for every router in the site (neighbours and wireless registration tables)."""
    _site(db, site_id)
    nodes, edges, known_macs = [], [], {}
    for r in db.query(Router).filter(Router.site_id == site_id, Router.is_active.is_(True)).all():
        node = {"id": f"r{r.id}", "label": r.name, "role": r.role, "host": r.host, "status": "offline"}
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                h = sync.health(api)
                view = sync.mesh_view(api)
            node.update(status="online", cpu=h["cpu_load"], model=h["model"], identity=h["identity"],
                        links=view["links"], neighbors=view["neighbors"])
            known_macs[h["identity"]] = node["id"]
        except RouterError as e:
            node["error"] = str(e)
        nodes.append(node)
    seen = set()
    for n in nodes:
        for nb in n.get("neighbors", []):
            target = known_macs.get(nb["identity"])
            if not target:
                target = f"x{nb['mac'] or nb['address']}"
                if target not in {x["id"] for x in nodes}:
                    nodes.append({"id": target, "label": nb["identity"] or nb["address"], "role": "external",
                                  "status": "seen", "board": nb["board"]})
            key = tuple(sorted((n["id"], target)))
            if key not in seen:
                seen.add(key)
                edges.append({"from": n["id"], "to": target, "interface": nb["interface"]})
    return {"nodes": nodes, "edges": edges}


# ---------------- discovery
@router.get("/discovery")
def discover_devices(site_id: int | None = None, local: bool = True, via_routers: bool = True,
                     db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    """MikroTik devices heard on this server's LAN (MNDP) and by added routers, flagged as added or new."""
    if site_id:
        _site(db, site_id)
    return discovery.discover(db, site_id, local=local, via_routers=via_routers)


# ---------------- routers
@router.get("/routers", response_model=list[RouterOut])
def list_routers(site_id: int | None = None, db: Session = Depends(get_db),
                 _: User = Depends(require_role("operator"))):
    q = db.query(Router).order_by(Router.site_id, Router.name)
    if site_id:
        q = q.filter(Router.site_id == site_id)
    return q.all()


@router.post("/routers", response_model=RouterOut, status_code=201)
def create_router(body: RouterIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("admin"))):
    _site(db, body.site_id)
    if not body.password:
        raise HTTPException(422, "Router password is required")
    r = Router(**body.model_dump(exclude={"password"}), password_enc=encrypt_secret(body.password))
    db.add(r)
    db.commit()
    audit.log(db, user, "router.create", r.name, {"host": r.host}, client_ip(request))
    sync.refresh_router(db, r)
    if r.status == "online" and (r.site.security_monitoring or r.site.anti_tether):
        security.push_site_rules(db, r.site)
    return r


@router.put("/routers/{router_id}", response_model=RouterOut)
def update_router(router_id: int, body: RouterIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("admin"))):
    r = _router(db, router_id)
    _site(db, body.site_id)
    for k, v in body.model_dump(exclude={"password"}).items():
        setattr(r, k, v)
    if body.password:
        r.password_enc = encrypt_secret(body.password)
    db.commit()
    audit.log(db, user, "router.update", r.name, ip=client_ip(request))
    return r


@router.delete("/routers/{router_id}")
def delete_router(router_id: int, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("admin"))):
    r = _router(db, router_id)
    db.delete(r)
    db.commit()
    audit.log(db, user, "router.delete", r.name, ip=client_ip(request))
    return {"ok": True}


@router.post("/routers/{router_id}/test")
def test_router(router_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("operator"))):
    return sync.refresh_router(db, _router(db, router_id))


@router.get("/routers/{router_id}/resources")
def router_resources(router_id: int, db: Session = Depends(get_db),
                     _: User = Depends(require_role("operator"))):
    r = _router(db, router_id)
    try:
        with open_router(r, get_setting(db, "router_timeout_s")) as api:
            out = sync.health(api)
            out["mesh"] = sync.mesh_view(api)
            out["interfaces"] = [{"name": i.get("name"), "type": i.get("type"), "running": i.get("running"),
                                  "rx_byte": i.get("rx-byte"), "tx_byte": i.get("tx-byte")}
                                 for i in api.list("/interface")]
        return out
    except RouterError as e:
        raise HTTPException(502, str(e))
