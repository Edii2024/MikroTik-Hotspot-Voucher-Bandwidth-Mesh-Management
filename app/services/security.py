"""Network protection: anti-tethering, abnormality detection, login-attack detection, auto-blocking.

How it works
------------
1. Router rules (pushed per site, every object commented "mv-sec:..."):
     anti-tether      mangle postrouting dst=<LAN> change-ttl set:1
                      -> packets reach the client with TTL 1; a phone that re-shares the
                         connection (hotspot / USB / Bluetooth tethering / pocket router) must
                         forward them, TTL hits 0 and they are dropped. Direct clients are unaffected.
     tether detect    mangle prerouting src=<LAN> ttl=63|127 -> address-list mv-tether
                      (phones/PCs send TTL 64/128; one less = it went through another device)
     conn flood       mangle forward new TCP SYN with connection-limit -> mv-conn-flood
     port scan        mangle prerouting psd -> mv-portscan
     blacklist        filter input/forward src-address-list=mv-blacklist drop (placed first)
     logging          /system logging topics=hotspot -> memory (failed voucher logins)
2. scan_site() runs after every enforcement cycle. Per router it reads those address lists,
   the active sessions and the new /log lines, records SecurityEvents and responds
   (disconnect, temporary block, disable voucher) according to the Protection settings.
3. The admin login and the public portal call admin_failure() / portal_failure() directly.

Blocks (BlockedHost) are temporary: hotspot = ip-binding type=blocked (by MAC), router = entry
in mv-blacklist. housekeeping() lifts expired blocks and purges old events. The mv-blacklist drop
rules are installed whenever a site is monitored or has an active router block, so a manual block
works on a site with monitoring off too.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import time
from collections import defaultdict, deque
from datetime import timedelta

from sqlalchemy.orm import Session

from app.models import BlockedHost, ConsentRecord, DevicePolicy, Router, SecurityEvent, Site, Voucher, utcnow
from app.services.mikrotik import BaseRouterAPI, RouterError, open_router
from app.services.settings_service import get_setting
from app.services.sync import HOTSPOT_ACTIVE, IP_BINDING, hotspot_routers, kick_user

log = logging.getLogger("meshvoucher.security")

MANGLE = "/ip/firewall/mangle"
FILTER = "/ip/firewall/filter"
ADDRESS_LIST = "/ip/firewall/address-list"
HOTSPOT_HOST = "/ip/hotspot/host"
LOGGING = "/system/logging"
LOG = "/log"
PREFIX = "mv-sec:"
WATCHED_LISTS = ("mv-tether", "mv-conn-flood", "mv-portscan")
RULE_SETTINGS = ("sec_conn_limit", "sec_detect_portscan")  # written into the router rules: re-push on change

# kind -> (default severity, human label)
KINDS: dict[str, tuple[str, str]] = {
    "tethering":            ("warning", "WiFi sharing (tethering / hotspot)"),
    "voucher_sharing":      ("warning", "Voucher used on another device"),
    "mac_clone":            ("critical", "Cloned / spoofed MAC address"),
    "limit_bypass":         ("critical", "Speed limit bypassed"),
    "connection_flood":     ("warning", "Connection flood (malware / torrent / DoS)"),
    "port_scan":            ("critical", "Port scan"),
    "hotspot_login_failed": ("info", "Wrong voucher code"),
    "hotspot_bruteforce":   ("critical", "Voucher guessing attack"),
    "router_login_failed":  ("info", "Failed router login"),
    "router_bruteforce":    ("critical", "Router login attack"),
    "admin_login_failed":   ("info", "Failed admin panel login"),
    "admin_bruteforce":     ("critical", "Admin panel login attack"),
    "portal_bruteforce":    ("critical", "Voucher lookup flooding (portal)"),
}

HS_FAIL = re.compile(r"(?:(?P<user>[^\s()]+) )?\((?P<ip>[0-9A-Fa-f.:]+)\): login failed: (?P<reason>.+)$")
RT_FAIL = re.compile(r"login failure for user (?P<user>\S+) from (?P<ip>[0-9A-Fa-f.:]+) via (?P<via>\S+)")

_hits: dict[tuple, deque] = defaultdict(deque)   # sliding-window counters (failures per device / IP)
_samples: dict[int, float] = {}                   # voucher id -> time of last usage sample


# ------------------------------------------------------------------ small helpers
def _hit(key: tuple, window: int = 600) -> int:
    q, now = _hits[key], time.time()
    q.append(now)
    while q and now - q[0] > window:
        q.popleft()
    return len(q)


def _reset(key: tuple) -> None:
    _hits.pop(key, None)


def _safe(api: BaseRouterAPI, path: str) -> list[dict]:
    try:
        return api.list(path)
    except RouterError:
        return []


def _seq(row: dict) -> int:
    try:
        return int(str(row.get(".id", "0")).lstrip("*"), 16)
    except ValueError:
        return 0


def _in_subnet(ip: str, subnet: str) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(subnet, strict=False)
    except ValueError:
        return False


def _who(code: str, mac: str, ip: str) -> str:
    parts = [f"voucher {code}" if code else "", mac, ip]
    return "Device " + " · ".join(p for p in parts if p) if any(parts) else "A device"


def label(kind: str) -> str:
    return KINDS.get(kind, ("warning", kind))[1]


# ------------------------------------------------------------------ events & blocks
def record(db: Session, kind: str, *, site_id: int | None = None, router_id: int | None = None, ip: str = "",
           mac: str = "", user: str = "", message: str = "", action: str = "", severity: str | None = None,
           n: int = 1) -> SecurityEvent:
    """Create an event, or bump the open one for the same thing seen within the last hour."""
    now = utcnow()
    ev = (db.query(SecurityEvent)
          .filter(SecurityEvent.kind == kind, SecurityEvent.site_id == site_id, SecurityEvent.source_ip == ip,
                  SecurityEvent.mac_address == mac, SecurityEvent.username == user,
                  SecurityEvent.status == "open", SecurityEvent.last_seen >= now - timedelta(hours=1))
          .order_by(SecurityEvent.id.desc()).first())
    if ev:
        ev.count += n
        ev.last_seen = now
        ev.message = message or ev.message
        ev.action = action or ev.action
    else:
        ev = SecurityEvent(kind=kind, severity=severity or KINDS.get(kind, ("warning",))[0], site_id=site_id,
                           router_id=router_id, source_ip=ip, mac_address=mac, username=user[:64],
                           message=message, action=action, count=n, first_seen=now, last_seen=now)
        db.add(ev)
        db.flush()  # sessions don't autoflush: make it visible to the next record() in this scan
    if ev.severity == "critical":
        log.warning("SECURITY %s site=%s ip=%s mac=%s user=%s: %s", kind, site_id, ip, mac, user, message)
    return ev


def new_block(db: Session, site_id: int | None, scope: str, mac: str, ip: str, reason: str,
              minutes: int | None = None, by: str = "system") -> BlockedHost:
    minutes = get_setting(db, "sec_block_minutes") if minutes is None else minutes
    expires = utcnow() + timedelta(minutes=minutes) if minutes else None
    b = (db.query(BlockedHost).filter(BlockedHost.active.is_(True), BlockedHost.scope == scope,
                                      BlockedHost.site_id == site_id, BlockedHost.mac_address == mac,
                                      BlockedHost.ip_address == ip).first())
    if b:  # already blocked: extend
        b.expires_at = expires if expires is None or b.expires_at is None else max(expires, b.expires_at)
        b.reason = reason[:200]
    else:
        b = BlockedHost(site_id=site_id, scope=scope, mac_address=mac, ip_address=ip, reason=reason[:200],
                        created_by=by, expires_at=expires)
        db.add(b)
    db.flush()
    return b


def _block_routers(db: Session, b: BlockedHost) -> list[Router]:
    if b.scope == "hotspot":
        return hotspot_routers(db, b.site_id) if b.site_id else []
    if b.scope == "router":
        q = db.query(Router).filter(Router.is_active.is_(True))
        return q.filter(Router.site_id == b.site_id).all() if b.site_id else q.all()
    return []  # portal / panel blocks live on this server only


def _blacklist_rules() -> list[dict]:
    return [{"path": FILTER, "comment": f"{PREFIX}blacklist-{chain}", "top": True,
             "data": {"chain": chain, "src-address-list": "mv-blacklist", "action": "drop"}}
            for chain in ("input", "forward")]


def _has_router_block(db: Session, site: Site) -> bool:
    now = utcnow()
    return db.query(BlockedHost.id).filter(
        BlockedHost.active.is_(True), BlockedHost.scope == "router",
        (BlockedHost.site_id == site.id) | (BlockedHost.site_id.is_(None)),
        (BlockedHost.expires_at.is_(None)) | (BlockedHost.expires_at > now)).first() is not None


def _add_rule(api: BaseRouterAPI, rule: dict) -> None:
    row = api.find_one(rule["path"], comment=rule["comment"])
    if row:
        api.update(rule["path"], row[".id"], **rule["data"])
        return
    extra = {}
    if rule.get("top"):
        first = next(iter(api.list(rule["path"])), None)
        if first:
            extra["place-before"] = first[".id"]
    api.add(rule["path"], comment=rule["comment"], **rule["data"], **extra)


def apply_block(db: Session, b: BlockedHost) -> list[str]:
    errors, tag = [], f"{PREFIX}block:{b.id}"
    minutes = int((b.expires_at - utcnow()).total_seconds() // 60) + 1 if b.expires_at else 0
    for r in _block_routers(db, b):
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                if b.scope == "hotspot":
                    data = {"type": "blocked"}
                    if b.mac_address:
                        data["mac-address"] = b.mac_address
                    else:
                        data["address"] = b.ip_address
                    api.upsert(IP_BINDING, {"comment": tag}, data)
                    if b.mac_address:
                        api.remove_where(HOTSPOT_ACTIVE, **{"mac-address": b.mac_address})
                    elif b.ip_address:
                        api.remove_where(HOTSPOT_ACTIVE, address=b.ip_address)
                else:
                    data = {"list": "mv-blacklist", "address": b.ip_address}
                    if minutes:
                        data["timeout"] = f"{minutes}m"
                    api.upsert(ADDRESS_LIST, {"comment": tag}, data)
                    for rule in _blacklist_rules():  # the list only blocks if something drops it
                        _add_rule(api, rule)
        except RouterError as e:
            errors.append(f"{r.name}: {e}")
    return errors


def lift_block(db: Session, b: BlockedHost) -> list[str]:
    errors, tag = [], f"{PREFIX}block:{b.id}"
    for r in _block_routers(db, b):
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                api.remove_where(IP_BINDING, comment=tag)
                api.remove_where(ADDRESS_LIST, comment=tag)
        except RouterError as e:
            errors.append(f"{r.name}: {e}")
    b.active = False
    db.commit()
    return errors


def is_blocked(db: Session, scope: str, ip: str) -> bool:
    now = utcnow()
    return db.query(BlockedHost.id).filter(
        BlockedHost.active.is_(True), BlockedHost.scope == scope, BlockedHost.ip_address == ip,
        (BlockedHost.expires_at.is_(None)) | (BlockedHost.expires_at > now)).first() is not None


# ------------------------------------------------------------------ router rules
def site_rules(db: Session, site: Site, hotspot: bool) -> list[dict]:
    lan, rules = site.lan_subnet, []
    if hotspot and site.anti_tether:
        rules.append({"path": MANGLE, "comment": PREFIX + "tether-ttl",
                      "data": {"chain": "postrouting", "dst-address": lan, "action": "change-ttl",
                               "new-ttl": "set:1", "passthrough": "yes"}})
    if site.security_monitoring:
        if hotspot:
            for ttl in (63, 127):
                rules.append({"path": MANGLE, "comment": f"{PREFIX}tether-detect-{ttl}",
                              "data": {"chain": "prerouting", "src-address": lan, "ttl": f"equal:{ttl}",
                                       "action": "add-src-to-address-list", "address-list": "mv-tether",
                                       "address-list-timeout": "1h", "passthrough": "yes"}})
            rules.append({"path": MANGLE, "comment": PREFIX + "conn-flood",
                          "data": {"chain": "forward", "src-address": lan, "protocol": "tcp", "tcp-flags": "syn",
                                   "connection-state": "new",
                                   "connection-limit": f"{get_setting(db, 'sec_conn_limit')},32",
                                   "action": "add-src-to-address-list", "address-list": "mv-conn-flood",
                                   "address-list-timeout": "10m", "passthrough": "yes"}})
        if get_setting(db, "sec_detect_portscan"):
            rules.append({"path": MANGLE, "comment": PREFIX + "portscan",
                          "data": {"chain": "prerouting", "protocol": "tcp", "psd": "21,3s,3,1",
                                   "action": "add-src-to-address-list", "address-list": "mv-portscan",
                                   "address-list-timeout": "1h", "passthrough": "yes"}})
    if site.security_monitoring or _has_router_block(db, site):
        rules.extend(_blacklist_rules())
    return rules


def apply_rules(api: BaseRouterAPI, rules: list[dict], monitoring: bool, hotspot: bool) -> None:
    wanted = {r["comment"] for r in rules}
    for path in (MANGLE, FILTER):
        for row in api.list(path):
            c = str(row.get("comment", ""))
            if c.startswith(PREFIX) and not c.startswith(PREFIX + "block:") and c not in wanted:
                api.remove(path, row[".id"])
    for rule in rules:
        _add_rule(api, rule)
    if monitoring and hotspot and not api.find_one(LOGGING, topics="hotspot", action="memory"):
        api.add(LOGGING, topics="hotspot", action="memory")  # failed voucher logins are hotspot,debug


def push_site_rules(db: Session, site: Site) -> list[dict]:
    out = []
    for r in db.query(Router).filter(Router.site_id == site.id, Router.is_active.is_(True)).all():
        hotspot = r.role in ("gateway", "standalone") and r.hotspot_enabled
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                apply_rules(api, site_rules(db, site, hotspot), site.security_monitoring, hotspot)
            out.append({"router": r.name, "ok": True})
        except RouterError as e:
            out.append({"router": r.name, "ok": False, "error": str(e)})
    return out


# ------------------------------------------------------------------ detection
def check_usage(db: Session, site: Site, v: Voucher, old_in: int, old_out: int) -> None:
    """Called by the enforcer with the previous counters: traffic faster than the plan allows means
    the speed limit is not applied (queue removed, bypass binding, cloned session...)."""
    now, prev = time.time(), _samples.get(v.id)
    _samples[v.id] = now
    if prev is None or not (old_in or old_out) or not get_setting(db, "sec_usage_anomaly"):
        return
    elapsed = now - prev
    d_out, d_in = v.bytes_out - old_out, v.bytes_in - old_in
    if elapsed < 20 or d_out < 0 or d_in < 0:
        return
    p = v.plan
    for direction, delta, cap in (("download", d_out, max(p.download_kbps, p.burst_download_kbps)),
                                  ("upload", d_in, max(p.upload_kbps, p.burst_upload_kbps))):
        rate = delta * 8 / 1000 / elapsed
        if cap and delta > 2 * 1048576 and rate > cap * 1.5 + 512:
            record(db, "limit_bypass", site_id=site.id, user=v.code, mac=v.mac_address, ip=v.last_ip,
                   message=f"Voucher {v.code} averaged {rate / 1024:.1f} Mbps {direction} but plan "
                           f"'{p.name}' allows {cap / 1024:.1f} Mbps - its speed limit is not being applied.")


def scan_site(db: Session, site: Site) -> dict:
    if not site.security_monitoring:
        return {}
    stats: dict[str, int] = defaultdict(int)
    pending: list[BlockedHost] = []
    trusted_macs = {d.mac_address.upper() for d in db.query(DevicePolicy).filter(
        DevicePolicy.site_id == site.id, DevicePolicy.action.in_(("allow", "limit")), DevicePolicy.is_active.is_(True))}
    routers = db.query(Router).filter(Router.site_id == site.id, Router.is_active.is_(True)).all()
    infra_ips = {r.host for r in routers}
    for r in routers:
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                _inspect(db, site, r, api, stats, pending, trusted_macs, infra_ips)
        except RouterError:
            continue  # the enforcer already marks the router offline
    db.commit()
    for b in {b.id: b for b in pending}.values():
        apply_block(db, b)
    return dict(stats)


def _inspect(db: Session, site: Site, r: Router, api: BaseRouterAPI, stats: dict, pending: list,
             trusted_macs: set, infra_ips: set) -> None:
    hotspot = r.role in ("gateway", "standalone") and r.hotspot_enabled
    active = _safe(api, HOTSPOT_ACTIVE) if hotspot else []
    by_ip = {str(a.get("address", "")): a for a in active}
    hosts = {str(h.get("address", "")): str(h.get("mac-address", "")) for h in _safe(api, HOTSPOT_HOST)} if hotspot else {}
    codes = {str(a.get("user", "")) for a in active if a.get("user")}
    vmap = {v.code: v for v in db.query(Voucher).filter(Voucher.site_id == site.id, Voucher.code.in_(codes))} if codes else {}

    # 1. hosts flagged by the router rules
    for e in _safe(api, ADDRESS_LIST):
        lst = e.get("list")
        if lst not in WATCHED_LISTS:
            continue
        try:
            api.remove(ADDRESS_LIST, e[".id"])  # consume; the rule re-adds it if it keeps happening
        except RouterError:
            pass
        ip = str(e.get("address", ""))
        a = by_ip.get(ip) or {}
        code, mac = str(a.get("user", "")), str(a.get("mac-address", "") or hosts.get(ip, ""))
        if mac.upper() in trusted_macs or ip in infra_ips:
            continue  # staff APs / bypassed devices / our own mesh routers
        who = _who(code, mac, ip)
        if lst == "mv-tether":
            action = _tether_response(db, site, api, code, mac, ip, pending)
            record(db, "tethering", site_id=site.id, router_id=r.id, ip=ip, mac=mac, user=code, action=action,
                   message=f"{who} is sharing its connection with other devices "
                           f"(packets arrive one hop further: phone hotspot, tethering or a pocket router).")
            stats["tethering"] += 1
        elif lst == "mv-conn-flood":
            record(db, "connection_flood", site_id=site.id, router_id=r.id, ip=ip, mac=mac, user=code,
                   message=f"{who} opened more than {get_setting(db, 'sec_conn_limit')} new connections - "
                           f"possible malware, torrent client or DoS.")
            stats["connection_flood"] += 1
        elif lst == "mv-portscan":
            inside = _in_subnet(ip, site.lan_subnet)
            action = ""
            if not inside and get_setting(db, "sec_auto_blacklist"):
                pending.append(new_block(db, site.id, "router", "", ip, "Port scan from outside"))
                action = f"IP blacklisted for {get_setting(db, 'sec_block_minutes')} min"
            record(db, "port_scan", site_id=site.id, router_id=r.id, ip=ip, mac=mac, user=code, action=action,
                   severity="critical" if inside else "warning",
                   message=f"{who} is scanning ports " + ("on your network." if inside else f"of {r.name} from the internet."))
            stats["port_scan"] += 1

    # 2. session anomalies
    by_mac: dict[str, set] = defaultdict(set)
    for a in active:
        if a.get("mac-address"):
            by_mac[str(a["mac-address"]).upper()].add(str(a.get("user", "")))
    for mac, users in by_mac.items():
        if len(users) > 1:
            record(db, "mac_clone", site_id=site.id, router_id=r.id, mac=mac,
                   message=f"MAC {mac} is logged in as {', '.join(sorted(users))} at the same time - "
                           f"one device is spoofing another's MAC address.")
            stats["mac_clone"] += 1
    for a in active:
        v = vmap.get(str(a.get("user", "")))
        mac = str(a.get("mac-address", "")).upper()
        if v and v.mac_address and mac and mac != v.mac_address.upper():
            kick_user(api, v.code)
            record(db, "voucher_sharing", site_id=site.id, router_id=r.id, ip=str(a.get("address", "")), mac=mac,
                   user=v.code, action="session disconnected",
                   message=f"Voucher {v.code} is locked to {v.mac_address} but was used by {mac}.")
            stats["voucher_sharing"] += 1

    # 3. router log: failed voucher logins and router login attacks
    rows = _safe(api, LOG)
    if not rows:
        return
    top = max(_seq(x) for x in rows)
    last = r.last_log_seq or 0
    if top < last:
        last = 0  # router rebooted, ids restarted
    for row in sorted(rows, key=_seq):
        if _seq(row) <= last:
            continue
        msg = str(row.get("message", ""))
        m = HS_FAIL.search(msg)
        if m and hotspot:
            _hotspot_failure(db, site, r, m["user"] or "", m["ip"], m["reason"], hosts, stats, pending)
            continue
        m = RT_FAIL.search(msg)
        if m:
            _router_failure(db, site, r, m["user"], m["ip"], m["via"], stats, pending)
    r.last_log_seq = top


def _tether_response(db: Session, site: Site, api: BaseRouterAPI, code: str, mac: str, ip: str, pending: list) -> str:
    act = get_setting(db, "sec_tether_action")
    if act == "log" or not (code or mac):
        return "logged"
    if code:
        kick_user(api, code)
    if act == "block" and (mac or ip):
        pending.append(new_block(db, site.id, "hotspot", mac, "" if mac else ip, "Sharing WiFi (tethering)"))
        return f"device blocked for {get_setting(db, 'sec_block_minutes')} min"
    if act == "disable_voucher" and code:
        v = db.query(Voucher).filter(Voucher.site_id == site.id, Voucher.code == code).first()
        if v:
            v.status, v.synced = "disabled", False  # pushed to the routers by the enforcer retry
            return "voucher disabled"
    return "session disconnected" if code else "logged"


def _hotspot_failure(db: Session, site: Site, r: Router, user: str, ip: str, reason: str, hosts: dict,
                     stats: dict, pending: list) -> None:
    mac, rl = hosts.get(ip, ""), reason.lower()
    if "no more sessions" in rl or "mac" in rl:
        record(db, "voucher_sharing", site_id=site.id, router_id=r.id, ip=ip, mac=mac, user=user,
               action="refused by router",
               message=f"Someone tried to use voucher {user} on another device ({mac or ip}): {reason}.")
        stats["voucher_sharing"] += 1
        return
    if not any(w in rl for w in ("invalid", "no such user", "password", "not found")):
        return
    record(db, "hotspot_login_failed", site_id=site.id, router_id=r.id, ip=ip, mac=mac,
           message=f"Wrong voucher code from {mac or ip} (last tried: {user or '?'}).")
    key = ("hs", site.id, mac or ip)
    n = _hit(key)
    if n >= get_setting(db, "sec_hotspot_fail_threshold"):
        _reset(key)
        pending.append(new_block(db, site.id, "hotspot", mac, "" if mac else ip, f"Voucher guessing: {n} wrong codes"))
        mins = get_setting(db, "sec_block_minutes")
        record(db, "hotspot_bruteforce", site_id=site.id, router_id=r.id, ip=ip, mac=mac,
               action=f"device blocked for {mins} min",
               message=f"{mac or ip} tried {n} wrong voucher codes within 10 minutes (guessing codes).")
        stats["hotspot_bruteforce"] += 1


def _router_failure(db: Session, site: Site, r: Router, user: str, ip: str, via: str, stats: dict, pending: list) -> None:
    if via == "api" and user == r.username:
        return  # our own stored credentials are wrong - shown as the router's connection error instead
    record(db, "router_login_failed", site_id=site.id, router_id=r.id, ip=ip, user=user,
           message=f"Failed {via} login as '{user}' on {r.name} from {ip}.")
    key = ("rt", ip)
    n = _hit(key)
    if n >= get_setting(db, "sec_router_fail_threshold"):
        _reset(key)
        action = "alert only"
        if get_setting(db, "sec_auto_blacklist"):
            pending.append(new_block(db, site.id, "router", "", ip, f"Router login attack via {via}"))
            action = f"IP blacklisted for {get_setting(db, 'sec_block_minutes')} min"
        record(db, "router_bruteforce", site_id=site.id, router_id=r.id, ip=ip, user=user, action=action,
               message=f"{n} failed {via} logins on {r.name} from {ip} (last user '{user}') - someone is "
                       f"trying to break into the router.")
        stats["router_bruteforce"] += 1


# ------------------------------------------------------------------ this server: admin panel & portal
def admin_failure(db: Session, ip: str, username: str, locked: bool) -> None:
    record(db, "admin_login_failed", ip=ip, user=username, message=f"Wrong password for '{username}' from {ip}.")
    if locked:
        record(db, "admin_bruteforce", ip=ip, user=username, action="account locked for this IP",
               message=f"Too many wrong passwords for '{username}' from {ip}.")
    # many usernames from one IP = password spraying -> block the IP from the panel
    limit = get_setting(db, "login_max_attempts") * 3
    if _hit(("admin-ip", ip), get_setting(db, "login_lockout_minutes") * 60) >= limit and not is_blocked(db, "panel", ip):
        new_block(db, None, "panel", "", ip, "Admin login attack (many failed logins)",
                  minutes=get_setting(db, "login_lockout_minutes"))
        record(db, "admin_bruteforce", ip=ip, action="IP blocked from the admin panel",
               message=f"{limit}+ failed admin logins from {ip} across several usernames (password spraying).")
    db.commit()


NO_MAC = "NO-MAC"  # portal block for requests that didn't say which device they come from


def is_portal_blocked(db: Session, ip: str, mac: str = "") -> bool:
    """Portal blocks are per device (IP + MAC): every client of a site behind NAT reaches this server
    from the same public IP, so an IP-only ban would lock the whole site out. A block with an
    empty MAC (IP-wide ceiling, or a manual admin block) still covers everyone on that IP."""
    now = utcnow()
    return db.query(BlockedHost.id).filter(
        BlockedHost.active.is_(True), BlockedHost.scope == "portal", BlockedHost.ip_address == ip,
        BlockedHost.mac_address.in_(("", mac or NO_MAC)),
        (BlockedHost.expires_at.is_(None)) | (BlockedHost.expires_at > now)).first() is not None


def portal_failure(db: Session, ip: str, site: Site, code: str, mac: str = "") -> None:
    device = mac or NO_MAC
    minutes = get_setting(db, "sec_block_minutes")
    n = _hit(("portal", ip, device))
    if n >= get_setting(db, "sec_portal_fail_threshold") and not is_portal_blocked(db, ip, mac):
        _reset(("portal", ip, device))
        new_block(db, site.id, "portal", device, ip, f"Voucher lookup flooding: {n} unknown codes")
        who = f"{ip} / {device}"
        record(db, "portal_bruteforce", site_id=site.id, ip=ip, mac=mac,
               action=f"Device blocked from the portal for {minutes} min",
               message=f"{who} checked {n} unknown voucher codes in 10 minutes (last: {code[:20]}) - guessing codes.")
        db.commit()
    # Ceiling for the whole IP, so rotating fake MACs doesn't allow unlimited guessing.
    n_ip = _hit(("portal-ip", ip))
    if n_ip >= get_setting(db, "sec_portal_ip_fail_threshold"):
        _reset(("portal-ip", ip))
        new_block(db, site.id, "portal", "", ip, f"Voucher lookup flooding from one IP: {n_ip} unknown codes")
        record(db, "portal_bruteforce", site_id=site.id, ip=ip, severity="critical",
               action=f"Whole IP blocked from the portal for {minutes} min",
               message=f"{n_ip} unknown voucher codes from {ip} in 10 minutes across devices - guessing codes.")
        db.commit()


# ------------------------------------------------------------------ housekeeping & reporting
def housekeeping(db: Session) -> None:
    now = utcnow()
    for b in db.query(BlockedHost).filter(BlockedHost.active.is_(True), BlockedHost.expires_at.is_not(None),
                                          BlockedHost.expires_at <= now).all():
        lift_block(db, b)
    keep = now - timedelta(days=get_setting(db, "sec_event_retention_days"))
    db.query(SecurityEvent).filter(SecurityEvent.last_seen < keep).delete(synchronize_session=False)
    db.query(BlockedHost).filter(BlockedHost.active.is_(False), BlockedHost.created_at < keep).delete(synchronize_session=False)
    consent_keep = now - timedelta(days=get_setting(db, "consent_retention_days"))
    db.query(ConsentRecord).filter(ConsentRecord.accepted_at < consent_keep).delete(synchronize_session=False)
    db.commit()
    for key in [k for k, q in _hits.items() if not q or time.time() - q[-1] > 3600]:
        _hits.pop(key, None)


def summary(db: Session, sites: list[int] | None = None) -> dict:
    """sites: limit to these site ids (an operator restricted to some sites); None = everything."""
    day = utcnow() - timedelta(hours=24)
    ev, bl = db.query(SecurityEvent), db.query(BlockedHost)
    if sites is not None:
        ev, bl = ev.filter(SecurityEvent.site_id.in_(sites)), bl.filter(BlockedHost.site_id.in_(sites))
    recent = ev.filter(SecurityEvent.last_seen >= day).all()
    by_kind: dict[str, int] = defaultdict(int)
    for e in recent:
        by_kind[e.kind] += e.count
    open_q = ev.filter(SecurityEvent.status == "open")
    attacks = ("hotspot_bruteforce", "router_bruteforce", "admin_bruteforce", "portal_bruteforce",
               "router_login_failed", "admin_login_failed", "hotspot_login_failed")
    return {
        "open": open_q.filter(SecurityEvent.severity != "info").count(),
        "open_critical": open_q.filter(SecurityEvent.severity == "critical").count(),
        "blocked": bl.filter(BlockedHost.active.is_(True)).count(),
        "tethering_24h": by_kind.get("tethering", 0),
        "auth_attacks_24h": sum(by_kind.get(k, 0) for k in attacks),
        "anomalies_24h": sum(by_kind.get(k, 0) for k in ("mac_clone", "limit_bypass", "connection_flood",
                                                          "port_scan", "voucher_sharing")),
        "by_kind_24h": dict(by_kind),
        "kinds": {k: {"severity": s, "label": lbl} for k, (s, lbl) in KINDS.items()},
    }
