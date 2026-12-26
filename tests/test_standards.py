"""Captive-portal standards: trusted proxies, per-device portal bans, RFC 8908/8910, headers, i18n, consent."""
import io
import os
import tempfile
import zipfile
from datetime import timedelta

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)  # test_api.py may already have configured the shared test DB

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.deps import client_ip  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Site, Voucher, utcnow  # noqa: E402
from app.services import capport  # noqa: E402
from app.services.mikrotik import MockRouterAPI  # noqa: E402

GW = "10.30.30.1"
LAN = "10.30.0.0/24"


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def env(c):
    site = c.post("/api/v1/sites", json={"name": "Std Plaza", "slug": "std-plaza", "lan_subnet": LAN}).json()
    c.post("/api/v1/routers", json={"site_id": site["id"], "name": "STD-GW", "host": GW, "username": "api",
                                    "password": "x", "role": "gateway"})
    plan = c.post("/api/v1/plans", json={"name": "Std 1GB", "profile_name": "std1gb", "price": 10,
                                         "data_limit_mb": 1024, "validity_hours": 24}).json()
    vs = c.post("/api/v1/vouchers/generate", json={"site_id": site["id"], "plan_id": plan["id"], "quantity": 2}).json()
    MockRouterAPI(GW).add(capport.DHCP_NETWORK, address=LAN, gateway="10.30.0.1", **{"dhcp-option": "other-opt"})
    return {"site": site, "plan": plan, "codes": [v["code"] for v in vs["vouchers"]]}


def _req(peer, xff=None):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers={"x-forwarded-for": xff} if xff else {})


def test_forwarded_for_only_trusted_from_proxies():
    assert client_ip(_req("203.0.113.9", "1.2.3.4")) == "203.0.113.9"          # forged by the client
    assert client_ip(_req("127.0.0.1", "198.51.100.7")) == "198.51.100.7"      # our local proxy
    # left-most hop is attacker-controlled: walk from the right past trusted hops
    assert client_ip(_req("127.0.0.1", "6.6.6.6, 198.51.100.7, 127.0.0.1")) == "198.51.100.7"


def test_portal_ban_is_per_device_behind_nat(c, env):
    with TestClient(app) as anon:
        url = "/api/v1/public/std-plaza/voucher-status"
        for i in range(10):
            assert anon.post(url, json={"code": f"BAD{i}X", "mac": "02:00:00:00:00:0A"}).status_code == 404
        assert anon.post(url, json={"code": "BAD99X", "mac": "02:00:00:00:00:0A"}).status_code == 429
        # another phone on the same public IP is unaffected
        r = anon.post(url, json={"code": env["codes"][0], "mac": "02-00-00-00-00-0b"})
        assert r.status_code == 200 and r.json()["status"] == "unused"


def test_capport_push_and_withdraw(c, env):
    sid, api = env["site"]["id"], MockRouterAPI(GW)
    # without an https public URL nothing is pushed
    c.put("/api/v1/settings", json={"portal_public_base_url": "http://portal.example.com"})
    body = {**{k: env["site"][k] for k in ("name", "slug", "lan_subnet")}, "capport_enabled": True,
            "hotspot_login_url": "https://wifi.example.com/login"}
    c.put(f"/api/v1/sites/{sid}", json=body)
    res = c.post(f"/api/v1/sites/{sid}/capport").json()
    assert not res["ok"] and "https" in res["errors"][0]
    assert not api.find_one(capport.DHCP_OPTION, name="mv-capport")

    c.put("/api/v1/settings", json={"portal_public_base_url": "https://portal.example.com",
                                    "capport_server_address": "10.99.0.2"})
    res = c.post(f"/api/v1/sites/{sid}/capport").json()
    assert res["ok"], res
    assert res["api_url"] == "https://portal.example.com/capport/std-plaza"
    opt = api.find_one(capport.DHCP_OPTION, name="mv-capport")
    assert opt["code"] == "114" and opt["value"] == "'https://portal.example.com/capport/std-plaza'"
    assert api.find_one(capport.DHCP_NETWORK, address=LAN)["dhcp-option"] == "other-opt,mv-capport"
    assert api.find_one(capport.WALLED_HOST, comment="mv-capport")["dst-host"] == "portal.example.com"
    assert api.find_one(capport.DNS_STATIC, comment="mv-capport")["address"] == "10.99.0.2"
    nat = api.find_one(capport.NAT, comment="mv-capport")
    assert nat["chain"] == "srcnat" and nat["src-address"] == LAN and nat["action"] == "accept"
    # pushing twice doesn't duplicate anything
    c.post(f"/api/v1/sites/{sid}/capport")
    assert len(api.list(capport.NAT, comment="mv-capport")) == 1
    assert api.find_one(capport.DHCP_NETWORK, address=LAN)["dhcp-option"] == "other-opt,mv-capport"

    c.put(f"/api/v1/sites/{sid}", json={**body, "capport_enabled": False})  # saving the site withdraws it
    assert not api.find_one(capport.DHCP_OPTION, name="mv-capport")
    assert not api.list(capport.NAT, comment="mv-capport")
    assert api.find_one(capport.DHCP_NETWORK, address=LAN)["dhcp-option"] == "other-opt"
    c.put(f"/api/v1/sites/{sid}", json={**body, "capport_enabled": True})
    assert api.find_one(capport.DHCP_OPTION, name="mv-capport")


