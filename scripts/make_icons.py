"""Build the favicon and desktop icons from the mobile app icon (mobile/public/icon-512.png).

Run after changing the icon:  .venv\\Scripts\\python scripts/make_icons.py
Needs Pillow (dev only, not in requirements.txt): .venv\\Scripts\\pip install pillow
"""
import shutil
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "mobile" / "public"
STATIC = ROOT / "app" / "static" / "icons"
DESKTOP = ROOT / "desktop" / "assets"


def main() -> None:
    STATIC.mkdir(parents=True, exist_ok=True)
    DESKTOP.mkdir(parents=True, exist_ok=True)
    big = Image.open(SRC / "icon-512.png").convert("RGBA")

    for name in ("icon.svg", "icon-192.png", "icon-512.png", "apple-touch-icon.png"):
        shutil.copyfile(SRC / name, STATIC / name)
    big.resize((32, 32), Image.LANCZOS).save(STATIC / "favicon-32.png")
    # Browsers: /favicon.ico; Windows: exe, taskbar and shortcut icon (256 is the largest Windows uses)
    big.save(STATIC / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    big.save(DESKTOP / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save(DESKTOP / "icon.png")  # window icon / Linux
    print("icons written to", STATIC, "and", DESKTOP)


if __name__ == "__main__":
    main()
