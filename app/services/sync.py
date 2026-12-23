"""Translate database objects into RouterOS configuration and push them.

Naming conventions on the router (so we never touch objects we don't own):
  hotspot user profile  name = plan.profile_name
  hotspot user          name = voucher.code, comment = "mv:v<id>:b<batch>"
  ip-binding            comment = "mv-dev:<device id>"
  simple queue (device) name = "mv-dev-<MAC without colons>"
  simple queue (site)   name = "mv-site-total", queue types "mv-pcq-up"/"mv-pcq-down"
  simple queue (other)  name = "mv-site-other" (child of mv-site-total, PCQ for traffic without a plan)
  security rules        comment starts with "mv-sec:" (see services/security.py)

Smart fair-share (site.fair_share)
  mv-site-total (max-limit = WAN)
    ├─ <hotspot user> dynamic queues  (hotspot profile parent-queue=mv-site-total, max = plan speed)
    ├─ mv-dev-<mac>                   (device policies, parent=mv-site-total)
    └─ mv-site-other                  (everything else, PCQ = equal split)
  HTB only hands out what is actually used: an idle user reserves nothing, spare capacity is
  lent to active users up to their plan speed, and when the link is full it is divided evenly
  between the users who are active (plan priority / guaranteed rate still apply).
"""
from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy.orm import Session

from app.models import DevicePolicy, Plan, Router, Site, Voucher, utcnow
from app.services import reports
from app.services.mikrotik import BaseRouterAPI, RouterError, open_router, parse_duration
from app.services.settings_service import get_setting

log = logging.getLogger("meshvoucher.sync")

HOTSPOT_USER = "/ip/hotspot/user"
HOTSPOT_PROFILE = "/ip/hotspot/user/profile"
HOTSPOT_ACTIVE = "/ip/hotspot/active"
IP_BINDING = "/ip/hotspot/ip-binding"
SIMPLE_QUEUE = "/queue/simple"
QUEUE_TYPE = "/queue/type"
DHCP_LEASE = "/ip/dhcp-server/lease"
SITE_TOTAL = "mv-site-total"
SITE_OTHER = "mv-site-other"


def parent_queue(site: Site | None) -> str:
    return SITE_TOTAL if site is not None and site.fair_share else ""


# ------------------------------------------------------------------ builders
def k(v: int) -> str:
    return f"{int(v)}k"


def build_rate_limit(p: Plan) -> str:
    """RouterOS rate-limit: rx/tx [burst rx/tx] [threshold rx/tx] [time rx/tx] [priority] [min rx/tx].
    For hotspot, rx = client upload, tx = client download."""
    base = f"{k(p.upload_kbps)}/{k(p.download_kbps)}"
    has_burst = p.burst_upload_kbps > 0 or p.burst_download_kbps > 0
    has_extra = p.priority != 8 or p.min_upload_kbps > 0 or p.min_download_kbps > 0
    if not has_burst and not has_extra:
        return base
    if has_burst:
        bu = p.burst_upload_kbps or p.upload_kbps
        bd = p.burst_download_kbps or p.download_kbps
        tu = p.upload_kbps * p.burst_threshold_percent // 100
        td = p.download_kbps * p.burst_threshold_percent // 100
        burst = f"{k(bu)}/{k(bd)} {k(tu)}/{k(td)} {p.burst_time_s}/{p.burst_time_s}"
    else:
        burst = "0/0 0/0 0/0"
    return f"{base} {burst} {p.priority} {k(p.min_upload_kbps)}/{k(p.min_download_kbps)}"


def profile_payload(p: Plan, parent: str = "") -> dict:
    data = {
        "rate-limit": build_rate_limit(p),
        # dynamic per-user queues become children of the site total (smart fair-share)
        "parent-queue": parent or "none",
        "shared-users": str(p.shared_users),
        "idle-timeout": p.idle_timeout or "none",
        "keepalive-timeout": "2m",
        # MAC cookie = returning device reconnects without retyping the voucher
        "add-mac-cookie": "yes",
        "mac-cookie-timeout": f"{p.validity_hours}h" if p.validity_hours else "3d",
    }
    if p.address_list:
        data["address-list"] = p.address_list
    return data


