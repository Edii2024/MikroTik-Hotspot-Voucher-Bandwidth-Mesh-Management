import os
import tempfile

_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
os.environ.update(MV_DATABASE_URL=f"sqlite:///{_db}", MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0",
                  MV_SUPERADMIN_USER="root", MV_SUPERADMIN_PASSWORD="RootPass!123",
                  MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-uploads-"))

from datetime import date, datetime, timedelta  # noqa: E402

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import RouterSample, SaleRecord, Setting, UsageRecord, Voucher  # noqa: E402
from app.services import reports  # noqa: E402
from app.services.mikrotik import MockRouterAPI  # noqa: E402

GW = "10.77.0.1"


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def env(c):
    site = c.post("/api/v1/sites", json={"name": "Report Town", "slug": "report-town", "lan_subnet": "10.77.50.0/24"}).json()
    gw = c.post("/api/v1/routers", json={"site_id": site["id"], "name": "RPT-GW", "host": GW, "username": "api",
                                         "password": "x", "role": "gateway"}).json()
    plan = c.post("/api/v1/plans", json={"name": "Report Day", "profile_name": "rpt-day", "price": 40,
                                         "validity_hours": 24}).json()
    reseller = c.post("/api/v1/users", json={"username": "rpt-reseller", "password": "Reseller!123", "role": "reseller",
                                             "commission_percent": 20, "credit": 1000}).json()
    with TestClient(app) as rc:
        tok = rc.post("/api/v1/auth/login", json={"username": "rpt-reseller", "password": "Reseller!123"}).json()["access_token"]
    return {"site": site, "gw": gw, "plan": plan, "reseller": reseller, "rtok": tok}


def _sell(c, site_id, plan_id, n, mac_base, headers=None):
    """Generate n vouchers, log each one in on the mock gateway and run enforcement."""
    r = c.post("/api/v1/vouchers/generate", json={"site_id": site_id, "plan_id": plan_id, "quantity": n},
               headers=headers or {})
    assert r.status_code == 201, r.text
    api = MockRouterAPI(GW)
    for i, v in enumerate(r.json()["vouchers"]):
        api.simulate_login(v["code"], f"{mac_base}:{i:02X}", f"10.77.50.{10 + i}", uptime="12m",
                           bytes_in=1_000_000, bytes_out=9_000_000)
    assert c.post("/api/v1/enforce").status_code == 200
    return r.json()["vouchers"]


def test_activation_is_written_to_the_ledger_and_survives_voucher_purge(c, env):
    sold = _sell(c, env["site"]["id"], env["plan"]["id"], 3, "AA:77:00:00:00")
    with SessionLocal() as db:
        recs = db.query(SaleRecord).filter(SaleRecord.voucher_id.in_([v["id"] for v in sold])).all()
        assert len(recs) == 3
        assert all(r.price == 40 and r.plan_name == "Report Day" and r.site_name == "Report Town" for r in recs)
        assert all(r.bytes_out == 9_000_000 and r.mac_address for r in recs)
        # the purge deletes expired vouchers; revenue must stay in the report
        db.query(Voucher).filter(Voucher.id == sold[0]["id"]).delete()
        db.commit()
    d = c.get("/api/v1/reports/financial", params={"site_id": env["site"]["id"]}).json()
    assert d["kpis"]["sales"]["value"] == 3
    assert d["kpis"]["revenue"]["value"] == 120
    assert d["kpis"]["devices"]["value"] == 3
    assert d["by_plan"][0]["name"] == "Report Day" and d["by_plan"][0]["share"] == 100
    assert sum(x["revenue"] for x in d["series"]) == 120
    assert d["period"]["group"] == "day" and len(d["series"]) == 30


def test_reseller_sees_only_own_sales_with_commission(c, env):
    h = {"Authorization": f"Bearer {env['rtok']}"}
    _sell(c, env["site"]["id"], env["plan"]["id"], 2, "BB:77:00:00:00", headers=h)
    mine = c.get("/api/v1/reports/financial", headers=h).json()
    assert mine["kpis"]["sales"]["value"] == 2
    assert mine["kpis"]["commission"]["value"] == 16  # 20 % of 2 x 40
    assert mine["kpis"]["net"]["value"] == 64
    assert "by_seller" not in mine
    admin = c.get("/api/v1/reports/financial", params={"site_id": env["site"]["id"]}).json()
    seller = next(s for s in admin["by_seller"] if s["name"] == "rpt-reseller")
    assert seller["count"] == 2 and seller["commission"] == 16 and seller["role"] == "reseller"
    # filter by seller
    only = c.get("/api/v1/reports/financial", params={"seller_id": env["reseller"]["id"]}).json()
    assert only["kpis"]["sales"]["value"] == 2


def test_resellers_cannot_open_network_reports(c, env):
    h = {"Authorization": f"Bearer {env['rtok']}"}
    assert c.get("/api/v1/reports/network", headers=h).status_code == 403


def test_network_report_uses_health_samples(c, env):
    with SessionLocal() as db:
        n = db.query(RouterSample).filter(RouterSample.router_id == env["gw"]["id"]).count()
        assert n >= 1
    c.post("/api/v1/enforce")  # within the sample interval: no duplicate sample
    with SessionLocal() as db:
        assert db.query(RouterSample).filter(RouterSample.router_id == env["gw"]["id"]).count() == n
    d = c.get("/api/v1/reports/network", params={"site_id": env["site"]["id"]}).json()
    row = next(r for r in d["routers"] if r["name"] == "RPT-GW")
    assert row["uptime"] == 100 and row["samples"] == n
    assert d["kpis"]["users_peak"]["value"] >= 3
    assert d["kpis"]["bytes"]["value"] >= 5 * 10_000_000
    assert d["history_since"]


def test_period_validation(c):
    assert c.get("/api/v1/reports/financial", params={"start": "2026-06-10", "end": "2026-06-01"}).status_code == 422
    assert c.get("/api/v1/reports/financial", params={"start": "2020-01-01", "end": "2026-01-01"}).status_code == 422
    assert c.get("/api/v1/reports/financial", params={"group": "year"}).status_code == 422
    r = c.get("/api/v1/reports/financial", params={"start": "2026-01-01", "end": "2026-03-31"}).json()
    assert r["period"]["group"] == "week" and r["period"]["previous_end"] == "2025-12-31"


def test_days_are_local_to_the_configured_time_zone():
    with SessionLocal() as db:
        db.merge(Setting(key="timezone", value="Pacific/Kiritimati"))  # UTC+14
        db.commit()
        p = reports.Period(db, date(2026, 6, 1), date(2026, 6, 7))
        assert p.key(datetime(2026, 6, 1, 12, 0)) == "2026-06-02"  # 12:00 UTC is already the next day there
        assert p.mid == datetime(2026, 5, 31, 10, 0)              # local midnight of 1 June in UTC
        db.merge(Setting(key="timezone", value="Not/AZone"))
        db.commit()
        assert reports.Period(db, date(2026, 6, 1), date(2026, 6, 1)).key(datetime(2026, 6, 1, 23, 0)) == "2026-06-01"
        with pytest.raises(HTTPException):
            reports.Period(db, date(2026, 6, 2), date(2026, 6, 1))
        db.merge(Setting(key="timezone", value="Africa/Banjul"))
        db.commit()


def test_csv_exports(c, env):
    r = c.get("/api/v1/reports/financial.csv", params={"site_id": env["site"]["id"]})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    lines = r.content.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("activated_local,code,site,plan")
    assert len(lines) == 1 + 5  # 3 + 2 sales on this site
    n = c.get("/api/v1/reports/network.csv", params={"site_id": env["site"]["id"]}).content.decode("utf-8-sig")
    assert "RPT-GW" in n and n.startswith("router,site,role")


def test_backfill_is_idempotent(c, env):
    with SessionLocal() as db:
        before = db.query(SaleRecord).count()
        assert reports.backfill_ledger(db) == 0
        assert db.query(SaleRecord).count() == before



def _set(**kw):
    with SessionLocal() as db:
        for k, v in kw.items():
            db.merge(Setting(key=k, value=v))
        db.commit()


def _usage(voucher_id):
    with SessionLocal() as db:
        rows = db.query(UsageRecord).filter(UsageRecord.voucher_id == voucher_id).all()
        return sum(r.bytes_in for r in rows), sum(r.bytes_out for r in rows)


def test_bandwidth_is_recorded_when_used_not_on_first_login(c, env):
    sold = _sell(c, env["site"]["id"], env["plan"]["id"], 2, "CC:77:00:00:00")
    v = sold[0]
    assert _usage(v["id"]) == (1_000_000, 9_000_000)  # first pass: the whole counter
    c.post("/api/v1/enforce")
    assert _usage(v["id"]) == (1_000_000, 9_000_000)  # no growth, nothing added
    api = MockRouterAPI(GW)
    api.simulate_login(v["code"], "CC:77:00:00:00:00", "10.77.50.10", uptime="40m", bytes_in=3_000_000, bytes_out=59_000_000)
    c.post("/api/v1/enforce")
    assert _usage(v["id"]) == (3_000_000, 59_000_000)  # growth added, not the counter again
    # the router reset the counter (user pushed again): what it shows now is new traffic
    api.simulate_login(v["code"], "CC:77:00:00:00:00", "10.77.50.10", uptime="41m", bytes_in=500_000, bytes_out=1_000_000)
    c.post("/api/v1/enforce")
    assert _usage(v["id"]) == (3_500_000, 60_000_000)
    with SessionLocal() as db:
        assert db.query(SaleRecord).filter(SaleRecord.voucher_id == v["id"]).one().bytes_out == 1_000_000

    d = c.get("/api/v1/reports/bandwidth", params={"site_id": env["site"]["id"]}).json()
    top = d["top_vouchers"][0]
    assert top["code"] == v["code"] and top["bytes"] == 63_500_000 and top["mac"]
    assert d["kpis"]["bytes"]["value"] == sum(x["download"] + x["upload"] for x in d["series"])
    assert d["kpis"]["download"]["value"] > d["kpis"]["upload"]["value"]
    assert d["by_plan"][0]["name"] == "Report Day" and d["by_plan"][0]["share"] == 100
    assert d["by_plan"][0]["revenue"] > 0 and d["kpis"]["revenue_per_gb"]["value"] > 0
    assert any(s["name"] == "rpt-reseller" for s in d["by_seller"])
    assert d["top_devices"] and d["kpis"]["busiest_hour"]["mbps"] > 0
    assert len(d["series"]) == 30 and sum(map(sum, d["heatmap"])) == d["kpis"]["bytes"]["value"]
    # today only: hourly buckets
    today = c.get("/api/v1/reports/bandwidth", params={"start": d["period"]["end"], "end": d["period"]["end"]}).json()
    assert today["period"]["group"] == "hour" and len(today["series"]) == 24


def test_report_access_follows_the_role_settings(c, env):
    h = {"Authorization": f"Bearer {env['rtok']}"}
    assert c.get("/api/v1/reports/access", headers=h).json() == {"financial": True, "bandwidth": False, "network": False}
    assert c.get("/api/v1/reports/bandwidth", headers=h).status_code == 403
    _set(report_bandwidth_role="reseller", report_financial_role="admin")
    try:
        assert c.get("/api/v1/reports/access", headers=h).json() == {"financial": False, "bandwidth": True, "network": False}
        assert c.get("/api/v1/reports/financial", headers=h).status_code == 403
        assert c.get("/api/v1/reports/financial.csv", headers=h).status_code == 403
        mine = c.get("/api/v1/reports/bandwidth", headers=h).json()
        assert mine["kpis"]["vouchers"]["value"] == 2  # only the reseller's own vouchers
        assert mine["kpis"]["bytes"]["value"] == 2 * 10_000_000
        assert "by_seller" not in mine and "revenue_per_gb" not in mine["kpis"]
        assert all(v["seller"] == "rpt-reseller" for v in mine["top_vouchers"])
    finally:
        _set(report_bandwidth_role="operator", report_financial_role="reseller")
    assert c.get("/api/v1/reports/access").json() == {"financial": True, "bandwidth": True, "network": True}


def test_bandwidth_csv_and_retention(c, env):
    r = c.get("/api/v1/reports/bandwidth.csv", params={"site_id": env["site"]["id"]})
    assert r.status_code == 200
    lines = r.content.decode("utf-8-sig").strip().splitlines()
    assert lines[0].startswith("code,site,plan,seller,device_mac,download_bytes")
    assert len(lines) == 1 + 7  # every voucher with traffic on this site
    with SessionLocal() as db:
        db.add(UsageRecord(voucher_id=999999, hour=datetime(2000, 1, 1), site_id=1, plan_id=1, bytes_in=1, bytes_out=1))
        db.commit()
        reports.purge_samples(db)
        assert not db.query(UsageRecord).filter(UsageRecord.voucher_id == 999999).count()
        assert reports.backfill_usage(db) == 0  # history already started: never re-added


# ------------------------------------------------------------------ every role against every report
ROLES = ("reseller", "operator", "admin", "super_admin")
LEVEL = {r: i for i, r in enumerate(ROLES)}
ENDPOINTS = {"financial": ("/api/v1/reports/financial", "/api/v1/reports/financial.csv"),
             "bandwidth": ("/api/v1/reports/bandwidth", "/api/v1/reports/bandwidth.csv"),
             "network": ("/api/v1/reports/network", "/api/v1/reports/network.csv")}
DEFAULT_ROLE = {"financial": "reseller", "bandwidth": "operator", "network": "operator"}


@pytest.fixture(scope="module")
def people(c, env):
    """A login per role, a second site with its own sales, and an operator limited to the first site."""
    other = c.post("/api/v1/sites", json={"name": "Other Town", "slug": "other-town", "lan_subnet": "10.78.50.0/24"}).json()
    c.post("/api/v1/routers", json={"site_id": other["id"], "name": "OTH-GW", "host": "10.78.0.1", "username": "api",
                                    "password": "x", "role": "gateway"})
    r = c.post("/api/v1/vouchers/generate", json={"site_id": other["id"], "plan_id": env["plan"]["id"], "quantity": 2})
    api = MockRouterAPI("10.78.0.1")
    for i, v in enumerate(r.json()["vouchers"]):
        api.simulate_login(v["code"], f"DD:78:00:00:00:{i:02X}", f"10.78.50.{10 + i}", uptime="5m",
                           bytes_in=2_000_000, bytes_out=8_000_000)
    c.post("/api/v1/enforce")
    users = {"admin": {}, "operator": {}, "site_operator": {"allowed_site_ids": [env["site"]["id"]]}}
    tokens = {"super_admin": c.headers["Authorization"],
              "reseller": f"Bearer {env['rtok']}"}
    for name, extra in users.items():
        role = "operator" if name == "site_operator" else name
        assert c.post("/api/v1/users", json={"username": f"rpt-{name}", "password": "Passw0rd!123", "role": role,
                                             **extra}).status_code in (200, 201)
        with TestClient(app) as x:
            tok = x.post("/api/v1/auth/login", json={"username": f"rpt-{name}", "password": "Passw0rd!123"}).json()
        tokens[name] = f"Bearer {tok['access_token']}"
    return {"other": other, "h": {k: {"Authorization": v} for k, v in tokens.items()}}


def _role_of(name):
    return "operator" if name == "site_operator" else name


@pytest.mark.parametrize("kind", list(ENDPOINTS))
@pytest.mark.parametrize("min_role", ROLES)
def test_every_role_against_every_access_setting(c, env, people, kind, min_role):
    _set(**{f"report_{kind}_role": min_role})
    try:
        for name, h in people["h"].items():
            ok = LEVEL[_role_of(name)] >= LEVEL[min_role]
            assert c.get("/api/v1/reports/access", headers=h).json()[kind] is ok, (name, kind, min_role)
            for path in ENDPOINTS[kind]:
                assert c.get(path, headers=h).status_code == (200 if ok else 403), (name, path, min_role)
    finally:
        _set(**{f"report_{kind}_role": DEFAULT_ROLE[kind]})


def test_default_access_for_each_role(c, people):
    want = {"reseller": {"financial": True, "bandwidth": False, "network": False}}
    for name, h in people["h"].items():
        got = c.get("/api/v1/reports/access", headers=h).json()
        assert got == want.get(name, {"financial": True, "bandwidth": True, "network": True}), name


def test_every_role_sees_only_its_own_data(c, env, people):
    for k in ENDPOINTS:
        _set(**{f"report_{k}_role": "reseller"})
    try:
        site, other, h = env["site"]["id"], people["other"]["id"], people["h"]
        everything = {k: c.get(ENDPOINTS[k][0], headers=h["super_admin"]).json() for k in ENDPOINTS}
        mine = {k: c.get(ENDPOINTS[k][0], headers=h["site_operator"]).json() for k in ENDPOINTS}
        only_site = {k: c.get(ENDPOINTS[k][0], params={"site_id": site}, headers=h["super_admin"]).json() for k in ENDPOINTS}

        # admins: every site, every seller
        for name in ("super_admin", "admin"):
            d = c.get("/api/v1/reports/bandwidth", headers=h[name]).json()
            assert {s["name"] for s in d["by_site"]} >= {"Report Town", "Other Town"}
            assert "by_seller" in d and "by_seller" in c.get("/api/v1/reports/financial", headers=h[name]).json()
            assert d["kpis"]["bytes"]["value"] == everything["bandwidth"]["kpis"]["bytes"]["value"]

        # an unrestricted operator: every site, but no per-seller split
        op = {k: c.get(ENDPOINTS[k][0], headers=h["operator"]).json() for k in ENDPOINTS}
        assert op["financial"]["kpis"]["revenue"] == everything["financial"]["kpis"]["revenue"]
        assert op["bandwidth"]["kpis"]["bytes"] == everything["bandwidth"]["kpis"]["bytes"]
        assert "by_seller" not in op["financial"] and "by_seller" not in op["bandwidth"]
        assert "commission" not in op["financial"]["kpis"]

        # an operator limited to one site: exactly that site, and asking for another is refused
        for k in ENDPOINTS:
            assert {n: v for n, v in only_site[k]["kpis"].items() if n in mine[k]["kpis"]} == mine[k]["kpis"], k
            for path in ENDPOINTS[k]:
                assert c.get(path, params={"site_id": other}, headers=h["site_operator"]).status_code == 403, path
        assert {s["name"] for s in mine["bandwidth"]["by_site"]} == {"Report Town"}
        assert {r["site"] for r in mine["network"]["routers"]} == {"Report Town"}
        csv_text = c.get("/api/v1/reports/bandwidth.csv", headers=h["site_operator"]).content.decode("utf-8-sig")
        assert "Other Town" not in csv_text and "Report Town" in csv_text

        # a reseller: only vouchers they generated, even when asking for someone else's
        for params in ({}, {"seller_id": 1}, {"site_id": other}):
            fin = c.get("/api/v1/reports/financial", params=params, headers=h["reseller"]).json()
            bw = c.get("/api/v1/reports/bandwidth", params=params, headers=h["reseller"]).json()
            assert fin["kpis"]["sales"]["value"] == (0 if params.get("site_id") else 2), params
            assert bw["kpis"]["vouchers"]["value"] == (0 if params.get("site_id") else 2), params
            assert all(v["seller"] == "rpt-reseller" for v in bw["top_vouchers"])
            assert "by_seller" not in fin and "by_seller" not in bw
        assert "rpt-reseller" in c.get("/api/v1/reports/bandwidth.csv", headers=h["reseller"]).text
        rows = c.get("/api/v1/reports/financial.csv", headers=h["reseller"]).content.decode("utf-8-sig").strip().splitlines()
        assert len(rows) == 1 + 2 and all("rpt-reseller" in r for r in rows[1:])
    finally:
        for k in ENDPOINTS:
            _set(**{f"report_{k}_role": DEFAULT_ROLE[k]})


def test_only_the_super_admin_can_change_who_sees_reports(c, people):
    for name in ("reseller", "operator", "site_operator", "admin"):
        assert c.put("/api/v1/settings", json={"report_network_role": "reseller"}, headers=people["h"][name]).status_code == 403
    assert c.put("/api/v1/settings", json={"report_network_role": "everyone"}).status_code == 422
    assert c.put("/api/v1/settings", json={"report_network_role": "admin"}).status_code == 200
    assert c.get("/api/v1/reports/network", headers=people["h"]["operator"]).status_code == 403
    assert c.put("/api/v1/settings", json={"report_network_role": "operator"}).status_code == 200
    assert c.get("/api/v1/reports/network", headers=people["h"]["operator"]).status_code == 200


def test_reports_page_opens_for_every_role(c, people):
    for name in people["h"]:
        r = c.get("/admin/reports")
        assert r.status_code == 200 and 'data-tab="bandwidth"' in r.text, name
    assert c.get("/api/v1/reports/access", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert TestClient(app).get("/api/v1/reports/bandwidth").status_code == 401
