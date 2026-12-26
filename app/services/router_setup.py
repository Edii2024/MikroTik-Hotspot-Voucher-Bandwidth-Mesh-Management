"""Automatic MikroTik setup: the User Guide's steps B-F, done over the RouterOS API.

Main router (setup_main): starts from MikroTik's factory configuration, builds a separate guest network
(bridge-hotspot), the hotspot on it, the firewall rules and an API login for this app. Everything is
matched by name or by a comment starting with "mv-setup:", so running it again repairs instead of duplicating.

Nodes (node_script): a node must be wiped first, and then has no address to connect to. So the app writes a
script that the node runs by itself right after the reset (run-after-reset).

Admin credentials are only used for the connection; they are never stored or logged.
"""
from __future__ import annotations

import ipaddress
import secrets
import socket
import string
from typing import Callable

from app.services.mikrotik import BaseRouterAPI, RouterError

GUEST, PRIVATE, NAME, TAG = "bridge-hotspot", "bridge", "mv-hotspot", "mv-setup:"
API_USER, API_GROUP = "meshvoucher", "mv"
API_POLICY = "read,write,api,test,policy,sensitive"
MGMT_PORT = "ether2"
BACKUP = "suulink-before-setup"
LINK = "link1"
UNLOCK_COMMAND = "/system/device-mode/update hotspot=yes"

PORT, BRIDGE, FILTER = "/interface/bridge/port", "/interface/bridge", "/ip/firewall/filter"
WIFI, ADDRESS, SERVICE = "/interface/wifi", "/ip/address", "/ip/service"


def truthy(v) -> bool:
    return v is True or str(v).lower() in ("true", "yes")


def new_password(n: int = 24) -> str:
    chars = string.ascii_letters + string.digits  # no symbols: safe inside RouterOS strings
    return "".join(secrets.choice(chars) for _ in range(n))


def _safe(api: BaseRouterAPI, path: str) -> list[dict]:
    """Menus that don't exist on this model or version count as empty."""
    try:
        return api.list(path)
    except RouterError:
        return []


def seen_ip(api: BaseRouterAPI, username: str, host: str) -> str:
    """This server's address as the router sees it (differs from ours behind NAT, VPN or a container)."""
    rows = [r for r in _safe(api, "/user/active")
            if r.get("name") == username and str(r.get("via", "")).startswith("api") and r.get("address")]
    if rows:
        return str(rows[-1]["address"])
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:  # sends nothing, only picks the route
        try:
            s.connect((host, 9))
            return s.getsockname()[0]
        except OSError:
            return ""


def _server_port(api: BaseRouterAPI, ip: str) -> str:
    arp = next((a for a in _safe(api, "/ip/arp") if a.get("address") == ip and a.get("mac-address")), None)
    if not arp:
        return ""
    host = next((h for h in _safe(api, "/interface/bridge/host")
                 if h.get("mac-address") == arp["mac-address"]), None)
    return str((host or {}).get("on-interface", ""))


def radios(api: BaseRouterAPI) -> list[dict]:
    return [w for w in _safe(api, WIFI) if not w.get("master-interface") and not truthy(w.get("dynamic"))]


def radio_5ghz(api: BaseRouterAPI) -> str:
    for r in _safe(api, "/interface/wifi/radio"):
        if "5ghz" in str(r.get("bands", "")) and r.get("interface"):
            return str(r["interface"])
    return next((str(w["name"]) for w in radios(api) if w.get("default-name", w.get("name")) == "wifi1"), "")


def guest_ports(api: BaseRouterAPI) -> list[str]:
    """Every ethernet port except the internet (WAN) port and ether2, which stays private."""
    wan = _wan(api)
    return [str(e["name"]) for e in _safe(api, "/interface/ethernet")
            if str(e.get("default-name") or e.get("name")).startswith("ether")
            and e["name"] != MGMT_PORT and e["name"] not in wan]


def _wan(api: BaseRouterAPI) -> set[str]:
    return {str(m.get("interface")) for m in _safe(api, "/interface/list/member") if m.get("list") == "WAN"}


