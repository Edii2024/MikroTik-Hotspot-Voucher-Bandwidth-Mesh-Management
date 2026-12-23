"""Backup & restore (super admin only: a backup contains every user, router and voucher)."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, require_role
from app.models import User, utcnow
from app.services import audit, backup

router = APIRouter(prefix="/api/v1/backup", tags=["backup"])
MAX_UPLOAD = 512 * 1024 * 1024
PRE_RESTORE_KEEP = 10


class BackupRequest(BaseModel):
    password: str = ""


def _check_password(pw: str) -> str:
    if pw and len(pw) < 8:
        raise HTTPException(422, "Backup password must be at least 8 characters")
    return pw


def _restore(db: Session, blob: bytes, password: str, user: User, request: Request, source: str) -> dict:
    # Validate before touching anything, then keep a copy of the current data in case this was a mistake.
    try:
        backup._read(blob)
    except backup.BackupError as e:
        raise HTTPException(422, str(e))
    safety = backup.save_backup(db, "pre-restore")
    backup.prune("pre-restore", PRE_RESTORE_KEEP)
    try:
        result = backup.restore_backup(db, blob, password)
    except backup.BackupError as e:
        raise HTTPException(422, str(e))
    result["safety_backup"] = safety.name
    # The audit table was replaced too; record the restore in the restored data.
    audit.log(db, None, "backup.restore", source,
              {"by": user.username, "safety_backup": safety.name, "tables": result["tables"]}, client_ip(request))
    return result


@router.post("/download")
def download_backup(body: BackupRequest, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_role("super_admin"))):
    """A fresh backup of everything as a zip. With a password, router passwords can move to another server."""
    blob = backup.create_backup(db, _check_password(body.password))
    audit.log(db, user, "backup.download", "", {"bytes": len(blob), "portable": bool(body.password)},
              client_ip(request))
    name = f"suulink-backup-{utcnow().strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(blob, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/restore")
async def restore_upload(request: Request, file: UploadFile = File(...), password: str = Form(""),
                         db: Session = Depends(get_db), user: User = Depends(require_role("super_admin"))):
    """Replace ALL current data with the uploaded backup. A copy of the current data is saved first."""
    blob = await file.read(MAX_UPLOAD + 1)
    if len(blob) > MAX_UPLOAD:
        raise HTTPException(413, "Backup file too large")
    return _restore(db, blob, password, user, request, (file.filename or "upload")[:120])


@router.get("/files")
def list_files(_: User = Depends(require_role("super_admin"))):
    """Backups stored on this server: automatic, manual and pre-restore safety copies."""
    return {"folder": str(backup.backup_dir().resolve()), "items": backup.list_backups()}


@router.post("/files", status_code=201)
def create_file(request: Request, db: Session = Depends(get_db), user: User = Depends(require_role("super_admin"))):
    path = backup.save_backup(db, "manual")
    audit.log(db, user, "backup.create", path.name, ip=client_ip(request))
    return next(b for b in backup.list_backups() if b["name"] == path.name)


@router.get("/files/{name}")
def get_file(name: str, _: User = Depends(require_role("super_admin"))):
    try:
        path = backup.stored_backup(name)
    except backup.BackupError as e:
        raise HTTPException(404, str(e))
    return FileResponse(path, media_type="application/zip", filename=f"suulink-{name}",
                        headers={"Cache-Control": "no-store"})


@router.delete("/files/{name}")
def delete_file(name: str, request: Request, db: Session = Depends(get_db),
                user: User = Depends(require_role("super_admin"))):
    try:
        backup.stored_backup(name).unlink()
    except backup.BackupError as e:
        raise HTTPException(404, str(e))
    audit.log(db, user, "backup.delete", name, ip=client_ip(request))
    return {"ok": True}


@router.post("/files/{name}/restore")
def restore_file(name: str, body: BackupRequest, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(require_role("super_admin"))):
    try:
        blob = backup.stored_backup(name).read_bytes()
    except backup.BackupError as e:
        raise HTTPException(404, str(e))
    return _restore(db, blob, body.password, user, request, name)
