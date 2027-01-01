"""Flat Metro weather glyphs and shared weather formatting helpers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
import time

import cairo


@dataclass(frozen=True)
class WeatherCondition:
    label: str
    kind: str      # clear | partly | cloudy | fog | rain | showers | sleet | snow | storm
    night: bool = False


_SYMBOLS: dict[str, tuple[str, str]] = {
    "clearsky": ("Clear sky", "clear"),
    "fair": ("Fair", "clear"),
    "partlycloudy": ("Partly cloudy", "partly"),
    "cloudy": ("Cloudy", "cloudy"),
    "fog": ("Fog", "fog"),
    "lightrainshowers": ("Light rain showers", "showers"),
    "rainshowers": ("Rain showers", "showers"),
    "heavyrainshowers": ("Heavy rain showers", "showers"),
    "lightrain": ("Light rain", "rain"),
    "rain": ("Rain", "rain"),
    "heavyrain": ("Heavy rain", "rain"),
    "lightrainshowersandthunder": ("Light showers, thunder", "storm"),
    "rainshowersandthunder": ("Showers, thunder", "storm"),
    "heavyrainshowersandthunder": ("Heavy showers, thunder", "storm"),
    "lightsleetshowers": ("Light sleet showers", "sleet"),
    "sleetshowers": ("Sleet showers", "sleet"),
    "heavysleetshowers": ("Heavy sleet showers", "sleet"),
    "lightsnowshowers": ("Light snow showers", "snow"),
    "snowshowers": ("Snow showers", "snow"),
    "heavysnowshowers": ("Heavy snow showers", "snow"),
    "lightssleetshowersandthunder": ("Light sleet showers, thunder", "storm"),
    "sleetshowersandthunder": ("Sleet showers, thunder", "storm"),
    "heavysleetshowersandthunder": ("Heavy sleet showers, thunder", "storm"),
    "lightssnowshowersandthunder": ("Light snow showers, thunder", "storm"),
    "snowshowersandthunder": ("Snow showers, thunder", "storm"),
    "heavysnowshowersandthunder": ("Heavy snow showers, thunder", "storm"),
    "lightrainandthunder": ("Light rain, thunder", "storm"),
    "rainandthunder": ("Rain, thunder", "storm"),
    "heavyrainandthunder": ("Heavy rain, thunder", "storm"),
    "lightsleet": ("Light sleet", "sleet"),
    "sleet": ("Sleet", "sleet"),
    "heavysleet": ("Heavy sleet", "sleet"),
    "lightsnow": ("Light snow", "snow"),
    "snow": ("Snow", "snow"),
    "heavysnow": ("Heavy snow", "snow"),
}


def describe_symbol(symbol: str) -> WeatherCondition:
    raw = (symbol or "").strip().lower()
    night = raw.endswith("_night") or "_night" in raw
    base = raw
    for suffix in ("_day", "_night", "_polartwilight"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    if base in _SYMBOLS:
        label, kind = _SYMBOLS[base]
        return WeatherCondition(label, kind, night)
    if "thunder" in base:
        return WeatherCondition("Thunderstorm", "storm", night)
    if "sleet" in base:
        return WeatherCondition("Sleet", "sleet", night)
    if "snow" in base:
        return WeatherCondition("Snow", "snow", night)
    if "showers" in base:
        return WeatherCondition("Showers", "showers", night)
    if "rain" in base:
        return WeatherCondition("Rain", "rain", night)
    if "fog" in base:
        return WeatherCondition("Fog", "fog", night)
    if "partly" in base:
        return WeatherCondition("Partly cloudy", "partly", night)
    if "cloud" in base:
        return WeatherCondition("Cloudy", "cloudy", night)
    return WeatherCondition(base.replace("_", " ").title() if base else "Weather", "cloudy", night)


def _paint(ctx, color, alpha: float) -> None:
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)


def _sun(ctx, cx: float, cy: float, r: float, color, alpha: float) -> None:
    ctx.save()
    _paint(ctx, color, alpha)
    ctx.arc(cx, cy, r * 0.62, 0, math.tau)
    ctx.fill()
    ctx.set_line_width(max(1.2, r * 0.16))
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    for i in range(8):
        a = i * math.tau / 8.0 + math.pi / 8.0
        ctx.move_to(cx + math.cos(a) * r * 0.82, cy + math.sin(a) * r * 0.82)
        ctx.line_to(cx + math.cos(a) * r * 1.15, cy + math.sin(a) * r * 1.15)
        ctx.stroke()
    ctx.restore()


def _moon(ctx, cx: float, cy: float, r: float, color, alpha: float) -> None:
    ctx.save()
    _paint(ctx, color, alpha)
    ctx.new_path()
    ctx.arc(cx - r * 0.08, cy, r * 0.78, 0, math.tau)
    ctx.new_sub_path()
    ctx.arc(cx + r * 0.26, cy - r * 0.16, r * 0.64, 0, math.tau)
    ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    ctx.fill()
    ctx.restore()


def _cloud(ctx, cx: float, cy: float, w: float, color, alpha: float) -> None:
    """Flat Metro cloud silhouette: three overlapping circles + flat base."""
    ctx.save()
    _paint(ctx, color, alpha)
    s = w
    # flat base with crisp square sides
    ctx.rectangle(cx - s * 0.36, cy - s * 0.04, s * 0.78, s * 0.26)
    ctx.fill()
    ctx.arc(cx - s * 0.22, cy + s * 0.04, s * 0.17, 0, math.tau)
    ctx.fill()
    ctx.arc(cx + s * 0.06, cy - s * 0.08, s * 0.22, 0, math.tau)
    ctx.fill()
    ctx.arc(cx + s * 0.28, cy + s * 0.06, s * 0.15, 0, math.tau)
    ctx.fill()
    ctx.restore()


def draw_weather_symbol(ctx: cairo.Context, cx: float, cy: float, size: float, kind: str,
                        color, alpha: float = 1.0, night: bool = False) -> None:
    """Draw a flat white Metro weather glyph inside a size x size box."""
    s = float(size)
    r = s * 0.5
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    if kind == "clear":
        if night:
            _moon(ctx, cx, cy, r, color, alpha)
        else:
            _sun(ctx, cx, cy, r, color, alpha)
    elif kind == "partly":
        _sun(ctx, cx + s * 0.20, cy - s * 0.18, s * 0.24, color, alpha)
        _cloud(ctx, cx - s * 0.06, cy + s * 0.08, s * 0.72, color, alpha)
    elif kind == "cloudy":
        _cloud(ctx, cx, cy, s * 0.88, color, alpha)
    elif kind == "fog":
        _cloud(ctx, cx, cy - s * 0.10, s * 0.78, color, alpha * 0.95)
        ctx.save()
        _paint(ctx, color, alpha)
        ctx.set_line_width(max(1.4, s * 0.08))
        for i, y in enumerate((0.22, 0.36)):
            ctx.move_to(cx - s * (0.34 - i * 0.06), cy + s * y)
            ctx.line_to(cx + s * (0.34 - i * 0.06), cy + s * y)
            ctx.stroke()
        ctx.restore()
    elif kind in ("rain", "showers", "sleet", "snow", "storm"):
        _cloud(ctx, cx, cy - s * 0.12, s * 0.80, color, alpha)
        if kind in ("rain", "showers"):
            ctx.save()
            _paint(ctx, color, alpha)
            ctx.set_line_width(max(1.5, s * 0.075))
            drops = 3 if kind == "rain" else 2
            for i in range(drops):
                dx = (-0.22 + i * 0.20) * s if drops == 3 else (-0.12 + i * 0.24) * s
                ctx.move_to(cx + dx + s * 0.04, cy + s * 0.10)
                ctx.line_to(cx + dx - s * 0.03, cy + s * 0.30)
                ctx.stroke()
            ctx.restore()
        elif kind == "sleet":
            ctx.save()
            _paint(ctx, color, alpha)
            ctx.set_line_width(max(1.5, s * 0.07))
            for i, dx in enumerate((-0.18, 0.06)):
                ctx.move_to(cx + dx * s + s * 0.04, cy + s * 0.11)
                ctx.line_to(cx + dx * s - s * 0.03, cy + s * 0.28)
                ctx.stroke()
            ctx.arc(cx + s * 0.24, cy + s * 0.27, max(1.6, s * 0.055), 0, math.tau)
            ctx.fill()
            ctx.restore()
        elif kind == "snow":
            ctx.save()
            _paint(ctx, color, alpha)
            ctx.set_line_width(max(1.4, s * 0.06))
            for i, dx in enumerate((-0.20, 0.02, 0.24)):
                px, py = cx + dx * s, cy + s * 0.25
                ctx.arc(px, py, max(1.6, s * 0.05), 0, math.tau)
                ctx.fill()
                ctx.move_to(px - s * 0.055, py)
                ctx.line_to(px + s * 0.055, py)
                ctx.stroke()
                ctx.move_to(px, py - s * 0.055)
                ctx.line_to(px, py + s * 0.055)
                ctx.stroke()
            ctx.restore()
        else:  # storm
            ctx.save()
            _paint(ctx, color, alpha)
            ctx.move_to(cx + s * 0.04, cy + s * 0.06)
            ctx.line_to(cx - s * 0.16, cy + s * 0.32)
            ctx.line_to(cx - s * 0.02, cy + s * 0.32)
            ctx.line_to(cx - s * 0.10, cy + s * 0.50)
            ctx.line_to(cx + s * 0.16, cy + s * 0.24)
            ctx.line_to(cx + s * 0.02, cy + s * 0.24)
            ctx.line_to(cx + s * 0.12, cy + s * 0.06)
            ctx.close_path()
            ctx.fill()
            ctx.restore()
    else:
        _cloud(ctx, cx, cy, s * 0.88, color, alpha)
    ctx.restore()


# ---------------------------------------------------------------------------
# Formatting helpers shared by tiles and detail views
# ---------------------------------------------------------------------------

def is_imperial(units: str | None) -> bool:
    return str(units or "metric").lower().startswith(("imperial", "f"))


def temp_value(temp_c: float | None, units: str | None) -> float | None:
    if temp_c is None:
        return None
    return temp_c * 9.0 / 5.0 + 32.0 if is_imperial(units) else temp_c


def _fmt_temp(v: float, decimals: int) -> str:
    txt = f"{v:.{decimals}f}"
    if txt.startswith("-") and float(txt) == 0.0:
        txt = txt[1:]
    return txt


def temp_text(temp_c: float | None, units: str | None, *, decimals: int = 0, unit: bool = False, missing: str = "—") -> str:
    v = temp_value(temp_c, units)
    if v is None:
        return missing
    unit_str = ("°F" if is_imperial(units) else "°C") if unit else "°"
    return f"{_fmt_temp(v, decimals)}{unit_str}"


def temp_unit(units: str | None) -> str:
    return "°F" if is_imperial(units) else "°C"


def wind_text(ms: float | None, units: str | None) -> str:
    if ms is None:
        return "—"
    if is_imperial(units):
        return f"{ms * 2.23694:.0f} mph"
    return f"{ms * 3.6:.0f} km/h"


def wind_dir(deg: float | None) -> str:
    if deg is None:
        return ""
    dirs = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    return dirs[int(((float(deg) % 360.0) + 22.5) // 45.0) % 8]


def precip_text(mm: float | None, units: str | None) -> str:
    if mm is None:
        return ""
    if is_imperial(units):
        return f"{mm / 25.4:.2f} in"
    return f"{mm:.1f} mm"


def parse_local(iso: str) -> datetime | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone()
    except Exception:
        return None


def hour_label(iso: str, hour12: bool = False) -> str:
    dt = parse_local(iso)
    if not dt:
        return "--:--"
    if hour12:
        return f"{dt.hour % 12 or 12} {'am' if dt.hour < 12 else 'pm'}"
    return dt.strftime("%H:%M")


def day_label(date_iso: str, index: int) -> str:
    if index == 0:
        return "today"
    try:
        return datetime.strptime(date_iso[:10], "%Y-%m-%d").strftime("%a").lower()
    except Exception:
        return "--"


def updated_label(iso: str) -> str:
    dt = parse_local(iso)
    return dt.strftime("%H:%M") if dt else "--:--"


def relative_age(ts: float, display: str = "") -> str:
    if ts and ts > 0:
        delta = max(0.0, time.time() - ts)
        if delta < 90:
            return "now" if delta < 45 else "1 min"
        if delta < 3600:
            return f"{int(delta // 60)} min"
        if delta < 86400:
            return f"{int(delta // 3600)} h"
        if delta < 86400 * 7:
            return f"{int(delta // 86400)} d"
        try:
            return datetime.fromtimestamp(ts).strftime("%d %b").lower()
        except Exception:
            return display[:12]
    return (display or "").strip()[:12].lower()
