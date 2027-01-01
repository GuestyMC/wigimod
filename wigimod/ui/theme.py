"""Metro visual language for WigiMod.

Flat tiles, sharp corners, solid fills and ink chosen for contrast.  Accent
presets are the classic Windows Phone 8 "Metro" palette.
"""
from __future__ import annotations

from dataclasses import dataclass
import io
import math
from pathlib import Path

import cairo

WHITE = (1.0, 1.0, 1.0)
BLACK = (0.0, 0.0, 0.0)

# Real Windows Phone 8 / Windows 8 palette (Metro UI Colors).
WP_ACCENTS: tuple[tuple[str, str], ...] = (
    ("Lime", "#A4C400"),
    ("Green", "#60A917"),
    ("Emerald", "#008A00"),
    ("Teal", "#00ABA9"),
    ("Cyan", "#1BA1E2"),
    ("Cobalt", "#0050EF"),
    ("Indigo", "#6A00FF"),
    ("Violet", "#AA00FF"),
    ("Pink", "#F472D0"),
    ("Magenta", "#D80073"),
    ("Crimson", "#A20025"),
    ("Red", "#E51400"),
    ("Orange", "#FA6800"),
    ("Amber", "#F0A30A"),
    ("Yellow", "#E3C800"),
    ("Brown", "#825A2C"),
    ("Olive", "#6D8764"),
    ("Steel", "#647687"),
    ("Mauve", "#76608A"),
    ("Taupe", "#87794E"),
)
WP_HEX: dict[str, str] = dict(WP_ACCENTS)
DEFAULT_ACCENT = "#0050EF"

# "colorful" theme palette — exactly the eight Windows Phone accents requested
# for the per-tile mix.  Every colour keeps white ink readable.
COLORFUL_ACCENTS: tuple[tuple[str, str], ...] = (
    ("cyan", "#1BA1E2"),
    ("magenta", "#D80073"),
    ("lime", "#A4C400"),
    ("orange", "#FA6800"),
    ("violet", "#AA00FF"),
    ("teal", "#00ABA9"),
    ("crimson", "#A20025"),
    ("amber", "#F0A30A"),
)
COLORFUL_HEX: tuple[str, ...] = tuple(h for _, h in COLORFUL_ACCENTS)
TYPE_COLOR_PREF: dict[str, str] = {
    "cpu": "#1BA1E2",       # cyan
    "gpu": "#D80073",       # magenta
    "ram": "#AA00FF",       # violet
    "network": "#A4C400",   # lime
    "media": "#A20025",     # crimson
    "clock": "#FA6800",     # orange
    "weather": "#00ABA9",   # teal
    "rss": "#F0A30A",       # amber
    "browser": "#0050EF",   # Cobalt
    "sensor": "#F0A30A",
}

# Default tile accents, picked from the WP palette.
ACCENTS: dict[str, str] = {
    "cpu": "#0050EF",      # Cobalt
    "gpu": "#008A00",      # Emerald
    "clock": "#FA6800",    # Orange
    "ram": "#6A00FF",      # Indigo
    "network": "#00ABA9",  # Teal
    "media": "#D80073",    # Magenta
    "sensor": "#0050EF",
    "weather": "#1BA1E2",  # Cyan
    "rss": "#A20025",      # Crimson
    "browser": "#0050EF",  # Cobalt
    "storage": "#825A2C",  # Brown
}

TILE_NAMES: dict[str, str] = {
    "cpu": "cpu", "gpu": "gpu", "clock": "clock", "ram": "memory",
    "network": "network", "media": "now playing", "sensor": "sensor",
    "weather": "weather", "rss": "news", "browser": "browser",
}


