"""Backup / restore, token binding to the username, and the favicon."""
import io
import json
import os
import tempfile
import zipfile

for _k, _v in dict(MV_DATABASE_URL=f"sqlite:///{tempfile.NamedTemporaryFile(suffix='.db', delete=False).name}",
                   MV_ROUTER_DRIVER="mock", MV_ENFORCER_INTERVAL="0", MV_SUPERADMIN_USER="root",
                   MV_SUPERADMIN_PASSWORD="RootPass!123", MV_UPLOAD_DIR=tempfile.mkdtemp(prefix="mv-up-")).items():
    os.environ.setdefault(_k, _v)  # test_api.py may already have configured the shared test DB

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Plan, Router, User  # noqa: E402
from app.routers.uploads import upload_dir  # noqa: E402
from app.security import create_token, decrypt_secret  # noqa: E402
from app.services import backup  # noqa: E402

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as client:
        tok = client.post("/api/v1/auth/login", json={"username": "root", "password": "RootPass!123"}).json()
        client.headers["Authorization"] = f"Bearer {tok['access_token']}"
        yield client


@pytest.fixture(scope="module")
def env(c):
    site = c.post("/api/v1/sites", json={"name": "Backup Bay", "slug": "backup-bay", "lan_subnet": "10.7.0.0/24"}).json()
    gw = c.post("/api/v1/routers", json={"site_id": site["id"], "name": "BK-GW", "host": "10.7.0.1",
                                         "username": "api", "password": "Router-Secret-1", "role": "gateway"}).json()
    plan = c.post("/api/v1/plans", json={"name": "BK 1h", "profile_name": "bk1h", "price": 3,
                                         "download_kbps": 1024, "upload_kbps": 512}).json()
    c.post("/api/v1/vouchers/generate", json={"site_id": site["id"], "plan_id": plan["id"], "quantity": 3})
    img = c.post("/api/v1/uploads/image", files={"file": ("logo.png", PNG, "image/png")}).json()
    return {"site": site, "gw": gw, "plan": plan, "img": img["url"].rsplit("/", 1)[1]}


def download(c, password=""):
    r = c.post("/api/v1/backup/download", json={"password": password})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    return r.content


def restore(c, blob, password=""):
    return c.post("/api/v1/backup/restore", files={"file": ("b.zip", blob, "application/zip")},
                  data={"password": password})


def router_password(router_id):
    with SessionLocal() as db:
        return decrypt_secret(db.get(Router, router_id).password_enc)


def test_backup_contents(c, env):
    with zipfile.ZipFile(io.BytesIO(download(c))) as z:
        manifest = json.loads(z.read("manifest.json"))
        data = json.loads(z.read("data.json"))
        assert f"uploads/{env['img']}" in z.namelist()
    assert manifest["format"] == backup.FORMAT and manifest["key_fingerprint"] == backup.key_fingerprint()
    assert "router_secrets" not in manifest  # no password -> router passwords only in their encrypted form
    assert any(r["name"] == "BK-GW" for r in data["routers"])
    assert "Router-Secret-1" not in json.dumps(data)


def test_roundtrip_replaces_data(c, env):
    blob = download(c)
    c.post("/api/v1/plans", json={"name": "After backup", "profile_name": "after", "price": 1,
                                  "download_kbps": 512, "upload_kbps": 256})
    (upload_dir() / env["img"]).unlink()

    r = restore(c, blob)
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["routers_need_password"] == 0 and res["uploads"] >= 1
    assert res["safety_backup"].startswith("pre-restore-")
    with SessionLocal() as db:
        names = {p.name for p in db.query(Plan).all()}
    assert "BK 1h" in names and "After backup" not in names
    assert (upload_dir() / env["img"]).read_bytes() == PNG
    assert router_password(env["gw"]["id"]) == "Router-Secret-1"
    # Same account (id + username) after the restore: the session keeps working, ids still increment.
    assert c.get("/api/v1/backup/files").status_code == 200
    assert c.post("/api/v1/plans", json={"name": "New after restore", "profile_name": "nar", "price": 1,
                                         "download_kbps": 512, "upload_kbps": 256}).status_code in (200, 201)