def test_capport_api_state(c, env):
    r = c.get("/capport/std-plaza")  # the test client isn't on the site's LAN -> unidentified
    assert r.headers["content-type"].startswith("application/captive+json")
    assert r.headers["cache-control"] == "private, no-store"
    assert r.json() == {"captive": True, "user-portal-url": "https://wifi.example.com/login"}

    code, api = env["codes"][1], MockRouterAPI(GW)
    with SessionLocal() as db:
        site = db.get(Site, env["site"]["id"])
        capport._cache.clear()
        assert capport.status(db, site, "10.30.0.50")["captive"] is True  # on the LAN, not logged in
        v = db.query(Voucher).filter(Voucher.code == code).first()
        v.status, v.activated_at, v.expires_at = "active", utcnow(), utcnow() + timedelta(hours=2)
        v.bytes_in, v.bytes_out = 100 * 1048576, 24 * 1048576
        db.commit()
        api.simulate_login(code, "02:00:00:00:00:50", "10.30.0.50", bytes_in=1, bytes_out=1)
        capport._cache.clear()
        st = capport.status(db, site, "10.30.0.50")
        assert st["captive"] is False and st["can-extend-session"] is False
        assert 7000 < st["seconds-remaining"] <= 7200
        assert st["bytes-remaining"] == 900 * 1048576
        # a device bypassed by ip-binding (e.g. a POS) is not captive either
        api.add(capport.HOTSPOT_HOST, address="10.30.0.77", **{"mac-address": "02:00:00:00:00:77", "bypassed": "true"})
        capport._cache.clear()
        assert capport.status(db, site, "10.30.0.77") == {"captive": False, "can-extend-session": False,
                                                          "user-portal-url": "https://wifi.example.com/login"}


def test_portal_uses_router_login_url_when_opened_directly(c, env):
    html = c.get("/portal/std-plaza").text
    assert 'action="https://wifi.example.com/login"' in html and "Preview mode" not in html
    assert 'action="#"' in c.get("/portal/std-plaza?preview=1").text