def hex_rgb(value: str) -> tuple[float, float, float]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def hex_rgb8(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _luminance(hex_value: str) -> float:
    def lin(c: int) -> float:
        x = c / 255.0
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    r, g, b = hex_rgb8(hex_value)
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def ink_for(hex_value: str) -> tuple[float, float, float]:
    """Metro on-accent ink: white for the WP accent palette, black only on very light fills."""
    return BLACK if _luminance(hex_value) > 0.65 else WHITE


@dataclass(frozen=True)
class Palette:
    bg: tuple[int, int, int]
    accent_hex: str
    accent8: tuple[int, int, int]
    ink: tuple[float, float, float] = WHITE

    @property
    def accent(self) -> tuple[float, float, float]:
        return tuple(c / 255.0 for c in self.accent8)  # type: ignore[return-value]


def make_palette(key: str, accent_hex: str | None = None, background: str = "#000000") -> Palette:
    hx = accent_hex or ACCENTS.get(key, DEFAULT_ACCENT)
    if not hx.startswith("#"):
        hx = "#" + hx
    return Palette(bg=hex_rgb8(background), accent_hex=hx.upper(), accent8=hex_rgb8(hx), ink=ink_for(hx))


def _hue_deg(hex_value: str) -> float:
    r, g, b = hex_rgb(hex_value)
    mx, mn = max(r, g, b), min(r, g, b)
    if mx - mn < 1e-6:
        return 0.0
    d = mx - mn
    if mx == r:
        h = ((g - b) / d) % 6.0
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return (h * 60.0) % 360.0


def _hue_dist(a: str, b: str) -> float:
    d = abs(_hue_deg(a) - _hue_deg(b)) % 360.0
    return min(d, 360.0 - d)


def _tiles_adjacent(a, b) -> bool:
    # True when two specs share a cell edge (4-neighbourhood).
    acols = range(a.col, a.col + a.cols)
    arows = range(a.row, a.row + a.rows)
    bcols = range(b.col, b.col + b.cols)
    brows = range(b.row, b.row + b.rows)
    for c in acols:
        for r in arows:
            for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if (c + dc) in bcols and (r + dr) in brows:
                    return True
    return False


def colorful_map(config, prefs: dict[str, str] | None = None) -> dict[str, str]:
    """Deterministic adjacent-different colouring for the colorful theme."""
    out: dict[str, str] = {}
    pages = getattr(config, "pages", ()) or ()
    prefs = prefs or {}
    for page in pages:
        specs = list(getattr(page, "tiles", ()) or ())
        assigned: dict[str, str] = {}
        for spec in specs:
            neigh = [assigned[o.id] for o in specs if o.id in assigned and _tiles_adjacent(spec, o)]
            pref = prefs.get(spec.id) or prefs.get(spec.type) or TYPE_COLOR_PREF.get(spec.type, DEFAULT_ACCENT)
            candidates = [pref] + [h for h in COLORFUL_HEX if h != pref]
            used = set(assigned.values())
            chosen = None
            # Prefer an unused page colour at least 35 degrees from every neighbour.
            for hx in candidates:
                if hx not in used and all(_hue_dist(hx, nh) >= 35.0 for nh in neigh):
                    chosen = hx
                    break
            if chosen is None:
                for hx in candidates:
                    if all(_hue_dist(hx, nh) >= 35.0 for nh in neigh):
                        chosen = hx
                        break
            if chosen is None:
                # Maximise minimum hue distance from neighbours.
                def mind(hx):
                    if not neigh:
                        return 360.0
                    return min(_hue_dist(hx, nh) for nh in neigh)
                chosen = max(candidates, key=lambda hx: (mind(hx), hx == pref))
            assigned[spec.id] = chosen
            out[spec.id] = chosen
    return out


def resolve_tile_accent(config, tile_type: str, options: dict | None = None, sensor_group: str | None = None,
                        tile_id: str | None = None) -> str:
    """Pick a tile accent: explicit override > colorful theme > single accent."""
    opts = options or {}
    explicit = opts.get("accent")
    if explicit:
        hx = str(explicit)
        return hx if hx.startswith("#") else "#" + hx
    mode = str(getattr(config, "tile_color_mode", "accent") or "accent").lower()
    if mode in ("colorful", "multicolor"):
        if tile_id is not None:
            cmap = colorful_map(config, getattr(config, "theme_tile_colors", None))
            if tile_id in cmap:
                return cmap[tile_id]
        return TYPE_COLOR_PREF.get(sensor_group or tile_type, ACCENTS.get(tile_type, DEFAULT_ACCENT))
    # One-accent mode uses the chosen accent for every tile; explicit
    # options.accent (above) always wins.  theme.tile_colors is only a
    # colorful-mode palette/preference map (and is written by theme apply).
    hx = str(getattr(config, "accent", None) or DEFAULT_ACCENT)
    return hx if hx.startswith("#") else "#" + hx


PALETTES: dict[str, Palette] = {key: make_palette(key, value) for key, value in ACCENTS.items()}


def background_color(theme_background: str) -> tuple[float, float, float]:
    s = str(theme_background or "black").strip().lower()
    if s == "white":
        return WHITE
    if s.startswith("#") and len(s) == 7:
        try:
            return hex_rgb(s)
        except Exception:
            return BLACK
    return BLACK


def _rel_luminance(rgb: tuple[float, float, float]) -> float:
    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2])


