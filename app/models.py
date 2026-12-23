"""Database models.

Domain overview
---------------
Site          A physical location / mesh network (e.g. "Serrekunda Market").
Router        A MikroTik device in a site. role = gateway | node | standalone.
              Gateways (and standalone) run the hotspot and receive vouchers;
              nodes are mesh members that are monitored (signal, neighbours, load).
Plan          A sellable package = bandwidth profile + quotas + validity + price.
              Synced to every hotspot router as /ip/hotspot/user/profile.
VoucherBatch  A generated lot of vouchers (for printing / reseller accounting).
Voucher       One ticket. Synced as /ip/hotspot/user. Lifecycle:
              unused -> active (first login) -> expired | disabled.
DevicePolicy  Per-MAC rule: allow (bypass), block, or limit (own queue with
              speeds, priority, burst and time-of-day schedule).
PortalTheme   Branding + content for the captive portal of a site.
Setting       Dynamic key/value configuration editable by the super admin.
SecurityEvent Detected abnormality / attack (tethering, cloned MAC, brute force...).
BlockedHost   Temporary block pushed to routers (MAC on hotspot, IP on firewall).
ConsentRecord Terms-of-use acceptance on the captive portal (version, device, time).
AuditLog      Who did what, when.
SaleRecord    Permanent sales ledger: one row per voucher activation (price, plan, seller,
              usage). Survives the voucher purge, so financial reports never lose history.
RouterSample  Router health over time (online, CPU, memory, users online), recorded by
              the enforcement loop every few minutes for the network reports.
UsageRecord   Traffic per voucher per hour: the growth of its byte counters between enforcement
              passes, so bandwidth reports count data on the hour it was used.
"""
from datetime import datetime, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(128), default="")
    email: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(128))
    # super_admin | admin | operator | reseller
    role: Mapped[str] = mapped_column(String(20), default="operator")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    credit: Mapped[float] = mapped_column(Float, default=0.0)          # reseller wallet
    commission_percent: Mapped[float] = mapped_column(Float, default=0.0)
    allowed_site_ids: Mapped[list] = mapped_column(JSON, default=list)  # [] = all sites
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Site(Base):
    __tablename__ = "sites"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    location: Mapped[str] = mapped_column(String(200), default="")
    lan_subnet: Mapped[str] = mapped_column(String(50), default="10.5.50.0/24")
    hotspot_server: Mapped[str] = mapped_column(String(64), default="all")
    total_download_kbps: Mapped[int] = mapped_column(Integer, default=0)  # WAN capacity for PCQ
    total_upload_kbps: Mapped[int] = mapped_column(Integer, default=0)
    # Smart fair-share: plan queues are nested under the site total, so idle capacity is
    # lent to whoever needs it and a congested link is split evenly (no reserved/wasted bandwidth).
    fair_share: Mapped[bool] = mapped_column(Boolean, default=False)
    # Anti-tethering: TTL=1 towards clients, so a phone re-sharing its WiFi/hotspot can't forward.
    anti_tether: Mapped[bool] = mapped_column(Boolean, default=False)
    # Detection rules + log analysis (tethering, floods, scans, login attacks).
    security_monitoring: Mapped[bool] = mapped_column(Boolean, default=True)
    # RFC 8910/8908: announce the Captive Portal API to clients via DHCP option 114, so
    # modern phones learn "sign-in needed / 2h left" without HTTP interception.
    capport_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # The router's login address (e.g. https://wifi.example.com/login). Used as the
    # RFC 8908 user-portal-url and as the login target when the portal is opened directly.
    hotspot_login_url: Mapped[str] = mapped_column(String(300), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    routers: Mapped[list["Router"]] = relationship(back_populates="site", cascade="all, delete-orphan")


class Router(Base):
    __tablename__ = "routers"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"))
    name: Mapped[str] = mapped_column(String(100))
    host: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer, default=8728)
    use_ssl: Mapped[bool] = mapped_column(Boolean, default=False)
    username: Mapped[str] = mapped_column(String(64))
    password_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted
    role: Mapped[str] = mapped_column(String(20), default="gateway")  # gateway|node|standalone
    hotspot_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # cached health
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="unknown")  # online|offline|unknown
    model: Mapped[str] = mapped_column(String(100), default="")
    ros_version: Mapped[str] = mapped_column(String(50), default="")
    cpu_load: Mapped[int] = mapped_column(Integer, default=0)
    uptime: Mapped[str] = mapped_column(String(50), default="")
    last_error: Mapped[str] = mapped_column(Text, default="")
    last_log_seq: Mapped[int] = mapped_column(Integer, default=0)  # last /log entry already analysed
    mac_address: Mapped[str] = mapped_column(String(32), default="")  # set when added from discovery
    site: Mapped[Site] = relationship(back_populates="routers")


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    profile_name: Mapped[str] = mapped_column(String(64), unique=True)  # name on the router
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[float] = mapped_column(Float, default=0.0)
    # bandwidth (kbps). upload = client->internet (router "rx")
    download_kbps: Mapped[int] = mapped_column(Integer, default=2048)
    upload_kbps: Mapped[int] = mapped_column(Integer, default=1024)
    burst_download_kbps: Mapped[int] = mapped_column(Integer, default=0)
    burst_upload_kbps: Mapped[int] = mapped_column(Integer, default=0)
    burst_threshold_percent: Mapped[int] = mapped_column(Integer, default=75)
    burst_time_s: Mapped[int] = mapped_column(Integer, default=8)
    priority: Mapped[int] = mapped_column(Integer, default=8)  # 1 highest .. 8 lowest
    min_download_kbps: Mapped[int] = mapped_column(Integer, default=0)  # guaranteed (limit-at)
    min_upload_kbps: Mapped[int] = mapped_column(Integer, default=0)
    # quotas
    time_limit_minutes: Mapped[int] = mapped_column(Integer, default=0)  # online time, 0 = unlimited
    data_limit_mb: Mapped[int] = mapped_column(Integer, default=0)       # 0 = unlimited
    validity_hours: Mapped[int] = mapped_column(Integer, default=24)     # wall clock after 1st login
    shared_users: Mapped[int] = mapped_column(Integer, default=1)        # simultaneous devices
    lock_to_device: Mapped[bool] = mapped_column(Boolean, default=True)  # bind MAC on 1st login
    idle_timeout: Mapped[str] = mapped_column(String(20), default="5m")
    address_list: Mapped[str] = mapped_column(String(64), default="")    # for firewall/mangle QoS
    color: Mapped[str] = mapped_column(String(20), default="#3c8dbc")
    show_on_portal: Mapped[bool] = mapped_column(Boolean, default=True)
    # captive portal presentation (managed in the Portal Designer)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)          # lower first, then price
    badge: Mapped[str] = mapped_column(String(30), default="")            # e.g. "Popular", "Best value"
    portal_site_ids: Mapped[list | None] = mapped_column(JSON, default=list, nullable=True)  # [] = every site
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def on_portal_of(self, site_id: int | None) -> bool:
        return bool(self.is_active and self.show_on_portal and
                    (site_id is None or not self.portal_site_ids or site_id in self.portal_site_ids))


