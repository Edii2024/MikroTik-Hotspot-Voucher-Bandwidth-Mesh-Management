"""Backup and restore of all data (database rows + uploaded images) as one zip file.

The format is database-neutral JSON, so a backup taken on the web server (PostgreSQL)
restores on the desktop app (SQLite) and the other way round.

    manifest.json   format/version, creation time, key fingerprint, row counts
    data.json       {table: [row, ...]} for every table
    uploads/<name>  uploaded logos and portal backgrounds

Router passwords are stored encrypted with this server's MV_SECRET_KEY. A backup restored
on a server with the same key needs nothing else. To move routers to a server with a
different key (web -> desktop, new install), give a backup password: the router passwords
are then also stored encrypted with that password and re-encrypted on restore.
"""
import base64
import io
import json
import os
import re
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy import DateTime, Integer, func, select, text
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (registers every table on Base.metadata)
from app.config import get_config
from app.database import Base
from app.models import utcnow
from app.routers.uploads import sniff_image, upload_dir
from app.security import decrypt_secret, encrypt_secret
from app.services.mikrotik import PASSWORD_UNREADABLE

FORMAT = "suulink-voucher-backup"
VERSION = 1
MAX_UNCOMPRESSED = 1024 * 1024 * 1024  # zip-bomb guard: 1 GB of content at most
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}$")
BACKUP_NAME = re.compile(r"^(auto|manual|pre-restore)-\d{8}-\d{6}\.zip$")
KDF_ITERATIONS = 600_000


class BackupError(ValueError):
    pass


def backup_dir() -> Path:
    d = Path(get_config().BACKUP_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def key_fingerprint() -> str:
    """Identifies the secret key without revealing it (same key -> router passwords still decrypt)."""
    digest = hashes.Hash(hashes.SHA256())
    digest.update(b"mv-backup-fingerprint:" + get_config().SECRET_KEY.encode())
    return digest.finalize().hex()[:16]


def _password_fernet(password: str, salt: bytes) -> Fernet:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=KDF_ITERATIONS)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(password.encode())))


def _json_default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    raise TypeError(f"Cannot serialise {type(o).__name__}")


# ---------------------------------------------------------------- create
def create_backup(db: Session, password: str = "") -> bytes:
    data: dict[str, list[dict]] = {}
    for table in Base.metadata.sorted_tables:
        order = [c for c in table.primary_key.columns]
        rows = db.execute(select(table).order_by(*order)).mappings().all()
        data[table.name] = [dict(r) for r in rows]

    manifest = {
        "format": FORMAT, "version": VERSION, "created_at": utcnow().isoformat() + "Z",
        "app": get_config().APP_NAME, "database": db.get_bind().dialect.name,
        "key_fingerprint": key_fingerprint(),
        "counts": {name: len(rows) for name, rows in data.items()},
    }
    if password:
        salt = os.urandom(16)
        f = _password_fernet(password, salt)
        router_secrets = {}
        for r in data.get("routers", []):
            try:
                router_secrets[str(r["id"])] = f.encrypt(decrypt_secret(r["password_enc"]).encode()).decode()
            except Exception:  # unreadable already (e.g. key changed earlier) - nothing to carry over
                continue
        manifest["router_secrets"] = {"salt": base64.b64encode(salt).decode(), "iterations": KDF_ITERATIONS,
                                      "items": router_secrets}

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
        z.writestr("data.json", json.dumps(data, default=_json_default, separators=(",", ":")))
        for p in sorted(upload_dir().iterdir()):
            if p.is_file() and SAFE_NAME.match(p.name):
                z.write(p, f"uploads/{p.name}")
    return buf.getvalue()


def save_backup(db: Session, kind: str) -> Path:
    """Write a backup into the backup folder (kind: auto | manual | pre-restore)."""
    name = f"{kind}-{utcnow().strftime('%Y%m%d-%H%M%S')}.zip"
    path = backup_dir() / name
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(create_backup(db))
    tmp.replace(path)
    return path


def prune(kind: str, keep: int) -> None:
    files = sorted(backup_dir().glob(f"{kind}-*.zip"), key=lambda p: p.name, reverse=True)
    for old in files[max(keep, 1):]:
        old.unlink(missing_ok=True)