def user_payload(v: Voucher, p: Plan, server: str) -> dict:
    data = {
        "password": v.password,
        "profile": p.profile_name,
        "server": server or "all",
        "comment": f"mv:v{v.id}:b{v.batch_id or 0}",
        "disabled": "yes" if v.status == "disabled" else "no",
    }
    if p.time_limit_minutes:
        data["limit-uptime"] = f"{p.time_limit_minutes}m"
    if p.data_limit_mb:
        data["limit-bytes-total"] = str(p.data_limit_mb * 1024 * 1024)
    if v.mac_address:
        data["mac-address"] = v.mac_address
    return data


def device_queue_payload(d: DevicePolicy, ip: str, parent: str = "") -> dict:
    data = {
        "target": f"{ip}/32",
        "max-limit": f"{k(d.upload_kbps)}/{k(d.download_kbps)}",
        "priority": f"{d.priority}/{d.priority}",
        "comment": f"mv-dev:{d.id} {d.label}".strip(),
    }
    if parent:
        data["parent"] = parent
    if d.min_upload_kbps or d.min_download_kbps:
        data["limit-at"] = f"{k(d.min_upload_kbps)}/{k(d.min_download_kbps)}"
    if d.burst_upload_kbps or d.burst_download_kbps:
        bu, bd = d.burst_upload_kbps or d.upload_kbps, d.burst_download_kbps or d.download_kbps
        data["burst-limit"] = f"{k(bu)}/{k(bd)}"
        data["burst-threshold"] = f"{k(d.upload_kbps * 3 // 4)}/{k(d.download_kbps * 3 // 4)}"
        data["burst-time"] = "8s/8s"
    if d.schedule:
        data["time"] = d.schedule
    return data


def queue_name(d: DevicePolicy) -> str:
    return "mv-dev-" + d.mac_address.replace(":", "")


# ------------------------------------------------------------------ router-level ops
def ensure_profile(api: BaseRouterAPI, p: Plan, parent: str = "") -> None:
    if parent and not api.find_one(SIMPLE_QUEUE, name=parent):
        parent = ""  # fair-share queue not on this router (yet) - never reference a missing parent
    api.upsert(HOTSPOT_PROFILE, {"name": p.profile_name}, profile_payload(p, parent))


def push_voucher(api: BaseRouterAPI, v: Voucher, p: Plan, server: str) -> None:
    api.upsert(HOTSPOT_USER, {"name": v.code}, user_payload(v, p, server))


def remove_voucher(api: BaseRouterAPI, code: str) -> None:
    api.remove_where(HOTSPOT_USER, name=code)


def kick_user(api: BaseRouterAPI, code: str) -> int:
    return api.remove_where(HOTSPOT_ACTIVE, user=code)


def lookup_ip(api: BaseRouterAPI, mac: str) -> str:
    for path in (DHCP_LEASE, "/ip/hotspot/host", "/ip/arp"):
        try:
            row = api.find_one(path, **{"mac-address": mac})
        except RouterError:
            continue
        if row and row.get("address"):
            return str(row["address"])
    return ""


def apply_device(api: BaseRouterAPI, d: DevicePolicy, parent: str = "") -> str:
    """Returns the IP used (may be ''). Raises RouterError when the policy can't be applied yet."""
    remove_device(api, d)
    if not d.is_active:
        return ""
    binding = {"mac-address": d.mac_address, "comment": f"mv-dev:{d.id}"}
    if d.action == "block":
        api.add(IP_BINDING, type="blocked", **binding)
        return ""
    # allow and limit both bypass the hotspot login (staff, CCTV, POS, IoT...)
    if d.ip_address:
        binding["address"] = d.ip_address
    api.add(IP_BINDING, type="bypassed", **binding)
    if d.action == "allow" and not (d.download_kbps or d.upload_kbps):
        return d.ip_address
    ip = d.ip_address or lookup_ip(api, d.mac_address)
    if not ip:
        raise RouterError("Device IP unknown (not in DHCP leases yet) - will retry automatically")
    other = api.find_one(SIMPLE_QUEUE, name=SITE_OTHER) if parent else None
    if parent and not api.find_one(SIMPLE_QUEUE, name=parent):
        parent = ""
    extra = {"place-before": other[".id"]} if other else {}  # must sit above the catch-all queue
    api.add(SIMPLE_QUEUE, name=queue_name(d), **device_queue_payload(d, ip, parent), **extra)
    return ip


