"""Fair-share bandwidth, anti-tethering, abnormality and attack detection (mock routers)."""
import os
import tempfile

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)  # test_api.py may already have configured the shared test DB

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Voucher  # noqa: E402
from app.services.mikrotik import MockRouterAPI  # noqa: E402

GW = "10.9.9.1"
ACTIVE, ADDR, BINDING, QUEUE = "/ip/hotspot/active", "/ip/firewall/address-list", "/ip/hotspot/ip-binding", "/queue/simple"


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def env(c):
    site = c.post("/api/v1/sites", json={"name": "Secure Cafe", "slug": "secure", "lan_subnet": "10.9.0.0/24"}).json()
    gw = c.post("/api/v1/routers", json={"site_id": site["id"], "name": "SEC-GW", "host": GW, "username": "api",
                                         "password": "x", "role": "gateway"}).json()
    plan = c.post("/api/v1/plans", json={"name": "Sec 1h", "profile_name": "sec1h", "price": 5,
                                         "download_kbps": 2048, "upload_kbps": 1024}).json()
    vs = c.post("/api/v1/vouchers/generate", json={"site_id": site["id"], "plan_id": plan["id"], "quantity": 6}).json()
    return {"site": site, "gw": gw, "plan": plan, "codes": [v["code"] for v in vs["vouchers"]]}


def events(c, kind):
    return c.get("/api/v1/security/events", params={"kind": kind, "status": ""}).json()


def test_smart_fair_share_nests_plans_and_devices(c, env):
    sid, api = env["site"]["id"], MockRouterAPI(GW)
    api.add("/ip/dhcp-server/lease", **{"mac-address": "22:22:22:22:22:22", "address": "10.9.0.200"})
    assert c.post(f"/api/v1/sites/{sid}/pcq", json={"total_download_kbps": 20480, "total_upload_kbps": 10240}).status_code == 200
    assert api.find_one(QUEUE, name="mv-site-other")["parent"] == "mv-site-total"
    assert api.find_one("/ip/hotspot/user/profile", name="sec1h")["parent-queue"] == "mv-site-total"
    assert next(s for s in c.get("/api/v1/sites").json() if s["id"] == sid)["fair_share"] is True
    # device queues share the same parent and sit above the catch-all queue
    d = c.post("/api/v1/devices", json={"site_id": sid, "mac_address": "22:22:22:22:22:22", "action": "limit",
                                        "download_kbps": 1024, "upload_kbps": 512}).json()
    assert d["synced"], d
    names = [q["name"] for q in api.list(QUEUE)]
    assert api.find_one(QUEUE, name="mv-dev-222222222222")["parent"] == "mv-site-total"
    assert names.index("mv-dev-222222222222") < names.index("mv-site-other")
    # turning it off detaches everything
    assert c.delete(f"/api/v1/sites/{sid}/pcq").status_code == 200
    assert api.find_one("/ip/hotspot/user/profile", name="sec1h")["parent-queue"] == "none"
    assert api.find_one(QUEUE, name="mv-site-total") is None
    assert api.find_one(QUEUE, name="mv-dev-222222222222")["parent"] == "none"


def test_protection_rules_pushed(c, env):
    sid, api = env["site"]["id"], MockRouterAPI(GW)
    assert c.post(f"/api/v1/sites/{sid}/protection", json={"anti_tether": True}).json()["results"][0]["ok"]
    ttl = api.find_one("/ip/firewall/mangle", comment="mv-sec:tether-ttl")
    assert ttl["new-ttl"] == "set:1" and ttl["dst-address"] == "10.9.0.0/24" and ttl["chain"] == "postrouting"
    assert api.find_one("/ip/firewall/mangle", comment="mv-sec:tether-detect-63")["ttl"] == "equal:63"
    assert api.list("/ip/firewall/filter")[0]["src-address-list"] == "mv-blacklist"
    assert api.find_one("/system/logging", topics="hotspot")
    c.post(f"/api/v1/sites/{sid}/protection", json={"anti_tether": False})
    assert api.find_one("/ip/firewall/mangle", comment="mv-sec:tether-ttl") is None
    assert api.find_one("/ip/firewall/mangle", comment="mv-sec:tether-detect-63")  # detection stays on