def test_security_headers_and_cors(c, env):
    portal = c.get("/portal/std-plaza")
    assert "frame-ancestors 'self'" in portal.headers["content-security-policy"]
    assert portal.headers["x-content-type-options"] == "nosniff"
    admin = c.get("/admin/login")
    assert admin.headers["x-frame-options"] == "DENY" and "default-src 'self'" in admin.headers["content-security-policy"]
    pre = c.options("/api/v1/public/std-plaza/voucher-status",
                    headers={"Origin": "http://10.30.0.1", "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 204 and pre.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-origin" not in c.get("/api/v1/sites", headers={"Origin": "https://evil.example"}).headers
    assert "strict-transport-security" not in portal.headers  # plain http in tests


def test_consent_recorded_and_exported(c, env):
    sid = env["site"]["id"]
    theme = c.get(f"/api/v1/portal/themes/{sid}").json()
    theme.update(terms_version="2026-12", privacy_url="privacy.html", language="fr")
    assert c.put(f"/api/v1/portal/themes/{sid}", json=theme).status_code == 200
    assert c.put(f"/api/v1/portal/themes/{sid}", json={**theme, "privacy_url": "javascript:alert(1)"}).status_code == 422
    html = c.get("/portal/std-plaza?mac=02:00:00:00:00:0C").text
    assert 'href="privacy.html"' in html and "Politique de confidentialité" in html
    assert "/api/v1/public/std-plaza/consent" in html and '"02:00:00:00:00:0C"' in html
    with TestClient(app) as anon:
        r = anon.post("/api/v1/public/std-plaza/consent",
                      json={"mac": "02-00-00-00-00-0c", "ip": "10.30.0.60", "username": env["codes"][0]})
        assert r.status_code == 204
        assert anon.get("/api/v1/portal/consents").status_code == 401
    rows = c.get("/api/v1/portal/consents", params={"site_id": sid}).json()["items"]
    assert rows[0]["mac"] == "02:00:00:00:00:0C" and rows[0]["terms_version"] == "2026-12" and rows[0]["language"] == "fr"
    tok = c.headers["Authorization"].split()[1]
    csv_text = c.get("/api/v1/portal/consents.csv", params={"token": tok, "site_id": sid}).text
    assert "02:00:00:00:00:0C" in csv_text and "2026-12" in csv_text
    assert c.get("/api/v1/portal/consents.csv", params={"token": "nope"}).status_code == 401


def test_everything_works_offline(c, env):
    """No page may load scripts, styles or fonts from the internet; every local asset must exist."""
    import re
    remote = re.compile(r'<(script|link|img|iframe)\b[^>]*\b(src|href)="(https?:)?//', re.I)
    local = re.compile(r'<(?:script|link)\b[^>]*\b(?:src|href)="(/static/[^"]+)"', re.I)
    pages = ["/admin/login", "/admin/dashboard", "/admin/mesh", "/admin/portal", "/admin/sites", "/docs", "/redoc",
             "/portal/std-plaza"]
    assets = set()
    for p in pages:
        html = c.get(p).text
        assert not remote.search(html), f"{p} loads something from the internet: {remote.search(html).group(0)}"
        assert "fonts.googleapis" not in html, p
        assets.update(local.findall(html))
    assert "/static/vendor/jquery.min.js" in assets and "/static/vendor/swagger/swagger-ui-bundle.js" in assets
    for a in assets:
        r = c.get(a)
        assert r.status_code == 200, a
        if a.endswith(".css"):  # fonts/images referenced from the stylesheets are local too
            assert not re.search(r"(@import\s+(url\()?\s*['\"]?|url\(\s*['\"]?)(https?:)?//", r.text), a
    assert c.get("/static/vendor/fontawesome/webfonts/fa-solid-900.woff2").status_code == 200
    assert c.get("/static/vendor/fonts/fira-sans-latin-400-normal.woff2").status_code == 200


def test_router_files_are_translated(c, env):
    sid = env["site"]["id"]
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/v1/portal/{sid}/router-files.zip?mode=hosted").content))
    status = z.read("status.html").decode()
    assert '<html lang="fr">' in status and "Vous êtes connecté" in status and "Se déconnecter" in status
    assert 'http-equiv="refresh"' not in status and 'id="autoBtn"' in status  # pausable updates (WCAG 2.2.1)
    login = z.read("login.html").decode()
    assert "MV_MAC = '$(mac)'" in login and "$(if chap-id)true$(else)false$(endif)" in login
    readme = z.read("README.txt").decode()
    assert "https://portal.example.com/capport/std-plaza" in readme and "login-by=https" in readme
    ext = zipfile.ZipFile(io.BytesIO(c.get(f"/api/v1/portal/{sid}/router-files.zip?mode=external").content))
    assert '<html lang="fr">' in ext.read("login.html").decode()


def test_setup_guide_covers_the_whole_router_setup(c):
    """Guide steps A-H: every contents link has its section, and the app-specific values are right."""
    import ipaddress
    import re
    page = c.get("/admin/guide").text
    links = re.findall(r'<a href="#([\w-]+)"', page)
    ids = set(re.findall(r'<section class="card mv-step" id="([\w-]+)"', page))
    assert ids <= set(links) and set(links) <= ids
    for anchor in ("router-setup", "setup-main", "setup-guest", "setup-login", "setup-app", "setup-nodes",
                   "setup-vouchers", "setup-test"):
        assert anchor in ids
    # setting the mode alone would switch containers off on a router that hosts this app
    assert "mode=advanced container=yes" in page
    # the panel wants the network, the hotspot wizard wants the router's address in it
    net = str(ipaddress.ip_interface("10.5.50.1/22").network)
    assert net in page and f"default: '{net}'" in c.get("/admin/sites").text
    assert "/admin/guide#router-setup" in c.get("/admin/sites").text


def test_container_does_not_trust_forged_addresses():
    """uvicorn must not rewrite the client address: the app checks MV_TRUSTED_PROXIES itself."""
    from pathlib import Path
    cmd = next(x for x in (Path(__file__).parents[1] / "Dockerfile").read_text("utf-8").splitlines() if x.startswith("CMD"))
    assert "forwarded-allow-ips" not in cmd