def remove_device(api: BaseRouterAPI, d: DevicePolicy) -> None:
    api.remove_where(IP_BINDING, comment=f"mv-dev:{d.id}")
    api.remove_where(SIMPLE_QUEUE, name=queue_name(d))


def apply_pcq(api: BaseRouterAPI, site: Site, down: int, up: int, per_down: int = 0, per_up: int = 0,
              nest: bool = False, plans: list[Plan] | None = None) -> None:
    """Fair-share. PCQ alone splits the WAN equally between active devices; with `nest` every plan
    queue (and device policy queue) also becomes a child of the site total - see module docstring."""
    api.upsert(QUEUE_TYPE, {"name": "mv-pcq-down"},
               {"kind": "pcq", "pcq-classifier": "dst-address", "pcq-rate": k(per_down) if per_down else "0"})
    api.upsert(QUEUE_TYPE, {"name": "mv-pcq-up"},
               {"kind": "pcq", "pcq-classifier": "src-address", "pcq-rate": k(per_up) if per_up else "0"})
    api.upsert(SIMPLE_QUEUE, {"name": SITE_TOTAL},
               {"target": site.lan_subnet, "max-limit": f"{k(up)}/{k(down)}",
                "queue": "mv-pcq-up/mv-pcq-down", "comment": "mv: site fair-share (PCQ)"})
    if nest:
        # catch-all child for traffic that has no plan/device queue, split equally by PCQ
        api.upsert(SIMPLE_QUEUE, {"name": SITE_OTHER},
                   {"target": site.lan_subnet, "parent": SITE_TOTAL, "max-limit": f"{k(up)}/{k(down)}",
                    "queue": "mv-pcq-up/mv-pcq-down", "priority": "8/8",
                    "comment": "mv: traffic without a plan (equal share)"})
        for p in plans or []:
            ensure_profile(api, p, SITE_TOTAL)
        for q in api.list(SIMPLE_QUEUE):
            if str(q.get("name", "")).startswith("mv-dev-") and q.get("parent", "none") in ("", "none"):
                api.update(SIMPLE_QUEUE, q[".id"], parent=SITE_TOTAL)
    else:
        _unnest(api, plans)


def _unnest(api: BaseRouterAPI, plans: list[Plan] | None) -> None:
    for p in plans or []:
        ensure_profile(api, p, "")
    for q in api.list(SIMPLE_QUEUE):
        if q.get("parent") == SITE_TOTAL and str(q.get("name", "")).startswith("mv-dev-"):
            api.update(SIMPLE_QUEUE, q[".id"], parent="none")
    api.remove_where(SIMPLE_QUEUE, name=SITE_OTHER)


def remove_pcq(api: BaseRouterAPI, plans: list[Plan] | None = None) -> None:
    _unnest(api, plans)
    api.remove_where(SIMPLE_QUEUE, name=SITE_TOTAL)
    for name in ("mv-pcq-down", "mv-pcq-up"):
        api.remove_where(QUEUE_TYPE, name=name)


def health(api: BaseRouterAPI) -> dict:
    res = api.find_one("/system/resource") or {}
    ident = api.find_one("/system/identity") or {}
    return {
        "identity": ident.get("name", ""),
        "model": str(res.get("board-name", "")),
        "ros_version": str(res.get("version", "")),
        "cpu_load": int(res.get("cpu-load", 0) or 0),
        "uptime": str(res.get("uptime", "")),
        "free_memory": int(res.get("free-memory", 0) or 0),
        "total_memory": int(res.get("total-memory", 0) or 0),
    }


