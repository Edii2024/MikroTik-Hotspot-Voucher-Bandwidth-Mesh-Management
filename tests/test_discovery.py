"""Discovery of MikroTik devices that are not added yet (MNDP parser + API on mock routers)."""
import os
import struct
import tempfile

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)  # test_api.py may already have configured the shared test DB

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services.discovery import MOCK_LOCAL, is_mikrotik_mac, parse_mndp  # noqa: E402
from app.services.mikrotik import MockRouterAPI  # noqa: E402

GW = "10.30.0.1"


def tlv(t: int, v: bytes) -> bytes:
    return struct.pack(">HH", t, len(v)) + v


def test_parse_mndp_packet():
    pkt = (b"\x00\x00\x00\x01" + tlv(1, bytes.fromhex("488F5A010203")) + tlv(5, b"GW-Beach") + tlv(7, b"7.16.1 (stable)")
           + tlv(8, b"MikroTik") + tlv(10, struct.pack("<I", 90061)) + tlv(12, b"hAP ax^2") + tlv(16, b"bridge")
           + tlv(17, bytes([192, 168, 88, 1])))
    d = parse_mndp(pkt, "192.168.88.1")
    assert d == {"platform": "MikroTik", "mac": "48:8F:5A:01:02:03", "identity": "GW-Beach", "version": "7.16.1 (stable)",
                 "uptime": "1d1h1m", "board": "hAP ax^2", "interface": "bridge", "ip": "192.168.88.1"}
    assert parse_mndp(b"\x00\x00\x00\x01" + tlv(5, b"no-mac")) is None   # MAC is mandatory
    assert parse_mndp(b"\x00\x00") is None                                 # too short
    truncated = parse_mndp(b"\x00\x00\x00\x01" + tlv(1, bytes(6)) + struct.pack(">HH", 5, 50) + b"short", "10.0.0.9")
    assert truncated["mac"] == "00:00:00:00:00:00" and truncated["ip"] == "10.0.0.9"
    assert is_mikrotik_mac("dc-2c-6e-aa-bb-cc") and not is_mikrotik_mac("00:11:22:33:44:55")


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def site(c):
    s = c.post("/api/v1/sites", json={"name": "Disco Bay", "slug": "disco-bay", "lan_subnet": "10.31.0.0/24"}).json()
    api = MockRouterAPI(GW)
    # the gateway's own LAN port is the first "local" device the server hears -> must show as already added
    api.add("/interface", name="bridge", **{"mac-address": MOCK_LOCAL[0]["mac"]})
    api.add("/ip/neighbor", identity="Node-Pier", address="10.31.0.2", board="wAP ax", version="7.16",
            platform="MikroTik", interface="wlan-mesh", **{"mac-address": "64:D1:54:00:00:02"})
    api.add("/ip/neighbor", identity="core-switch", address="10.31.0.250", platform="Cisco IOS",
            **{"mac-address": "00:1B:2C:3D:4E:5F"})  # not MikroTik -> ignored
    api.add("/ip/arp", address="10.31.0.9", interface="bridge", **{"mac-address": "D4:CA:6D:00:00:09"})
    api.add("/ip/arp", address="10.31.0.50", interface="bridge", **{"mac-address": "AA:BB:CC:00:00:50"})  # a phone
    gw = c.post("/api/v1/routers", json={"site_id": s["id"], "name": "Disco-GW", "host": GW, "username": "api",
                                         "password": "x", "role": "gateway"}).json()
    return {"site": s, "gw": gw}


def test_discovery_merges_sources_and_flags_added(c, site):
    r = c.get("/api/v1/discovery", params={"site_id": site["site"]["id"]}).json()
    by_mac = {d["mac"]: d for d in r["devices"]}
    assert r["local"] == {"enabled": True, "error": ""} and r["routers"] == [{"router": "Disco-GW", "ok": True}]
    lobby = by_mac[MOCK_LOCAL[0]["mac"]]
    assert lobby["added"]["name"] == "Disco-GW" and lobby["sources"] == ["local"]       # matched via interface MAC
    terrace = by_mac[MOCK_LOCAL[1]["mac"]]
    assert terrace["added"] is None and terrace["ip"] == "" and not terrace["likely"]
    pier = by_mac["64:D1:54:00:00:02"]
    assert pier["identity"] == "Node-Pier" and pier["board"] == "wAP ax" and pier["seen_by"] == ["Disco-GW"]
    assert by_mac["D4:CA:6D:00:00:09"]["likely"] is True and by_mac["D4:CA:6D:00:00:09"]["sources"] == ["arp"]
    assert "00:1B:2C:3D:4E:5F" not in by_mac and "AA:BB:CC:00:00:50" not in by_mac
    assert r["new"] == 3
    assert r["devices"][-1]["added"]  # new devices first, added ones last


def test_add_from_discovery_marks_device_added(c, site):
    body = {"site_id": site["site"]["id"], "name": "Node-Pier", "host": "10.31.0.2", "username": "api", "password": "x",
            "role": "node", "hotspot_enabled": False, "mac_address": "64-d1-54-00-00-02"}
    r = c.post("/api/v1/routers", json=body)
    assert r.status_code == 201 and r.json()["mac_address"] == "64:D1:54:00:00:02"
    devs = {d["mac"]: d for d in c.get("/api/v1/discovery", params={"local": False}).json()["devices"]}
    assert devs["64:D1:54:00:00:02"]["added"]["name"] == "Node-Pier"
    bad = dict(body, name="x", mac_address="not-a-mac")
    assert c.post("/api/v1/routers", json=bad).status_code == 422


def test_discovery_requires_admin(c, site):
    c.post("/api/v1/users", json={"username": "discop", "password": "OpPass!12345", "role": "operator"})
    with TestClient(app) as op:
        tok = op.post("/api/v1/auth/login", json={"username": "discop", "password": "OpPass!12345"}).json()["access_token"]
        assert op.get("/api/v1/discovery", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
