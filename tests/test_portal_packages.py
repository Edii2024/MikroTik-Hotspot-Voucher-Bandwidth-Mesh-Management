"""Packages on the captive portal: super admin CRUD, order, badge, per-site visibility."""
import os
import tempfile

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)  # test_api.py may already have configured the shared test DB

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def env(c):
    a = c.post("/api/v1/sites", json={"name": "Pkg Beach", "slug": "pkg-beach", "lan_subnet": "10.20.0.0/24"}).json()
    b = c.post("/api/v1/sites", json={"name": "Pkg Market", "slug": "pkg-market", "lan_subnet": "10.21.0.0/24"}).json()
    mk = lambda name, prof, price, **kw: c.post("/api/v1/plans", json={"name": name, "profile_name": prof, "price": price, **kw}).json()  # noqa: E731
    return {"a": a, "b": b,
            "cheap": mk("PKG Cheap", "pkg-cheap", 5),
            "big": mk("PKG Big", "pkg-big", 90, badge="Best value", sort_order=-5),
            "local": mk("PKG Beach Only", "pkg-beach-only", 20, portal_site_ids=[a["id"]])}


def names(html):
    return [n for n in ("PKG Big", "PKG Cheap", "PKG Beach Only") if n in html]


def test_create_with_portal_fields(c, env):
    assert env["big"]["badge"] == "Best value" and env["big"]["sort_order"] == -5
    assert env["local"]["portal_site_ids"] == [env["a"]["id"]]
    assert env["cheap"]["portal_site_ids"] == []


def test_portal_order_badge_and_site_visibility(c, env):
    beach = c.get("/portal/pkg-beach").text
    market = c.get("/portal/pkg-market").text
    # sort_order first (Big = -5), then price
    assert beach.index("PKG Big") < beach.index("PKG Cheap") < beach.index("PKG Beach Only")
    assert 'class="tag">Best value' in beach
    assert "PKG Beach Only" not in market and "PKG Cheap" in market
    pub = [p["name"] for p in c.get("/api/v1/public/pkg-market/plans").json()]
    assert "PKG Beach Only" not in pub and "PKG Big" in pub


def test_quick_edit_reorder_and_hide(c, env):
    pid = env["cheap"]["id"]
    r = c.patch(f"/api/v1/portal/packages/{pid}", json={"badge": " Popular ", "description": "Great for chatting"})
    assert r.status_code == 200 and r.json()["badge"] == "Popular"
    ids = [env["cheap"]["id"], env["local"]["id"], env["big"]["id"]]
    assert c.post("/api/v1/portal/packages/reorder", json={"ids": ids}).json()["ok"]
    beach = c.get("/portal/pkg-beach").text
    assert beach.index("PKG Cheap") < beach.index("PKG Beach Only") < beach.index("PKG Big")
    assert "Great for chatting" in beach
    c.patch(f"/api/v1/portal/packages/{pid}", json={"show_on_portal": False})
    assert "PKG Cheap" not in c.get("/portal/pkg-beach").text
    listing = {p["id"]: p for p in c.get("/api/v1/portal/packages", params={"site_id": env["b"]["id"]}).json()}
    assert listing[pid]["visible"] is False and listing[env["local"]["id"]]["visible"] is False
    assert listing[env["big"]["id"]]["visible"] is True
    # bad input
    assert c.patch(f"/api/v1/portal/packages/{pid}", json={"portal_site_ids": [99999]}).status_code == 422
    assert c.patch("/api/v1/portal/packages/99999", json={"badge": "x"}).status_code == 404
    assert c.patch(f"/api/v1/portal/packages/{pid}", json={"badge": "x" * 31}).status_code == 422


def test_full_edit_and_delete(c, env):
    big = env["big"]
    body = {k: v for k, v in big.items() if k not in ("id", "created_at", "rate_limit")}
    body.update(price=99, portal_site_ids=[env["b"]["id"]])
    r = c.put(f"/api/v1/plans/{big['id']}", json=body)
    assert r.status_code == 200 and r.json()["price"] == 99
    assert "PKG Big" not in c.get("/portal/pkg-beach").text and "PKG Big" in c.get("/portal/pkg-market").text
    assert c.delete(f"/api/v1/plans/{env['local']['id']}").json() == {"ok": True, "archived": False}


def test_only_super_admin_edits_portal_packages(c, env):
    c.post("/api/v1/users", json={"username": "pkgadmin", "password": "AdminPass!123", "role": "admin"})
    with TestClient(app) as other:
        tok = other.post("/api/v1/auth/login", json={"username": "pkgadmin", "password": "AdminPass!123"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        assert other.get("/api/v1/portal/packages", headers=h).status_code == 200
        assert other.patch(f"/api/v1/portal/packages/{env['cheap']['id']}", headers=h, json={"badge": "x"}).status_code == 403
        assert other.post("/api/v1/portal/packages/reorder", headers=h, json={"ids": [env["cheap"]["id"]]}).status_code == 403