def mesh_view(api: BaseRouterAPI) -> dict:
    """Neighbours + wireless links (works on wireless and v7 'wifi' packages)."""
    def safe(path):
        try:
            return api.list(path)
        except RouterError:
            return []
    neighbors = [{"identity": n.get("identity", ""), "address": n.get("address", ""),
                  "mac": n.get("mac-address", ""), "interface": n.get("interface", ""),
                  "board": n.get("board", ""), "platform": n.get("platform", "")}
                 for n in safe("/ip/neighbor")]
    links = []
    for path in ("/interface/wifi/registration-table", "/interface/wireless/registration-table"):
        for r in safe(path):
            links.append({"mac": r.get("mac-address", ""), "interface": r.get("interface", ""),
                          "signal": r.get("signal", r.get("signal-strength", "")),
                          "tx_rate": r.get("tx-rate", ""), "rx_rate": r.get("rx-rate", ""),
                          "uptime": r.get("uptime", "")})
    return {"neighbors": neighbors, "links": links}


# ------------------------------------------------------------------ DB orchestration
def hotspot_routers(db: Session, site_id: int) -> list[Router]:
    return db.query(Router).filter(Router.site_id == site_id, Router.is_active.is_(True),
                                   Router.hotspot_enabled.is_(True),
                                   Router.role.in_(("gateway", "standalone"))).all()


def _mark(router: Router, ok: bool, err: str = "") -> None:
    router.status = "online" if ok else "offline"
    router.last_error = err[:500]
    if ok:
        router.last_seen = utcnow()


def sync_vouchers(db: Session, vouchers: list[Voucher]) -> dict:
    """Push vouchers (grouped by site) to every hotspot router of their site."""
    result = {"pushed": 0, "failed": 0, "errors": []}
    timeout = get_setting(db, "router_timeout_s")
    by_site: dict[int, list[Voucher]] = {}
    for v in vouchers:
        by_site.setdefault(v.site_id, []).append(v)
    for site_id, items in by_site.items():
        site = db.get(Site, site_id)
        routers = hotspot_routers(db, site_id)
        if not routers:
            for v in items:
                v.synced, v.sync_error = False, "No hotspot router in this site"
            result["failed"] += len(items)
            continue
        ok_codes: dict[int, int] = {v.id: 0 for v in items}
        for r in routers:
            try:
                with open_router(r, timeout) as api:
                    for plan in {v.plan_id: v.plan for v in items}.values():
                        ensure_profile(api, plan, parent_queue(site))
                    for v in items:
                        try:
                            if v.status == "expired":
                                remove_voucher(api, v.code)
                            else:
                                push_voucher(api, v, v.plan, site.hotspot_server)
                            ok_codes[v.id] += 1
                        except RouterError as e:
                            v.sync_error = f"{r.name}: {e}"
                _mark(r, True)
            except RouterError as e:
                _mark(r, False, str(e))
                result["errors"].append(f"{r.name}: {e}")
                for v in items:
                    v.sync_error = f"{r.name}: {e}"
        for v in items:
            v.synced = ok_codes[v.id] == len(routers)
            if v.synced:
                v.sync_error = ""
                result["pushed"] += 1
            else:
                result["failed"] += 1
    db.commit()
    return result


def unsync_voucher(db: Session, v: Voucher, kick: bool = True) -> None:
    timeout = get_setting(db, "router_timeout_s")
    for r in hotspot_routers(db, v.site_id):
        try:
            with open_router(r, timeout) as api:
                if kick:
                    kick_user(api, v.code)
                remove_voucher(api, v.code)
        except RouterError as e:
            log.warning("unsync %s on %s failed: %s", v.code, r.name, e)


def sync_plan(db: Session, plan: Plan) -> dict:
    timeout = get_setting(db, "router_timeout_s")
    out = {"ok": [], "failed": []}
    for r in db.query(Router).filter(Router.is_active.is_(True), Router.hotspot_enabled.is_(True),
                                     Router.role.in_(("gateway", "standalone"))).all():
        try:
            with open_router(r, timeout) as api:
                ensure_profile(api, plan, parent_queue(r.site))
            _mark(r, True)
            out["ok"].append(r.name)
        except RouterError as e:
            _mark(r, False, str(e))
            out["failed"].append({"router": r.name, "error": str(e)})
    db.commit()
    return out