def check(api: BaseRouterAPI, server_ip: str, guest: str) -> dict:
    """Look only. `problems` block the setup, `warnings` don't."""
    problems, warnings = [], []
    res = api.find_one("/system/resource") or {}
    version = str(res.get("version", ""))
    if not version.startswith("7."):
        problems.append(f"RouterOS 7 is required, this router runs {version or 'an unknown version'}. Update it first.")
    mode = next(iter(_safe(api, "/system/device-mode")), {})
    locked = "hotspot" in mode and not truthy(mode["hotspot"])
    if locked:
        problems.append("The hotspot feature is locked (device mode). Unlock it, then check again.")
    if not api.find_one(BRIDGE, name=PRIVATE):
        problems.append(f"No '{PRIVATE}' interface. Start from the factory default configuration.")
    if not any(r.get("chain") == "input" and r.get("action") == "drop" and not truthy(r.get("disabled"))
               and not str(r.get("comment", "")).startswith("mv-") for r in _safe(api, FILTER)):
        problems.append("The factory firewall is missing, so guests could reach the router's admin pages. "
                        "Start from the factory default configuration.")
    wan = _wan(api)
    if not wan:
        problems.append("No internet port found (interface list WAN). Start from the factory default configuration.")
    if MGMT_PORT in wan:
        problems.append(f"{MGMT_PORT} is the internet port, but the setup keeps it for your PC.")
    lan_members = {m.get("interface") for m in _safe(api, "/interface/list/member") if m.get("list") == "LAN"}
    if GUEST in lan_members:
        problems.append(f"'{GUEST}' is in the LAN interface list, which gives guests access to the router. Remove it.")
    if any(h.get("name") != NAME for h in _safe(api, "/ip/hotspot")):
        problems.append("This router already has a hotspot. Add it in Sites & Routers instead; "
                        "the setup won't touch it.")
    net = ipaddress.ip_interface(guest).network
    for a in _safe(api, ADDRESS):
        try:
            other = ipaddress.ip_interface(str(a.get("address"))).network
        except ValueError:
            continue
        if a.get("interface") != GUEST and other.overlaps(net):
            problems.append(f"The guest network {net} overlaps {other} on {a.get('interface')}. Choose another.")
    ports, wifi = guest_ports(api), [str(w["name"]) for w in radios(api)]
    port = _server_port(api, server_ip)
    if port in ports or port in wifi:
        problems.append(f"This server is connected through {port}, which becomes a guest port. "
                        f"Move its cable to {MGMT_PORT}, then check again.")
    if not server_ip:
        problems.append("Could not work out this server's address as the router sees it.")
    if not wifi:
        warnings.append("No supported Wi-Fi found on this router. Only the cable ports are set up for guests.")
    return {"model": str(res.get("board-name", "")), "version": version, "server_ip": server_ip,
            "server_port": port, "guest_ports": ports, "wifi": wifi, "guest_subnet": str(net),
            "wan": sorted(wan), "hotspot_locked": locked, "unlock_command": UNLOCK_COMMAND,
            "already_done": bool(next((h for h in _safe(api, "/ip/hotspot") if h.get("name") == NAME), None)),
            "problems": problems, "warnings": warnings}


def unlock(api: BaseRouterAPI) -> None:
    """Ask for the hotspot feature only: `mode=...` would reset other features such as containers.
    The router keeps the command open until someone power-cycles it, so a timeout is the normal answer."""
    try:
        api.command("/system/device-mode/update", hotspot="yes")
    except RouterError as e:
        if "timed out" not in str(e).lower():
            raise


# ------------------------------------------------------------------ main router
def _pool(guest: str) -> str:
    iface = ipaddress.ip_interface(guest)
    first, last, me = iface.network[1], iface.network[-2], iface.ip
    out = []
    if me > first:
        out.append(f"{first}-{me - 1}")
    if me < last:
        out.append(f"{me + 1}-{last}")
    return ",".join(out)