def test_portable_router_passwords(c, env, monkeypatch):
    blob = download(c, password="Move-It-2026")
    snapshot = download(c)
    # Simulate restoring on another install (different MV_SECRET_KEY)
    monkeypatch.setattr(backup, "key_fingerprint", lambda: "another-server")
    assert "password" in restore(c, blob).json()["detail"]
    assert restore(c, blob, "wrong-password").json()["detail"] == "Wrong backup password"
    r = restore(c, blob, "Move-It-2026")
    assert r.status_code == 200 and r.json()["routers_need_password"] == 0
    assert router_password(env["gw"]["id"]) == "Router-Secret-1"
    # Without a backup password the routers come back, flagged for a new password
    r = restore(c, snapshot)
    assert r.status_code == 200 and r.json()["routers_need_password"] >= 1
    with SessionLocal() as db:  # flagged at once, with instructions, not only on the next poll
        gw = db.get(Router, env["gw"]["id"])
        assert gw.status == "offline" and "enter its password again" in gw.last_error


def test_short_backup_password_rejected(c):
    assert c.post("/api/v1/backup/download", json={"password": "short"}).status_code == 422


def test_bad_files_rejected(c, env):
    assert restore(c, b"not a zip").status_code == 422
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps({"format": "something-else"}))
        z.writestr("data.json", "{}")
    assert restore(c, buf.getvalue()).status_code == 422
    with SessionLocal() as db:  # nothing was wiped
        assert db.query(Plan).filter(Plan.name == "BK 1h").count() == 1


def test_only_images_restored_to_uploads(c, env):
    src = zipfile.ZipFile(io.BytesIO(download(c)))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in src.namelist():
            z.writestr(n, src.read(n))
        z.writestr("uploads/evil.html", "<script>alert(1)</script>")
        z.writestr("uploads/fake.png", "<script>alert(1)</script>")
        z.writestr("uploads/../escape.png", PNG)
    assert restore(c, buf.getvalue()).status_code == 200
    for bad in ("evil.html", "fake.png"):
        assert not (upload_dir() / bad).exists()
    assert not (upload_dir().parent / "escape.png").exists()


def test_stored_backups(c):
    item = c.post("/api/v1/backup/files").json()
    assert item["name"].startswith("manual-")
    names = [b["name"] for b in c.get("/api/v1/backup/files").json()["items"]]
    assert item["name"] in names
    r = c.get(f"/api/v1/backup/files/{item['name']}")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert c.get("/api/v1/backup/files/..%2F..%2Fmeshvoucher.db").status_code == 404
    assert c.delete(f"/api/v1/backup/files/{item['name']}").status_code == 200
    assert c.get(f"/api/v1/backup/files/{item['name']}").status_code == 404


def test_backup_requires_super_admin(c):
    r = c.post("/api/v1/users", json={"username": "bk-admin", "password": "AdminPass!123", "role": "admin"})
    assert r.status_code in (200, 201), r.text
    tok = c.post("/api/v1/auth/login", json={"username": "bk-admin", "password": "AdminPass!123"}).json()
    h = {"Authorization": f"Bearer {tok['access_token']}"}
    assert c.post("/api/v1/backup/download", json={}, headers=h).status_code == 403
    assert c.get("/api/v1/backup/files", headers=h).status_code == 403


def test_token_bound_to_username(c):
    with SessionLocal() as db:
        root = db.query(User).filter(User.username == "root").one()
    forged = create_token(root.id, "super_admin", "someone-else")  # same id, different account
    assert c.get("/api/v1/backup/files", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_favicon(c):
    r = c.get("/favicon.ico")
    assert r.status_code == 200 and r.headers["content-type"] == "image/x-icon"
    assert c.get("/static/icons/icon.svg").status_code == 200
    assert 'rel="icon"' in c.get("/admin/login").text
