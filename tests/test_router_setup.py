"""Automatic router setup against a simulated factory-default hAP ax3."""
import os
import tempfile

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import router_setup as rs
from app.services.mikrotik import MockRouterAPI, RouterError

PC, PC_MAC = "192.168.88.10", "AA:AA:AA:AA:AA:01"


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


def factory(host, pc_port="ether2", **mode):
    MockRouterAPI._stores.pop(host, None)
    api = MockRouterAPI(host)
    api.add("/interface/bridge", name="bridge")
    for i in range(1, 6):
        api.add("/interface/ethernet", name=f"ether{i}", **{"default-name": f"ether{i}"})
    for w, band in (("wifi1", "5ghz-a:20mhz"), ("wifi2", "2ghz-n:20mhz")):
        api.add("/interface/wifi", name=w, **{"default-name": w, "security.authentication-types": "wpa2-psk"})
        api.add("/interface/wifi/radio", interface=w, bands=band)
    for p in ("ether2", "ether3", "ether4", "ether5", "wifi1", "wifi2"):
        api.add("/interface/bridge/port", interface=p, bridge="bridge")
    api.add("/interface/list/member", list="WAN", interface="ether1")
    api.add("/interface/list/member", list="LAN", interface="bridge")
    api.add("/ip/address", address="192.168.88.1/24", interface="bridge")
    api.add("/ip/firewall/filter", chain="input", action="drop", **{"in-interface-list": "!LAN"})
    api.add("/ip/firewall/filter", chain="forward", action="fasttrack-connection")
    api.add("/ip/service", name="api")
    api.add("/system/device-mode", mode="home", **{"hotspot": "yes", "container": "yes", **mode})
    api.add("/user/active", name="admin", via="api", address=PC)
    api.add("/ip/arp", address=PC, **{"mac-address": PC_MAC})
    api.add("/interface/bridge/host", **{"mac-address": PC_MAC, "on-interface": pc_port})
    return api


def body(host, **kw):
    return {"host": host, "password": "admin-secret", "site_name": "Auto " + host, "country": "Latvia", **kw}


def test_main_router_is_configured_and_added(c):
    api = factory("10.9.0.1")
    r = c.post("/api/v1/setup/main", json=body("10.9.0.1")).json()
    assert r["ok"], r
    ports = {p["interface"]: p for p in api.list("/interface/bridge/port")}
    assert ports["ether2"]["bridge"] == "bridge"  # the admin's PC is never cut off
    for p in ("ether3", "ether4", "ether5", "wifi1", "wifi2"):
        assert (ports[p]["bridge"], ports[p]["horizon"]) == ("bridge-hotspot", "1")
    w1, w2 = (api.find_one("/interface/wifi", name=n) for n in ("wifi1", "wifi2"))
    assert w1["channel.frequency"] == "5180" and "channel.frequency" not in w2
    for w in (w1, w2):
        assert w["security.authentication-types"] == "" and w["datapath.client-isolation"] == "yes" \
            and w["disabled"] == "no"
    assert api.find_one("/ip/firewall/filter", action="fasttrack-connection")["disabled"] == "yes"
    assert api.find_one("/ip/pool", name="mv-hotspot")["ranges"] == "10.5.48.1-10.5.50.0,10.5.50.2-10.5.51.254"
    assert api.find_one("/ip/hotspot", name="mv-hotspot")["interface"] == "bridge-hotspot"
    assert api.find_one("/ip/service", name="api")["address"] == f"{PC}/32"
    assert api.find_one("/user", name="meshvoucher")["address"] == f"{PC}/32"
    assert api.store["commands"][0]["path"] == "/system/backup/save"  # before anything else
    site = next(s for s in c.get("/api/v1/sites").json() if s["id"] == r["site_id"])
    assert site["lan_subnet"] == "10.5.48.0/22"
    row = next(x for x in c.get("/api/v1/routers").json() if x["id"] == r["router_id"])
    assert (row["username"], row["role"], row["status"]) == ("meshvoucher", "gateway", "online")
    assert "admin-secret" not in c.get("/api/v1/audit").text


def test_running_again_repairs_without_duplicates(c):
    api = factory("10.9.0.2")
    first = c.post("/api/v1/setup/main", json=body("10.9.0.2")).json()
    menus = ("/interface/bridge/port", "/ip/firewall/filter", "/ip/firewall/nat", "/ip/pool", "/ip/dhcp-server",
             "/ip/dhcp-server/network", "/ip/hotspot", "/ip/address", "/user")
    count = {m: len(api.list(m)) for m in menus}
    again = c.post("/api/v1/setup/main", json=body("10.9.0.2", site_id=first["site_id"])).json()
    assert again["ok"] and again["router_id"] == first["router_id"]
    assert {m: len(api.list(m)) for m in menus} == count


def test_guest_access_to_the_server_comes_before_the_drop_rules(c):
    api = factory("10.9.0.3")
    c.post("/api/v1/setup/main", json=body("10.9.0.3", guest_portal=True, portal_port=8780))
    rules = [r.get("comment", "") for r in api.list("/ip/firewall/filter")]
    allow = rules.index("mv-setup:guests-portal")
    assert allow < rules.index("mv-setup:guests-private") and allow < rules.index("mv-setup:guests-server")
    c.post("/api/v1/setup/main", json=body("10.9.0.3"))  # option off again
    assert not api.find_one("/ip/firewall/filter", comment="mv-setup:guests-portal")
    assert not api.find_one("/ip/hotspot/walled-garden/ip", comment="mv-setup:guests-portal")


