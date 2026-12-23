"""Backend entry point for the Electron desktop app.

Run directly in development (``python desktop/backend_entry.py``) or frozen with
PyInstaller (see build-backend.ps1). Host/port come from MV_HOST / MV_PORT; every
other MV_* variable is read by app/config.py as usual.
"""
import os
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    # Running from source: make the repo root importable.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from app.main import app  # noqa: E402  (direct import so PyInstaller bundles the app)


def main() -> None:
    host = os.getenv("MV_HOST", "127.0.0.1")
    port = int(os.getenv("MV_PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="info", proxy_headers=True,
                forwarded_allow_ips=os.getenv("MV_TRUSTED_PROXIES", "127.0.0.1"))


if __name__ == "__main__":
    main()
