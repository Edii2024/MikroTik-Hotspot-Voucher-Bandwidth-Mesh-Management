import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import get_config
from app.database import SessionLocal, ensure_schema
from app.deps import is_https
from app.models import User
from app.routers import admin, auth, backup as backup_router, devices, network, plans, portal, reports as reports_router, \
    security, setup, uploads, users, vouchers
from app.security import hash_password
from app.services import backup, reports, sync
from app.services.settings_service import get_setting
from app.templating import BASE, templates

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("meshvoucher")
cfg = get_config()

PANEL_PAGES = {
    "dashboard": "Dashboard", "reports": "Reports", "vouchers": "Vouchers", "plans": "Plans & Bandwidth", "sites": "Sites & Routers",
    "setup": "Router Setup",
    "mesh": "Mesh Monitor", "devices": "Device Policies", "sessions": "Live Sessions", "security": "Security Center",
    "portal": "Portal Designer",
    "users": "Users & Resellers", "settings": "System Settings", "audit": "Audit Log",
    "guide": "User Guide",
}


def bootstrap() -> None:
    ensure_schema()
    with SessionLocal() as db:
        if not db.query(User).filter(User.role == "super_admin").first():
            db.add(User(username=cfg.SUPERADMIN_USER, full_name="Super Admin", role="super_admin",
                        password_hash=hash_password(cfg.SUPERADMIN_PASSWORD)))
            db.commit()
            log.warning("Created super admin '%s' - change the password after first login!", cfg.SUPERADMIN_USER)
        reports.backfill_ledger(db)  # activations from before the sales ledger existed
        reports.backfill_usage(db)   # bandwidth history starts from the usage already recorded


async def enforcer_loop() -> None:
    while True:
        await asyncio.sleep(cfg.ENFORCER_INTERVAL)
        try:
            def run():
                with SessionLocal() as db:
                    return sync.enforce_all(db)
            res = await asyncio.to_thread(run)
            log.info("enforcer: %s", res)
        except Exception:
            log.exception("enforcer failed")


async def backup_loop() -> None:
    """Daily automatic backup into MV_BACKUP_DIR (checked hourly, first check a minute after start)."""
    await asyncio.sleep(60)
    while True:
        try:
            def run():
                with SessionLocal() as db:
                    if not get_setting(db, "auto_backup_enabled") or not backup.auto_backup_due():
                        return None
                    path = backup.save_backup(db, "auto")
                    backup.prune("auto", int(get_setting(db, "backup_keep")))
                    return path.name
            name = await asyncio.to_thread(run)
            if name:
                log.info("automatic backup: %s", name)
        except Exception:
            log.exception("automatic backup failed")
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(_: FastAPI):
    bootstrap()
    # Background jobs follow MV_ENFORCER_INTERVAL: 0 (tests, read-only replicas) disables them all.
    tasks = [asyncio.create_task(enforcer_loop()), asyncio.create_task(backup_loop())] \
        if cfg.ENFORCER_INTERVAL > 0 else []
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(title=f"{cfg.APP_NAME} API", version="1.0.0", lifespan=lifespan,
              description="MikroTik hotspot voucher, bandwidth and mesh management API.",
              docs_url=None, redoc_url=None)  # served below from local files, so they work offline


@app.get("/docs", include_in_schema=False)
def swagger_docs():
    return get_swagger_ui_html(openapi_url=app.openapi_url, title=f"{app.title} - docs",
                               swagger_js_url="/static/vendor/swagger/swagger-ui-bundle.js",
                               swagger_css_url="/static/vendor/swagger/swagger-ui.css",
                               swagger_favicon_url="/static/icons/favicon-32.png")


@app.get("/redoc", include_in_schema=False)
def redoc_docs():
    return get_redoc_html(openapi_url=app.openapi_url, title=f"{app.title} - ReDoc",
                          redoc_js_url="/static/vendor/redoc/redoc.standalone.js", redoc_favicon_url="/static/icons/favicon-32.png",
                          with_google_fonts=False)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(BASE / "static" / "icons" / "favicon.ico", media_type="image/x-icon",
                        headers={"Cache-Control": "public, max-age=604800"})
if cfg.CORS_ORIGINS:  # admin API from other origins only when explicitly configured
    app.add_middleware(CORSMiddleware, allow_origins=cfg.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
app.mount("/uploads", StaticFiles(directory=str(uploads.upload_dir())), name="uploads")
# Mobile PWA (built from mobile/ with `npm run build`); same origin as the API, so no CORS is needed.
MOBILE_DIR = BASE / "mobile"
if MOBILE_DIR.is_dir():
    app.mount("/m", StaticFiles(directory=str(MOBILE_DIR), html=True), name="mobile")

PUBLIC_CORS_PREFIXES = ("/api/v1/public/", "/capport/")
# Every admin asset is served from /static/vendor (scripts/vendor_assets.py), so the panel works
# fully offline and the browser may load nothing from other origins.
CSP_ADMIN = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
             "font-src 'self' data:; img-src 'self' data: blob: https:; connect-src 'self'; frame-src 'self'; "
             "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'")
