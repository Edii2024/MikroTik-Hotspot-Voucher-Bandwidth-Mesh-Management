"""Captive Portal identification (RFC 8910) and Captive Portal API (RFC 8908).

Modern phones (Android 11+, iOS 14+) no longer need to be tricked by HTTP interception:
DHCP option 114 tells them the URL of a small JSON API, and that API says whether the
device is still captive and, once online, how much time / data is left.

What gets pushed to every hotspot router of a site (all tagged comment="mv-capport"):
  /ip dhcp-server option   name=mv-capport code=114 value='https://<server>/capport/<slug>'
                           (+ added to the dhcp-option list of the site's DHCP network)
  /ip hotspot walled-garden            dst-host=<server host>   (API reachable before login)
  and, when "capport_server_address" is set (the server's VPN address):
  /ip hotspot walled-garden ip         dst-address=<server>
  /ip dns static                       <server host> -> <server address>
  /ip firewall nat (srcnat, first)     src=<LAN> dst=<server> action=accept
      -> the server sees each phone's own LAN address instead of the router's NAT address,
         which is how the API knows which device is asking. The server must route the LAN
         subnets back through the VPN (e.g. WireGuard AllowedIPs).
"""
from __future__ import annotations

import ipaddress
import logging
import time
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.models import Site, Voucher, utcnow
from app.services.mikrotik import BaseRouterAPI, RouterError, open_router
from app.services.settings_service import get_setting
from app.services.sync import HOTSPOT_ACTIVE, hotspot_routers

log = logging.getLogger("meshvoucher.capport")

TAG = "mv-capport"
DHCP_OPTION = "/ip/dhcp-server/option"
DHCP_NETWORK = "/ip/dhcp-server/network"
WALLED_HOST = "/ip/hotspot/walled-garden"
WALLED_IP = "/ip/hotspot/walled-garden/ip"
DNS_STATIC = "/ip/dns/static"
NAT = "/ip/firewall/nat"
HOTSPOT_HOST = "/ip/hotspot/host"
CACHE_S = 10

_cache: dict[int, tuple[float, list[dict], list[dict]]] = {}  # site id -> (time, hosts, active)


def _truthy(v) -> bool:
    return v is True or str(v).lower() in ("true", "yes")


def base_url(db: Session) -> str:
    return (get_setting(db, "portal_public_base_url") or "").rstrip("/")


def api_url(db: Session, site: Site) -> str:
    base = base_url(db)
    return f"{base}/capport/{site.slug}" if base else ""


def user_portal_url(db: Session, site: Site) -> str:
    base = base_url(db)
    return site.hotspot_login_url or (f"{base}/portal/{site.slug}" if base else "")


def problems(db: Session, site: Site) -> list[str]:
    """Why announcing the API would not work (empty = fine)."""
    out = []
    url = api_url(db, site)
    if not url:
        out.append("Set System Settings > Portal > Public URL (https://...) first.")
    elif urlparse(url).scheme != "https":
        out.append("The Public URL must be https:// - RFC 8908 only allows the API over HTTPS.")
    addr = get_setting(db, "capport_server_address")
    if addr:
        try:
            ipaddress.ip_address(addr)
        except ValueError:
            out.append(f"'Server IP as seen from the routers' is not an IP address: {addr}")
    return out


def warnings(db: Session, site: Site) -> list[str]:
    out = []
    if not get_setting(db, "capport_server_address"):
        out.append("Without the server's VPN address the API can't tell phones apart behind NAT; "
                   "they will be told to sign in even after login.")
    portal = user_portal_url(db, site)
    if portal and urlparse(portal).scheme != "https":
        out.append("The login page is not https: iOS and Android may ignore an http user-portal-url. "
                   "Give the hotspot an SSL certificate and use https for 'Router login URL'.")
    return out


# ------------------------------------------------------------------ router configuration
def _set_network_option(api: BaseRouterAPI, lan: str, add: bool) -> bool:
    net = api.find_one(DHCP_NETWORK, address=lan)
    if not net:
        return False
    opts = [o for o in str(net.get("dhcp-option", "")).split(",") if o and o != TAG]
    if add:
        opts.append(TAG)
    api.update(DHCP_NETWORK, net[".id"], **{"dhcp-option": ",".join(opts)})
    return True


