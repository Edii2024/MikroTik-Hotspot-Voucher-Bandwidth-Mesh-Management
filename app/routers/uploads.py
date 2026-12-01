"""Image uploads for logos and portal backgrounds.

Files are stored in MV_UPLOAD_DIR under a random name and served at /uploads/<name>.
The returned URL is saved in the usual *_url fields, so pasting an external URL still works.
The file type is decided from the file's first bytes, never from the client's name or
Content-Type, and SVG is refused because it can carry scripts.
"""
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile

from app.config import get_config
from app.deps import client_ip, require_role
from app.database import get_db
from app.models import User
from app.services import audit

router = APIRouter(prefix="/api/v1/uploads", tags=["uploads"])
UPLOAD_PREFIX = "/uploads/"


def upload_dir() -> Path:
    d = Path(get_config().UPLOAD_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def sniff_image(head: bytes) -> str | None:
    """Return a file extension for PNG/JPEG/GIF/WebP/ICO data, else None."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:4] == b"\x00\x00\x01\x00":
        return "ico"
    return None


def local_upload_path(url: str) -> Path | None:
    """Map a '/uploads/<name>' URL to its file on disk (None for external URLs or missing files)."""
    if not url or not url.startswith(UPLOAD_PREFIX):
        return None
    name = url[len(UPLOAD_PREFIX):]
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    p = upload_dir() / name
    return p if p.is_file() else None


@router.post("/image", status_code=201)
async def upload_image(request: Request, file: UploadFile = File(...), db=Depends(get_db),
                       user: User = Depends(require_role("admin"))):
    limit = get_config().UPLOAD_MAX_MB * 1024 * 1024
    data = await file.read(limit + 1)
    if not data:
        raise HTTPException(422, "Empty file")
    if len(data) > limit:
        raise HTTPException(413, f"Image too large (max {get_config().UPLOAD_MAX_MB} MB)")
    ext = sniff_image(data[:16])
    if not ext:
        raise HTTPException(415, "Use a PNG, JPG, GIF, WebP or ICO image (SVG is not allowed)")
    name = f"{uuid.uuid4().hex}.{ext}"
    (upload_dir() / name).write_bytes(data)
    audit.log(db, user, "upload.image", name, {"original": (file.filename or "")[:120], "bytes": len(data)},
              client_ip(request))
    return {"url": UPLOAD_PREFIX + name, "bytes": len(data)}