def _rule(api: BaseRouterAPI, path: str, tag: str, data: dict, before: str = "") -> None:
    row = api.find_one(path, comment=TAG + tag)
    if row:
        api.update(path, row[".id"], **data)
        return
    anchor = api.find_one(path, comment=TAG + before) if before else None
    api.add(path, comment=TAG + tag, **data, **({"place-before": anchor[".id"]} if anchor else {}))


def _put_port(api: BaseRouterAPI, interface: str) -> None:
    data = {"bridge": GUEST, "horizon": "1"}
    row = api.find_one(PORT, interface=interface)
    if row:
        api.update(PORT, row[".id"], **data)
    else:
        api.add(PORT, interface=interface, **data)


def _open_ap(ssid: str, country: str) -> dict:
    data = {"configuration.mode": "ap", "configuration.ssid": ssid, "security.authentication-types": "",
            "security.ft": "no", "security.ft-over-ds": "no", "datapath.client-isolation": "yes"}
    if country:
        data["configuration.country"] = country
    return data


def allow_api(api: BaseRouterAPI, server_ip: str) -> None:
    svc = next((s for s in api.list(SERVICE) if s.get("name") == "api" and not truthy(s.get("dynamic"))), None)
    if not svc:
        raise RouterError("the api service was not found")
    allowed = [a for a in str(svc.get("address") or "").split(",") if a]
    if f"{server_ip}/32" not in allowed:
        allowed.append(f"{server_ip}/32")
    api.update(SERVICE, svc[".id"], address=",".join(allowed), disabled="no")


def setup_main(api: BaseRouterAPI, *, server_ip: str, guest: str, ssid: str, country: str, channel: int,
               dns_name: str, api_password: str, portal_port: int = 0) -> list[dict]:
    """Returns one entry per step and stops at the first failure. Guest Wi-Fi is switched off first and only
    switched on at the very end, so an unfinished setup never leaves an open network on the private bridge."""
    ports, wifi, five = guest_ports(api), radios(api), radio_5ghz(api)
    iface = ipaddress.ip_interface(guest)
    net, me = str(iface.network), str(iface.ip)

    def backup():
        api.command("/system/backup/save", name=BACKUP, **{"dont-encrypt": "yes"})

    def prepare_wifi():
        for w in wifi:
            data = {**_open_ap(ssid, country), "disabled": "yes"}
            if channel and w["name"] == five:
                data["channel.frequency"] = str(channel)
            api.update(WIFI, w[".id"], **data)

    def bridge():
        if not api.find_one(BRIDGE, name=GUEST):
            api.add(BRIDGE, name=GUEST)
        for p in ports + [str(w["name"]) for w in wifi]:
            _put_port(api, p)

    def firewall():
        _rule(api, FILTER, "guests-private", {"chain": "forward", "in-interface": GUEST, "out-interface": PRIVATE,
                                               "action": "drop"})
        if ipaddress.ip_address(server_ip).is_private:  # e.g. this app in a container on the router
            _rule(api, FILTER, "guests-server", {"chain": "forward", "in-interface": GUEST,
                                                  "dst-address": server_ip, "action": "drop"})
        garden = "/ip/hotspot/walled-garden/ip"
        if portal_port:
            to = {"dst-address": server_ip, "protocol": "tcp", "dst-port": str(portal_port), "action": "accept"}
            _rule(api, FILTER, "guests-portal", {"chain": "forward", "in-interface": GUEST, **to},
                  before="guests-private")
            _rule(api, garden, "guests-portal", to)
        else:
            api.remove_where(FILTER, comment=TAG + "guests-portal")
            for row in _safe(api, garden):
                if row.get("comment") == TAG + "guests-portal":
                    api.remove(garden, row[".id"])
        for r in api.list(FILTER, action="fasttrack-connection"):
            if not truthy(r.get("dynamic")):
                api.update(FILTER, r[".id"], disabled="yes")

    def network():
        api.upsert(ADDRESS, {"interface": GUEST}, {"address": guest})
        api.upsert("/ip/pool", {"name": NAME}, {"ranges": _pool(guest)})
        api.upsert("/ip/dhcp-server/network", {"comment": TAG + "guests"},
                   {"address": net, "gateway": me, "dns-server": me})
        api.upsert("/ip/dhcp-server", {"name": NAME},
                   {"interface": GUEST, "address-pool": NAME, "lease-time": "1h", "disabled": "no"})
        _rule(api, "/ip/firewall/nat", "guests-internet", {"chain": "srcnat", "src-address": net,
                                                            "action": "masquerade"})
        api.command("/ip/dns/set", **{"allow-remote-requests": "yes"})

    def hotspot():
        api.upsert("/ip/hotspot/profile", {"name": NAME},
                   {"hotspot-address": me, "dns-name": dns_name, "login-by": "cookie,http-chap,mac-cookie",
                    "use-radius": "no"})
        api.upsert("/ip/hotspot", {"name": NAME},
                   {"interface": GUEST, "address-pool": NAME, "profile": NAME, "disabled": "no"})

    def login():
        api.upsert("/user/group", {"name": API_GROUP}, {"policy": API_POLICY})
        api.upsert("/user", {"name": API_USER},
                   {"group": API_GROUP, "password": api_password, "address": f"{server_ip}/32"})
        allow_api(api, server_ip)

    def start_wifi():
        for w in wifi:
            api.update(WIFI, w[".id"], disabled="no")

    steps: list[tuple[str, Callable]] = [
        (f"Back up the router ({BACKUP}.backup)", backup),
        ("Prepare the guest Wi-Fi (still switched off)", prepare_wifi),
        (f"Move {', '.join(ports + [str(w['name']) for w in wifi]) or 'no ports'} to the guest network", bridge),
        ("Protect the private network and turn FastTrack off", firewall),
        (f"Create the guest network {net}", network),
        ("Turn on the hotspot login page", hotspot),
        ("Create this app's login on the router", login),
        ("Switch on the guest Wi-Fi", start_wifi),
    ]
    if not wifi:
        steps = [s for s in steps if s[1] not in (prepare_wifi, start_wifi)]
    out = []
    for label, fn in steps:
        try:
            fn()
            out.append({"step": label, "ok": True})
        except RouterError as e:
            out.append({"step": label, "ok": False, "error": str(e)})
            break
    return out