def ink_on_background(theme_background: str) -> tuple[float, float, float]:
    s = str(theme_background or "black").strip().lower()
    if s == "white":
        return BLACK
    if s.startswith("#") and len(s) == 7:
        try:
            return BLACK if _rel_luminance(hex_rgb(s)) > 0.55 else WHITE
        except Exception:
            return WHITE
    return WHITE


# --- theme images (wallpaper + optional glyphs) ---------------------------
_IMAGE_CACHE: dict[tuple[str, int], tuple[object, int, int]] = {}
_IMAGE_KEEPALIVE: dict[tuple[str, int], bytearray] = {}


def _surface_from_bytes(path: str, data: bytes):
    import cairo
    ext = Path(path).suffix.lower()
    if ext == ".svg":
        try:
            import gi
            gi.require_version("Rsvg", "2.0")
            from gi.repository import Rsvg
            handle = Rsvg.Handle.new_from_data(data)
            # Render at the SVG's intrinsic size (or 256px fallback).
            ok, w, h = handle.get_intrinsic_size_in_pixels()
            if not ok or w <= 0 or h <= 0:
                w, h = 256, 256
            scale = min(1.0, 512.0 / max(w, h))
            w, h = max(1, int(w * scale)), max(1, int(h * scale))
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            cr = cairo.Context(surf)
            try:
                viewport = Rsvg.Rectangle()
                viewport.x, viewport.y, viewport.width, viewport.height = 0, 0, w, h
                handle.render_document(cr, viewport)
            except Exception:
                handle.render_document(cr, None)
            surf.flush()
            return surf, w, h, None
        except Exception:
            return None, 0, 0, None
    try:
        from PIL import Image
        import numpy as np
        with Image.open(io.BytesIO(data)) as im:
            rgba = im.convert("RGBA")
            arr = np.asarray(rgba, dtype=np.uint8).copy()
        h, w = arr.shape[:2]
        a = arr[..., 3:4].astype(np.uint16)
        rgb = ((arr[..., :3].astype(np.uint16) * a + 127) // 255).astype(np.uint8)
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[..., 0] = rgb[..., 2]
        out[..., 1] = rgb[..., 1]
        out[..., 2] = rgb[..., 0]
        out[..., 3] = arr[..., 3]
        buf = bytearray(out.tobytes())
        surf = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_ARGB32, w, h, w * 4)
        return surf, w, h, buf
    except Exception:
        return None, 0, 0, None


def load_theme_image(path: str | None):
    """Return (cairo surface, w, h) for a theme image, cached on mtime."""
    if not path:
        return None, 0, 0
    try:
        p = Path(path)
        st = p.stat()
        key = (str(p), int(st.st_mtime_ns))
        hit = _IMAGE_CACHE.get(key)
        if hit is not None:
            return hit
        data = p.read_bytes()
        surf, w, h, buf = _surface_from_bytes(str(p), data)
        if surf is None:
            return None, 0, 0
        _IMAGE_CACHE[key] = (surf, w, h)
        if buf is not None:
            _IMAGE_KEEPALIVE[key] = buf
        if len(_IMAGE_CACHE) > 32:
            for k in list(_IMAGE_CACHE)[:-16]:
                _IMAGE_CACHE.pop(k, None)
                _IMAGE_KEEPALIVE.pop(k, None)
        return surf, w, h
    except Exception:
        return None, 0, 0


def draw_page_background(ctx, config, width: float, height: float) -> None:
    """Fill the page colour and draw an optional wallpaper (cover, clipped)."""
    bg = background_color(config.background)
    ctx.save()
    ctx.set_source_rgb(*bg)
    ctx.rectangle(0, 0, width, height)
    ctx.fill()
    wallpaper = getattr(config, "wallpaper", None)
    if wallpaper:
        surf, iw, ih = load_theme_image(wallpaper)
        if surf is not None and iw > 0 and ih > 0:
            scale = max(width / iw, height / ih)
            dw, dh = iw * scale, ih * scale
            ctx.save()
            ctx.rectangle(0, 0, width, height)
            ctx.clip()
            ctx.translate((width - dw) / 2.0, (height - dh) / 2.0)
            ctx.scale(scale, scale)
            ctx.set_source_surface(surf, 0, 0)
            ctx.get_source().set_filter(cairo.FILTER_GOOD)
            ctx.paint()
            ctx.restore()
    ctx.restore()


def theme_font_weight(config) -> str:
    fw = str(getattr(config, "font_weight", "light") or "light").lower()
    return "light" if fw == "light" else "semibold"


def package_root() -> Path:
    return Path(__file__).resolve().parents[2]


def fonts_dir() -> Path:
    return package_root() / "assets" / "fonts"