def sync_device(db: Session, d: DevicePolicy, delete: bool = False) -> None:
    timeout = get_setting(db, "router_timeout_s")
    errors = []
    parent = parent_queue(db.get(Site, d.site_id))
    for r in hotspot_routers(db, d.site_id):
        try:
            with open_router(r, timeout) as api:
                if delete:
                    remove_device(api, d)
                else:
                    apply_device(api, d, parent)
        except RouterError as e:
            errors.append(f"{r.name}: {e}")
    if not delete:
        d.synced = not errors
        d.sync_error = "; ".join(errors)[:1000]
        db.commit()


def refresh_router(db: Session, r: Router) -> dict:
    try:
        with open_router(r, get_setting(db, "router_timeout_s")) as api:
            h = health(api)
        r.model, r.ros_version, r.cpu_load, r.uptime = h["model"], h["ros_version"], h["cpu_load"], h["uptime"]
        _mark(r, True)
        db.commit()
        return {"ok": True, **h}
    except RouterError as e:
        _mark(r, False, str(e))
        db.commit()
        return {"ok": False, "error": str(e)}


def list_active_sessions(db: Session, site_ids: list[int]) -> list[dict]:
    timeout = get_setting(db, "router_timeout_s")
    sessions = []
    for site_id in site_ids:
        for r in hotspot_routers(db, site_id):
            try:
                with open_router(r, timeout) as api:
                    for a in api.list(HOTSPOT_ACTIVE):
                        sessions.append({
                            "router_id": r.id, "router": r.name, "site_id": site_id, "id": a.get(".id"),
                            "user": a.get("user", ""), "mac": a.get("mac-address", ""), "ip": a.get("address", ""),
                            "uptime": a.get("uptime", ""), "uptime_s": parse_duration(a.get("uptime")),
                            "bytes_in": int(a.get("bytes-in", 0) or 0), "bytes_out": int(a.get("bytes-out", 0) or 0),
                            "login_by": a.get("login-by", ""),
                        })
            except RouterError as e:
                _mark(r, False, str(e))
    db.commit()
    return sessions


# ------------------------------------------------------------------ enforcement loop
def expire_voucher(db: Session, v: Voucher, reason: str = "") -> None:
    v.status = "expired"
    now = utcnow()
    if not v.expires_at or v.expires_at > now:
        v.expires_at = now
    if get_setting(db, "remove_expired_from_router") or get_setting(db, "kick_on_expiry"):
        timeout = get_setting(db, "router_timeout_s")
        for r in hotspot_routers(db, v.site_id):
            try:
                with open_router(r, timeout) as api:
                    if get_setting(db, "kick_on_expiry"):
                        kick_user(api, v.code)
                    if get_setting(db, "remove_expired_from_router"):
                        remove_voucher(api, v.code)
            except RouterError as e:
                log.warning("expire %s on %s: %s", v.code, r.name, e)
    log.info("voucher %s expired %s", v.code, reason)


