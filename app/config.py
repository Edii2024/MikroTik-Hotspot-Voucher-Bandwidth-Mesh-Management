"""Static (boot-time) configuration loaded from environment variables.

Everything an operator may want to change at runtime lives in the database
(see app/services/settings_service.py) and is editable by the super admin.
"""
import os
from functools import lru_cache


class Config:
    APP_NAME: str = os.getenv("MV_APP_NAME", "SuuLink Voucher Wifi")
    SECRET_KEY: str = os.getenv("MV_SECRET_KEY", "change-me-in-production-please-32b")
    DATABASE_URL: str = os.getenv("MV_DATABASE_URL", "sqlite:///./meshvoucher.db")
    JWT_EXPIRE_MINUTES: int = int(os.getenv("MV_JWT_EXPIRE_MINUTES", "720"))
    # "live" talks to real routers, "mock" uses an in-memory RouterOS simulator
    ROUTER_DRIVER: str = os.getenv("MV_ROUTER_DRIVER", "live")
    # Background enforcement loop (activation, expiry, MAC lock); 0 disables
    ENFORCER_INTERVAL: int = int(os.getenv("MV_ENFORCER_INTERVAL", "60"))
    SUPERADMIN_USER: str = os.getenv("MV_SUPERADMIN_USER", "superadmin")
    SUPERADMIN_PASSWORD: str = os.getenv("MV_SUPERADMIN_PASSWORD", "ChangeMe!2026")
    # Origins allowed to call the admin API from another site (empty = same origin only).
    # The public portal endpoints (/api/v1/public/*, /capport/*) always allow any origin,
    # because the router-hosted login page calls them from the router's own address.
    CORS_ORIGINS: list[str] = [o.strip() for o in os.getenv("MV_CORS_ORIGINS", "").split(",") if o.strip()]
    # Reverse proxies whose X-Forwarded-For header is believed (IPs or CIDRs). Anyone else could
    # forge the header to dodge rate limits and bans, or get someone else's IP banned.
    TRUSTED_PROXIES: list[str] = [p.strip() for p in os.getenv("MV_TRUSTED_PROXIES", "127.0.0.1,::1").split(",")
                                  if p.strip()]
    # Uploaded images (logos, portal backgrounds). Keep it on a persistent volume.
    UPLOAD_DIR: str = os.getenv("MV_UPLOAD_DIR", "./data/uploads")
    UPLOAD_MAX_MB: int = int(os.getenv("MV_UPLOAD_MAX_MB", "2"))
    # Automatic and pre-restore backups (zip files). Keep it on a persistent volume.
    BACKUP_DIR: str = os.getenv("MV_BACKUP_DIR", "./data/backups")


@lru_cache
def get_config() -> Config:
    return Config()