@pytest.mark.parametrize("prepare, words", [
    (lambda h: factory(h, pc_port="ether4"), "ether4"),
    (lambda h: factory(h, hotspot="no"), "locked"),
    (lambda h: factory(h).add("/ip/hotspot", name="hotspot1", interface="bridge"), "already has a hotspot"),
    (lambda h: factory(h).add("/ip/address", address="10.5.49.7/24", interface="ether1"), "overlaps"),
    (lambda h: factory(h).remove_where("/ip/firewall/filter", chain="input"), "firewall is missing"),
])
def test_unsafe_routers_are_left_alone(c, prepare, words):
    prepare("10.9.0.4")
    api = MockRouterAPI("10.9.0.4")
    before = {k: [dict(r) for r in v] for k, v in api.store.items() if v}
    assert words in " ".join(c.post("/api/v1/setup/check", json=body("10.9.0.4")).json()["problems"])
    assert c.post("/api/v1/setup/main", json=body("10.9.0.4")).status_code == 409
    assert {k: v for k, v in api.store.items() if v} == before


def test_unlock_changes_only_the_hotspot_feature(c):
    api = factory("10.9.0.5", hotspot="no")
    assert c.post("/api/v1/setup/unlock", json=body("10.9.0.5")).status_code == 200
    assert api.store["commands"] == [{"path": "/system/device-mode/update", "hotspot": "yes"}]


def test_failed_step_stops_and_keeps_the_open_wifi_off(c, monkeypatch):
    api = factory("10.9.0.6")
    real = MockRouterAPI.upsert

    def broken(self, path, match, data):
        if path == "/ip/hotspot":
            raise RouterError("boom")
        return real(self, path, match, data)
    monkeypatch.setattr(MockRouterAPI, "upsert", broken)
    r = c.post("/api/v1/setup/main", json=body("10.9.0.6")).json()
    assert not r["ok"] and r["steps"][-1]["error"] == "boom" and "site_id" not in r
    assert {w["disabled"] for w in api.list("/interface/wifi")} == {"yes"}


def test_nodes(c):
    api = factory("10.9.0.7")
    sid = c.post("/api/v1/setup/main", json=body("10.9.0.7", ssid="Cafe $1")).json()["site_id"]
    node = {"site_id": sid, "name": "node-1", "admin_password": 'pa"ss$word'}
    s = c.post("/api/v1/setup/node", json=node)
    assert s.status_code == 200, s.text
    assert r'password="pa\"ss\$word"' in s.text and r'configuration.ssid="Cafe \$1"' in s.text
    assert "station-bridge" not in s.text and "channel.frequency=5220" in s.text
    assert "/ip/hotspot" not in s.text and "/ip/dhcp-server" not in s.text
    assert not api.find_one("/interface/wifi", name="link1")

    w = c.post("/api/v1/setup/node", json={**node, "name": "node-2", "wireless": True}).text
    link = api.find_one("/interface/wifi", name="link1")
    assert link["configuration.hide-ssid"] == "yes" and link["security.passphrase"] in w and "station-bridge" in w
    w3 = c.post("/api/v1/setup/node", json={**node, "name": "node-3", "wireless": True}).text
    assert link["security.passphrase"] in w3  # earlier nodes keep working

    fin = {"site_id": sid, "name": "node-1"}
    assert c.post("/api/v1/setup/node/finish", json=fin).status_code == 502  # not on the network yet
    api.add("/ip/dhcp-server/lease", address="10.5.50.77", dynamic="true",
            **{"host-name": "node-1", "mac-address": "48:8F:5A:00:00:07"})
    r = c.post("/api/v1/setup/node/finish", json=fin).json()
    assert r["ok"] and r["ip"] == "10.5.50.77"
    assert api.find_one("/ip/dhcp-server/lease", address="10.5.50.77")["dynamic"] == "false"
    assert api.find_one("/ip/hotspot/ip-binding", type="bypassed")["mac-address"] == "48:8F:5A:00:00:07"
    assert c.post("/api/v1/setup/node", json=node).status_code == 409  # a running node isn't overwritten


def test_inputs_and_roles(c):
    for bad in ({"guest_address": "8.8.8.8/22"}, {"guest_address": "10.5.48.0/22"}, {"dns_name": "a b"}, {"ssid": "x\ny"}):
        assert c.post("/api/v1/setup/main", json=body("10.9.0.8", **bad)).status_code == 422
    with pytest.raises(ValueError):
        rs.q("a\nb")
    c.post("/api/v1/users", json={"username": "setup_op", "password": "OpPass!123", "role": "operator"})
    tok = c.post("/api/v1/auth/login", json={"username": "setup_op", "password": "OpPass!123"}).json()["access_token"]
    assert c.post("/api/v1/setup/check", json=body("10.9.0.8"),
                  headers={"Authorization": f"Bearer {tok}"}).status_code == 403
    assert "Router Setup" in c.get("/admin/setup").text