def test_tethering_detected_and_kicked(c, env):
    code, api = env["codes"][0], MockRouterAPI(GW)
    api.simulate_login(code, "AA:00:00:00:00:50", "10.9.0.50")
    api.add(ADDR, list="mv-tether", address="10.9.0.50")
    c.post("/api/v1/enforce")
    ev = events(c, "tethering")
    assert ev and ev[0]["user"] == code and ev[0]["action"] == "session disconnected"
    assert api.find_one(ACTIVE, user=code) is None
    assert api.find_one(ADDR, list="mv-tether") is None  # consumed


def test_voucher_guessing_blocks_device(c, env):
    api = MockRouterAPI(GW)
    api.add("/ip/hotspot/host", address="10.9.0.77", **{"mac-address": "DE:AD:BE:EF:00:77"})
    for i in range(8):
        api.add("/log", topics="hotspot,info,debug", message=f"GUESS{i} (10.9.0.77): login failed: invalid username or password")
    c.post("/api/v1/enforce")
    assert len(events(c, "hotspot_bruteforce")) == 1
    assert events(c, "hotspot_login_failed")[0]["count"] == 8  # deduplicated
    block = next(b for b in c.get("/api/v1/security/blocks").json() if b["mac"] == "DE:AD:BE:EF:00:77")
    binding = api.find_one(BINDING, comment=f"mv-sec:block:{block['id']}")
    assert binding["type"] == "blocked" and binding["mac-address"] == "DE:AD:BE:EF:00:77"
    c.post("/api/v1/enforce")  # the same log lines are not analysed twice
    assert events(c, "hotspot_login_failed")[0]["count"] == 8
    assert c.delete(f"/api/v1/security/blocks/{block['id']}").json()["ok"]
    assert api.find_one(BINDING, comment=f"mv-sec:block:{block['id']}") is None


def test_router_login_attack_blacklisted(c, env):
    api = MockRouterAPI(GW)
    for _ in range(5):
        api.add("/log", topics="system,error,critical", message="login failure for user admin from 203.0.113.9 via winbox")
    api.add("/log", topics="system,error,critical", message="login failure for user api from 198.51.100.1 via api")
    c.post("/api/v1/enforce")
    ev = events(c, "router_bruteforce")
    assert ev and ev[0]["ip"] == "203.0.113.9" and "blacklisted" in ev[0]["action"]
    assert api.find_one(ADDR, list="mv-blacklist", address="203.0.113.9")
    # failures of our own API account are a config problem, not an attack
    assert not any(e["ip"] == "198.51.100.1" for e in events(c, "router_login_failed"))


def test_cloned_mac_and_locked_voucher(c, env):
    api = MockRouterAPI(GW)
    a, b, locked = env["codes"][1], env["codes"][2], env["codes"][3]
    api.simulate_login(a, "AA:00:00:00:00:61", "10.9.0.61")
    api.simulate_login(b, "AA:00:00:00:00:61", "10.9.0.62")
    with SessionLocal() as db:
        v = db.query(Voucher).filter(Voucher.code == locked).first()
        v.status, v.mac_address = "active", "AA:00:00:00:00:70"
        db.commit()
    api.simulate_login(locked, "AA:00:00:00:00:71", "10.9.0.71")
    c.post("/api/v1/enforce")
    assert events(c, "mac_clone")[0]["mac"] == "AA:00:00:00:00:61"
    shared = [e for e in events(c, "voucher_sharing") if e["user"] == locked]
    assert shared and shared[0]["action"] == "session disconnected"
    assert api.find_one(ACTIVE, user=locked) is None


def test_portal_code_guessing_banned(c, env):
    with TestClient(app) as anon:
        for i in range(10):
            assert anon.post("/api/v1/public/secure/voucher-status", json={"code": f"NOPE{i}"}).status_code == 404
        assert anon.post("/api/v1/public/secure/voucher-status", json={"code": "NOPE99"}).status_code == 429
    assert events(c, "portal_bruteforce")


def test_admin_login_attack_detected(c, env):
    with TestClient(app) as anon:
        for _ in range(5):
            assert anon.post("/api/v1/auth/login", json={"username": "ghost", "password": "nope"}).status_code == 401
        assert anon.post("/api/v1/auth/login", json={"username": "ghost", "password": "nope"}).status_code == 429
    assert events(c, "admin_bruteforce")
    s = c.get("/api/v1/security/summary").json()
    assert s["open_critical"] >= 1 and s["blocked"] >= 1 and s["tethering_24h"] >= 1
    assert c.get("/admin/security").status_code == 200
    assert c.post("/api/v1/security/events/resolve-all").json()["resolved"] >= 1
