"""Dynamic settings: a typed registry of keys the super admin can edit at runtime.

The admin panel renders its Settings page straight from SETTINGS_SCHEMA, so
adding a new key here makes it appear in the UI with no front-end changes.
"""
from typing import Any

from sqlalchemy.orm import Session

from app.models import Setting

SETTINGS_SCHEMA: dict[str, dict[str, Any]] = {
    # --- branding
    "company_name":       {"group": "Branding", "type": "string", "default": "SuuLink Voucher Wifi", "label": "Company name"},
    "company_logo_url":   {"group": "Branding", "type": "string", "default": "", "widget": "image", "label": "Logo (panel + tickets)"},
    "currency":           {"group": "Branding", "type": "string", "default": "GMD", "label": "Currency code"},
    "timezone":           {"group": "Branding", "type": "string", "default": "Africa/Banjul", "label": "Time zone"},
    "panel_skin":         {"group": "Branding", "type": "select", "default": "dark", "options": ["dark", "light"], "label": "Admin sidebar theme"},
    # --- vouchers
    "voucher_code_length":  {"group": "Vouchers", "type": "int", "default": 8, "min": 4, "max": 24, "label": "Code length"},
    "voucher_charset":      {"group": "Vouchers", "type": "select", "default": "alnum_upper", "options": ["numeric", "alpha_upper", "alnum_upper", "alnum_mixed"], "label": "Code characters"},
    "voucher_prefix":       {"group": "Vouchers", "type": "string", "default": "", "label": "Code prefix"},
    "voucher_exclude_ambiguous": {"group": "Vouchers", "type": "bool", "default": True, "label": "Exclude ambiguous characters (0/O, 1/I/L)"},
    "voucher_same_password": {"group": "Vouchers", "type": "bool", "default": True, "label": "Password equals code (one-field login)"},
    "voucher_delete_after_expiry_days": {"group": "Vouchers", "type": "int", "default": 30, "min": 0, "max": 3650, "label": "Purge expired vouchers after N days (0 = never)"},
    "ticket_footer_text":   {"group": "Vouchers", "type": "string", "default": "Thank you for choosing us", "label": "Printed ticket footer"},
    "tickets_per_row":      {"group": "Vouchers", "type": "int", "default": 4, "min": 1, "max": 8, "label": "Printed tickets per row"},
    # --- network / enforcement
    "enforce_validity":     {"group": "Network", "type": "bool", "default": True, "label": "Expire vouchers by validity (wall clock after first login)"},
    "auto_sync_on_create":  {"group": "Network", "type": "bool", "default": True, "label": "Push vouchers to routers immediately"},
    "kick_on_expiry":       {"group": "Network", "type": "bool", "default": True, "label": "Disconnect active session when voucher expires"},
    "remove_expired_from_router": {"group": "Network", "type": "bool", "default": True, "label": "Remove expired users from router"},
    "default_idle_timeout": {"group": "Network", "type": "string", "default": "5m", "label": "Default idle timeout"},
    "router_timeout_s":     {"group": "Network", "type": "int", "default": 8, "min": 2, "max": 60, "label": "Router API timeout (s)"},
    # --- reports
    "report_sample_minutes": {"group": "Reports", "type": "int", "default": 5, "min": 1, "max": 60, "label": "Record router health (CPU, memory, users online) every N minutes"},
    "report_sample_retention_days": {"group": "Reports", "type": "int", "default": 180, "min": 7, "max": 1825, "label": "Keep router health history for N days (sales history is kept forever)"},
    "report_usage_retention_days": {"group": "Reports", "type": "int", "default": 365, "min": 7, "max": 1825, "label": "Keep hourly bandwidth history for N days"},
    "report_financial_role": {"group": "Reports", "type": "select", "default": "reseller", "options": ["reseller", "operator", "admin", "super_admin"], "label": "Lowest role that can open the Financial report (resellers only see their own sales)"},
    "report_bandwidth_role": {"group": "Reports", "type": "select", "default": "operator", "options": ["reseller", "operator", "admin", "super_admin"], "label": "Lowest role that can open the Bandwidth report (resellers only see their own vouchers)"},
    "report_network_role": {"group": "Reports", "type": "select", "default": "operator", "options": ["reseller", "operator", "admin", "super_admin"], "label": "Lowest role that can open the Network report"},
    # --- portal
    "portal_public_base_url": {"group": "Portal", "type": "string", "default": "", "label": "Public URL of this server (for external portal redirect)"},
    "portal_rate_limit_per_min": {"group": "Portal", "type": "int", "default": 20, "min": 1, "max": 600, "label": "Status-check requests per device per minute"},
    "capport_server_address": {"group": "Portal", "type": "string", "default": "", "label": "This server's IP as seen from the routers (VPN address) - lets the Captive Portal API (RFC 8908) recognise each phone"},
    # --- backup
    "auto_backup_enabled":  {"group": "Backup", "type": "bool", "default": True, "label": "Automatic daily backup"},
    "backup_keep":          {"group": "Backup", "type": "int", "default": 14, "min": 1, "max": 365, "label": "Automatic backups to keep"},
    # --- privacy
    "consent_retention_days": {"group": "Privacy", "type": "int", "default": 365, "min": 1, "max": 3650, "label": "Keep terms-of-use acceptance records for N days"},
    # --- security
    "login_max_attempts":   {"group": "Security", "type": "int", "default": 5, "min": 1, "max": 50, "label": "Admin login attempts before lockout"},
    "login_lockout_minutes": {"group": "Security", "type": "int", "default": 15, "min": 1, "max": 1440, "label": "Lockout duration (min)"},
    "reseller_requires_credit": {"group": "Security", "type": "bool", "default": True, "label": "Resellers must have credit to generate vouchers"},
    # --- protection (detection & automatic response)
    "sec_tether_action":    {"group": "Protection", "type": "select", "default": "kick", "options": ["log", "kick", "block", "disable_voucher"], "label": "When a device shares its WiFi (tethering)"},
    "sec_block_minutes":    {"group": "Protection", "type": "int", "default": 60, "min": 1, "max": 43200, "label": "Automatic block duration (min)"},
    "sec_hotspot_fail_threshold": {"group": "Protection", "type": "int", "default": 8, "min": 2, "max": 200, "label": "Wrong voucher codes per device (10 min) before blocking"},
    "sec_router_fail_threshold": {"group": "Protection", "type": "int", "default": 5, "min": 2, "max": 200, "label": "Failed router logins (Winbox/SSH/API) per IP before alert"},
    "sec_auto_blacklist":   {"group": "Protection", "type": "bool", "default": True, "label": "Auto-block IPs attacking router logins"},
    "sec_portal_fail_threshold": {"group": "Protection", "type": "int", "default": 10, "min": 3, "max": 500, "label": "Unknown codes in the portal balance checker per device (10 min) before blocking"},
    "sec_portal_ip_fail_threshold": {"group": "Protection", "type": "int", "default": 100, "min": 10, "max": 10000, "label": "Unknown codes per public IP (10 min) before blocking the whole IP (a site behind NAT shares one IP)"},
    "sec_conn_limit":       {"group": "Protection", "type": "int", "default": 300, "min": 50, "max": 10000, "label": "New TCP connections per client flagged as a flood"},
    "sec_detect_portscan":  {"group": "Protection", "type": "bool", "default": True, "label": "Detect port scans"},
    "sec_usage_anomaly":    {"group": "Protection", "type": "bool", "default": True, "label": "Alert when a voucher goes faster than its plan (limit bypass)"},
    "sec_event_retention_days": {"group": "Protection", "type": "int", "default": 30, "min": 1, "max": 3650, "label": "Keep security events for N days"},
}


