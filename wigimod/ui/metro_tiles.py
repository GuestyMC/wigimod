"""Metro live-tile faces (Windows Phone 8.1 / Windows 10 Mobile).

One consistent layout grid inside every tile:
  * 14 px padding on all sides
  * one small flat white glyph top-right
  * big numeric value on a shared row baseline (same size for the same height)
  * thin flat bar for percentages
  * lowercase tile name bottom-left at >= 16 px
  * secondary text >= 16 px and readable at arm's length

The tile classes own data plumbing/hit-testing; this module paints the faces.
"""
from __future__ import annotations

from datetime import datetime
import math
from urllib.parse import urlparse

import cairo

from ..core.animation import clamp, ease_in_out_cubic
from . import icons
from . import text as T
from .browser_logo import draw_browser_emblem
from .theme import TILE_NAMES, load_theme_image, theme_font_weight
from .weather_art import (
    describe_symbol,
    draw_weather_symbol,
    hour_label,
    temp_text,
    temp_unit,
    wind_text,
)

PAD = 14.0
GLYPH_BIG = 24.0
GLYPH_SMALL = 18.0
NAME_PX = 17.0
SEC_PX = 17.0
CAP_PX = 16.0


def _variant(tile) -> str:
    if tile.spec.cols == 1 and tile.spec.rows == 1:
        return "small"
    if tile.spec.cols == 1:
        return "tall"
    if tile.spec.cols >= 3:
        return "wide"
    return "medium"


def _tile_name(tile) -> str:
    if tile.type_name == "sensor" and hasattr(tile, "sensor"):
        return str(tile.sensor.label).lower()
    return TILE_NAMES.get(tile.type_name, tile.type_name).lower()


def _geom(tile) -> dict:
    r = tile.rect
    v = _variant(tile)
    two_row = r.h >= 160
    big = 64.0 if two_row else 40.0
    glyph = GLYPH_BIG if two_row else GLYPH_SMALL
    return {
        "v": v,
        "small": v == "small",
        "wide": v == "wide",
        "two_row": two_row,
        "x": r.x + PAD,
        "y": r.y + PAD,
        "w": r.w - 2 * PAD,
        "h": r.h - 2 * PAD,
        "big": big,
        "big_baseline": r.y + (94.0 if two_row else 60.0),
        "cap_baseline": r.y + PAD + 12.0,
        "sec1": r.y + (136.0 if two_row else 76.0),
        "sec2": r.y + (162.0 if two_row else 90.0),
        "bar_y": r.y + (112.0 if two_row else 68.0),
        "glyph_cx": r.right - PAD - glyph / 2.0,
        "glyph_cy": r.y + PAD + glyph / 2.0,
        "glyph": glyph,
        "name_baseline": r.bottom - PAD - 3.8,
    }


def _text_w(ctx, text, weight, size, tracking=0.0) -> float:
    return T.text_width(ctx, text, weight, size, tracking)


def _fit(ctx, text, weight, size, max_w, min_size=16.0, tracking=0.0) -> float:
    return T.fit_size(ctx, text, weight, size, max_w, min_size, tracking=tracking)


def _ellipsize(ctx, text: str, weight: str, size: float, max_w: float, tracking: float = 0.0) -> str:
    text = str(text or "")
    if max_w <= 0.0 or not text:
        return ""
    if T.text_width(ctx, text, weight, size, tracking) <= max_w:
        return text
    ell = "…"
    if T.text_width(ctx, ell, weight, size, tracking) > max_w:
        return ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        cand = text[:mid].rstrip()
        if cand and T.text_width(ctx, cand + ell, weight, size, tracking) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    cand = text[:lo].rstrip()
    return (cand + ell) if cand else ell


def _draw_fit(ctx, x, baseline, text, ink, alpha=0.84, *, size=SEC_PX, max_w=None,
              weight="semibold", align="left"):
    wlim = max_w if max_w is not None else 10000.0
    sz = _fit(ctx, text, weight, size, wlim, 16.0)
    txt = _ellipsize(ctx, text, weight, sz, wlim)
    return T.draw_text(ctx, x, baseline, txt, weight, sz, ink, alpha, align=align)


def fill_rect(ctx, x, y, w, h, color, alpha=1.0):
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def fill_circle(ctx, cx, cy, radius, color, alpha=1.0):
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    ctx.new_path()
    ctx.arc(cx, cy, radius, 0.0, math.tau)
    ctx.fill()


# ---------------------------------------------------------------------------
# Small flat white vector glyphs
# ---------------------------------------------------------------------------

def glyph_chip(ctx, cx, cy, size, ink, alpha=1.0):
    s = float(size)
    half = s * 0.34
    ctx.save()
    ctx.set_source_rgba(ink[0], ink[1], ink[2], alpha)
    ctx.set_line_width(max(1.8, s * 0.085))
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    ctx.new_path()
    ctx.rectangle(cx - half, cy - half, half * 2, half * 2)
    ctx.stroke()
    inner = half * 0.42
    ctx.rectangle(cx - inner, cy - inner, inner * 2, inner * 2)
    ctx.stroke()
    pin_len = s * 0.16
    for i in (-1, 0, 1):
        off = i * half * 0.55
        ctx.move_to(cx + off, cy - half)
        ctx.line_to(cx + off, cy - half - pin_len)
        ctx.move_to(cx + off, cy + half)
        ctx.line_to(cx + off, cy + half + pin_len)
        ctx.move_to(cx - half, cy + off)
        ctx.line_to(cx - half - pin_len, cy + off)
        ctx.move_to(cx + half, cy + off)
        ctx.line_to(cx + half + pin_len, cy + off)
    ctx.stroke()
    ctx.restore()


def glyph_memory(ctx, cx, cy, size, ink, alpha=1.0):
    s = float(size)
    w, h = s * 0.88, s * 0.40
    ctx.save()
    ctx.set_source_rgba(ink[0], ink[1], ink[2], alpha)
    ctx.set_line_width(max(1.8, s * 0.085))
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    ctx.new_path()
    ctx.rectangle(cx - w / 2, cy - h / 2 - s * 0.08, w, h)
    ctx.stroke()
    ctx.rectangle(cx - w * 0.22, cy - h * 0.16 - s * 0.08, w * 0.16, h * 0.32)
    ctx.stroke()
    ctx.rectangle(cx + w * 0.06, cy - h * 0.16 - s * 0.08, w * 0.16, h * 0.32)
    ctx.stroke()
    for i in range(5):
        px = cx - w * 0.36 + i * (w * 0.72 / 4.0)
        ctx.move_to(px, cy + h * 0.42 - s * 0.08)
        ctx.line_to(px, cy + h * 0.42 + s * 0.14 - s * 0.08)
    ctx.stroke()
    ctx.restore()