def enforce_site(db: Session, site: Site) -> dict:
    """Detect first logins, lock MACs, copy usage counters, expire by validity / quota."""
    stats = {"activated": 0, "expired": 0, "updated": 0, "routers_failed": 0}
    now = utcnow()
    timeout = get_setting(db, "router_timeout_s")
    users: dict[str, dict] = {}
    active: dict[str, dict] = {}
    routers = hotspot_routers(db, site.id)
    for r in routers:
        try:
            with open_router(r, timeout) as api:
                for u in api.list(HOTSPOT_USER):
                    if str(u.get("comment", "")).startswith("mv:"):
                        prev = users.get(u["name"])
                        # across several gateways keep the max counters
                        if not prev or parse_duration(u.get("uptime")) > parse_duration(prev.get("uptime")):
                            users[u["name"]] = u
                sessions = api.list(HOTSPOT_ACTIVE)
                for a in sessions:
                    active[a.get("user", "")] = a
                h = health(api)
                r.cpu_load, r.uptime, r.model, r.ros_version = h["cpu_load"], h["uptime"], h["model"], h["ros_version"]
            _mark(r, True)
            reports.record_sample(db, r, True, h, len(sessions))
        except RouterError as e:
            _mark(r, False, str(e))
            reports.record_sample(db, r, False)
            stats["routers_failed"] += 1

    if stats["routers_failed"] == len(routers):
        db.commit()
        return stats  # nothing reliable to act on

    from app.services import security  # local import: security builds on this module

    vouchers = db.query(Voucher).filter(Voucher.site_id == site.id,
                                        Voucher.status.in_(("unused", "active"))).all()
    to_push: list[Voucher] = []
    for v in vouchers:
        plan = v.plan
        u = users.get(v.code)
        a = active.get(v.code)
        if u:
            old_in, old_out = v.bytes_in, v.bytes_out
            v.uptime_seconds = parse_duration(u.get("uptime"))
            v.bytes_in = int(u.get("bytes-in", 0) or 0)
            v.bytes_out = int(u.get("bytes-out", 0) or 0)
            security.check_usage(db, site, v, old_in, old_out)
        if a:
            v.last_ip = str(a.get("address", ""))
        if v.status == "unused" and (a or v.uptime_seconds > 0):
            v.status = "active"
            v.activated_at = now
            if plan.validity_hours:
                v.expires_at = now + timedelta(hours=plan.validity_hours)
            mac = str(a.get("mac-address", "")) if a else ""
            if mac and plan.lock_to_device and plan.shared_users == 1 and not v.mac_address:
                v.mac_address = mac
                to_push.append(v)
            stats["activated"] += 1
        if v.status == "active":
            reason = ""
            if get_setting(db, "enforce_validity") and v.expires_at and v.expires_at <= now:
                reason = "validity"
            elif plan.time_limit_minutes and v.uptime_seconds >= plan.time_limit_minutes * 60:
                reason = "time quota"
            elif plan.data_limit_mb and (v.bytes_in + v.bytes_out) >= plan.data_limit_mb * 1024 * 1024:
                reason = "data quota"
            if reason:
                expire_voucher(db, v, reason)
                stats["expired"] += 1
                if v in to_push:
                    to_push.remove(v)
        stats["updated"] += 1

    # retry anything that failed to sync earlier
    retry = db.query(Voucher).filter(Voucher.site_id == site.id, Voucher.synced.is_(False),
                                     Voucher.status.in_(("unused", "active", "disabled"))).limit(500).all()
    to_push.extend(x for x in retry if x not in to_push)
    reports.sync_ledger(db, vouchers)  # new activations + latest usage into the permanent sales ledger
    db.commit()
    if to_push:
        sync_vouchers(db, to_push)
    for d in db.query(DevicePolicy).filter(DevicePolicy.site_id == site.id, DevicePolicy.synced.is_(False),
                                           DevicePolicy.is_active.is_(True)).all():
        sync_device(db, d)
    return stats


def sample_other_routers(db: Session) -> None:
    """Health history for routers the enforcement pass does not visit (mesh nodes, hotspot off).
    Only contacts a router when its next sample is due."""
    timeout = get_setting(db, "router_timeout_s")
    for r in db.query(Router).filter(Router.is_active.is_(True)).all():
        if (r.hotspot_enabled and r.role in ("gateway", "standalone")) or not reports.sample_due(db, r.id):
            continue
        try:
            with open_router(r, timeout) as api:
                h = health(api)
            r.cpu_load, r.uptime, r.model, r.ros_version = h["cpu_load"], h["uptime"], h["model"], h["ros_version"]
            _mark(r, True)
            reports.record_sample(db, r, True, h)
        except RouterError as e:
            _mark(r, False, str(e))
            reports.record_sample(db, r, False)
    db.commit()


def enforce_all(db: Session) -> dict:
    from app.services import security
    out = {}
    for site in db.query(Site).all():
        out[site.slug] = enforce_site(db, site)
        try:
            sec = security.scan_site(db, site)
            if sec:
                out[site.slug]["security"] = sec
        except Exception:  # detection must never break voucher enforcement
            log.exception("security scan of %s failed", site.slug)
            db.rollback()
    security.housekeeping(db)
    try:
        sample_other_routers(db)
        reports.purge_samples(db)
    except Exception:  # reporting must never break voucher enforcement
        log.exception("router health sampling failed")
        db.rollback()
    days = get_setting(db, "voucher_delete_after_expiry_days")
    if days:
        cutoff = utcnow() - timedelta(days=days)
        db.query(Voucher).filter(Voucher.status == "expired", Voucher.expires_at.is_not(None),
                                 Voucher.expires_at < cutoff).delete(synchronize_session=False)
        db.commit()
    return out
