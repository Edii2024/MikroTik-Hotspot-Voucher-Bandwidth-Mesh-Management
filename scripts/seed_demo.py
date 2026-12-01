"""Populate a demo database (use with MV_ROUTER_DRIVER=mock to try the panel without hardware).

    MV_ROUTER_DRIVER=mock python -m scripts.seed_demo
"""
import random
from datetime import timedelta

from app.config import get_config
from app.database import SessionLocal
from app.main import bootstrap
from app.models import DevicePolicy, Plan, PortalTheme, Router, Site, User, utcnow
from app.security import encrypt_secret
from app.services import sync
from app.services.mikrotik import MockRouterAPI
from app.services.vouchers import generate_batch

PLANS = [
    dict(name="1 Hour Lite", profile_name="hour-2m", price=10, download_kbps=2048, upload_kbps=1024, validity_hours=1,
         time_limit_minutes=60, color="#17a2b8"),
    dict(name="1 Day Standard", profile_name="day-5m", price=25, download_kbps=5120, upload_kbps=2048,
         burst_download_kbps=10240, burst_upload_kbps=4096, validity_hours=24, data_limit_mb=3072, color="#007bff"),
    dict(name="7 Days Plus", profile_name="week-10m", price=150, download_kbps=10240, upload_kbps=4096,
         burst_download_kbps=20480, validity_hours=168, data_limit_mb=20480, shared_users=2, priority=5, color="#28a745"),
    dict(name="30 Days Business", profile_name="month-20m", price=500, download_kbps=20480, upload_kbps=8192,
         min_download_kbps=4096, min_upload_kbps=2048, validity_hours=720, shared_users=3, priority=3, color="#6f42c1"),
]


def main():
    assert get_config().ROUTER_DRIVER == "mock", "Run with MV_ROUTER_DRIVER=mock"
    bootstrap()
    db = SessionLocal()
    admin = db.query(User).filter(User.role == "super_admin").first()
    site = Site(name="Serrekunda Market Mesh", slug="serrekunda", location="Serrekunda, The Gambia",
                lan_subnet="10.5.50.0/24", total_download_kbps=102400, total_upload_kbps=40960)
    site2 = Site(name="Kololi Beach Cafe", slug="kololi", location="Kololi", lan_subnet="10.6.0.0/24")
    db.add_all([site, site2])
    db.commit()
    routers = [
        Router(site_id=site.id, name="GW-Main", host="10.10.0.1", username="api", password_enc=encrypt_secret("x"), role="gateway"),
        Router(site_id=site.id, name="Node-North", host="10.10.0.2", username="api", password_enc=encrypt_secret("x"), role="node", hotspot_enabled=False),
        Router(site_id=site.id, name="Node-South", host="10.10.0.3", username="api", password_enc=encrypt_secret("x"), role="node", hotspot_enabled=False),
        Router(site_id=site2.id, name="Cafe-hAP", host="10.20.0.1", username="api", password_enc=encrypt_secret("x"), role="standalone"),
    ]
    db.add_all(routers)
    db.commit()
    for r in routers:
        sync.refresh_router(db, r)
    gw = MockRouterAPI("10.10.0.1")
    for i, (h, ident, mac) in enumerate([("10.10.0.2", "mock-10.10.0.2", "DC:2C:6E:00:00:02"), ("10.10.0.3", "mock-10.10.0.3", "DC:2C:6E:00:00:03")]):
        gw.add("/ip/neighbor", identity=ident, address=h, board="cAP ax", **{"mac-address": mac, "interface": "wifi-mesh"})
        gw.add("/interface/wifi/registration-table", interface="wifi-mesh", signal=str(-58 - i * 11),
               uptime="2d3h", **{"mac-address": mac, "tx-rate": "866.7Mbps", "rx-rate": "780Mbps"})
    MockRouterAPI("10.10.0.3").add("/ip/neighbor", identity="Unknown-AP", address="10.10.0.9", board="RB951",
                                   **{"mac-address": "4C:5E:0C:11:22:33", "interface": "ether2"})

    plans = [Plan(**p) for p in PLANS]
    db.add_all(plans)
    db.commit()
    db.add(PortalTheme(site_id=None, title="Serrekunda Free-Roam WiFi", subtitle="Fast internet across the whole market",
                       primary_color="#f97316", background_color="#0b1220", support_phone="+220 700 0000",
                       support_whatsapp="2207000000", announcement="New: 7-day plan now with 2 devices!"))
    db.commit()

    random.seed(7)
    now = utcnow()
    for plan, qty in zip(plans, (30, 40, 15, 6)):
        _, vs = generate_batch(db, admin, site, plan, qty, note="Demo stock")
        sync.sync_vouchers(db, vs)
        for v in vs[: qty // 2]:
            mac = ":".join(f"{random.randint(0, 255):02X}" for _ in range(6))
            gw.simulate_login(v.code, mac, f"10.5.50.{random.randint(10, 250)}", uptime=f"{random.randint(5, 300)}m",
                              bytes_in=random.randint(2, 80) * 1048576, bytes_out=random.randint(20, 900) * 1048576)
    sync.enforce_all(db)
    # spread activations over the last two weeks for nicer charts
    from app.models import Voucher
    for v in db.query(Voucher).filter(Voucher.activated_at.is_not(None)).all():
        v.activated_at = now - timedelta(days=random.randint(0, 13), hours=random.randint(0, 20))
        v.expires_at = v.activated_at + timedelta(hours=v.plan.validity_hours) if v.plan.validity_hours else None
    db.commit()
    gw.add("/ip/dhcp-server/lease", **{"mac-address": "00:11:22:33:44:55", "address": "10.5.50.200"})
    for d in [DevicePolicy(site_id=site.id, mac_address="00:11:22:33:44:55", label="Gate CCTV", device_type="cctv",
                           action="limit", download_kbps=512, upload_kbps=4096, min_upload_kbps=2048, priority=2),
              DevicePolicy(site_id=site.id, mac_address="00:11:22:33:44:66", label="Manager phone", device_type="phone",
                           action="allow"),
              DevicePolicy(site_id=site.id, mac_address="00:11:22:33:44:77", label="Abuser", action="block")]:
        db.add(d)
        db.commit()
        sync.sync_device(db, d)
    db.add(User(username="shop1", full_name="Market Kiosk", role="reseller", credit=1000, commission_percent=15,
                password_hash=admin.password_hash))
    db.commit()
    print("Demo data ready.")


if __name__ == "__main__":
    main()