def glyph_sensor(ctx, cx, cy, size, ink, alpha=1.0):
    s = float(size)
    ctx.save()
    ctx.set_source_rgba(ink[0], ink[1], ink[2], alpha)
    ctx.set_line_width(max(1.8, s * 0.08))
    ctx.new_path()
    ctx.arc(cx, cy, s * 0.36, 0, math.tau)
    ctx.stroke()
    ctx.new_path()
    ctx.arc(cx, cy, s * 0.08, 0, math.tau)
    ctx.fill()
    ctx.restore()


def glyph_clock(ctx, cx, cy, size, ink, alpha=1.0):
    s = float(size)
    ctx.save()
    ctx.set_source_rgba(ink[0], ink[1], ink[2], alpha)
    ctx.set_line_width(max(1.8, s * 0.08))
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    ctx.new_path()
    ctx.arc(cx, cy, s * 0.38, 0, math.tau)
    ctx.stroke()
    ctx.move_to(cx, cy - s * 0.24)
    ctx.line_to(cx, cy)
    ctx.line_to(cx + s * 0.18, cy + s * 0.10)
    ctx.stroke()
    ctx.restore()


def glyph_weather(ctx, cx, cy, size, ink, alpha=0.96, kind="cloudy", night=False):
    draw_weather_symbol(ctx, cx, cy, size * 1.05, kind, ink, alpha, night)


def _glyph(ctx, kind: str, cx: float, cy: float, size: float, ink, alpha=0.96, **kw):
    if kind in ("cpu", "gpu"):
        glyph_chip(ctx, cx, cy, size, ink, alpha)
    elif kind == "ram":
        glyph_memory(ctx, cx, cy, size, ink, alpha)
    elif kind == "sensor":
        glyph_sensor(ctx, cx, cy, size, ink, alpha)
    elif kind == "clock":
        glyph_clock(ctx, cx, cy, size, ink, alpha)
    elif kind == "down":
        icons.arrow_down(ctx, cx, cy, size * 0.88, ink, alpha, width=max(2.2, size * 0.13))
    elif kind == "up":
        icons.arrow_up(ctx, cx, cy, size * 0.88, ink, alpha, width=max(2.2, size * 0.13))
    elif kind == "media":
        icons.music_note(ctx, cx, cy, size * 0.95, ink, alpha)
    elif kind == "rss":
        icons.rss(ctx, cx, cy, size, ink, alpha)
    elif kind == "browser":
        icons.globe(ctx, cx, cy, size, ink, alpha)
    elif kind == "play":
        icons.play(ctx, cx, cy, size * 0.92, ink, alpha)
    elif kind == "pause":
        icons.pause(ctx, cx, cy, size * 0.92, ink, alpha)
    elif kind == "weather":
        glyph_weather(ctx, cx, cy, size, ink, alpha, kw.get("kind_weather", "cloudy"), kw.get("night", False))


def _face_glyph(ctx, tile, kind, g, ink, alpha=0.96, **kw):
    cfg = getattr(tile, "config", None)
    glyphs = getattr(cfg, "glyphs", None) or {}
    path = glyphs.get(getattr(tile.spec, "id", "")) or glyphs.get(tile.type_name)
    if path:
        surf, iw, ih = load_theme_image(path)
        if surf is not None and iw > 0 and ih > 0:
            size = float(g["glyph"])
            scale = size / max(iw, ih)
            ctx.save()
            ctx.translate(g["glyph_cx"], g["glyph_cy"])
            ctx.scale(scale, scale)
            ctx.translate(-iw / 2.0, -ih / 2.0)
            ctx.set_source_surface(surf, 0, 0)
            ctx.get_source().set_filter(cairo.FILTER_GOOD)
            ctx.paint_with_alpha(alpha)
            ctx.restore()
            return
    _glyph(ctx, kind, g["glyph_cx"], g["glyph_cy"], g["glyph"], ink, alpha, **kw)


def _draw_name(ctx, tile, ink):
    r = tile.rect
    g = _geom(tile)
    name = _tile_name(tile)
    weight = theme_font_weight(getattr(tile, "config", None))
    size = _fit(ctx, name, weight, NAME_PX, r.w - 2 * PAD, 16.0)
    T.draw_text(ctx, r.x + PAD, g["name_baseline"], name, weight, size, ink, 0.96)


def _bar(ctx, x, y, w, h, frac, ink):
    frac = clamp(frac)
    fill_rect(ctx, x, y, w, h, ink, 0.25)
    if frac > 0.001:
        fill_rect(ctx, x, y, max(2.0, w * frac), h, ink, 0.96)


def _draw_big(ctx, x, baseline, text, ink, target_size, max_w, *, unit=None, tracking=-2.0):
    size = _fit(ctx, text, "light", target_size, max_w, 20.0, tracking=tracking)
    tw = T.draw_text(ctx, x, baseline, text, "light", size, ink, 0.99, tracking=tracking)
    if unit:
        us = max(16.0, min(22.0, size * 0.36))
        T.draw_text(ctx, x + tw + 4, baseline, unit, "semibold", us, ink, 0.90)
    return tw


def _small_metric(ctx, tile, g, ink, *, caption, main, unit=None, detail=None, frac=None, glyph=None,
                  glyph_kw=None):
    r = tile.rect
    x, w = g["x"], g["w"]
    if glyph:
        _face_glyph(ctx, tile, glyph, g, ink, **(glyph_kw or {}))
    # caption top-left >=16, fits beside the glyph
    cap = str(caption).lower()
    cs = _fit(ctx, cap, "semibold", CAP_PX, w - g["glyph"] - 4, 16.0)
    T.draw_text(ctx, x, g["cap_baseline"], cap, "semibold", cs, ink, 0.82)
    max_w = w - (g["glyph"] if glyph else 0.0) - 4 if not unit else w
    _draw_big(ctx, x, g["big_baseline"], main, ink, g["big"], w, unit=unit, tracking=-1.5)
    if frac is not None:
        _bar(ctx, x, g["bar_y"], w, 5.0, frac, ink)
    if detail:
        ds = _fit(ctx, detail, "semibold", SEC_PX, w, 16.0)
        T.draw_text(ctx, x, g["sec1"] if frac is not None else g["bar_y"] + 14.0, detail,
                    "semibold", ds, ink, 0.84)


# ---------------------------------------------------------------------------
# CPU / GPU / RAM / sensor / network
# ---------------------------------------------------------------------------

