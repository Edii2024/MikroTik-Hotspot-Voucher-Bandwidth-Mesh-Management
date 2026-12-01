from pathlib import Path

from fastapi.templating import Jinja2Templates

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=str(BASE / "templates"))


def fmt_bytes(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def fmt_speed(kbps: int) -> str:
    return f"{kbps / 1024:g} Mbps" if kbps >= 1024 else f"{kbps} kbps"


def fmt_minutes(m: int) -> str:
    if not m:
        return "Unlimited"
    d, rem = divmod(m, 1440)
    h, mm = divmod(rem, 60)
    parts = [f"{d}d" if d else "", f"{h}h" if h else "", f"{mm}m" if mm else ""]
    return " ".join(p for p in parts if p)


def _rgb(color: str) -> tuple[float, float, float] | None:
    c = (color or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return None
    try:
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return None


def luminance(color: str) -> float:
    """WCAG relative luminance of a hex colour (0 = black, 1 = white); 0 if unparseable."""
    rgb = _rgb(color)
    if not rgb:
        return 0.0
    lin = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def on_color(color: str) -> str:
    """Text colour (near-black or white) with the better contrast on `color`."""
    lum = luminance(color)
    return "#0b1220" if (lum + 0.05) / 0.06 > 1.05 / (lum + 0.05) else "#ffffff"


def is_light(color: str) -> bool:
    return luminance(color) > 0.4


templates.env.filters.update(bytes=fmt_bytes, speed=fmt_speed, minutes=fmt_minutes, on_color=on_color,
                             is_light=is_light)
