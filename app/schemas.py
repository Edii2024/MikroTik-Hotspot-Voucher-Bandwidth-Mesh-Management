from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
import re

MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
SCHEDULE_RE = re.compile(r"^(\d{1,2}h(\d{1,2}m)?-\d{1,2}h(\d{1,2}m)?)(,(sun|mon|tue|wed|thu|fri|sat))*$")
Role = Literal["super_admin", "admin", "operator", "reseller"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


def _is_web_url(v: str) -> bool:
    from urllib.parse import urlparse
    p = urlparse(v)
    return p.scheme in ("http", "https") and bool(p.netloc)


def norm_mac(v: str) -> str:
    """'aa-bb-cc-dd-ee-ff' -> 'AA:BB:CC:DD:EE:FF'; '' if it isn't a MAC address."""
    v = (v or "").strip().upper().replace("-", ":")
    return v if MAC_RE.match(v) else ""


# ---------- auth / users ----------
class LoginIn(BaseModel):
    username: str
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    username: str


class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str | None = Field(default=None, min_length=8)
    full_name: str = ""
    email: str = ""
    role: Role = "operator"
    is_active: bool = True
    credit: float = 0
    commission_percent: float = Field(default=0, ge=0, le=100)
    allowed_site_ids: list[int] = []


class UserOut(ORM):
    id: int
    username: str
    full_name: str
    email: str
    role: str
    is_active: bool
    credit: float
    commission_percent: float
    allowed_site_ids: list[int]
    created_at: datetime
    last_login: datetime | None


class PasswordChange(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8)


class CreditTopup(BaseModel):
    amount: float


# ---------- sites / routers ----------
class SiteIn(BaseModel):
    name: str
    slug: str = Field(pattern=r"^[a-z0-9-]{2,60}$")
    location: str = ""
    lan_subnet: str = "10.5.50.0/24"
    hotspot_server: str = "all"
    total_download_kbps: int = Field(default=0, ge=0)
    total_upload_kbps: int = Field(default=0, ge=0)
    anti_tether: bool = False
    security_monitoring: bool = True
    capport_enabled: bool = False
    hotspot_login_url: str = Field(default="", max_length=300)
    notes: str = ""

    @field_validator("hotspot_login_url")
    @classmethod
    def check_login_url(cls, v: str) -> str:
        v = (v or "").strip()
        if v and not _is_web_url(v):
            raise ValueError("Must be an http(s) address, e.g. https://wifi.example.com/login")
        return v


class SiteOut(ORM, SiteIn):
    id: int
    fair_share: bool = False
    created_at: datetime


class ProtectionIn(BaseModel):
    anti_tether: bool
    security_monitoring: bool = True


class RouterIn(BaseModel):
    site_id: int
    name: str
    host: str
    port: int = 8728
    use_ssl: bool = False
    username: str
    password: str | None = None
    role: Literal["gateway", "node", "standalone"] = "gateway"
    hotspot_enabled: bool = True
    is_active: bool = True
    mac_address: str = ""  # optional; filled from discovery, used to recognise the device later

    @field_validator("mac_address")
    @classmethod
    def norm_mac(cls, v: str) -> str:
        v = (v or "").strip().upper().replace("-", ":")
        if v and not MAC_RE.match(v):
            raise ValueError("Invalid MAC address (expected AA:BB:CC:DD:EE:FF)")
        return v


class RouterOut(ORM):
    id: int
    site_id: int
    name: str
    host: str
    port: int
    use_ssl: bool
    username: str
    mac_address: str | None = ""
    role: str
    hotspot_enabled: bool
    is_active: bool
    last_seen: datetime | None
    status: str
    model: str
    ros_version: str
    cpu_load: int
    uptime: str
    last_error: str


class PCQIn(BaseModel):
    total_download_kbps: int = Field(gt=0)
    total_upload_kbps: int = Field(gt=0)
    per_user_download_kbps: int = Field(default=0, ge=0)  # cap for traffic without a plan; 0 = equal share
    per_user_upload_kbps: int = Field(default=0, ge=0)
    # nest every plan queue under the site total: leftover bandwidth is lent, congestion is split evenly
    nest_plans: bool = True


# ---------- plans ----------
class PlanIn(BaseModel):
    name: str
    profile_name: str = Field(pattern=r"^[A-Za-z0-9_.-]{2,64}$")
    description: str = ""
    price: float = Field(default=0, ge=0)
    download_kbps: int = Field(default=2048, ge=0)
    upload_kbps: int = Field(default=1024, ge=0)
    burst_download_kbps: int = Field(default=0, ge=0)
    burst_upload_kbps: int = Field(default=0, ge=0)
    burst_threshold_percent: int = Field(default=75, ge=1, le=100)
    burst_time_s: int = Field(default=8, ge=1, le=3600)
    priority: int = Field(default=8, ge=1, le=8)
    min_download_kbps: int = Field(default=0, ge=0)
    min_upload_kbps: int = Field(default=0, ge=0)
    time_limit_minutes: int = Field(default=0, ge=0)
    data_limit_mb: int = Field(default=0, ge=0)
    validity_hours: int = Field(default=24, ge=0)
    shared_users: int = Field(default=1, ge=1, le=100)
    lock_to_device: bool = True
    idle_timeout: str = "5m"
    address_list: str = ""
    color: str = "#3c8dbc"
    show_on_portal: bool = True
    sort_order: int = Field(default=0, ge=-9999, le=9999)
    badge: str = Field(default="", max_length=30)
    portal_site_ids: list[int] = []  # [] = shown on every site
    is_active: bool = True

    @field_validator("portal_site_ids", mode="before")
    @classmethod
    def none_is_all(cls, v):
        return v or []


class PlanOut(ORM, PlanIn):
    id: int
    created_at: datetime
    rate_limit: str | None = None


class PlanPortalIn(BaseModel):
    """Portal-only presentation of a package - no router sync needed."""
    show_on_portal: bool | None = None
    badge: str | None = Field(default=None, max_length=30)
    description: str | None = None
    color: str | None = None
    portal_site_ids: list[int] | None = None
    sort_order: int | None = Field(default=None, ge=-9999, le=9999)


class ReorderIn(BaseModel):
    ids: list[int] = Field(min_length=1)


# ---------- vouchers ----------
class VoucherGenerate(BaseModel):
    site_id: int
    plan_id: int
    quantity: int = Field(ge=1, le=5000)
    note: str = ""
    prefix: str | None = None
    code_length: int | None = Field(default=None, ge=4, le=24)
    same_password: bool | None = None  # password == code (single-field login)


class VoucherOut(ORM):
    id: int
    code: str
    password: str
    site_id: int
    plan_id: int
    batch_id: int | None
    status: str
    price: float
    mac_address: str
    last_ip: str
    bytes_in: int
    bytes_out: int
    uptime_seconds: int
    synced: bool
    sync_error: str
    created_at: datetime
    activated_at: datetime | None
    expires_at: datetime | None


class VoucherUpdate(BaseModel):
    status: Literal["unused", "active", "expired", "disabled"] | None = None
    mac_address: str | None = None
    extend_hours: int | None = Field(default=None, ge=1)


class BulkAction(BaseModel):
    ids: list[int]
    action: Literal["disable", "enable", "delete", "resync", "reset_mac"]


class BatchOut(ORM):
    id: int
    site_id: int
    plan_id: int
    created_by: int
    quantity: int
    note: str
    total_value: float
    created_at: datetime


# ---------- devices ----------
class DeviceIn(BaseModel):
    site_id: int
    mac_address: str
    label: str = ""
    device_type: Literal["phone", "laptop", "tv", "cctv", "pos", "iot", "server", "ap", "other"] = "other"
    action: Literal["allow", "block", "limit"] = "limit"
    ip_address: str = ""
    download_kbps: int = Field(default=0, ge=0)
    upload_kbps: int = Field(default=0, ge=0)
    burst_download_kbps: int = Field(default=0, ge=0)
    burst_upload_kbps: int = Field(default=0, ge=0)
    min_download_kbps: int = Field(default=0, ge=0)
    min_upload_kbps: int = Field(default=0, ge=0)
    priority: int = Field(default=8, ge=1, le=8)
    schedule: str = ""
    is_active: bool = True

    @field_validator("mac_address")
    @classmethod
    def norm_mac(cls, v: str) -> str:
        v = v.strip().upper().replace("-", ":")
        if not MAC_RE.match(v):
            raise ValueError("Invalid MAC address (expected AA:BB:CC:DD:EE:FF)")
        return v

    @field_validator("schedule")
    @classmethod
    def check_schedule(cls, v: str) -> str:
        v = v.strip().lower()
        if v and not SCHEDULE_RE.match(v):
            raise ValueError("Schedule must look like '8h-18h,mon,tue' (RouterOS queue time)")
        return v


class DeviceOut(ORM, DeviceIn):
    id: int
    synced: bool
    sync_error: str
    created_at: datetime


# ---------- portal ----------
class PortalThemeIn(BaseModel):
    title: str = "Welcome to our WiFi"
    subtitle: str = "Enter your voucher code to connect"
    logo_url: str = ""
    background_url: str = ""
    primary_color: str = "#0d6efd"
    background_color: str = "#0f172a"
    text_color: str = "#ffffff"
    layout: Literal["card", "split", "minimal"] = "card"
    login_mode: Literal["voucher", "userpass"] = "voucher"
    show_plans: bool = True
    show_status_check: bool = True
    terms_text: str = ""
    require_terms: bool = True
    terms_version: str = Field(default="1", min_length=1, max_length=20)
    privacy_url: str = Field(default="", max_length=500)
    support_phone: str = ""
    support_whatsapp: str = ""
    announcement: str = ""
    custom_css: str = ""
    custom_footer_html: str = ""
    language: str = "en"

    @field_validator("privacy_url")
    @classmethod
    def check_privacy_url(cls, v: str) -> str:
        """An http(s) address, or a file on the router's hotspot folder (e.g. privacy.html)."""
        v = (v or "").strip()
        if v and not (_is_web_url(v) or re.fullmatch(r"[A-Za-z0-9_\-./]+\.html?", v)):
            raise ValueError("Use an http(s) address or a hotspot file name like privacy.html")
        return v


class PortalThemeOut(ORM, PortalThemeIn):
    id: int
    site_id: int | None


class BlockIn(BaseModel):
    site_id: int | None = None
    scope: Literal["hotspot", "router", "portal", "panel"] = "hotspot"
    mac_address: str = ""
    ip_address: str = ""
    reason: str = Field(default="Blocked by admin", max_length=200)
    minutes: int = Field(default=60, ge=0, le=525600)  # 0 = until removed

    @field_validator("mac_address")
    @classmethod
    def norm_mac(cls, v: str) -> str:
        v = v.strip().upper().replace("-", ":")
        if v and not MAC_RE.match(v):
            raise ValueError("Invalid MAC address (expected AA:BB:CC:DD:EE:FF)")
        return v

    @field_validator("ip_address")
    @classmethod
    def check_ip(cls, v: str) -> str:
        import ipaddress
        v = v.strip()
        if v:
            ipaddress.ip_address(v)
        return v


class VoucherStatusIn(BaseModel):
    code: str = Field(min_length=3, max_length=40)
    mac: str = Field(default="", max_length=32)  # from the router redirect; lets bans target one device


class ConsentIn(BaseModel):
    mac: str = Field(default="", max_length=32)
    ip: str = Field(default="", max_length=64)
    username: str = Field(default="", max_length=64)
    terms_version: str = Field(default="", max_length=20)
    language: str = Field(default="", max_length=10)