def _coerce(key: str, value: Any) -> Any:
    spec = SETTINGS_SCHEMA[key]
    t = spec["type"]
    if t == "int":
        value = int(value)
        if "min" in spec and value < spec["min"] or "max" in spec and value > spec["max"]:
            raise ValueError(f"{key} must be between {spec.get('min')} and {spec.get('max')}")
    elif t == "bool":
        value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
    elif t == "select":
        if value not in spec["options"]:
            raise ValueError(f"{key} must be one of {spec['options']}")
    else:
        value = str(value)
    return value


def get_setting(db: Session, key: str) -> Any:
    row = db.get(Setting, key)
    if row is not None:
        return row.value
    return SETTINGS_SCHEMA[key]["default"]


def get_all(db: Session) -> dict[str, Any]:
    stored = {s.key: s.value for s in db.query(Setting).all()}
    return {k: stored.get(k, spec["default"]) for k, spec in SETTINGS_SCHEMA.items()}


def update_many(db: Session, values: dict[str, Any]) -> dict[str, Any]:
    errors = {}
    for key, raw in values.items():
        if key not in SETTINGS_SCHEMA:
            errors[key] = "unknown setting"
            continue
        try:
            val = _coerce(key, raw)
        except (ValueError, TypeError) as e:
            errors[key] = str(e)
            continue
        row = db.get(Setting, key)
        if row:
            row.value = val
        else:
            db.add(Setting(key=key, value=val))
    if errors:
        db.rollback()
        raise ValueError(errors)
    db.commit()
    return get_all(db)