def list_backups() -> list[dict]:
    out = []
    for p in sorted(backup_dir().glob("*.zip"), key=lambda p: p.name, reverse=True):
        if BACKUP_NAME.match(p.name):
            st = p.stat()
            out.append({"name": p.name, "kind": p.name.rsplit("-", 2)[0],
                        "bytes": st.st_size,  # naive UTC, like every other timestamp in the API
                        "created_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).replace(tzinfo=None).isoformat()})
    return out


def stored_backup(name: str) -> Path:
    if not BACKUP_NAME.match(name):
        raise BackupError("Unknown backup")
    p = backup_dir() / name
    if not p.is_file():
        raise BackupError("Unknown backup")
    return p


def auto_backup_due(hours: int = 24) -> bool:
    latest = max((p.stat().st_mtime for p in backup_dir().glob("auto-*.zip")), default=0)
    return (datetime.now().timestamp() - latest) >= hours * 3600


# ---------------------------------------------------------------- restore
def _read(blob: bytes) -> tuple[dict, dict, dict[str, bytes]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise BackupError("Not a backup file (expected a .zip made by this app)")
    with z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNCOMPRESSED:
            raise BackupError("Backup is too large")
        names = set(z.namelist())
        if not {"manifest.json", "data.json"} <= names:
            raise BackupError("Not a backup file (manifest.json or data.json missing)")
        try:
            manifest = json.loads(z.read("manifest.json"))
            data = json.loads(z.read("data.json"))
        except ValueError:
            raise BackupError("Backup file is damaged")
        if manifest.get("format") != FORMAT:
            raise BackupError("Not a backup file made by this app")
        if int(manifest.get("version", 0)) > VERSION:
            raise BackupError("This backup was made by a newer version of the app - update first")
        if not isinstance(data, dict):
            raise BackupError("Backup file is damaged")
        files: dict[str, bytes] = {}
        for n in names:
            if not n.startswith("uploads/") or n.endswith("/"):
                continue
            fname = n[len("uploads/"):]
            content = z.read(n)
            ext = sniff_image(content[:16])
            # Only real images under safe names: /uploads is served from this origin, so an
            # .html or .svg file smuggled into a backup would be stored XSS.
            if SAFE_NAME.match(fname) and ext and fname.lower().endswith("." + ext):
                files[fname] = content
    return manifest, data, files


def _convert(table, row: dict) -> dict:
    out = {}
    for col in table.columns:
        if col.name not in row:
            continue
        v = row[col.name]
        if v is not None and isinstance(col.type, DateTime) and isinstance(v, str):
            v = datetime.fromisoformat(v.removesuffix("Z"))
        out[col.name] = v
    return out


def _router_passwords(manifest: dict, data: dict, password: str) -> tuple[dict[int, str] | None, int]:
    """New password_enc per router id (None = same key, keep all), and how many routers need a new password."""
    routers = data.get("routers") or []
    if not routers or manifest.get("key_fingerprint") == key_fingerprint():
        return None, 0
    rs = manifest.get("router_secrets")
    if not rs:
        return {}, len(routers)
    if not password:
        raise BackupError("This backup is protected with a backup password - enter it to restore router passwords")
    f = _password_fernet(password, base64.b64decode(rs["salt"]))
    out = {}
    try:
        for rid, token in (rs.get("items") or {}).items():
            out[int(rid)] = encrypt_secret(f.decrypt(token.encode()).decode())
    except InvalidToken:
        raise BackupError("Wrong backup password")
    return out, len(routers) - len(out)


def restore_backup(db: Session, blob: bytes, password: str = "") -> dict:
    manifest, data, files = _read(blob)
    new_secrets, need_password = _router_passwords(manifest, data, password)  # fails before anything changes

    tables = Base.metadata.sorted_tables
    conn = db.connection()
    try:
        for table in reversed(tables):
            conn.execute(table.delete())
        restored = {}
        for table in tables:
            rows = [_convert(table, r) for r in (data.get(table.name) or []) if isinstance(r, dict)]
            if table.name == "routers" and new_secrets is not None:
                for r in rows:
                    if r.get("id") in new_secrets:
                        r["password_enc"] = new_secrets[r["id"]]
                    else:  # flag it right away instead of waiting for the next poll to fail
                        r["status"], r["last_error"] = "offline", PASSWORD_UNREADABLE
            for i in range(0, len(rows), 500):
                conn.execute(table.insert(), rows[i:i + 500])
            restored[table.name] = len(rows)
        if conn.dialect.name == "postgresql":  # explicit ids were inserted: move the sequences past them
            for table in tables:
                pk = list(table.primary_key.columns)
                if len(pk) == 1 and isinstance(pk[0].type, Integer) and pk[0].autoincrement in (True, "auto"):
                    top = conn.execute(select(func.max(pk[0]))).scalar()
                    conn.execute(text("SELECT setval(pg_get_serial_sequence(:t, :c), :v, :called)"),
                                 {"t": table.name, "c": pk[0].name, "v": top or 1, "called": top is not None})
        db.commit()
    except Exception as e:
        db.rollback()
        raise BackupError(f"Restore failed, nothing was changed: {e.__class__.__name__}: {str(e)[:200]}")

    for fname, content in files.items():
        (upload_dir() / fname).write_bytes(content)
    return {"ok": True, "tables": restored, "uploads": len(files), "created_at": manifest.get("created_at"),
            "routers_need_password": need_password}
