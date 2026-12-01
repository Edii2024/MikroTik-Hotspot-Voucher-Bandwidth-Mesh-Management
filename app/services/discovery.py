"""Find MikroTik devices that are not added yet (like Winbox's "Neighbors" tab).

Three sources, merged by MAC address:
  local    MNDP (MikroTik Neighbor Discovery, UDP 5678) on this server's own LAN. Every
           RouterOS device answers / broadcasts identity, MAC, IP, board, version and the
           interface it was heard on - works before any router is added.
  neighbor /ip/neighbor of routers that are already added (MNDP/CDP/LLDP), so devices on
           their LANs and across the mesh are found even if this server is far away.
  arp      ARP + DHCP lease tables of added routers, keeping MACs whose vendor prefix
           belongs to MikroTik (marked "likely": the device may not be a router).
A device is "added" when its MAC (or one of an added router's interface MACs) or its IP
matches a router in the database.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
import struct
import time

from sqlalchemy.orm import Session

from app.config import get_config
from app.models import Router
from app.services.mikrotik import RouterError, open_router
from app.services.settings_service import get_setting

log = logging.getLogger("meshvoucher.discovery")

MNDP_PORT = 5678
# IEEE OUIs registered to MikroTik / Routerboard (devices can also use other MACs, e.g. on bridges)
MIKROTIK_OUIS = {
    "00:0C:42", "04:F4:1C", "08:55:31", "18:FD:74", "2C:C8:1B", "48:8F:5A", "48:A9:8A", "4C:5E:0C",
    "64:D1:54", "6C:3B:6B", "74:4D:28", "78:9A:18", "B8:69:F4", "C4:AD:34", "CC:2D:E0", "D4:01:C3",
    "D4:CA:6D", "DC:2C:6E", "E4:8D:8C", "F4:1E:57",
}

# Demo/test mode (MV_ROUTER_DRIVER=mock): what a LAN scan "hears", so the feature can be tried without hardware.
MOCK_LOCAL = [
    {"mac": "48:8F:5A:A1:B2:C3", "identity": "hAP-ax2-Lobby", "ip": "192.168.88.1", "board": "hAP ax^2",
     "version": "7.16.1 (stable)", "platform": "MikroTik", "interface": "ether1", "uptime": "2d3h4m"},
    {"mac": "DC:2C:6E:10:20:30", "identity": "cAP-ax-Terrace", "ip": "", "board": "cAP ax",
     "version": "7.15.3 (stable)", "platform": "MikroTik", "interface": "ether1", "uptime": "6h12m"},
]


def norm_mac(mac: str) -> str:
    m = (mac or "").strip().upper().replace("-", ":")
    return m if len(m) == 17 else ""


def is_mikrotik_mac(mac: str) -> bool:
    return norm_mac(mac)[:8] in MIKROTIK_OUIS


def _fmt_uptime(seconds: int) -> str:
    d, rem = divmod(int(seconds), 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    return (f"{d}d" if d else "") + (f"{h}h" if h or d else "") + f"{m}m"


def parse_mndp(data: bytes, src_ip: str = "") -> dict | None:
    """MNDP packet: 4-byte header, then TLVs (type u16 BE, length u16 BE, value)."""
    if len(data) < 8:
        return None
    out: dict = {"platform": "MikroTik"}
    i = 4
    while i + 4 <= len(data):
        t, ln = struct.unpack(">HH", data[i:i + 4])
        v = data[i + 4:i + 4 + ln]
        i += 4 + ln
        if len(v) < ln:
            break
        text = v.decode("utf-8", "replace").strip("\x00")
        if t == 1 and ln == 6:
            out["mac"] = ":".join(f"{b:02X}" for b in v)
        elif t == 5:
            out["identity"] = text
        elif t == 7:
            out["version"] = text
        elif t == 8:
            out["platform"] = text or "MikroTik"
        elif t == 10 and ln == 4:
            out["uptime"] = _fmt_uptime(struct.unpack("<I", v)[0])
        elif t == 11:
            out["software_id"] = text
        elif t == 12:
            out["board"] = text
        elif t == 16:
            out["interface"] = text
        elif t == 17 and ln == 4:
            out["ip"] = str(ipaddress.IPv4Address(v))
    if not out.get("mac"):
        return None
    out.setdefault("ip", src_ip if src_ip and src_ip != "0.0.0.0" else "")
    return out


def mndp_scan(timeout: float = 3.0) -> tuple[list[dict], str]:
    """Broadcast an MNDP request and collect answers. Returns (devices, error)."""
    if get_config().ROUTER_DRIVER == "mock":
        return [dict(d) for d in MOCK_LOCAL], ""
    found: dict[str, dict] = {}
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s.bind(("", MNDP_PORT))  # replies and periodic announcements go to port 5678
        except OSError:
            s.bind(("", 0))          # port busy (e.g. Winbox open): we still get direct replies
        s.settimeout(0.3)
        for _ in range(2):           # two requests in case one is lost
            try:
                s.sendto(b"\x00\x00\x00\x00", ("255.255.255.255", MNDP_PORT))
            except OSError as e:
                return [], f"cannot broadcast on this network ({e})"
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                data, (ip, _) = s.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            d = parse_mndp(data, ip)
            if d:
                found[d["mac"]] = {**found.get(d["mac"], {}), **d}
    except OSError as e:
        return [], str(e)
    finally:
        s.close()
    return list(found.values()), ""


def scan_via_routers(db: Session, routers: list[Router]) -> tuple[list[dict], dict[str, int], list[dict]]:
    """Neighbours + MikroTik-looking ARP/DHCP entries seen by added routers.
    Returns (devices, {interface MAC of an added router: router id}, per-router status)."""
    devices, own_macs, status = [], {}, []
    timeout = get_setting(db, "router_timeout_s")
    for r in routers:
        try:
            with open_router(r, timeout) as api:
                for i in _safe(api, "/interface"):
                    if norm_mac(i.get("mac-address", "")):
                        own_macs[norm_mac(i["mac-address"])] = r.id
                for n in _safe(api, "/ip/neighbor"):
                    mac = norm_mac(n.get("mac-address", ""))
                    platform = str(n.get("platform", ""))
                    if not mac or not ("mikrotik" in platform.lower() or n.get("board") or is_mikrotik_mac(mac)):
                        continue  # skip non-MikroTik CDP/LLDP neighbours (switches, phones...)
                    devices.append({"mac": mac, "identity": str(n.get("identity", "")), "ip": str(n.get("address", "")),
                                    "board": str(n.get("board", "")), "version": str(n.get("version", "")),
                                    "platform": platform or "MikroTik", "interface": str(n.get("interface", "")),
                                    "uptime": str(n.get("uptime", "")), "source": "neighbor", "seen_by": r.name})
                for path in ("/ip/arp", "/ip/dhcp-server/lease"):
                    for a in _safe(api, path):
                        mac = norm_mac(a.get("mac-address", ""))
                        if mac and is_mikrotik_mac(mac):
                            devices.append({"mac": mac, "ip": str(a.get("address", "")), "identity": str(a.get("host-name", "")),
                                            "interface": str(a.get("interface", a.get("server", ""))), "platform": "MikroTik?",
                                            "source": "arp", "seen_by": r.name})
            status.append({"router": r.name, "ok": True})
        except RouterError as e:
            status.append({"router": r.name, "ok": False, "error": str(e)})
    return devices, own_macs, status


def _safe(api, path: str) -> list[dict]:
    try:
        return api.list(path)
    except RouterError:
        return []


def discover(db: Session, site_id: int | None = None, local: bool = True, via_routers: bool = True) -> dict:
    started = time.monotonic()
    q = db.query(Router).filter(Router.is_active.is_(True))
    all_routers = q.all()
    scan_routers = [r for r in all_routers if not site_id or r.site_id == site_id]
    merged: dict[str, dict] = {}
    rank = {"local": 0, "neighbor": 1, "arp": 2}

    def add(d: dict, source: str, seen_by: str) -> None:
        mac = norm_mac(d.get("mac", ""))
        if not mac:
            return
        cur = merged.setdefault(mac, {"mac": mac, "identity": "", "ip": "", "board": "", "version": "", "platform": "",
                                      "interface": "", "uptime": "", "sources": [], "seen_by": [], "likely": True})
        for k in ("identity", "ip", "board", "version", "platform", "interface", "uptime"):
            if d.get(k) and (not cur[k] or rank[source] < cur.get("_rank", 9)):
                cur[k] = d[k]
        cur["_rank"] = min(cur.get("_rank", 9), rank[source])
        if source not in cur["sources"]:
            cur["sources"].append(source)
        if seen_by not in cur["seen_by"]:
            cur["seen_by"].append(seen_by)
        if source != "arp":
            cur["likely"] = False  # confirmed by MNDP/neighbour data, not just the vendor prefix

    local_error, router_status, own_macs = "", [], {}
    if local:
        devs, local_error = mndp_scan()
        for d in devs:
            add(d, "local", "this server")
    if via_routers and scan_routers:
        devs, own_macs, router_status = scan_via_routers(db, scan_routers)
        for d in devs:
            add(d, d["source"], d["seen_by"])

    by_mac = {norm_mac(r.mac_address or ""): r for r in all_routers if norm_mac(r.mac_address or "")}
    by_host = {r.host: r for r in all_routers}
    routers_by_id = {r.id: r for r in all_routers}
    out = []
    for d in merged.values():
        d.pop("_rank", None)
        r = by_mac.get(d["mac"]) or routers_by_id.get(own_macs.get(d["mac"], -1)) or (by_host.get(d["ip"]) if d["ip"] else None)
        d["added"] = {"id": r.id, "name": r.name, "site_id": r.site_id} if r else None
        d["vendor"] = "MikroTik" if is_mikrotik_mac(d["mac"]) else ""
        out.append(d)
    out.sort(key=lambda d: (d["added"] is not None, d["likely"], d["identity"].lower() or "~", d["mac"]))
    return {"devices": out, "local": {"enabled": local, "error": local_error},
            "routers": router_status, "seconds": round(time.monotonic() - started, 1),
            "new": sum(1 for d in out if not d["added"])}