def _draw_metric_face(ctx, tile, ink, state, now, *, kind, alt):
    r = tile.rect
    g = _geom(tile)
    x, w = g["x"], g["w"]
    v = g["v"]
    small = g["small"]

    # Data ----------------------------------------------------------------
    if kind in ("cpu", "gpu"):
        pref = kind
        load = max(0.0, min(100.0, state.value(f"{pref}_load")))
        temp = state.value(f"{pref}_temp")
        clock = state.value(f"{pref}_clock")
        ok_load, ok_temp, ok_clock = (state.available(f"{pref}_load"), state.available(f"{pref}_temp"),
                                      state.available(f"{pref}_clock"))
        load_txt = f"{load:.0f}%" if ok_load else "—"
        temp_txt = f"{temp:.0f}°" if ok_temp else "—"
        clock_txt = f"{clock:.1f}" if ok_clock else "—"
        clock_unit = "ghz"
        frac = load / 100.0 if ok_load else 0.0
        if v == "wide":
            # Three equal columns: load, temperature, clock — all on one baseline.
            if alt:
                cols = (("temperature", temp_txt, None), ("clock", clock_txt, clock_unit),
                        ("load", load_txt, None))
            else:
                cols = (("load", load_txt, None), ("temperature", temp_txt, None),
                        ("clock", clock_txt, clock_unit))
            _wide_three(ctx, tile, g, ink, cols, frac=frac if not alt else None,
                        bar_col=0 if not alt else 2, glyph=kind)
            return
        if alt:
            main, unit, cap = temp_txt, "", "temperature"
            bits = []
            if ok_load:
                bits.append(f"load {load:.0f}%")
            if ok_clock:
                bits.append(f"{clock:.1f} ghz")
            detail = "  ·  ".join(bits)
            frac2 = None
        else:
            main, unit, cap = load_txt, "", "load"
            bits = []
            if ok_temp:
                bits.append(f"{temp:.0f}°")
            if ok_clock:
                bits.append(f"{clock:.1f} ghz")
            detail = "  ·  ".join(bits)
            frac2 = frac
        if small:
            _small_metric(ctx, tile, g, ink, caption=cap, main=main, unit=unit, frac=frac2, glyph=kind)
        else:
            _medium_metric(ctx, tile, g, ink, caption=cap, main=main, unit=unit, detail=detail,
                           frac=frac2, glyph=kind)
        return

    if kind == "ram":
        pct = max(0.0, min(100.0, state.value("ram_percent")))
        used = state.value("ram_used")
        avail = state.value("ram_available")
        total = state.value("ram_total")
        ok_pct = state.available("ram_percent")
        ok_used, ok_avail, ok_total = (state.available("ram_used"), state.available("ram_available"),
                                       state.available("ram_total"))
        if v == "wide":
            if alt:
                cols = (("available", f"{avail:.1f}" if ok_avail else "—", "gb"),
                        ("used", f"{used:.1f}" if ok_used else "—", "gb"),
                        ("total", f"{total:.1f}" if ok_total else "—", "gb"))
            else:
                cols = (("used", f"{pct:.0f}%" if ok_pct else "—", None),
                        ("used", f"{used:.1f}" if ok_used else "—", "gb"),
                        ("free", f"{avail:.1f}" if ok_avail else "—", "gb"))
            _wide_three(ctx, tile, g, ink, cols, frac=(pct / 100.0 if ok_pct else 0.0) if not alt else None,
                        bar_col=0, glyph="ram")
            return
        if alt:
            main = f"{avail:.1f}" if ok_avail else "—"
            unit = "gb"
            cap = "available"
            frac2 = clamp(avail / total) if ok_avail and ok_total and total > 0 else 0.0
            detail = f"{used:.1f} gb used" if ok_used else ""
        else:
            main = f"{pct:.0f}%" if ok_pct else "—"
            unit = None
            cap = "memory used"
            frac2 = pct / 100.0 if ok_pct else 0.0
            detail = f"{used:.1f} of {total:.1f} gb" if ok_used and ok_total else ""
        if small:
            _small_metric(ctx, tile, g, ink, caption=cap, main=main, unit=unit, frac=frac2, glyph="ram")
        else:
            _medium_metric(ctx, tile, g, ink, caption=cap, main=main, unit=unit, detail=detail,
                           frac=frac2, glyph="ram")
        return

    if kind == "sensor":
        sp = tile.sensor
        ok = state.available(sp.metric)
        val = state.value(sp.metric) if ok else 0.0
        from .tiles.sensor import sensor_fraction
        frac = sensor_fraction(sp, state, val) if ok else 0.0
        show_bar = sp.scale in ("percent", "fixed", "total")
        main = f"{val:.{sp.decimals}f}" if ok else "—"
        unit = sp.unit or ""
        cap = str(sp.label).lower() if alt else "sensor"
        if small:
            _small_metric(ctx, tile, g, ink, caption=cap, main=main, unit=unit,
                          frac=frac if show_bar else None, glyph="sensor")
        else:
            _medium_metric(ctx, tile, g, ink, caption=cap, main=main, unit=unit, detail=None,
                           frac=frac if show_bar else None, glyph="sensor")
        return

    if kind == "network":
        rx = max(0.0, state.value("net_rx"))
        tx = max(0.0, state.value("net_tx"))
        ok_rx, ok_tx = state.available("net_rx"), state.available("net_tx")
        if alt:
            main = f"{tx:.2f}" if ok_tx else "—"
            cap = "upload"
            detail = f"download {rx:.2f} mb/s" if ok_rx else ""
            glyph = "up"
        else:
            main = f"{rx:.2f}" if ok_rx else "—"
            cap = "download"
            detail = f"upload {tx:.2f} mb/s" if ok_tx else ""
            glyph = "down"
        if small:
            _small_metric(ctx, tile, g, ink, caption=cap, main=main, unit="mb/s", glyph=glyph)
        else:
            _medium_metric(ctx, tile, g, ink, caption=cap, main=main, unit="mb/s", detail=detail,
                           frac=None, glyph=glyph)
        return