class VoucherBatch(Base):
    __tablename__ = "voucher_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"))
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(String(200), default="")
    total_value: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Voucher(Base):
    __tablename__ = "vouchers"
    __table_args__ = (UniqueConstraint("code", name="uq_voucher_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), index=True)
    password: Mapped[str] = mapped_column(String(40))
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"))
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("voucher_batches.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="unused", index=True)  # unused|active|expired|disabled
    price: Mapped[float] = mapped_column(Float, default=0.0)
    mac_address: Mapped[str] = mapped_column(String(32), default="")
    last_ip: Mapped[str] = mapped_column(String(64), default="")
    bytes_in: Mapped[int] = mapped_column(Integer, default=0)
    bytes_out: Mapped[int] = mapped_column(Integer, default=0)
    uptime_seconds: Mapped[int] = mapped_column(Integer, default=0)
    synced: Mapped[bool] = mapped_column(Boolean, default=False)
    sync_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    plan: Mapped[Plan] = relationship()
    site: Mapped[Site] = relationship()


class DevicePolicy(Base):
    __tablename__ = "device_policies"
    __table_args__ = (UniqueConstraint("site_id", "mac_address", name="uq_site_mac"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"))
    mac_address: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(100), default="")
    device_type: Mapped[str] = mapped_column(String(30), default="other")  # phone|laptop|tv|cctv|pos|iot|server|other
    action: Mapped[str] = mapped_column(String(10), default="limit")  # allow|block|limit
    ip_address: Mapped[str] = mapped_column(String(64), default="")    # static IP; looked up from DHCP if blank
    download_kbps: Mapped[int] = mapped_column(Integer, default=0)
    upload_kbps: Mapped[int] = mapped_column(Integer, default=0)
    burst_download_kbps: Mapped[int] = mapped_column(Integer, default=0)
    burst_upload_kbps: Mapped[int] = mapped_column(Integer, default=0)
    min_download_kbps: Mapped[int] = mapped_column(Integer, default=0)
    min_upload_kbps: Mapped[int] = mapped_column(Integer, default=0)
    priority: Mapped[int] = mapped_column(Integer, default=8)
    schedule: Mapped[str] = mapped_column(String(100), default="")  # RouterOS queue time e.g. "8h-18h,mon,tue,wed,thu,fri"
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    synced: Mapped[bool] = mapped_column(Boolean, default=False)
    sync_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PortalTheme(Base):
    __tablename__ = "portal_themes"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id"), nullable=True, unique=True)  # null = default
    title: Mapped[str] = mapped_column(String(120), default="Welcome to our WiFi")
    subtitle: Mapped[str] = mapped_column(String(200), default="Enter your voucher code to connect")
    logo_url: Mapped[str] = mapped_column(String(500), default="")
    background_url: Mapped[str] = mapped_column(String(500), default="")
    primary_color: Mapped[str] = mapped_column(String(20), default="#0d6efd")
    background_color: Mapped[str] = mapped_column(String(20), default="#0f172a")
    text_color: Mapped[str] = mapped_column(String(20), default="#ffffff")
    layout: Mapped[str] = mapped_column(String(20), default="card")  # card|split|minimal
    login_mode: Mapped[str] = mapped_column(String(20), default="voucher")  # voucher|userpass
    show_plans: Mapped[bool] = mapped_column(Boolean, default=True)
    show_status_check: Mapped[bool] = mapped_column(Boolean, default=True)
    terms_text: Mapped[str] = mapped_column(Text, default="By connecting you agree to fair use of this network.")
    require_terms: Mapped[bool] = mapped_column(Boolean, default=True)
    # Bump when the terms change: each acceptance is recorded with the version shown.
    terms_version: Mapped[str] = mapped_column(String(20), default="1")
    privacy_url: Mapped[str] = mapped_column(String(500), default="")  # privacy notice (walled garden!)
    support_phone: Mapped[str] = mapped_column(String(50), default="")
    support_whatsapp: Mapped[str] = mapped_column(String(50), default="")
    announcement: Mapped[str] = mapped_column(Text, default="")
    custom_css: Mapped[str] = mapped_column(Text, default="")
    custom_footer_html: Mapped[str] = mapped_column(Text, default="")
    language: Mapped[str] = mapped_column(String(10), default="en")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SecurityEvent(Base):
    """An abnormality or attack. Repeats of the same thing within an hour bump `count`."""
    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    router_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="warning")  # info|warning|critical
    source_ip: Mapped[str] = mapped_column(String(64), default="")
    mac_address: Mapped[str] = mapped_column(String(32), default="")
    username: Mapped[str] = mapped_column(String(64), default="")  # voucher code / login name
    message: Mapped[str] = mapped_column(Text, default="")
    action: Mapped[str] = mapped_column(String(120), default="")   # what was done automatically
    count: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open|resolved
    first_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class BlockedHost(Base):
    """Temporary block. hotspot = ip-binding blocked (MAC), router = firewall blacklist, portal = this server."""
    __tablename__ = "blocked_hosts"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scope: Mapped[str] = mapped_column(String(10), default="hotspot")  # hotspot|router|portal
    mac_address: Mapped[str] = mapped_column(String(32), default="")
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    reason: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(64), default="system")
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # None = until removed


class ConsentRecord(Base):
    """Proof that a device accepted the portal terms (which version, when, with which voucher)."""
    __tablename__ = "consent_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    mac_address: Mapped[str] = mapped_column(String(32), default="", index=True)
    client_ip: Mapped[str] = mapped_column(String(64), default="")   # LAN address reported by the router
    seen_ip: Mapped[str] = mapped_column(String(64), default="")     # address this server saw
    username: Mapped[str] = mapped_column(String(64), default="")    # voucher code / login name
    terms_version: Mapped[str] = mapped_column(String(20), default="")
    language: Mapped[str] = mapped_column(String(10), default="")
    accepted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    username: Mapped[str] = mapped_column(String(64), default="system")
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(200), default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    ip: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class SaleRecord(Base):
    """One voucher activation. No foreign keys on purpose: the row outlives the voucher, plan, site
    or seller it names, and keeps their names so old reports still read correctly."""
    __tablename__ = "sale_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    code: Mapped[str] = mapped_column(String(40), default="")
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    site_name: Mapped[str] = mapped_column(String(100), default="")
    plan_id: Mapped[int] = mapped_column(Integer, index=True)
    plan_name: Mapped[str] = mapped_column(String(100), default="")
    seller_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # who generated the batch
    seller_name: Mapped[str] = mapped_column(String(64), default="")
    seller_role: Mapped[str] = mapped_column(String(20), default="")
    price: Mapped[float] = mapped_column(Float, default=0.0)
    commission: Mapped[float] = mapped_column(Float, default=0.0)  # reseller's share, fixed at activation
    mac_address: Mapped[str] = mapped_column(String(32), default="")
    bytes_in: Mapped[int] = mapped_column(BigInteger, default=0)   # client upload
    bytes_out: Mapped[int] = mapped_column(BigInteger, default=0)  # client download
    uptime_seconds: Mapped[int] = mapped_column(Integer, default=0)
    activated_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class RouterSample(Base):
    __tablename__ = "router_samples"
    id: Mapped[int] = mapped_column(primary_key=True)
    router_id: Mapped[int] = mapped_column(Integer, index=True)
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    online: Mapped[bool] = mapped_column(Boolean, default=False)
    cpu: Mapped[int] = mapped_column(Integer, default=0)          # %
    memory: Mapped[int] = mapped_column(Integer, default=0)       # % used
    users: Mapped[int] = mapped_column(Integer, default=0)        # hotspot sessions online


class UsageRecord(Base):
    """Data one voucher used in one hour (naive UTC, on the hour). No foreign keys, like SaleRecord:
    the row outlives the voucher. site/plan/seller are copied so reports filter without joins."""
    __tablename__ = "usage_records"
    __table_args__ = (UniqueConstraint("voucher_id", "hour", name="uq_usage_voucher_hour"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    voucher_id: Mapped[int] = mapped_column(Integer, index=True)
    hour: Mapped[datetime] = mapped_column(DateTime, index=True)
    site_id: Mapped[int] = mapped_column(Integer, index=True)
    plan_id: Mapped[int] = mapped_column(Integer, index=True)
    seller_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    bytes_in: Mapped[int] = mapped_column(BigInteger, default=0)   # client upload
    bytes_out: Mapped[int] = mapped_column(BigInteger, default=0)  # client download
