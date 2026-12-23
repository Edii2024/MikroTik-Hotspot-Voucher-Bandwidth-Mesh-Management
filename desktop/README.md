# SuuLink Voucher Wifi — Desktop (Electron)

Electron wrapper around the FastAPI server. On launch it starts the backend as a
child process, waits for `/health`, and opens the admin panel in its own window.
Closing the window stops the server.

## Run in development

Uses the repo's `.venv`, `meshvoucher.db`, `data/uploads` and the default secret key,
so routers added from the web version keep working.

```powershell
cd desktop
npm install
npm start
```

The app uses port 8780, not 8000, so it never collides with Laravel (`artisan serve`)
or a dev `uvicorn`. If 8780 is taken, it moves to the next free port on its own
(the window title shows which one).

## Build the Windows installer

```powershell
cd desktop
npm run dist          # everything: mobile app + backend + NSIS installer
npm run dist:only     # installer only (reuses backend-dist/)
```

`npm run dist` builds every part of the repo into the app:

| Part | Source | In the app at |
|---|---|---|
| Admin panel | `app/templates/admin`, `app/static` | `/admin` |
| Mobile app (PWA) | `mobile/` → built to `app/mobile` | `/m/` (View → Mobile App / Open on Phone, Ctrl+M) |
| Captive portal | `app/templates/portal` | `/portal/…` |
| API + docs | `app/` | `/api/v1`, `/docs`, `/redoc` |

The build stops with "Missing from build" if any part didn't make it in.
Output: `desktop/release/SuuLink Voucher Wifi Setup <version>.exe`.
Re-run `npm run dist` after any Python, template or mobile change.

## Installed app data

Everything lives in `%APPDATA%\SuuLink Voucher Wifi\` (File → Open Data Folder):

| File | Purpose |
|---|---|
| `meshvoucher.db` | SQLite database |
| `uploads/` | Logos and portal backgrounds |
| `backups/` | Daily automatic backups and pre-restore copies (File → Backup & Restore, Ctrl+B) |
| `secret.key` | Signs logins and encrypts router passwords. **Back it up with the DB.** Without it, saved router passwords can't be decrypted. |
| `desktop-config.json` | `host`, `port`, `routerDriver`, `enforcerInterval` |
| `backend.log` | Server output (Help → Server Log) |

The first login is `superadmin` / `ChangeMe!2026`. Change it right away.

By default the server listens on `0.0.0.0:8780`, so MikroTik routers on the LAN can
reach the portal API. Windows Firewall will ask to allow it. Set `"host": "127.0.0.1"`
if routers never need to reach this PC. Any `MV_*` environment variable still overrides
these settings.