# ------------------------------------------------------------------ nodes
def gateway_info(api: BaseRouterAPI, username: str, host: str) -> dict:
    """What a node has to copy from the main router."""
    guest = api.find_one(ADDRESS, interface=GUEST)
    if not guest:
        raise RouterError(f"no '{GUEST}' network on the main router. Set up the main router first")
    five = radio_5ghz(api)
    ap = next((w for w in radios(api) if w["name"] == five), None) or next(iter(radios(api)), {})
    private = api.find_one(ADDRESS, interface=PRIVATE)
    return {"gateway_ip": str(ipaddress.ip_interface(str(guest["address"])).ip),
            "ssid": str(ap.get("configuration.ssid", "")), "country": str(ap.get("configuration.country", "")),
            "radio": five, "server_ip": seen_ip(api, username, host),
            "private_net": str(ipaddress.ip_interface(str(private["address"])).network) if private else ""}


def ensure_link(api: BaseRouterAPI, info: dict) -> tuple[str, str]:
    """Hidden 5 GHz network that wireless nodes connect to. Its passphrase is kept on the router only."""
    if not info["radio"]:
        raise RouterError("the main router has no 5 GHz Wi-Fi for a wireless link. Use a cable node")
    row = api.find_one(WIFI, name=LINK)
    ssid = (info["ssid"][:27] + "-Link")
    if row and row.get("security.passphrase"):
        ssid, passphrase = str(row.get("configuration.ssid") or ssid), str(row["security.passphrase"])
    else:
        passphrase = new_password()
    data = {"master-interface": info["radio"], "configuration.mode": "ap", "configuration.ssid": ssid,
            "configuration.hide-ssid": "yes", "security.authentication-types": "wpa2-psk,wpa3-psk",
            "security.passphrase": passphrase, "disabled": "no"}
    api.upsert(WIFI, {"name": LINK}, data)
    _put_port(api, LINK)
    return ssid, passphrase