def apply(api: BaseRouterAPI, site: Site, url: str, server_addr: str) -> None:
    host = urlparse(url).hostname or ""
    api.upsert(DHCP_OPTION, {"name": TAG}, {"code": "114", "value": f"'{url}'"})
    if not _set_network_option(api, site.lan_subnet, True):
        raise RouterError(f"no DHCP network with address {site.lan_subnet} on this router")
    api.upsert(WALLED_HOST, {"comment": TAG}, {"dst-host": host, "action": "allow"})
    if server_addr:
        api.upsert(WALLED_IP, {"comment": TAG}, {"dst-address": server_addr, "action": "accept"})
        if host and host != server_addr:
            api.upsert(DNS_STATIC, {"comment": TAG}, {"name": host, "address": server_addr})
        data = {"chain": "srcnat", "src-address": site.lan_subnet, "dst-address": server_addr, "action": "accept"}
        row = api.find_one(NAT, comment=TAG)
        if row:
            api.update(NAT, row[".id"], **data)
        else:
            first = next((r for r in api.list(NAT) if not _truthy(r.get("dynamic"))), None)
            extra = {"place-before": first[".id"]} if first else {}
            api.add(NAT, comment=TAG, **data, **extra)
    else:
        for path in (WALLED_IP, DNS_STATIC, NAT):
            api.remove_where(path, comment=TAG)


def remove(api: BaseRouterAPI, site: Site) -> None:
    _set_network_option(api, site.lan_subnet, False)
    api.remove_where(DHCP_OPTION, name=TAG)
    for path in (WALLED_HOST, WALLED_IP, DNS_STATIC, NAT):
        api.remove_where(path, comment=TAG)


def push_site(db: Session, site: Site) -> dict:
    """Announce (or withdraw) the Captive Portal API on every hotspot router of the site."""
    errors = problems(db, site) if site.capport_enabled else []
    if errors:
        return {"ok": False, "errors": errors, "warnings": [], "results": []}
    url, addr = api_url(db, site), get_setting(db, "capport_server_address")
    results = []
    for r in hotspot_routers(db, site.id):
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                apply(api, site, url, addr) if site.capport_enabled else remove(api, site)
            results.append({"router": r.name, "ok": True})
        except RouterError as e:
            results.append({"router": r.name, "ok": False, "error": str(e)})
    _cache.pop(site.id, None)
    return {"ok": all(x["ok"] for x in results), "enabled": site.capport_enabled, "api_url": url,
            "errors": [], "warnings": warnings(db, site) if site.capport_enabled else [], "results": results}


# ------------------------------------------------------------------ the API itself
def _in_lan(ip: str, site: Site) -> bool:
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(site.lan_subnet, strict=False)
    except ValueError:
        return False


def _tables(db: Session, site: Site) -> tuple[list[dict], list[dict]]:
    hit = _cache.get(site.id)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1], hit[2]
    hosts, active = [], []
    for r in hotspot_routers(db, site.id):
        try:
            with open_router(r, get_setting(db, "router_timeout_s")) as api:
                hosts += api.list(HOTSPOT_HOST)
                active += api.list(HOTSPOT_ACTIVE)
        except RouterError as e:
            log.warning("capport lookup on %s failed: %s", r.name, e)
    _cache[site.id] = (time.time(), hosts, active)
    return hosts, active


def status(db: Session, site: Site, ip: str) -> dict:
    """RFC 8908 'API State' for the device at `ip`."""
    portal = user_portal_url(db, site)
    captive = {"captive": True, **({"user-portal-url": portal} if portal else {})}
    if not _in_lan(ip, site):
        return captive  # can't tell which device this is (see module docstring)
    hosts, active = _tables(db, site)
    at = lambda row: ip in (row.get("address"), row.get("to-address"))  # noqa: E731
    sess = next((a for a in active if at(a)), None)
    host = next((h for h in hosts if at(h)), None)
    if not sess and not (host and (_truthy(host.get("authorized")) or _truthy(host.get("bypassed")))):
        return captive
    out: dict = {"captive": False, "can-extend-session": False}
    if portal:
        out["user-portal-url"] = portal
    v = sess and db.query(Voucher).filter(Voucher.site_id == site.id, Voucher.code == sess.get("user")).first()
    if v:
        p, left = v.plan, []
        if v.expires_at:
            left.append((v.expires_at - utcnow()).total_seconds())
        if p.time_limit_minutes:
            left.append(p.time_limit_minutes * 60 - v.uptime_seconds)
        if left:
            out["seconds-remaining"] = max(0, int(min(left)))
        if p.data_limit_mb:
            used = max(v.bytes_in + v.bytes_out,
                       int(sess.get("bytes-in", 0) or 0) + int(sess.get("bytes-out", 0) or 0))
            out["bytes-remaining"] = max(0, p.data_limit_mb * 1048576 - used)
    return out