def _medium_metric(ctx, tile, g, ink, *, caption, main, unit=None, detail=None, frac=None, glyph=None,
                   glyph_kw=None):
    r = tile.rect
    x, w = g["x"], g["w"]
    if glyph:
        _face_glyph(ctx, tile, glyph, g, ink, **(glyph_kw or {}))
    cs = _fit(ctx, str(caption).lower(), "semibold", CAP_PX, w - g["glyph"] - 2, 16.0)
    T.draw_text(ctx, x, g["cap_baseline"], str(caption).lower(), "semibold", cs, ink, 0.84)
    unit_w = _text_w(ctx, unit, "semibold", 21.0) + 6 if unit else 0.0
    _draw_big(ctx, x, g["big_baseline"], main, ink, g["big"], w - unit_w, unit=unit, tracking=-2.0)
    if frac is not None:
        _bar(ctx, x, g["bar_y"], w, 5.0, frac, ink)
    if detail:
        dy = g["sec1"] if frac is not None else g["bar_y"] + 20.0
        ds = _fit(ctx, detail, "semibold", SEC_PX, w, 16.0)
        T.draw_text(ctx, x, dy, detail, "semibold", ds, ink, 0.84)


def _wide_three(ctx, tile, g, ink, cols, *, frac=None, bar_col=0, glyph=None):
    """Wide tile: three values sharing one baseline, using the full width."""
    r = tile.rect
    x, w = g["x"], g["w"]
    if glyph:
        _face_glyph(ctx, tile, glyph, g, ink)
    n = 3
    gap = 12.0
    col_w = (w - gap * (n - 1)) / n
    for i, (cap, val, unit) in enumerate(cols):
        cx = x + i * (col_w + gap)
        cw = max(40.0, col_w)
        cs = _fit(ctx, str(cap).lower(), "semibold", CAP_PX, cw, 16.0)
        T.draw_text(ctx, cx, g["cap_baseline"], str(cap).lower(), "semibold", cs, ink, 0.84)
        unit_w = _text_w(ctx, unit, "semibold", 20.0) + 5 if unit else 0.0
        _draw_big(ctx, cx, g["big_baseline"], val, ink, g["big"], cw - unit_w, unit=unit, tracking=-2.0)
        if frac is not None and i == bar_col:
            _bar(ctx, cx, g["bar_y"], max(32.0, min(cw, 130.0)), 5.0, frac, ink)


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------

def _weather_units(tile, snap) -> str:
    return str(tile.options.get("units") or (snap.units if snap is not None else "metric"))


def _draw_weather_face(ctx, tile, ink, state, now, alt):
    r = tile.rect
    g = _geom(tile)
    x, w = g["x"], g["w"]
    v = g["v"]
    small = g["small"]
    snap = state.resolve_weather(tile.options.get("location"))
    if snap is None or snap.temp_c is None:
        if snap is not None and snap.error and snap.temp_c is None:
            msg, hint = "forecast unavailable", "retrying automatically"
        else:
            msg, hint = "loading forecast…", "met norway"
        _face_glyph(ctx, tile, "weather", g, ink, kind_weather="cloudy")
        cap = (snap.name if snap is not None and snap.name else "weather").lower()
        _draw_fit(ctx, x, g["cap_baseline"], cap, ink, 0.84, size=CAP_PX, max_w=w - 34)
        size = _fit(ctx, msg, "light", g["big"], w, 20.0, tracking=-1.0)
        T.draw_text(ctx, x, g["big_baseline"], msg, "light", size, ink, 0.96, tracking=-1.0)
        if not small:
            T.draw_text(ctx, x, g["sec1"], hint, "semibold", SEC_PX, ink, 0.78)
        return
    units = _weather_units(tile, snap)
    cond = describe_symbol(snap.symbol)
    cap = (snap.name or "weather").lower()
    if not alt:
        _draw_fit(ctx, x, g["cap_baseline"], cap, ink, 0.84, size=CAP_PX, max_w=w - 34)
    _face_glyph(ctx, tile, "weather", g, ink, kind_weather=cond.kind, night=cond.night)

    if not alt:
        temp = temp_text(snap.temp_c, units, unit=False)
        unit = temp_unit(units)
        hi = temp_text(snap.high_c, units) if snap.high_c is not None else None
        lo = temp_text(snap.low_c, units) if snap.low_c is not None else None
        hl = f"high {hi}  low {lo}" if hi and lo else ""
        if small:
            _small_metric(ctx, tile, g, ink, caption=cap, main=temp, unit=unit, glyph=None)
            return
        if v == "wide":
            # Left: now conditions. Right: next hours using the tile width.
            _draw_big(ctx, x, g["big_baseline"], temp, ink, g["big"], 140.0, unit=unit, tracking=-2.0)
            _draw_fit(ctx, x, g["sec1"], cond.label.lower(), ink, 0.88, max_w=150.0)
            if hl:
                _draw_fit(ctx, x, g["sec2"], hl, ink, 0.82, max_w=170.0)
            hourly = list(snap.hourly or ())[:4]
            rx = x + w * 0.47
            rw = x + w - 30.0 - rx
            if hourly:
                cw = rw / len(hourly)
                for i, hr in enumerate(hourly):
                    cx = rx + cw * (i + 0.5)
                    T.draw_text(ctx, cx, g["cap_baseline"], hour_label(hr.time_iso, bool(getattr(tile.config, "hour12", False))), "semibold",
                                16.0, ink, 0.78, align="center")
                    ts = temp_text(hr.temp_c, units)
                    T.draw_text(ctx, cx, g["big_baseline"] - 8, ts, "light", 36.0, ink, 0.98,
                                align="center", tracking=-1.0)
                    if hr.precip_mm > 0.05:
                        T.draw_text(ctx, cx, g["sec1"], f"{hr.precip_mm:.1f} mm", "semibold",
                                    16.0, ink, 0.72, align="center")
            return
        _medium_metric(ctx, tile, g, ink, caption=cap, main=temp, unit=unit, detail=hl, glyph=None)
        if cond.label:
            # secondary condition line right under the value
            _draw_fit(ctx, x, g["sec2"], cond.label.lower(), ink, 0.82, max_w=w)
        return

    # Forecast / stats face -------------------------------------------------
    hi_t = temp_text(snap.high_c, units, unit=True) if snap.high_c is not None else "—"
    lo_t = temp_text(snap.low_c, units, unit=True) if snap.low_c is not None else "—"
    if small:
        _small_metric(ctx, tile, g, ink, caption="forecast", main=hi_t, glyph=None)
        return
    if v == "wide":
        T.draw_text(ctx, x, g["cap_baseline"], "forecast", "semibold", CAP_PX, ink, 0.84)
        _draw_big(ctx, x, g["big_baseline"], hi_t, ink, g["big"], 150.0, tracking=-2.0)
        T.draw_text(ctx, x, g["sec1"], f"low {lo_t}", "semibold", SEC_PX, ink, 0.84)
        bits = []
        if snap.wind_speed_ms is not None:
            bits.append(f"wind {wind_text(snap.wind_speed_ms, units)}")
        if snap.humidity is not None:
            bits.append(f"humidity {snap.humidity:.0f}%")
        if snap.pressure_hpa is not None:
            bits.append(f"{snap.pressure_hpa:.0f} hpa")
        if bits:
            line = "  ·  ".join(bits)
            _draw_fit(ctx, x, g["sec2"], line, ink, 0.80, max_w=w * 0.44)
        hourly = list(snap.hourly or ())[:4]
        if hourly:
            rx = x + w * 0.48
            rw = x + w - 30.0 - rx
            cw = rw / len(hourly)
            for i, hr in enumerate(hourly):
                cx = rx + cw * (i + 0.5)
                T.draw_text(ctx, cx, g["cap_baseline"], hour_label(hr.time_iso, bool(getattr(tile.config, "hour12", False))), "semibold",
                            16.0, ink, 0.78, align="center")
                ts = temp_text(hr.temp_c, units)
                T.draw_text(ctx, cx, g["big_baseline"] - 8, ts, "light", 36.0, ink, 0.98,
                            align="center", tracking=-1.0)
                if hr.precip_mm > 0.05:
                    T.draw_text(ctx, cx, g["sec1"], f"{hr.precip_mm:.1f} mm", "semibold",
                                16.0, ink, 0.72, align="center")
        return
    T.draw_text(ctx, x, g["cap_baseline"], "forecast", "semibold", CAP_PX, ink, 0.84)
    _draw_big(ctx, x, g["big_baseline"], hi_t, ink, g["big"], w, tracking=-2.0)
    T.draw_text(ctx, x, g["sec1"], f"low {lo_t}", "semibold", SEC_PX, ink, 0.84)
    bits = []
    if snap.wind_speed_ms is not None:
        bits.append(f"wind {wind_text(snap.wind_speed_ms, units)}")
    if snap.humidity is not None:
        bits.append(f"humidity {snap.humidity:.0f}%")
    if bits:
        line = "  ·  ".join(bits)
        _draw_fit(ctx, x, g["sec2"], line, ink, 0.80, max_w=w)


