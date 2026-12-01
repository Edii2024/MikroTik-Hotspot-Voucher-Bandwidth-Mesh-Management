import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import get_config
from app.database import SessionLocal, ensure_schema
from app.deps import is_https
from app.models import User
from app.routers import admin, auth, devices, network, plans, portal, security, uploads, users, vouchers
from app.security import hash_password
from app.services import sync
from app.templating import BASE, templates

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("meshvoucher")
cfg = get_config()

PANEL_PAGES = {
    "dashboard": "Dashboard", "vouchers": "Vouchers", "plans": "Plans & Bandwidth", "sites": "Sites & Routers",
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    bootstrap()
    task = asyncio.create_task(enforcer_loop()) if cfg.ENFORCER_INTERVAL > 0 else None
    yield
    if task:
        task.cancel()


app = FastAPI(title=f"{cfg.APP_NAME} API", version="1.0.0", lifespan=lifespan,
              description="MikroTik hotspot voucher, bandwidth and mesh management API.")
if cfg.CORS_ORIGINS:  # admin API from other origins only when explicitly configured
    app.add_middleware(CORSMiddleware, allow_origins=cfg.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
app.mount("/uploads", StaticFiles(directory=str(uploads.upload_dir())), name="uploads")

PUBLIC_CORS_PREFIXES = ("/api/v1/public/", "/capport/")
CDN = "https://cdn.jsdelivr.net"
CSP_ADMIN = ("default-src 'self'; "
             f"script-src 'self' 'unsafe-inline' {CDN}; "
             f"style-src 'self' 'unsafe-inline' {CDN} https://fonts.googleapis.com; "
             f"font-src 'self' data: {CDN} https://fonts.gstatic.com; "
             "img-src 'self' data: blob: https:; connect-src 'self'; frame-src 'self'; "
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
    return response


for r in (auth, users, network, plans, vouchers, devices, admin, portal, uploads, security):
    app.include_router(r.router)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/admin/dashboard")


@app.get("/health", tags=["system"])
def health():
    return {"ok": True, "driver": cfg.ROUTER_DRIVER}


@app.get("/admin/login", response_class=HTMLResponse, include_in_schema=False)
def admin_login(request: Request):
    return templates.TemplateResponse(request, "admin/login.html", {})


@app.get("/admin", include_in_schema=False)
def admin_root():
    return RedirectResponse("/admin/dashboard")


@app.get("/admin/{page}", response_class=HTMLResponse, include_in_schema=False)
def admin_page(page: str, request: Request):
    if page not in PANEL_PAGES:
        raise HTTPException(404)
    return templates.TemplateResponse(request, f"admin/{page}.html",
                                      {"page": page, "title": PANEL_PAGES[page], "pages": PANEL_PAGES})
