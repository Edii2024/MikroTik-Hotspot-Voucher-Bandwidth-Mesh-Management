"""Device detection: phones get the mobile app, computers and tablets the desktop admin panel."""
import os
import tempfile

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)  # test_api.py may already have configured the shared test DB

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import MOBILE_DIR, app  # noqa: E402

pytestmark = pytest.mark.skipif(not MOBILE_DIR.is_dir(), reason="mobile app not built (cd mobile && npm run build)")

IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
          "Version/18.1 Mobile/15E148 Safari/604.1")
ANDROID_PHONE = ("Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) "
                 "Chrome/131.0.0.0 Mobile Safari/537.36")
ANDROID_TABLET = ("Mozilla/5.0 (Linux; Android 14; SM-X710) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0.0.0 Safari/537.36")
IPAD = ("Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/17.0 Mobile/15E148 Safari/604.1")
WINDOWS = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/131.0.0.0 Safari/537.36")
ELECTRON = WINDOWS + " Electron/33.2.1"


@pytest.fixture()
def c():
    with TestClient(app, follow_redirects=False) as client:
        yield client


def where(c, path, ua, **headers):
    r = c.get(path, headers={"User-Agent": ua, **headers})
    return r.headers.get("location") if r.is_redirect else r.status_code


@pytest.mark.parametrize("ua,expected", [
    (IPHONE, "/m/"), (ANDROID_PHONE, "/m/"),
    (WINDOWS, "/admin/dashboard"), (ELECTRON, "/admin/dashboard"),
    (IPAD, "/admin/dashboard"), (ANDROID_TABLET, "/admin/dashboard"),
])
def test_root_follows_device(c, ua, expected):
    assert where(c, "/", ua) == expected


def test_client_hint_wins_over_user_agent(c):
    assert where(c, "/", WINDOWS, **{"Sec-CH-UA-Mobile": "?1"}) == "/m/"
    assert where(c, "/", ANDROID_PHONE, **{"Sec-CH-UA-Mobile": "?0"}) == "/admin/dashboard"  # "desktop site"


def test_entry_pages_redirect_phones_but_deep_pages_stay(c):
    for path in ("/admin", "/admin/login", "/admin/dashboard"):
        assert where(c, path, IPHONE) == "/m/", path
        assert where(c, path, WINDOWS) in (200, "/admin/dashboard"), path
    assert where(c, "/admin/vouchers", IPHONE) == 200  # direct links to panel pages still work on a phone


def test_switch_is_remembered(c):
    r = c.get("/view/desktop", headers={"User-Agent": IPHONE})
    assert r.headers["location"] == "/admin/dashboard"
    assert "mv_view=desktop" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    assert where(c, "/", IPHONE) == "/admin/dashboard"
    assert where(c, "/admin/dashboard", IPHONE) == 200

    assert c.get("/view/mobile", headers={"User-Agent": WINDOWS}).headers["location"] == "/m/"
    assert where(c, "/admin/login", WINDOWS) == "/m/"

    assert c.get("/view/auto").headers["location"] == "/"
    assert where(c, "/", WINDOWS) == "/admin/dashboard"
    assert where(c, "/", IPHONE) == "/m/"


def test_bad_view_and_caching(c):
    assert c.get("/view/tablet").status_code == 404
    r = c.get("/", headers={"User-Agent": IPHONE})
    assert r.headers["cache-control"] == "no-store" and "User-Agent" in r.headers["vary"]
