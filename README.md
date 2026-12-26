# SuuLink Voucher Wifi — MikroTik Hotspot Voucher, Bandwidth & Mesh Management

Developed by [SuuLink](https://suulink.com).

A REST API with an AdminLTE control panel for running paid WiFi on MikroTik. It handles one router or a whole mesh of them across many sites.
Vouchers, speed plans, per-device bandwidth rules, the captive portal design and every system setting are managed centrally and
pushed to your routers through the RouterOS API (v6 and v7).

```
             ┌──────── SuuLink Voucher Wifi server (FastAPI + DB) ──────┐
 Admin panel │  REST API  ·  enforcement engine  ·  portal renderer     │  Public portal
 (AdminLTE) ─┤  JWT + roles · audit log · dynamic settings              ├─ /portal/<site>
             └───────┬──────────────────────┬───────────────────────────┘
          RouterOS API (8728/8729, ideally over VPN/WireGuard)
         ┌───────────┴─────────┐   ┌────────┴────────┐
         │ Site A: GW-Main     │   │ Site B: Cafe hAP │
         │  ├─ Node-North (mesh)│  │  (standalone)    │
         │  └─ Node-South (mesh)│  └──────────────────┘
         └─────────────────────┘
```

## Feature set (and where it comes from)

| Area | What you get | Inspired by |
|---|---|---|
| **Vouchers** | Batch generation (up to 5,000), configurable charset/length/prefix, no ambiguous characters, one-field or code+PIN login, printable colour-coded tickets, CSV export, bulk disable/enable/delete/reset-MAC/resync, extend validity | Mikhmon, Omada, UniFi Hotspot |
| **Lifecycle engine** | Detects first login, starts the **validity clock** (wall-clock, e.g. 24h after first use), **locks the voucher to the first device's MAC**, copies usage counters, expires by validity / time quota / data quota, kicks the session and removes the user from every gateway. Retries failed syncs automatically | IronWiFi, Tanaza |
| **Plans & bandwidth** | Download/upload, **burst** (rate, threshold %, time), **priority 1–8**, **guaranteed rate (CIR)**, online-time quota, data quota, devices-at-once, idle timeout, firewall address-list for QoS, MAC-cookie auto-reconnect. Compiled to a RouterOS `rate-limit` string you can see in the panel | RouterOS best practice |
| **Per-device control** | By MAC: **Allow** (bypass login), **Block**, or **Limit** with its own queue (max, guaranteed, burst, priority, **time-of-day schedule** like `8h-18h,mon-fri`). One-click presets: CCTV, POS, staff laptop, Smart TV, IoT, VIP. Auto-detects IP from DHCP leases | Enterprise NAC / UniFi |
| **Smart fair-share** | Plan queues are nested under a site-total queue (`parent-queue`): idle users reserve nothing, spare capacity is lent up to each plan's speed, and a full link is split evenly between active users. Traffic without a plan gets an equal PCQ share | MikroTik HTB + PCQ |
| **Anti-tethering** | Per site: packets reach clients with TTL 1, so a phone can't re-share the WiFi (hotspot / USB / Bluetooth / pocket router). Sharers are detected by TTL 63/127 and kicked, blocked or have their voucher disabled. Only enable when mesh nodes bridge client traffic | TTL mangle |
| **Security Center** | Detects cloned MACs, vouchers used on another device, traffic faster than the plan (limit bypass), connection floods and port scans. Catches voucher-code guessing (hotspot log + portal), Winbox/SSH/API attacks on routers and admin-panel attacks, then blocks them for a set time (ip-binding by MAC / `mv-blacklist` firewall list). Alerts, blocks and thresholds are managed in the panel | — |
| **Mesh** | Multiple sites, each with gateway / node / standalone routers. Vouchers go to every gateway so users can **roam between gateways**. Live **topology map** (neighbour discovery + wifi/wireless registration tables with signal), CPU/uptime health | Tanaza, Omada mesh |
| **Captive portal designer** | Per-site or default theme: logo, background, colours, 3 layouts, voucher-only or user/pass, plans & prices, **balance checker**, terms checkbox, announcement banner, phone/WhatsApp support, EN/FR, custom CSS/HTML. **Live phone preview**. Export as router-hosted files (CHAP) or external portal redirect | Tanaza, IronWiFi splash |
| **Roles** | Super admin · Admin · Operator · **Reseller** (prepaid credit wallet, commission %, sees only their own vouchers), site restrictions per user | Mikhmon reseller, WISP billing |
| **Operations** | Dashboard (revenue today/total, 14-day sales chart, revenue by plan, router health), live sessions with disconnect, full **audit log**, login lockout | — |
| **100% offline** | No CDN or Google Fonts: the panel's libraries, icons, fonts and the API docs are bundled in `app/static/vendor/` (refresh with `python -m scripts.vendor_assets`), and the captive portal pages are self-contained. Works on an isolated LAN with no internet | — |
| **Dynamic settings** | Everything operational lives in the DB and is editable by the super admin without restart; the Settings page renders itself from the schema | — |
| **Security** | bcrypt passwords, JWT, router passwords **encrypted at rest** (Fernet), rate-limited login & public endpoints, URL validation on portal parameters, soft-delete users, objects on the router tagged so SuuLink Voucher Wifi never touches config it doesn't own. `X-Forwarded-For` only trusted from configured proxies, portal bans per device (IP + MAC) so one guesser can't lock out a whole site behind NAT, CSP / HSTS / frame protection headers, CORS limited to the public portal endpoints | OWASP |
| **Captive portal standards** | **RFC 8910** DHCP option 114 + **RFC 8908** Captive Portal API (`/capport/<site>`): phones open the portal and show time/data left without HTTP interception. HTTPS login guidance, WCAG 2.2 AA portal pages (EN/FR, pausable status refresh, contrast check in the designer) | IETF CAPPORT, WCAG |
| **Privacy** | Privacy-notice link, versioned terms, a **consent log** (device, voucher, terms version, time) with CSV export and automatic purge after N days | GDPR-style data protection |

## Quick start (demo, no hardware needed)

```bash
pip install -r requirements.txt
MV_ROUTER_DRIVER=mock MV_DATABASE_URL=sqlite:///./demo.db python -m scripts.seed_demo   # sample sites/routers/plans/vouchers
MV_ROUTER_DRIVER=mock MV_DATABASE_URL=sqlite:///./demo.db uvicorn app.main:app --reload
```
Open http://localhost:8000/admin and sign in as `superadmin` / `ChangeMe!2026`. Interactive API docs are at http://localhost:8000/docs.
(Mock routers live in memory, so the demo's "online sessions" disappear when the server restarts.)

Run the tests: `pytest -q` (41 end-to-end tests run against the simulated RouterOS).

## Production

```bash
cp .env.example .env          # set MV_SECRET_KEY, DB password, super admin password
docker compose up -d --build
```
Put Nginx or Caddy with HTTPS in front of port 8000 and list its address in `MV_TRUSTED_PROXIES` (with the proxy on the
Docker host that is the bridge network, e.g. `172.16.0.0/12`) - otherwise every client looks like the proxy, or a client
could fake its address. Run **one** app instance/worker, because the enforcement loop must run exactly once.

### Captive Portal API (RFC 8908 / RFC 8910)

1. System Settings → Portal: set **Public URL** to an `https://` address, and **Server IP as seen from the routers** to
   this server's VPN (WireGuard) address. Route each site's LAN subnet back over the VPN on the server side.
2. Sites → edit a site: set **Router login URL** (ideally `https://wifi.example.com/login` with a hotspot SSL certificate)
   and tick **Announce Captive Portal API**. Saving pushes, per gateway: DHCP option 114, walled-garden entries, a static
   DNS entry and a srcnat-accept rule so the server sees each phone's own LAN address (all tagged `mv-capport`).
3. Without the server VPN address the API cannot tell phones apart behind NAT and answers "captive" to everyone, so
   only enable it once step 1 is done.

### Prepare each MikroTik

**Automatic:** panel → **Router Setup**. Plug this PC into ether2 of a factory-default RouterOS 7 router, enter its address and
admin password, and the app checks it, backs it up, configures it and adds it to the panel. For nodes it creates a setup file that the
node runs after a reset. Factory resets, device-mode power cycles and cables stay manual.

**By hand:** the full WinBox walkthrough is in the panel: **User Guide, steps A to H** (`/admin/guide#router-setup`), written for a
hAP ax³ main router with optional nodes. In short:

1. **Device mode:** `/system/device-mode/update mode=advanced`, then power-cycle within 5 minutes. If the app runs in a
   container on the router, add `container=yes` to the same command, because setting the mode resets it.
2. **Guest network:** put ether3-5 and the Wi-Fi on `bridge-hotspot` (horizon 1, client isolation), keep ether2 on the
   private `bridge`, drop forwarding from `bridge-hotspot` to `bridge`, and disable FastTrack (it bypasses speed limits).
3. **Login page:** run Hotspot Setup on `bridge-hotspot` with `10.5.50.1/22`. In the panel, that site's **Hotspot LAN
   subnet** is `10.5.48.0/22`. User Manager and RADIUS are not needed.
4. **API login for the app:**

```routeros
/ip/service/set api address=<SERVER_IP>/32          # or api-ssl on 8729
/user/group/add name=mv policy=read,write,api,test,policy,sensitive
/user/add name=meshvoucher group=mv password=<STRONG> address=<SERVER_IP>/32
```
Reach remote sites over a **WireGuard / L2TP / SSTP VPN** rather than exposing the API to the internet. Then in the panel:
1. **Sites & Routers** → add a site, add its routers (Gateway = runs the hotspot; Node = mesh member, monitored only) → *Test connection*.
2. **Plans** → create packages (they're pushed as hotspot user profiles).
3. **Vouchers** → *Generate* → tickets open ready to print.
4. **Portal Designer** → style it → download *Router files* → upload `login.html`, `status.html`, `alogin.html` to the router's `hotspot/` folder.
5. Optional: **Sites → Fair-share (PCQ)**, **Device Policies** for CCTV/POS/staff.

### Mesh notes
* Typical layout: one **gateway** runs the hotspot and the nodes are plain bridges to it, by cable or a one-hop 5 GHz `station-bridge`
  link. Then usage is counted in one place and roaming is seamless. The hAP ax³ does not support MikroTik's MeshPoint.
* Nodes need a **Device Policy → Allow** for their MAC and the `api` service open to the server, or the app can't monitor them.
* With **several gateways in one site**, every gateway receives every voucher. Activation and expiry are coordinated by the server,
  but each router counts uptime/bytes on its own (the engine keeps the highest). For strict shared quotas across many gateways, add
  RADIUS (see roadmap).

## Reports

**Reports** (panel menu, and *More → Reports* / *Home → Full reports* in the mobile app) covers any period up to
two years, compared with the period of the same length just before it, grouped by hour / day / week / month in the
**Time zone** setting. Export to CSV (opens in Excel) or Print / PDF.

* **Financial:** gross revenue, reseller commission and net revenue, vouchers sold, average sale, unique devices,
  data used; revenue trend vs the previous period; performance by plan, site and seller; a weekday × hour heatmap of
  when customers buy; unsold stock and how many days it lasts at the current pace. Resellers see only their own sales.
* **Network** (operator and up): availability (SLA), peak / average users online, CPU and memory per router, data used,
  security events by severity, top threats and sources.
* Every activation is copied into a permanent **sales ledger** (`sale_records`), so revenue history survives the
  expired-voucher purge. Existing activations are copied in on first start.
* Router health is sampled by the enforcement loop every *Settings → Reports* minutes (default 5) and kept 180 days
  (`router_samples`). Network charts start filling from the first sample. Security events follow their own retention.

## Mobile app & remote access

A phone-friendly React PWA lives in `mobile/` and is served by the backend at **`/m/`**. It covers the dashboard,
vouchers (search, details, extend, disable, reset device, create + share + print), live sessions (kick), security
alerts and router status. On the phone, open `/m/` and choose **Add to Home Screen** to install it.

* Rebuild after changing it: `cd mobile; npm install; npm run build` (output goes to `app/mobile/`, which is committed,
  so servers and Docker need no Node). `npm run dev` gives hot reload on :5173 with the API proxied to :8000.
* **Remote access:** `powershell -ExecutionPolicy Bypass -File scripts\start-remote.ps1` sets a random `MV_SECRET_KEY`
  (kept in `data\secret.key`), starts the server and opens a Cloudflare quick tunnel that prints a public
  `https://….trycloudflare.com` address. That address changes on every start. For a fixed one, create a named tunnel
  on your own domain (`cloudflared tunnel login`, `cloudflared tunnel create suulink`, `cloudflared tunnel route dns suulink wifi.example.com`).
* One tunnel address serves everything: `/` sends phones to `/m/` and desktops to `/admin/`. Set
  **Settings → Portal → Public URL of this server** to the tunnel address so the router's hosted login page can reach it.
* Before exposing the server: change the super admin password, and never run it publicly with the default `MV_SECRET_KEY`.

## API overview (`/docs` has the full schema)

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/auth/login` | Get JWT |
| CRUD | `/api/v1/sites`, `/api/v1/routers` | Network inventory · `POST /routers/{id}/test` · `GET /routers/{id}/resources` |
| POST | `/api/v1/sites/{id}/sync` · `/pcq` · GET `/mesh` | Full resync · fair-share · topology |
| POST | `/api/v1/setup/check` · `/unlock` · `/main` · `/node` · `/node/finish` | Automatic router setup |
| CRUD | `/api/v1/plans` | Bandwidth plans · `POST /plans/{id}/sync` |
| POST | `/api/v1/vouchers/generate` | Create a batch (reseller credit enforced) |
| GET | `/api/v1/vouchers?status=&site_id=&search=&page=` | List/filter |
| PATCH/DELETE | `/api/v1/vouchers/{id}` | Status, MAC, `extend_hours` |
| POST | `/api/v1/vouchers/bulk` | disable / enable / delete / resync / reset_mac |
| GET | `/api/v1/vouchers/batches` · `/export.csv` · `/print?batch_id=&token=` | Batches, export, ticket sheet |
| CRUD | `/api/v1/devices` · GET `/devices/presets` | Per-MAC policies |
| GET/POST | `/api/v1/sessions` · `/sessions/{router}/{id}/kick` | Live users |
| GET | `/api/v1/dashboard` | KPIs & charts |
| GET/PUT | `/api/v1/settings` | Dynamic settings (PUT = super admin) |
| GET/PUT | `/api/v1/portal/themes/{site_id\|0}` · GET `/portal/{site_id}/router-files.zip?mode=hosted\|external` | Portal design |
| Public | `GET /portal/{slug}` · `GET /api/v1/public/{slug}/plans` · `POST /api/v1/public/{slug}/voucher-status` · `POST /api/v1/public/{slug}/consent` | Captive portal |
| Public | `GET /capport/{slug}` | RFC 8908 Captive Portal API (`application/captive+json`) |
| POST | `/api/v1/sites/{id}/capport` | Announce / withdraw the Captive Portal API on the site's gateways |
| GET | `/api/v1/portal/consents` · `/consents.csv?token=` | Terms-acceptance log |
| POST | `/api/v1/enforce` | Run the lifecycle engine now |

## Project layout
```
app/
  main.py               app, panel routes, bootstrap, background enforcer
  models.py schemas.py  DB models & API schemas
  services/mikrotik.py  RouterOS driver (live + in-memory simulator)
  services/sync.py      DB -> RouterOS translation, enforcement engine, PCQ, mesh
  services/vouchers.py  code generation, reseller credit
  services/settings_service.py   dynamic settings registry
  routers/              REST endpoints
  templates/admin/      AdminLTE pages     templates/portal/  captive portal
scripts/seed_demo.py    demo data           tests/test_api.py  end-to-end tests
```

## Roadmap ideas
* Mobile-money self-purchase on the portal (Wave, Afrimoney, QMoney) → auto-issue voucher by SMS
* Built-in RADIUS (FreeRADIUS + `radcheck`) for shared quotas across many gateways
* SMS/WhatsApp ticket delivery, Telegram alerts when a router goes offline
* Database migrations with Alembic (tables are auto-created today)
