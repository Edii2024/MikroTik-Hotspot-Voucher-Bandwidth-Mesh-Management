import os
import tempfile

_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
os.environ.update(MV_DATABASE_URL=f"sqlite:///{_db}", MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0",
                  MV_SUPERADMIN_USER="root", MV_SUPERADMIN_PASSWORD="RootPass!123",
                  MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-uploads-"))

from datetime import timedelta  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Plan, Voucher, utcnow  # noqa: E402
from app.services.mikrotik import MockRouterAPI  # noqa: E402
from app.services.sync import build_rate_limit  # noqa: E402


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def setup(c):
    site = c.post("/api/v1/sites", json={"name": "Market Mesh", "slug": "market", "lan_subnet": "10.5.50.0/24"}).json()
    gw = c.post("/api/v1/routers", json={"site_id": site["id"], "name": "GW-1", "host": "10.0.0.1",
                                         "username": "api", "password": "x", "role": "gateway"}).json()
    node = c.post("/api/v1/routers", json={"site_id": site["id"], "name": "Node-A", "host": "10.0.0.2",
                                           "username": "api", "password": "x", "role": "node",
                                           "hotspot_enabled": False}).json()
    plan = c.post("/api/v1/plans", json={"name": "1 Day 5Mbps", "profile_name": "day5", "price": 25,
                                         "download_kbps": 5120, "upload_kbps": 2048, "burst_download_kbps": 10240,
                                         "validity_hours": 24, "data_limit_mb": 2048}).json()
    return {"site": site, "gw": gw, "node": node, "plan": plan}


def test_rate_limit_builder():
    p = Plan(upload_kbps=1024, download_kbps=2048, burst_upload_kbps=0, burst_download_kbps=0, priority=8,
             min_upload_kbps=0, min_download_kbps=0, burst_threshold_percent=75, burst_time_s=8)
    assert build_rate_limit(p) == "1024k/2048k"
    p.burst_download_kbps, p.priority = 4096, 4
    assert build_rate_limit(p) == "1024k/2048k 1024k/4096k 768k/1536k 8/8 4 0k/0k"


def test_auth_required():
    with TestClient(app) as anon:
        assert anon.get("/api/v1/vouchers").status_code == 401


def test_router_online_and_profile_synced(c, setup):
    assert setup["gw"]["status"] == "online"
    api = MockRouterAPI("10.0.0.1")
    prof = api.find_one("/ip/hotspot/user/profile", name="day5")
    assert prof["rate-limit"].startswith("2048k/5120k 2048k/10240k")
    assert prof["shared-users"] == "1"


def test_generate_and_sync(c, setup):
    r = c.post("/api/v1/vouchers/generate", json={"site_id": setup["site"]["id"], "plan_id": setup["plan"]["id"],
                                                  "quantity": 10, "note": "test"})
    assert r.status_code == 201, r.text
    data = r.json()
    assert data["sync"]["pushed"] == 10
    codes = [v["code"] for v in data["vouchers"]]
    assert len(set(codes)) == 10 and all(len(x) == 8 for x in codes)
    api = MockRouterAPI("10.0.0.1")
    u = api.find_one("/ip/hotspot/user", name=codes[0])
    assert u["profile"] == "day5" and u["limit-bytes-total"] == str(2048 * 1048576)
    # node routers never receive vouchers
    assert MockRouterAPI("10.0.0.2").list("/ip/hotspot/user") == []
    lst = c.get("/api/v1/vouchers", params={"status": "unused"}).json()
    assert lst["total"] == 10


def test_activation_mac_lock_and_expiry(c, setup):
    code = c.get("/api/v1/vouchers", params={"status": "unused", "per_page": 1}).json()["items"][0]["code"]
    api = MockRouterAPI("10.0.0.1")
    api.simulate_login(code, "AA:BB:CC:00:11:22", "10.5.50.20", uptime="10m", bytes_out=123456)
    c.post("/api/v1/enforce")
    v = c.get("/api/v1/vouchers", params={"search": code}).json()["items"][0]
    assert v["status"] == "active" and v["mac_address"] == "AA:BB:CC:00:11:22"
    assert v["expires_at"] and v["bytes_out"] == 123456
    assert api.find_one("/ip/hotspot/user", name=code)["mac-address"] == "AA:BB:CC:00:11:22"
    # status check from portal
    st = c.post("/api/v1/public/market/voucher-status", json={"code": code}).json()
    assert st["status"] == "active" and st["validity_seconds_left"] > 0
    # time travel: force expiry
    with SessionLocal() as db:
        vv = db.query(Voucher).filter(Voucher.code == code).first()
        vv.expires_at = utcnow() - timedelta(minutes=1)
        db.commit()
    c.post("/api/v1/enforce")
    v = c.get("/api/v1/vouchers", params={"search": code}).json()["items"][0]
    assert v["status"] == "expired"
    assert api.find_one("/ip/hotspot/user", name=code) is None
    assert api.find_one("/ip/hotspot/active", user=code) is None


def test_sessions_and_kick(c, setup):
    code = c.get("/api/v1/vouchers", params={"status": "unused", "per_page": 1}).json()["items"][0]["code"]
    MockRouterAPI("10.0.0.1").simulate_login(code, "AA:BB:CC:00:11:33", "10.5.50.21")
    sess = c.get("/api/v1/sessions").json()
    s = next(x for x in sess if x["user"] == code)
    assert s["plan"] == "1 Day 5Mbps"
    assert c.post(f"/api/v1/sessions/{s['router_id']}/{s['id']}/kick").json()["ok"]
    assert not any(x["user"] == code for x in c.get("/api/v1/sessions").json())


def test_device_policies(c, setup):
    sid = setup["site"]["id"]
    api = MockRouterAPI("10.0.0.1")
    api.add("/ip/dhcp-server/lease", **{"mac-address": "11:22:33:44:55:66", "address": "10.5.50.99"})
    d = c.post("/api/v1/devices", json={"site_id": sid, "mac_address": "11-22-33-44-55-66", "label": "CCTV gate",
                                        "action": "limit", "download_kbps": 512, "upload_kbps": 4096,
                                        "priority": 2, "schedule": "8h-18h,mon,fri"}).json()
    assert d["synced"], d
    q = api.find_one("/queue/simple", name="mv-dev-112233445566")
    assert q["target"] == "10.5.50.99/32" and q["max-limit"] == "4096k/512k" and q["time"] == "8h-18h,mon,fri"
    assert api.find_one("/ip/hotspot/ip-binding", comment=f"mv-dev:{d['id']}")["type"] == "bypassed"
    # unknown IP -> not synced yet, retried later
    d2 = c.post("/api/v1/devices", json={"site_id": sid, "mac_address": "AA:AA:AA:AA:AA:AA",
                                         "action": "limit", "download_kbps": 100, "upload_kbps": 100}).json()
    assert not d2["synced"] and "IP unknown" in d2["sync_error"]
    blk = c.post("/api/v1/devices", json={"site_id": sid, "mac_address": "BB:BB:BB:BB:BB:BB", "action": "block"}).json()
    assert api.find_one("/ip/hotspot/ip-binding", comment=f"mv-dev:{blk['id']}")["type"] == "blocked"
    c.delete(f"/api/v1/devices/{d['id']}")
    assert api.find_one("/queue/simple", name="mv-dev-112233445566") is None
    bad = c.post("/api/v1/devices", json={"site_id": sid, "mac_address": "zz", "action": "block"})
    assert bad.status_code == 422


def test_pcq_and_mesh(c, setup):
    sid = setup["site"]["id"]
    r = c.post(f"/api/v1/sites/{sid}/pcq", json={"total_download_kbps": 51200, "total_upload_kbps": 20480}).json()
    assert r["results"][0]["ok"]
    api = MockRouterAPI("10.0.0.1")
    assert api.find_one("/queue/simple", name="mv-site-total")["queue"] == "mv-pcq-up/mv-pcq-down"
    api.add("/ip/neighbor", identity="mock-10.0.0.2", address="10.0.0.2", **{"mac-address": "DE:AD:00:00:00:02",
                                                                               "interface": "wlan-mesh"})
    m = c.get(f"/api/v1/sites/{sid}/mesh").json()
    assert len(m["nodes"]) == 2 and m["edges"][0]["interface"] == "wlan-mesh"


def test_reseller_credit(c, setup):
    c.post("/api/v1/users", json={"username": "shop1", "password": "ShopPass!1", "role": "reseller",
                                  "credit": 100, "commission_percent": 20})
    with TestClient(app) as rc:
        t = rc.post("/api/v1/auth/login", json={"username": "shop1", "password": "ShopPass!1"}).json()
        rc.headers["Authorization"] = f"Bearer {t['access_token']}"
        body = {"site_id": setup["site"]["id"], "plan_id": setup["plan"]["id"], "quantity": 5}
        assert rc.post("/api/v1/vouchers/generate", json=body).status_code == 201  # 5*25*0.8 = 100
        assert rc.post("/api/v1/vouchers/generate", json=body).status_code == 402
        assert rc.get("/api/v1/vouchers").json()["total"] == 5   # sees only own vouchers
        assert rc.get("/api/v1/settings").status_code == 403
        assert rc.post("/api/v1/users", json={"username": "x1x", "password": "12345678", "role": "admin"}).status_code == 403


def test_settings_dynamic(c):
    r = c.put("/api/v1/settings", json={"voucher_code_length": 6, "voucher_charset": "numeric", "company_name": "Banjul Net"})
    assert r.status_code == 200 and r.json()["company_name"] == "Banjul Net"
    assert c.put("/api/v1/settings", json={"voucher_charset": "emoji"}).status_code == 422
    assert c.put("/api/v1/settings", json={"voucher_code_length": 2}).status_code == 422


def test_numeric_codes_after_settings(c, setup):
    v = c.post("/api/v1/vouchers/generate", json={"site_id": setup["site"]["id"], "plan_id": setup["plan"]["id"],
                                                  "quantity": 3}).json()["vouchers"]
    assert all(x["code"].isdigit() and len(x["code"]) == 6 for x in v)


def test_portal_and_router_files(c, setup):
    sid = setup["site"]["id"]
    t = c.put(f"/api/v1/portal/themes/{sid}", json={"title": "Market WiFi", "primary_color": "#ff6600",
                                                    "layout": "split"}).json()
    assert t["site_id"] == sid
    page = c.get("/portal/market", params={"link-login-only": "http://10.5.50.1/login", "mac": "AA:BB"}).text
    assert "Market WiFi" in page and "http://10.5.50.1/login" in page and "1 Day 5Mbps" in page
    evil = c.get("/portal/market", params={"link-login-only": "javascript:alert(1)"}).text
    assert "javascript:alert" not in evil
    z = c.get(f"/api/v1/portal/{sid}/router-files.zip", params={"mode": "hosted"})
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    import io
    import zipfile
    zf = zipfile.ZipFile(io.BytesIO(z.content))
    login = zf.read("login.html").decode()
    assert "$(link-login-only)" in login and "hexMD5" in login and "Market WiFi" in login
    ext = zipfile.ZipFile(io.BytesIO(c.get(f"/api/v1/portal/{sid}/router-files.zip",
                                           params={"mode": "external"}).content)).read("login.html").decode()
    assert "/portal/market" in ext


def test_dashboard_print_audit_csv(c, setup):
    d = c.get("/api/v1/dashboard").json()
    assert d["vouchers"]["expired"] >= 1 and d["revenue_total"] >= 25 and d["routers"]["online"] >= 1
    tok = c.headers["Authorization"].split()[1]
    batch = c.get("/api/v1/vouchers/batches").json()[0]
    html = c.get("/api/v1/vouchers/print", params={"batch_id": batch["id"], "token": tok})
    assert html.status_code == 200 and "ticket" in html.text
    assert c.get("/api/v1/vouchers/export.csv").text.startswith("code,password")
    assert any(a["action"] == "voucher.generate" for a in c.get("/api/v1/audit").json())


def test_bulk_disable_and_panel_pages(c, setup):
    ids = [v["id"] for v in c.get("/api/v1/vouchers", params={"status": "unused", "per_page": 2}).json()["items"]]
    assert c.post("/api/v1/vouchers/bulk", json={"ids": ids, "action": "disable"}).json()["affected"] == 2
    code = c.get(f"/api/v1/vouchers/{ids[0]}").json()["code"]
    assert MockRouterAPI("10.0.0.1").find_one("/ip/hotspot/user", name=code)["disabled"] == "yes"
    for p in ("login", "dashboard", "vouchers", "plans", "sites", "mesh", "devices", "sessions", "portal",
              "users", "settings", "audit"):
        assert c.get(f"/admin/{p}").status_code == 200, p


PNG_1PX = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                        "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def test_image_upload_and_hosted_zip(c, setup):
    import io
    import zipfile
    r = c.post("/api/v1/uploads/image", files={"file": ("logo.png", PNG_1PX, "image/png")})
    assert r.status_code == 201, r.text
    url = r.json()["url"]
    assert url.startswith("/uploads/") and url.endswith(".png")
    served = c.get(url)
    assert served.status_code == 200 and served.content == PNG_1PX
    assert served.headers["x-content-type-options"] == "nosniff"

    # type comes from the bytes, not the name: fake image, SVG and oversize are refused
    assert c.post("/api/v1/uploads/image", files={"file": ("x.png", b"<html>hi</html>", "image/png")}).status_code == 415
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert c.post("/api/v1/uploads/image", files={"file": ("x.svg", svg, "image/svg+xml")}).status_code == 415
    big = PNG_1PX + b"\0" * (2 * 1024 * 1024)
    assert c.post("/api/v1/uploads/image", files={"file": ("big.png", big, "image/png")}).status_code == 413

    # hosted router files bundle the uploaded logo and reference it relatively
    sid = setup["site"]["id"]
    theme = c.get(f"/api/v1/portal/themes/{sid}").json()
    theme.update(logo_url=url, background_url="https://example.com/bg.jpg")
    for k in ("id", "site_id"):
        theme.pop(k)
    assert c.put(f"/api/v1/portal/themes/{sid}", json=theme).status_code == 200
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/v1/portal/{sid}/router-files.zip").content))
    name = url.rsplit("/", 1)[1]
    assert z.read(f"img/{name}") == PNG_1PX
    login = z.read("login.html").decode()
    assert f'src="img/{name}"' in login and "/uploads/" not in login
    assert "https://example.com/bg.jpg" in login   # external URLs are left alone
    # the external (server-hosted) portal keeps the server URL
    assert url in c.get("/portal/market").text


def test_image_upload_requires_admin(c, setup):
    from fastapi.testclient import TestClient as TC
    with TC(app) as anon:
        assert anon.post("/api/v1/uploads/image", files={"file": ("l.png", PNG_1PX, "image/png")}).status_code == 401
    assert c.post("/api/v1/users", json={"username": "op1", "password": "OpPass!1234", "role": "operator"}).status_code == 201
    with TC(app) as op:
        tok = op.post("/api/v1/auth/login", json={"username": "op1", "password": "OpPass!1234"}).json()["access_token"]
        r = op.post("/api/v1/uploads/image", headers={"Authorization": f"Bearer {tok}"},
                    files={"file": ("l.png", PNG_1PX, "image/png")})
        assert r.status_code == 403