# Captive portal: self-contained page; logos may be external, the login form posts to the router.
CSP_PORTAL = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
              "img-src * data: blob:; font-src * data:; connect-src 'self' http: https:; form-action http: https:; "
              "frame-ancestors 'self'; base-uri 'self'; object-src 'none'")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    path = request.url.path
    public = path.startswith(PUBLIC_CORS_PREFIXES)
    if public and request.method == "OPTIONS":  # CORS preflight from the router-hosted login page
        response = Response(status_code=204)
    else:
        response = await call_next(request)
    h = response.headers
    if public:
        # Called from the router's own address (hosted login page); no cookies are involved.
        h["Access-Control-Allow-Origin"] = "*"
        h["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        h["Access-Control-Allow-Headers"] = "Content-Type"
        h["Access-Control-Max-Age"] = "600"
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
    if is_https(request):
        h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if path.startswith("/admin"):
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Content-Security-Policy", CSP_ADMIN)
    elif path.startswith("/portal/"):
        h.setdefault("X-Frame-Options", "SAMEORIGIN")  # the Portal Designer previews it in a frame
        h.setdefault("Content-Security-Policy", CSP_PORTAL)
        h.setdefault("Cache-Control", "no-store")
    elif path.startswith("/uploads/"):
        h["Cache-Control"] = "public, max-age=31536000, immutable"  # names are random, never reused
    elif path.startswith("/m/"):
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob: https:; "
                     "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'")
        # hashed bundles never change; the shell and service worker must be revalidated to pick up new builds
        h["Cache-Control"] = ("public, max-age=31536000, immutable" if path.startswith("/m/assets/")
                              else "no-cache")
    return response


@app.get("/m", include_in_schema=False)
def mobile_root():
    return RedirectResponse("/m/")


for r in (auth, users, network, plans, vouchers, devices, admin, portal, uploads, security, backup_router,
          reports_router, setup):
    app.include_router(r.router)


# ---------------- device detection: phones get the mobile app, computers and tablets the admin panel
MOBILE_UA = ("iphone", "ipod", "android", "mobile", "windows phone", "opera mini", "blackberry")
TABLET_UA = ("ipad", "tablet", "kindle", "silk/")  # big screens: the full panel works well there
VIEW_COOKIE = "mv_view"  # remembered choice: mobile | desktop (absent = auto-detect)
VIEW_HOME = {"mobile": "/m/", "desktop": "/admin/dashboard"}


def is_mobile_device(request: Request) -> bool:
    hint = request.headers.get("sec-ch-ua-mobile")  # Chromium client hint (HTTPS/localhost only)
    if hint in ("?0", "?1"):
        return hint == "?1"
    ua = request.headers.get("user-agent", "").lower()
    if any(k in ua for k in TABLET_UA):
        return False
    # Android tablets omit "Mobile" from their user agent; Android phones always include it.
    if "android" in ua and "mobile" not in ua:
        return False
    return any(k in ua for k in MOBILE_UA)


def preferred_view(request: Request) -> str:
    if not MOBILE_DIR.is_dir():
        return "desktop"
    choice = request.cookies.get(VIEW_COOKIE)
    if choice in VIEW_HOME:
        return choice
    return "mobile" if is_mobile_device(request) else "desktop"


def _view_redirect(url: str) -> RedirectResponse:
    # The answer depends on the device and the cookie, so caches must not share it.
    return RedirectResponse(url, headers={"Cache-Control": "no-store",
                                          "Vary": "User-Agent, Sec-CH-UA-Mobile, Cookie"})


@app.get("/", include_in_schema=False)
def root(request: Request):
    """One public address for everything: phones land in the mobile app, desktops in the admin panel."""
    return _view_redirect(VIEW_HOME[preferred_view(request)])


@app.get("/view/{mode}", include_in_schema=False)
def switch_view(mode: str, request: Request):
    """Switch between the mobile app and the desktop panel (remembered for a year); 'auto' forgets the choice."""
    if mode not in ("mobile", "desktop", "auto"):
        raise HTTPException(404)
    if mode == "auto":
        response = _view_redirect("/")
        response.delete_cookie(VIEW_COOKIE, path="/")
        return response
    if mode == "mobile" and not MOBILE_DIR.is_dir():
        raise HTTPException(404, "The mobile app is not installed on this server")
    response = _view_redirect(VIEW_HOME[mode])
    response.set_cookie(VIEW_COOKIE, mode, max_age=365 * 24 * 3600, path="/", httponly=True, samesite="lax",
                        secure=is_https(request))
    return response


@app.get("/health", tags=["system"])
def health():
    return {"ok": True, "driver": cfg.ROUTER_DRIVER}


# Entry pages follow the device; deeper pages (/admin/vouchers ...) always open, so a phone can still
# reach any panel page through a direct link.
@app.get("/admin/login", response_class=HTMLResponse, include_in_schema=False)
def admin_login(request: Request):
    if preferred_view(request) == "mobile":
        return _view_redirect("/m/")
    return templates.TemplateResponse(request, "admin/login.html", {})


@app.get("/admin", include_in_schema=False)
def admin_root(request: Request):
    return _view_redirect(VIEW_HOME[preferred_view(request)])


@app.get("/admin/{page}", response_class=HTMLResponse, include_in_schema=False)
def admin_page(page: str, request: Request):
    if page not in PANEL_PAGES:
        raise HTTPException(404)
    if page == "dashboard" and preferred_view(request) == "mobile":
        return _view_redirect("/m/")
    return templates.TemplateResponse(request, f"admin/{page}.html",
                                      {"page": page, "title": PANEL_PAGES[page], "pages": PANEL_PAGES})