# ---------------------------------------------------------------------------
# News / RSS
# ---------------------------------------------------------------------------

def _domain(link: str) -> str:
    try:
        host = urlparse(link).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _metro_rss_rotation(tile, feed, now):
    items = feed.items if feed is not None else ()
    n = len(items)
    if n == 0:
        return 0, 0.0, 0, -1e9
    try:
        interval = max(3.0, min(60.0, float(tile.options.get("rotate_s", 7.0))))
    except (TypeError, ValueError):
        interval = 7.0
    stagger = (float(getattr(tile, "flip_offset", 0.0)) * 0.41) % interval
    tt = max(0.0, now) + stagger
    idx = int(tt // interval) % n
    key = (id(feed), n, items[0].title if n else "")
    if getattr(tile, "_metro_rss_key", None) != key:
        tile._metro_rss_key = key
        tile._metro_rss_idx = idx
        tile._metro_rss_from = idx
        tile._metro_rss_start = -1e9
    elif idx != getattr(tile, "_metro_rss_idx", idx):
        tile._metro_rss_from = getattr(tile, "_metro_rss_idx", idx)
        tile._metro_rss_idx = idx
        tile._metro_rss_start = now
    return idx, (tt % interval) / interval, getattr(tile, "_metro_rss_from", idx), \
        float(getattr(tile, "_metro_rss_start", -1e9))


def _draw_rss_face(ctx, tile, ink, state, now, alt):
    r = tile.rect
    g = _geom(tile)
    x, w = g["x"], g["w"]
    v = g["v"]
    small = g["small"]
    feed = state.resolve_feed(tile.options.get("source"))
    items = feed.items if feed is not None else ()
    source = (feed.name if feed is not None and feed.name else "news").lower()
    _draw_fit(ctx, x, g["cap_baseline"], source, ink, 0.84, size=CAP_PX, max_w=w - 34)
    _face_glyph(ctx, tile, "rss", g, ink, alpha=0.94)
    if not items:
        if feed is not None and feed.error:
            msg = "feed unavailable"
        elif feed is None:
            msg = "no feed configured"
        else:
            msg = "loading stories…"
        ms = _fit(ctx, msg, "light", 28.0 if not small else 20.0, w, 16.0, tracking=-0.5)
        T.draw_text(ctx, x, g["big_baseline"], msg, "light", ms, ink, 0.95, tracking=-0.5)
        return
    n = len(items)
    y_top = g["cap_baseline"] + 14.0
    y_bottom = g["name_baseline"] - 28.0
    if alt:
        # Top stories face.
        if small:
            it = items[0]
            size, lines = T.fit_wrap(ctx, it.title, "semibold", 16.0, w, 32.0, max_lines=2, min_size=13.0,
                                     line_height=1.1, tracking=-0.2)
            yy = y_top
            for ln in lines[:2]:
                T.draw_text(ctx, x, yy + size * 0.84, ln, "semibold", size, ink, 0.94)
                yy += size * 1.1
            return
        if v == "wide":
            rows = 3
            col_gap = 16.0
            col_w = (w - col_gap) / 2.0
            row_h = (y_bottom - y_top) / 3.0
            for i, it in enumerate(items[:6]):
                col, row = i // 3, i % 3
                cx = x + col * (col_w + col_gap)
                yy = y_top + row * row_h
                T.draw_text(ctx, cx, yy + 14, str(i + 1), "semibold", 16.0, ink, 0.62)
                ts, lines = T.fit_wrap(ctx, it.title, "semibold", 17.0, col_w - 24, row_h - 10,
                                       max_lines=2, min_size=14.0, line_height=1.1, tracking=-0.2)
                ly = yy
                for ln in lines[:2]:
                    T.draw_text(ctx, cx + 22, ly + ts * 0.85, ln, "semibold", ts, ink, 0.93)
                    ly += ts * 1.1
            return
        rows = min(3 if small else (4 if v == "tall" else 3), n)
        row_h = (y_bottom - y_top) / max(1, rows)
        for i, it in enumerate(items[:rows]):
            yy = y_top + i * row_h
            T.draw_text(ctx, x, yy + 14, str(i + 1), "semibold", 16.0, ink, 0.62)
            ts, lines = T.fit_wrap(ctx, it.title, "semibold", 18.0 if v != "wide" else 19.0, w - 26,
                                   row_h - 8, max_lines=2, min_size=16.0, line_height=1.1, tracking=-0.2)
            ly = yy
            for ln in lines[:2]:
                T.draw_text(ctx, x + 24, ly + ts * 0.85, ln, "semibold", ts, ink, 0.93)
                ly += ts * 1.1
        return
    # Rotating single headline face.
    idx, frac, from_idx, started = _metro_rss_rotation(tile, feed, now)
    cur = items[idx % n]
    prev = items[from_idx % n]
    p = clamp((now - started) / 0.42) if n > 1 else 1.0
    if v == "wide":
        left_w = w * 0.58
        right_x = x + left_w + 18.0
        right_w = x + w - right_x
        head_w = left_w
        right_items = [items[(idx + k) % n] for k in range(1, min(n, 4))]
    else:
        head_w = w
        right_items = []
        right_x = 0.0
        right_w = 0.0

    def draw_headline(item, dy, alpha):
        max_size = 32.0 if v == "wide" else 26.0 if not small else 17.0
        min_size = 16.0
        size, lines = T.fit_wrap(ctx, item.title, "light", max_size, head_w, y_bottom - y_top,
                                 max_lines=4 if not small else 3, min_size=min_size,
                                 line_height=1.09, tracking=-0.5)
        yy = y_top + dy
        for ln in lines:
            T.draw_text(ctx, x, yy + size * 0.88, ln, "light", size, ink, alpha, tracking=-0.5)
            yy += size * 1.09
    ctx.save()
    ctx.rectangle(x, y_top, head_w, y_bottom - y_top)
    ctx.clip()
    if p < 1.0 and prev.title != cur.title:
        e = ease_in_out_cubic(p)
        shift = (y_bottom - y_top) + 10
        ctx.save(); ctx.translate(0, -e * shift); draw_headline(prev, 0, 1.0 - 0.25 * e); ctx.restore()
        ctx.save(); ctx.translate(0, (1.0 - e) * shift); draw_headline(cur, 0, 0.75 + 0.25 * e); ctx.restore()
    else:
        draw_headline(cur, 0, 1.0)
    ctx.restore()
    if v == "wide" and right_items:
        row_h = (y_bottom - y_top) / max(1, len(right_items))
        for i, it in enumerate(right_items):
            yy = y_top + i * row_h
            ts, lines = T.fit_wrap(ctx, it.title, "semibold", 17.0, right_w, row_h - 6,
                                   max_lines=2, min_size=15.0, line_height=1.08, tracking=-0.2)
            ly = yy
            for ln in lines[:2]:
                T.draw_text(ctx, right_x, ly + ts * 0.85, ln, "semibold", ts, ink, 0.78)
                ly += ts * 1.08
    # small rotation progress bar on the right of the name line
    bar_w = 90.0
    bar_x = r.right - PAD - bar_w
    bar_y = g["name_baseline"] - 5.0
    fill_rect(ctx, bar_x, bar_y, bar_w, 3.0, ink, 0.24)
    if frac > 0:
        fill_rect(ctx, bar_x, bar_y, max(1.0, bar_w * frac), 3.0, ink, 0.92)


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------

def _time_parts(dt: datetime, hour12: bool):
    if hour12:
        h = dt.hour % 12 or 12
        suffix = "am" if dt.hour < 12 else "pm"
        return f"{h}:{dt.minute:02d}", suffix
    return f"{dt:%H:%M}", ""


def _tile_hour12(tile) -> bool:
    opts = getattr(tile, "options", {}) or {}
    if "hour12" in opts:
        return bool(opts["hour12"])
    return bool(getattr(getattr(tile, "config", None), "hour12", False))


def _draw_clock_face(ctx, tile, ink, state, now, alt):
    r = tile.rect
    g = _geom(tile)
    x, w = g["x"], g["w"]
    v = g["v"]
    small = g["small"]
    dt = datetime.now()
    hour12 = _tile_hour12(tile)
    time_str, suffix = _time_parts(dt, hour12)
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    mons = ("january", "february", "march", "april", "may", "june", "july",
            "august", "september", "october", "november", "december")
    _face_glyph(ctx, tile, "clock", g, ink, alpha=0.94)
    if not alt:
        T.draw_text(ctx, x, g["cap_baseline"], "time", "semibold", CAP_PX, ink, 0.82)
        if v == "wide":
            # Big time left, full date block right using the width.
            unit_w = 28.0 if suffix else 0.0
            _draw_big(ctx, x, g["big_baseline"], time_str, ink, g["big"], w * 0.44, tracking=-2.5)
            if suffix:
                tw = _text_w(ctx, time_str, "light", g["big"], -2.5)
                T.draw_text(ctx, x + tw + 8, g["big_baseline"] - 4, suffix, "semibold", 22.0, ink, 0.85)
            rx = x + w * 0.50
            T.draw_text(ctx, rx, g["cap_baseline"], days[dt.weekday()], "semibold", 18.0, ink, 0.88)
            T.draw_text(ctx, rx, g["big_baseline"] - 8, str(dt.day), "light", 48.0, ink, 0.98,
                        tracking=-1.5)
            dw = _text_w(ctx, str(dt.day), "light", 48.0, -1.5)
            T.draw_text(ctx, rx + dw + 10, g["big_baseline"] - 16, mons[dt.month - 1], "semibold",
                        18.0, ink, 0.86)
            T.draw_text(ctx, rx + dw + 10, g["big_baseline"] + 8, str(dt.year), "semibold",
                        17.0, ink, 0.74)
            sec = dt.second + dt.microsecond / 1e6
            _bar(ctx, x, g["sec1"] - 4, w * 0.44, 4.0, sec / 60.0, ink)
            return
        tw = _draw_big(ctx, x, g["big_baseline"], time_str, ink, g["big"], w, tracking=-2.0)
        if suffix and not small:
            T.draw_text(ctx, x + tw + 6, g["big_baseline"] - 2, suffix, "semibold", 20.0, ink, 0.86)
        date_line = f"{days[dt.weekday()][:3]} {dt.day} {mons[dt.month - 1][:3]}"
        if not small:
            _draw_fit(ctx, x, g["sec1"], date_line, ink, 0.84, max_w=w)
            sec = dt.second + dt.microsecond / 1e6
            _bar(ctx, x, g["sec2"] - 4, w, 4.0, sec / 60.0, ink)
        return
    # Alternate face: date first.
    _draw_fit(ctx, x, g["cap_baseline"], days[dt.weekday()], ink, 0.84, size=CAP_PX, max_w=w - 32)
    if v == "wide":
        _draw_big(ctx, x, g["big_baseline"], str(dt.day), ink, g["big"], 120.0, tracking=-2.5)
        rx = x + w * 0.34
        # Keep month, year and the "local time" caption on separate baselines
        # with clear gaps (the old layout overlapped month/year descenders).
        T.draw_text(ctx, rx, g["big_baseline"] - 36, mons[dt.month - 1], "semibold", 22.0, ink, 0.94)
        T.draw_text(ctx, rx, g["big_baseline"] + 12, str(dt.year), "light", 36.0, ink, 0.96, tracking=-1.5)
        T.draw_text(ctx, rx, g["sec1"], "local time", "semibold", SEC_PX, ink, 0.74)
        return
    _draw_big(ctx, x, g["big_baseline"], str(dt.day), ink, g["big"], w * 0.6, tracking=-2.0)
    if not small:
        _draw_fit(ctx, x, g["sec1"], mons[dt.month - 1], ink, 0.86, max_w=w)
        T.draw_text(ctx, x, g["sec2"], str(dt.year), "semibold", SEC_PX, ink, 0.76)


# ---------------------------------------------------------------------------
# Media
# ---------------------------------------------------------------------------

def _clean_artist(artist: str) -> str:
    for sfx in (" - Topic", " - VEVO", "VEVO"):
        if artist.endswith(sfx):
            artist = artist[: -len(sfx)].rstrip()
    return artist.strip()


def _draw_equalizer(ctx, x, y, w, h, state, now, ink, alpha=0.92, count=11):
    playing = state.media.playing
    count = max(4, int(count))
    gap = w / (count * 1.75)
    bar_w = max(3.0, (w - gap * (count - 1)) / count)
    phase = now * 2.2
    rest = (7, 13, 9, 16, 11, 20, 13, 18, 10, 15, 8, 12)
    for i in range(count):
        if playing:
            wave = (0.5 + 0.5 * math.sin(phase * 1.55 + i * 0.61)) * (
                0.42 + 0.58 * abs(math.sin(phase * 0.68 + i * 0.29 + 1.1)))
            bh = 3.0 + (h - 3.0) * clamp(wave * 1.12)
        else:
            bh = h * rest[i % len(rest)] / 20.0
        fill_rect(ctx, x + i * (bar_w + gap), y + h - bh, bar_w, bh, ink,
                  alpha if state.media.available else alpha * 0.5)


def _draw_media_face(ctx, tile, ink, state, now, alt):
    r = tile.rect
    g = _geom(tile)
    x, w = g["x"], g["w"]
    v = g["v"]
    small = g["small"]
    media = state.media
    title = (media.title.strip() or "nothing playing") if media.available else "nothing playing"
    artist = _clean_artist(media.artist) if media.available else "start a player on this pc"
    if not artist and media.available:
        artist = media.album.strip() if media.album else media.player or "unknown artist"
    playing = media.available and media.playing
    _face_glyph(ctx, tile, "pause" if playing else "play", g, ink, alpha=0.94)
    T.draw_text(ctx, x, g["cap_baseline"], "now playing", "semibold", CAP_PX, ink, 0.82)
    if alt:
        if small:
            T.draw_text(ctx, x, g["big_baseline"], "track", "light", 20.0, ink, 0.95)
            return
        elapsed = T.format_clock(state.media_position(now)) if media.available else "--:--"
        total = T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--"
        prog = state.media_progress(now) if media.available else 0.0
        if v == "wide":
            _draw_big(ctx, x, g["big_baseline"], elapsed, ink, g["big"], 150.0, tracking=-2.0)
            rx = x + w * 0.42
            T.draw_text(ctx, rx, g["cap_baseline"], "total", "semibold", CAP_PX, ink, 0.80)
            T.draw_text(ctx, rx, g["big_baseline"], total, "light", 46.0, ink, 0.95, tracking=-1.5)
            _bar(ctx, x, g["bar_y"], w * 0.72, 5.0, prog, ink)
            _draw_equalizer(ctx, x + w * 0.78, g["bar_y"] - 4, w * 0.22, 48.0, state, now, ink, 0.82,
                            count=9)
            _draw_fit(ctx, x, g["sec1"], title, ink, 0.82, max_w=w * 0.70)
            if artist:
                _draw_fit(ctx, x, g["sec2"], artist, ink, 0.72, max_w=w * 0.70)
            return
        T.draw_text(ctx, x, g["cap_baseline"], "elapsed", "semibold", CAP_PX, ink, 0.80)
        _draw_big(ctx, x, g["big_baseline"], elapsed, ink, g["big"], w * 0.6, tracking=-2.0)
        T.draw_text(ctx, x + w * 0.62, g["cap_baseline"], "total", "semibold", CAP_PX, ink, 0.80)
        T.draw_text(ctx, x + w * 0.62, g["big_baseline"], total, "light", 32.0, ink, 0.95)
        _bar(ctx, x, g["bar_y"], w, 5.0, prog, ink)
        _draw_fit(ctx, x, g["sec1"], title, ink, 0.84, max_w=w)
        return
    # Primary face: title/artist on the left; equalizer/progress uses wide space.
    if small:
        ts, lines = T.fit_wrap(ctx, title, "light", 19.0, w, 46.0, max_lines=2, min_size=16.0,
                               line_height=1.05, tracking=-0.4)
        yy = g["cap_baseline"] + 10.0
        for ln in lines[:2]:
            T.draw_text(ctx, x, yy + ts * 0.84, ln, "light", ts, ink, 0.97, tracking=-0.4)
            yy += ts * 1.05
        return
    if v == "wide":
        left_w = w * 0.56
        ts, lines = T.fit_wrap(ctx, title, "light", 31.0, left_w, 94.0, max_lines=3, min_size=20.0,
                               line_height=1.06, tracking=-0.5)
        yy = g["cap_baseline"] + 12.0
        for ln in lines[:3]:
            T.draw_text(ctx, x, yy + ts * 0.86, ln, "light", ts, ink, 0.98, tracking=-0.5)
            yy += ts * 1.06
        if artist:
            _draw_fit(ctx, x, g["sec2"], artist, ink, 0.80, max_w=left_w)
        rx = x + left_w + 18.0
        rw = x + w - rx
        _draw_equalizer(ctx, rx, g["cap_baseline"] + 6, rw, 72.0, state, now, ink, 0.90, count=14)
        prog = state.media_progress(now) if media.available else 0.0
        _bar(ctx, rx, g["bar_y"] + 2, rw, 5.0, prog, ink)
        elapsed = T.format_clock(state.media_position(now)) if media.available else "--:--"
        total = T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--"
        T.draw_text(ctx, rx, g["sec1"] + 4, elapsed, "semibold", SEC_PX, ink, 0.82)
        T.draw_text(ctx, rx + rw, g["sec1"] + 4, total, "semibold", SEC_PX, ink, 0.82, align="right")
        return
    # medium/tall media tile: title, artist, equalizer, progress
    ts, lines = T.fit_wrap(ctx, title, "light", 28.0, w, 92.0, max_lines=3, min_size=18.0,
                           line_height=1.06, tracking=-0.4)
    yy = g["cap_baseline"] + 8.0
    for ln in lines[:3]:
        T.draw_text(ctx, x, yy + ts * 0.86, ln, "light", ts, ink, 0.98, tracking=-0.4)
        yy += ts * 1.06
    if artist:
        _draw_fit(ctx, x, g["sec1"], artist, ink, 0.82, max_w=w)
    _draw_equalizer(ctx, x, g["bar_y"] + 8, w * 0.55, 34.0, state, now, ink, 0.86, count=10)
    prog = state.media_progress(now) if media.available else 0.0
    _bar(ctx, x, g["bar_y"] + 12, w, 5.0, prog, ink)
    elapsed = T.format_clock(state.media_position(now)) if media.available else "--:--"
    total = T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--"
    T.draw_text(ctx, x, g["sec2"] + 4, elapsed, "semibold", SEC_PX, ink, 0.80)
    T.draw_text(ctx, x + w, g["sec2"] + 4, total, "semibold", SEC_PX, ink, 0.80, align="right")


# ---------------------------------------------------------------------------
# Browser (on-device Internet Explorer tile)
# ---------------------------------------------------------------------------

def _draw_browser_face(ctx, tile, ink, state, now, alt):
    r = tile.rect
    g = _geom(tile)
    x, w = g["x"], g["w"]
    v = g["v"]
    small = g["small"]
    try:
        target = str(tile.target_url() or "").strip()
    except Exception:
        target = str(getattr(getattr(tile, "config", None), "browser_home", "") or "").strip()
    home = _domain(target) or ("new tab page" if not target else target)
    _face_glyph(ctx, tile, "browser", g, ink, alpha=0.94)
    caption = "browser" if alt else "internet"
    cs = _fit(ctx, caption, "semibold", CAP_PX, w - g["glyph"] - 4, 16.0)
    T.draw_text(ctx, x, g["cap_baseline"], caption, "semibold", cs, ink, 0.82)

    def fit_line(text, max_w, size=SEC_PX, alpha=0.84, baseline=None, lx=None):
        ts, lines = T.fit_wrap(ctx, text, "semibold", size, max_w, size * 1.25,
                               max_lines=1, min_size=16.0)
        if lines:
            T.draw_text(ctx, lx if lx is not None else x, baseline if baseline is not None else g["sec1"],
                        lines[0], "semibold", ts, ink, alpha)

    def emblem(cx, cy, size, alpha=1.0):
        draw_browser_emblem(ctx, cx, cy, size, ink=ink, orbit=ink,
                            ink_alpha=alpha, orbit_alpha=0.58 * alpha)

    if small:
        emblem(x + 20.0, g["big_baseline"] - 10.0, 46.0)
        return

    if v == "wide":
        emblem(x + 36.5, g["big_baseline"] - 14.0, 84.0)
        rx = x + max(w * 0.32, 126.0)
        rw = x + w - rx
        headline = "internet explorer" if alt else home
        shape_sz, lines = T.fit_wrap(ctx, headline, "light", 34.0, rw, 78.0, max_lines=2,
                                     min_size=20.0, line_height=1.06, tracking=-0.5)
        yy = g["cap_baseline"] + 20.0
        for ln in lines[:2]:
            T.draw_text(ctx, rx, yy + shape_sz * 0.88, ln, "light", shape_sz, ink, 0.98,
                        tracking=-0.5)
            yy += shape_sz * 1.06
        fit_line("tap to open", rw, alpha=0.78, baseline=g["sec1"] + 4.0, lx=rx)
        return

    emblem(x + 30.5, g["big_baseline"] - 16.0, 70.0)
    fit_line(home if not alt else "internet explorer", w, alpha=0.86)
    fit_line("tap to open", w, alpha=0.74, baseline=g["sec2"])


# ---------------------------------------------------------------------------
# Public face entry points
# ---------------------------------------------------------------------------

def draw_metro_face(ctx: cairo.Context, tile, state, now: float, alt: bool = False) -> None:
    r = tile.rect
    opacity = float(getattr(getattr(tile, "config", None), "tile_opacity", 1.0) or 1.0)
    fill_rect(ctx, r.x, r.y, r.w, r.h, tile.palette.accent, clamp(opacity, 0.4, 1.0))
    kind = tile.type_name
    if kind in ("cpu", "gpu", "ram", "network", "sensor"):
        _draw_metric_face(ctx, tile, tile.ink, state, now, kind=kind, alt=alt)
    elif kind == "weather":
        _draw_weather_face(ctx, tile, tile.ink, state, now, alt)
    elif kind == "rss":
        _draw_rss_face(ctx, tile, tile.ink, state, now, alt)
    elif kind == "clock":
        _draw_clock_face(ctx, tile, tile.ink, state, now, alt)
    elif kind == "media":
        _draw_media_face(ctx, tile, tile.ink, state, now, alt)
    elif kind == "browser":
        _draw_browser_face(ctx, tile, tile.ink, state, now, alt)
    else:
        T.draw_text(ctx, r.x + PAD, r.y + 40, "tile", "semibold", 17.0, tile.ink, 0.8)
    _draw_name(ctx, tile, tile.ink)


def draw_metro_tile_with_flip(ctx: cairo.Context, tile, state, now: float, edit_mode: bool = False) -> None:
    period = max(4.0, tile.flip_period)
    hold = min(period * 0.45, tile.alt_hold)
    dur = tile.flip_duration
    span = max(0.2, period - hold - dur - 0.2)
    delay = 0.15 + (tile.flip_offset % span)
    phase = (now - delay) % period
    in_alt = phase < hold
    progress = None
    if 0.0 <= phase < dur:
        progress = phase / dur
        incoming_alt = True
    elif hold <= phase < hold + dur:
        progress = (phase - hold) / dur
        incoming_alt = False
    if progress is None or edit_mode:
        draw_metro_face(ctx, tile, state, now, alt=in_alt and not edit_mode)
        return
    r = tile.rect
    e = ease_in_out_cubic(progress)
    shift = r.h + 8.0
    ctx.save()
    ctx.rectangle(r.x, r.y, r.w, r.h)
    ctx.clip()
    ctx.save()
    ctx.translate(0, -e * shift)
    draw_metro_face(ctx, tile, state, now, alt=not incoming_alt)
    ctx.restore()
    ctx.save()
    ctx.translate(0, (1.0 - e) * shift)
    draw_metro_face(ctx, tile, state, now, alt=incoming_alt)
    ctx.restore()
    ctx.restore()