def q(value: str) -> str:
    """Quote text for a RouterOS script."""
    if any(ord(c) < 32 for c in value):
        raise ValueError("control characters are not allowed")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'


def node_script(*, name: str, admin_password: str, api_password: str, info: dict, channel: int = 0,
                link: tuple[str, str] | None = None) -> str:
    """`link` = (ssid, passphrase) makes a wireless node; without it the node uses a cable."""
    country = f" configuration.country={q(info['country'])}" if info["country"] else ""
    ap = (f"configuration.mode=ap configuration.ssid={q(info['ssid'])}{country} "
          'security.authentication-types="" datapath.client-isolation=yes')
    allowed = ",".join(dict.fromkeys(f"{ip}/32" for ip in (info["server_ip"], info["gateway_ip"]) if ip))
    lines = [
        f"# SuuLink node {name} ({'wireless' if link else 'cable'}). Contains passwords: delete this file after use.",
        "# Wait until the ports and both radios exist (at most 60 seconds).",
        "{ :local i 0; :while (($i < 60) && ([:len [/interface/wifi/find]] < 2)) do={ :set i ($i + 1); :delay 1s } }",
        ":delay 3s",
        f"/user/set [find name=admin] password={q(admin_password)}",
        f"/system/identity/set name={q(name)}",
        "/interface/bridge/add name=bridge1",
        ":foreach e in=[/interface/ethernet/find] do={ /interface/bridge/port/add bridge=bridge1 interface=$e }",
    ]
    if link:
        lines += [
            f"/interface/wifi/set [find default-name=wifi1] configuration.mode=station-bridge "
            f"configuration.ssid={q(link[0])}{country} security.authentication-types=wpa2-psk,wpa3-psk "
            f"security.passphrase={q(link[1])} disabled=no",
            f"/interface/wifi/add name=wifi3 master-interface=[/interface/wifi/find default-name=wifi1] {ap} disabled=no",
        ]
    else:
        freq = f" channel.frequency={channel}" if channel else ""
        lines.append(f"/interface/wifi/set [find default-name=wifi1] {ap}{freq} disabled=no")
    lines += [
        f"/interface/wifi/set [find default-name=wifi2] {ap} disabled=no",
        ":foreach w in=[/interface/wifi/find] do={ /interface/bridge/port/add bridge=bridge1 interface=$w }",
        "/ip/dhcp-client/add interface=bridge1 disabled=no",
        f"/user/group/add name={API_GROUP} policy={API_POLICY}",
        f"/user/add name={API_USER} group={API_GROUP} password={q(api_password)}",
        ':foreach s in={"telnet";"ftp";"www";"ssh";"api-ssl"} do={ '
        ":do { /ip/service/set [find name=$s] disabled=yes } on-error={} }",
        f"/ip/service/set api address={allowed} disabled=no",
    ]
    if info["private_net"]:
        lines.append(f"/ip/service/set winbox address={info['private_net']}")
    lines.append(':log info "SuuLink node setup finished"')
    return "\n".join(lines) + "\n"


def find_node(api: BaseRouterAPI, name: str) -> tuple[str, str]:
    """(ip, mac) of a node by the name it sends to the DHCP server. Its address is made permanent."""
    rows = [r for r in api.list("/ip/dhcp-server/lease") if r.get("host-name") == name and r.get("mac-address")
            and (r.get("active-address") or r.get("address"))]
    if not rows:
        raise RouterError(f"'{name}' has not asked the main router for an address yet. "
                          "Check its cable or signal, wait a minute and try again")
    if len({r["mac-address"] for r in rows}) > 1:
        raise RouterError(f"more than one device calls itself '{name}'. Give the node a unique name")
    row = rows[0]
    if truthy(row.get("dynamic")):
        api.command("/ip/dhcp-server/lease/make-static", **{".id": row[".id"]})
    return str(row.get("active-address") or row["address"]), str(row["mac-address"]).upper()
