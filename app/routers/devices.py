"""Per-device bandwidth management (by MAC address)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import client_ip, require_role
from app.models import DevicePolicy, User
from app.schemas import DeviceIn, DeviceOut
from app.services import audit, sync

router = APIRouter(prefix="/api/v1/devices", tags=["devices"])

# Ready-made profiles the panel offers as one-click presets
PRESETS = {
    "cctv":   {"label": "CCTV camera", "device_type": "cctv", "action": "limit", "download_kbps": 512,
               "upload_kbps": 4096, "min_upload_kbps": 2048, "priority": 2},
    "pos":    {"label": "POS / payment terminal", "device_type": "pos", "action": "limit", "download_kbps": 1024,
               "upload_kbps": 1024, "min_download_kbps": 256, "min_upload_kbps": 256, "priority": 1},
    "staff":  {"label": "Staff laptop (office hours)", "device_type": "laptop", "action": "limit",
               "download_kbps": 10240, "upload_kbps": 4096, "burst_download_kbps": 20480, "priority": 3,
               "schedule": "8h-18h,mon,tue,wed,thu,fri"},
    "tv":     {"label": "Smart TV / streaming", "device_type": "tv", "action": "limit", "download_kbps": 8192,
               "upload_kbps": 512, "priority": 6},
    "iot":    {"label": "IoT / sensor", "device_type": "iot", "action": "limit", "download_kbps": 256,
               "upload_kbps": 256, "priority": 5},
    "vip":    {"label": "VIP unlimited", "device_type": "phone", "action": "allow"},
    "block":  {"label": "Blocked device", "device_type": "other", "action": "block"},
}


@router.get("/presets")
def presets(_: User = Depends(require_role("operator"))):
    return PRESETS


@router.get("", response_model=list[DeviceOut])
def list_devices(site_id: int | None = None, db: Session = Depends(get_db),
                 _: User = Depends(require_role("operator"))):
    q = db.query(DevicePolicy).order_by(DevicePolicy.id.desc())
    if site_id:
        q = q.filter(DevicePolicy.site_id == site_id)
    return q.all()


@router.post("", response_model=DeviceOut, status_code=201)
def create_device(body: DeviceIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("admin"))):
    if db.query(DevicePolicy).filter(DevicePolicy.site_id == body.site_id,
                                     DevicePolicy.mac_address == body.mac_address).first():
        raise HTTPException(409, "A policy already exists for this MAC in this site")
    if body.action == "limit" and not (body.download_kbps and body.upload_kbps):
        raise HTTPException(422, "Limit policies need download and upload speeds")
    d = DevicePolicy(**body.model_dump())
    db.add(d)
    db.commit()
    sync.sync_device(db, d)
    audit.log(db, user, "device.create", d.mac_address, {"action": d.action}, client_ip(request))
    return d


@router.put("/{device_id}", response_model=DeviceOut)
def update_device(device_id: int, body: DeviceIn, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("admin"))):
    d = db.get(DevicePolicy, device_id)
    if not d:
        raise HTTPException(404, "Device not found")
    sync.sync_device(db, d, delete=True)  # remove old objects first (MAC may change)
    for k, v in body.model_dump().items():
        setattr(d, k, v)
    db.commit()
    sync.sync_device(db, d)
    audit.log(db, user, "device.update", d.mac_address, ip=client_ip(request))
    return d


@router.delete("/{device_id}")
def delete_device(device_id: int, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("admin"))):
    d = db.get(DevicePolicy, device_id)
    if not d:
        raise HTTPException(404, "Device not found")
    sync.sync_device(db, d, delete=True)
    db.delete(d)
    db.commit()
    audit.log(db, user, "device.delete", d.mac_address, ip=client_ip(request))
    return {"ok": True}


@router.post("/{device_id}/sync", response_model=DeviceOut)
def resync_device(device_id: int, db: Session = Depends(get_db), _: User = Depends(require_role("operator"))):
    d = db.get(DevicePolicy, device_id)
    if not d:
        raise HTTPException(404, "Device not found")
    sync.sync_device(db, d)
    return d
