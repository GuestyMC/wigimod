"""Responsive faces, alternate live-tile faces and staggered flip rendering.

Native layouts (CPU/GPU/RAM/Network medium 2x2, Clock/Media tall 1x2) live in
their tile modules.  This module supplies compact (small/tall/wide) variants
for built-in tiles plus the alternate "back" faces used by the staggered
Metro flip timers.  Every layout shares the same 16 px internal padding and
header baseline so text aligns across tiles.
"""
from __future__ import annotations

import math
from datetime import datetime

import cairo

from ..core.animation import ease_in_out_cubic
from . import icons
from . import metro_tiles
from . import text as T
from .tiles.base import (
    TILE_PAD,
    draw_sparkline,
    fill_circle,
    fill_rect,
    history_points,
    ring_gauge,
    SparklineStyle,
    tile_header,
    tile_progress,
    tile_rule,
)

NATIVE_VARIANT = {"cpu": "medium", "gpu": "medium", "ram": "medium", "network": "medium", "clock": "tall", "media": "tall", "sensor": "any"}
ANALOG = None


def _fmt(v: float, dec: int) -> str:
    return f"{v:.{dec}f}"


def _graph_pts(state, name: str, now: float, window: float = 20.0, live: float | None = None):
    pts = history_points(state.history(name), now, window, 0, 1)
    if pts:
        pts = pts + [(1.0, state.value(name) if live is None else live)]
    return pts


def _draw_equalizer(ctx, x: float, y: float, w: float, h: float, state, now: float, ink, count: int = 13, bar_w: float = 6.0, playing: bool = False) -> None:
    count = max(4, int(count))
    gap = (w - count * bar_w) / max(1, count - 1)
    bottom = y + h
    phase = now * 2.2
    rest = (7, 13, 9, 16, 11, 20, 13, 18, 10, 15, 8, 12, 6, 14, 9, 17, 11, 15, 8, 13)
    for i in range(count):
        if playing:
            wave = (0.5 + 0.5 * math.sin(phase * 1.55 + i * 0.61)) * (0.42 + 0.58 * abs(math.sin(phase * 0.68 + i * 0.29 + 1.1)))
            bh = 4.0 + (h - 4.0) * max(0.0, min(1.0, wave * 1.12))
        else:
            bh = h * rest[i % len(rest)] / 20.0
        fill_rect(ctx, x + i * (bar_w + gap), bottom - bh, bar_w, bh, ink, 0.95 if state.media.available else 0.45)


def draw_analog_clock(ctx, cx: float, cy: float, r: float, ink, now: float | None = None) -> None:
    dt = datetime.now()
    sec = dt.second + dt.microsecond / 1_000_000.0
    minute = dt.minute + sec / 60.0
    hour = (dt.hour % 12) + minute / 60.0
    ring_gauge(ctx, cx, cy, r - 4.0, max(3.0, r * 0.055), sec / 60.0, ink, track_alpha=0.24)
    for i in range(12):
        a = -math.pi / 2.0 + i * math.tau / 12.0
        r0 = (r - 18.0) if i % 3 == 0 else (r - 12.0)
        ctx.set_source_rgba(ink[0], ink[1], ink[2], 0.72)
        ctx.set_line_width(max(1.6, r * 0.035) if i % 3 == 0 else max(1.0, r * 0.02))
        ctx.set_line_cap(cairo.LINE_CAP_BUTT)
        ctx.move_to(cx + math.cos(a) * r0, cy + math.sin(a) * r0)
        ctx.line_to(cx + math.cos(a) * (r - 7.0), cy + math.sin(a) * (r - 7.0))
        ctx.stroke()

    def hand(deg: float, length: float, width: float, alpha: float) -> None:
        a = math.radians(deg - 90.0)
        ctx.set_source_rgba(ink[0], ink[1], ink[2], alpha)
        ctx.set_line_width(width)
        ctx.set_line_cap(cairo.LINE_CAP_BUTT)
        ctx.move_to(cx - math.cos(a) * length * 0.12, cy - math.sin(a) * length * 0.12)
        ctx.line_to(cx + math.cos(a) * length, cy + math.sin(a) * length)
        ctx.stroke()

    hand(hour * 30.0, r * 0.48, max(4.0, r * 0.075), 1.0)
    hand(minute * 6.0, r * 0.68, max(2.8, r * 0.048), 1.0)
    hand(sec * 6.0, r * 0.78, max(1.8, r * 0.02), 0.95)
    fill_circle(ctx, cx, cy, max(3.5, r * 0.055), ink, 1.0)


def _short_tag(ink, alpha: float = 0.86):
    return (ink[0], ink[1], ink[2], alpha)


# ---------------------------------------------------------------------------
# Compact faces (non-native tile sizes)
# ---------------------------------------------------------------------------

def _compact_cpu(ctx, tile, state, now, ink, alt: bool = False) -> None:
    r, kind = tile.rect, tile.type_name
    pref = "cpu" if kind == "cpu" else "gpu"
    v = tile.variant()
    fill_rect(ctx, r.x, r.y, r.w, r.h, tile.palette.accent)
    max_w = r.w - 2 * TILE_PAD
    load = max(0.0, min(100.0, state.value(f"{pref}_load")))
    load_ok = state.available(f"{pref}_load")
    if v == "small":
        tile_header(ctx, tile, kind)
        ring_cx, ring_cy = r.right - TILE_PAD - 23, r.y + 78
        ring_gauge(ctx, ring_cx, ring_cy, 21.0, 6.0, load / 100.0 if load_ok else 0.0, ink, track_alpha=0.24)
        val = f"{load:.0f}%" if load_ok else "—"
        size = T.fit_size(ctx, val, "bold", 40, max_w - 64, 20, tracking=-1.0)
        T.draw_text(ctx, r.x + TILE_PAD, r.y + 82, val, "bold", size, ink, 1.0, tracking=-1.0)
        sub = (f"{state.value(f'{pref}_temp'):.0f}°C · {state.value(f'{pref}_clock'):.1f} GHz"
               if state.available(f"{pref}_temp") and state.available(f"{pref}_clock") else "LIVE")
        T.draw_text(ctx, r.x + TILE_PAD, r.bottom - TILE_PAD, sub, "semibold", 10.5, ink, 0.84)
        return
    if v == "wide":
        short = state.cpu_short_name() if pref == "cpu" else state.gpu_short_name()
        tile_header(ctx, tile, kind, short)
        x = r.x + TILE_PAD
        T.draw_text(ctx, x, r.y + 112, kind.upper(), "bold", 66, ink, 1.0, tracking=-1.2)
        size = T.fit_size(ctx, short, "semibold", 13, max_w * 0.48, 9, tracking=1.4)
        T.draw_text(ctx, x + 1, r.y + 138, short, "semibold", size, ink, 0.82, tracking=1.4)
        if pref == "cpu":
            foot = f"{state.cpu_cores} CORES · {state.cpu_threads} THREADS" if state.cpu_cores else "LIVE"
        else:
            foot = f"{state.value('gpu_mem_total'):.0f} GB VRAM · GRAPHICS" if state.available("gpu_mem_total") else "GRAPHICS"
        fsize = T.fit_size(ctx, foot, "semibold", 11.5, max_w * 0.5, 8.5, tracking=1.1)
        T.draw_text(ctx, x + 1, r.bottom - TILE_PAD, foot, "semibold", fsize, ink, 0.80, tracking=1.1)
        # Temp + clock stat pairs under the wordmark.
        for i, (label, key, fmt, unit) in enumerate((
            ("TEMP", f"{pref}_temp", "{:.0f}", "°C"),
            ("CLOCK", f"{pref}_clock", "{:.1f}", "GHz"),
        )):
            sx = r.x + TILE_PAD + i * 128
            ok = state.available(key)
            val = (fmt.format(state.value(key)) + unit) if ok else "—"
            T.draw_text(ctx, sx, r.y + 190, val, "bold", 23, ink, 1.0, tracking=-0.5)
            T.draw_text(ctx, sx, r.y + 210, label, "semibold", 10, ink, 0.78, tracking=1.4)
        cx = r.right - TILE_PAD - 88.0
        cy = r.y + 132.0
        ring_gauge(ctx, cx, cy, 72.0, 13.0, load / 100.0 if load_ok else 0.0, ink, track_alpha=0.24)
        val = f"{load:.0f}%" if load_ok else "—"
        T.draw_text(ctx, cx, cy + 12, val, "bold", 40, ink, 1.0, align="center", tracking=-1.0)
        T.draw_text(ctx, cx, cy + 34, "LOAD", "semibold", 10.5, ink, 0.80, tracking=1.6, align="center")
        return
    # tall
    tile_header(ctx, tile, kind)
    cx, cy = r.x + r.w / 2.0, r.y + 132.0
    ring_gauge(ctx, cx, cy, 56.0, 11.0, load / 100.0 if load_ok else 0.0, ink, track_alpha=0.24)
    T.draw_text(ctx, cx, cy + 12, f"{load:.0f}%" if load_ok else "—", "bold", 34, ink, 1.0, align="center")
    sub = (f"{state.value(f'{pref}_temp'):.0f}°C  ·  {state.value(f'{pref}_clock'):.1f} GHz"
           if state.available(f"{pref}_temp") and state.available(f"{pref}_clock") else "LIVE")
    size = T.fit_size(ctx, sub, "semibold", 12, max_w, 9)
    T.draw_text(ctx, cx, r.bottom - TILE_PAD, sub, "semibold", size, ink, 0.85, align="center")


def _compact_ram(ctx, tile, state, now, ink) -> None:
    r, v = tile.rect, tile.variant()
    fill_rect(ctx, r.x, r.y, r.w, r.h, tile.palette.accent)
    pct = max(0.0, min(100.0, state.value("ram_percent")))
    pct_ok = state.available("ram_percent")
    max_w = r.w - 2 * TILE_PAD
    x = r.x + TILE_PAD
    frac = pct / 100.0 if pct_ok else 0.0
    if v == "small":
        tile_header(ctx, tile, "RAM")
        pct_txt = f"{pct:.0f}%" if pct_ok else "—"
        size = T.fit_size(ctx, pct_txt, "bold", 42, max_w, 22, tracking=-1.2)
        T.draw_text(ctx, x, r.y + 80, pct_txt, "bold", size, ink, 1.0, tracking=-1.2)
        sub = f"{state.value('ram_used'):.1f} / {state.value('ram_total'):.1f} GB" if state.available("ram_used") and state.available("ram_total") else "MEMORY"
        T.draw_text(ctx, x, r.y + 96, sub, "semibold", 10.5, ink, 0.84)
        tile_progress(ctx, x, r.bottom - TILE_PAD - 5, max_w, 5, frac, ink, 0.25)
        return
    if v == "wide":
        tile_header(ctx, tile, "MEMORY", f"OF {state.value('ram_total'):.1f} GB" if state.available("ram_total") else "RAM")
        num = f"{pct:.0f}" if pct_ok else "—"
        size = T.fit_size(ctx, num, "bold", 112, max_w * 0.42, 48, tracking=-2.0)
        T.draw_text(ctx, x, r.y + 184, num, "bold", size, ink, 1.0, tracking=-2.0)
        w = T.text_width(ctx, num, "bold", size, -2.0)
        T.draw_text(ctx, x + w + 4, r.y + 184, "%", "semibold", 42, ink, 0.95)
        sx = r.x + r.w * 0.58
        rows = (("USED", "ram_used", 1), ("FREE", "ram_available", 1))
        for i, (lbl, key, dec) in enumerate(rows):
            y = r.y + 62 + i * 74
            T.draw_text(ctx, sx, y, lbl, "semibold", 10.5, ink, 0.78, tracking=1.4)
            val = f"{state.value(key):.1f} GB" if state.available(key) else "—"
            T.draw_text(ctx, sx, y + 34, val, "bold", 30, ink, 1.0)
        tile_progress(ctx, x, r.bottom - TILE_PAD - 16, max_w, 16, frac, ink, 0.25)
        return
    # tall
    tile_header(ctx, tile, "MEMORY", "RAM")
    pct_txt = f"{pct:.0f}%" if pct_ok else "—"
    size = T.fit_size(ctx, pct_txt, "bold", 68, max_w, 34, tracking=-1.5)
    T.draw_text(ctx, x, r.y + 134, pct_txt, "bold", size, ink, 1.0, tracking=-1.5)
    sub = f"{state.value('ram_used'):.1f} GB USED" if state.available("ram_used") else "MEMORY"
    T.draw_text(ctx, x, r.y + 160, sub, "semibold", 12.5, ink, 0.84)
    tile_progress(ctx, x, r.y + 196, max_w, 16, frac, ink, 0.25)
    total = f"OF {state.value('ram_total'):.1f} GB" if state.available("ram_total") else ""
    T.draw_text(ctx, x, r.bottom - TILE_PAD, total, "semibold", 11.5, ink, 0.80, tracking=1.2)


def _compact_network(ctx, tile, state, now, ink) -> None:
    r, v = tile.rect, tile.variant()
    fill_rect(ctx, r.x, r.y, r.w, r.h, tile.palette.accent)
    max_w = r.w - 2 * TILE_PAD
    x = r.x + TILE_PAD
    rx, tx = max(0.0, state.value("net_rx")), max(0.0, state.value("net_tx"))
    rx_ok, tx_ok = state.available("net_rx"), state.available("net_tx")
    iface = (state.net_interface or "NET").upper()
    if v == "small":
        tile_header(ctx, tile, "NET", iface)
        icons.arrow_down(ctx, x + 6, r.y + 52, 11, ink, 1.0, 2.4)
        val = f"{rx:.2f}" if rx_ok else "—"
        T.draw_text(ctx, x + 20, r.y + 61, val, "bold", 26, ink, 1.0, tracking=-0.6)
        T.draw_text(ctx, r.right - TILE_PAD, r.y + 61, "MB/s", "semibold", 10.5, ink, 0.8, align="right")
        icons.arrow_up(ctx, x + 6, r.y + 84, 10, ink, 1.0, 2.2)
        val = f"{tx:.2f}" if tx_ok else "—"
        T.draw_text(ctx, x + 20, r.y + 93, val, "bold", 20, ink, 1.0, tracking=-0.4)
        T.draw_text(ctx, r.right - TILE_PAD, r.y + 93, "MB/s", "semibold", 10, ink, 0.78, align="right")
        return
    if v == "wide":
        tile_header(ctx, tile, "NETWORK", iface)
        half = (max_w - 20) / 2.0
        mid = r.x + r.w / 2.0
        fill_rect(ctx, mid, r.y + 44, 1, r.h - 88, ink, 0.24)
        for i, (val, key, ok, arrow, label) in enumerate((
            (rx, "net_rx", rx_ok, "down", "DOWNLOAD"), (tx, "net_tx", tx_ok, "up", "UPLOAD"))):
            ox = x if i == 0 else mid + 16
            (icons.arrow_down if arrow == "down" else icons.arrow_up)(ctx, ox + 10, r.y + 88, 17, ink, 1.0, 3.0)
            txt = f"{val:.2f}" if ok else "—"
            size = T.fit_size(ctx, txt, "bold", 54, half - 78, 28, tracking=-1.0)
            T.draw_text(ctx, ox + 30, r.y + 104, txt, "bold", size, ink, 1.0, tracking=-1.0)
            T.draw_text(ctx, ox + half, r.y + 104, "MB/s", "semibold", 15, ink, 0.86, align="right")
            pts = _graph_pts(state, key, now, 20.0, val)
            vals = [p.value for p in state.history(key)] + [val, 0.25]
            draw_sparkline(ctx, ox, r.y + 124, half, 96, pts, ink, vmax=max(0.25, max(vals) * 1.15),
                           style=SparklineStyle(line_width=2.6, fill_alpha=0.15, baseline_alpha=0.20))
            T.draw_text(ctx, ox, r.bottom - TILE_PAD, label, "semibold", 10.5, ink, 0.78, tracking=1.4)
        return
    # tall
    tile_header(ctx, tile, "NETWORK")
    icons.arrow_down(ctx, x + 8, r.y + 58, 13, ink, 1.0, 2.6)
    T.draw_text(ctx, x + 24, r.y + 68, f"{rx:.2f}" if rx_ok else "—", "bold", 30, ink, 1.0, tracking=-0.6)
    T.draw_text(ctx, r.right - TILE_PAD, r.y + 68, "MB/s", "semibold", 10.5, ink, 0.8, align="right")
    draw_sparkline(ctx, x, r.y + 82, max_w, 42, _graph_pts(state, "net_rx", now, 20.0, rx), ink,
                   vmax=max(0.25, max([rx] + [p.value for p in state.history("net_rx")]) * 1.15))
    tile_rule(ctx, x, r.y + 140, max_w, ink, 0.20)
    icons.arrow_up(ctx, x + 8, r.y + 168, 13, ink, 1.0, 2.6)
    T.draw_text(ctx, x + 24, r.y + 178, f"{tx:.2f}" if tx_ok else "—", "bold", 30, ink, 1.0, tracking=-0.6)
    T.draw_text(ctx, r.right - TILE_PAD, r.y + 178, "MB/s", "semibold", 10.5, ink, 0.8, align="right")
    draw_sparkline(ctx, x, r.y + 192, max_w, 42, _graph_pts(state, "net_tx", now, 20.0, tx), ink,
                   vmax=max(0.15, max([tx] + [p.value for p in state.history("net_tx")]) * 1.15))


def _compact_clock(ctx, tile, state, now, ink) -> None:
    r, v = tile.rect, tile.variant()
    fill_rect(ctx, r.x, r.y, r.w, r.h, tile.palette.accent)
    dt = datetime.now()
    days = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
    mons_long = ("JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER")
    mons = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
    x = r.x + TILE_PAD
    max_w = r.w - 2 * TILE_PAD
    sec = dt.second + dt.microsecond / 1e6
    if "hour12" in tile.options:
        hour12 = bool(tile.options.get("hour12"))
    else:
        hour12 = bool(getattr(getattr(tile, "config", None), "hour12", False))
    time_str = (f"{dt.hour % 12 or 12}:{dt.minute:02d}") if hour12 else f"{dt:%H:%M}"
    if v == "small":
        tile_header(ctx, tile, days[dt.weekday()][:3], f"{dt.day} {mons[dt.month - 1]}")
        size = T.fit_size(ctx, "23:59", "bold", 46, max_w, 26, tracking=-1.5)
        T.draw_text(ctx, x, r.y + 80, time_str, "bold", size, ink, 1.0, tracking=-1.5)
        T.draw_text(ctx, x, r.y + 98, str(dt.year), "semibold", 12, ink, 0.82, tracking=1.0)
        tile_progress(ctx, x, r.bottom - TILE_PAD - 4, max_w, 4, sec / 60.0, ink, 0.25)
        return
    if v == "wide":
        tile_header(ctx, tile, days[dt.weekday()], f"{dt.day} {mons[dt.month - 1]} {dt.year}")
        tw_area = r.w * 0.56
        size = T.fit_size(ctx, "23:59", "bold", 112, tw_area - TILE_PAD, 56, tracking=-3.0)
        T.draw_text(ctx, x, r.y + 150, time_str, "bold", size, ink, 1.0, tracking=-3.0)
        T.draw_text(ctx, x + 2, r.y + 184, f"{dt.day} {mons[dt.month - 1]} {dt.year}", "semibold", 19, ink, 0.85, tracking=1.2)
        tile_progress(ctx, x, r.y + 214, tw_area - TILE_PAD, 5, sec / 60.0, ink, 0.25)
        rad = min(r.h * 0.34, 82.0)
        draw_analog_clock(ctx, r.right - TILE_PAD - rad - 6, r.y + r.h / 2.0 + 6, rad, ink, now)
        return
    # medium 2x2
    tile_header(ctx, tile, days[dt.weekday()], f"{dt.day} {mons[dt.month - 1]} {dt.year}")
    size = T.fit_size(ctx, "23:59", "bold", 96, max_w, 48, tracking=-3.0)
    T.draw_text(ctx, x, r.y + 132, time_str, "bold", size, ink, 1.0, tracking=-3.0)
    day_size = T.fit_size(ctx, str(dt.day), "bold", 68, max_w * 0.35, 40, tracking=-2.0)
    T.draw_text(ctx, x, r.y + 212, str(dt.day), "bold", day_size, ink, 1.0, tracking=-2.0)
    dw = T.text_width(ctx, str(dt.day), "bold", day_size, -2.0)
    mx = x + dw + 14
    T.draw_text(ctx, mx, r.y + 186, mons_long[dt.month - 1], "bold", 17, ink, 0.95, tracking=1.1)
    T.draw_text(ctx, mx, r.y + 212, str(dt.year), "semibold", 17, ink, 0.82, tracking=1.0)
    tile_progress(ctx, x, r.bottom - TILE_PAD - 5, max_w, 5, sec / 60.0, ink, 0.25)


def _compact_media(ctx, tile, state, now, ink) -> None:
    r, v = tile.rect, tile.variant()
    fill_rect(ctx, r.x, r.y, r.w, r.h, tile.palette.accent)
    max_w = r.w - 2 * TILE_PAD
    x = r.x + TILE_PAD
    media = state.media
    title = (media.title.strip() or "Nothing playing") if media.available else "Nothing playing"
    artist = media.artist.strip() if media.available else "Start a player on this PC"
    for sfx in (" - Topic", " - VEVO", "VEVO"):
        if artist.endswith(sfx):
            artist = artist[: -len(sfx)].rstrip()
    playing = media.playing
    if v == "small":
        tile_header(ctx, tile, "NOW PLAYING")
        if media.available:
            gx = r.right - TILE_PAD - 4
            if playing:
                icons.pause(ctx, gx, r.y + 22, 9, ink, 0.9)
            else:
                icons.play(ctx, gx + 1.5, r.y + 22, 9, ink, 0.9)
        ts, tlines = T.fit_wrap(ctx, title, "bold", 19, max_w, 36, max_lines=2, min_size=12, line_height=1.12, tracking=-0.2)
        y = r.y + 48
        for line in tlines[:2]:
            T.draw_text(ctx, x, y, line, "bold", ts, ink, 1.0, tracking=-0.2)
            y += ts * 1.12
        asize = T.fit_size(ctx, artist, "semibold", 11, max_w, 8.5)
        T.draw_text(ctx, x, r.y + 92, artist, "semibold", asize, ink, 0.84)
        prog = state.media_progress(now) if media.available else 0.0
        tile_progress(ctx, x, r.bottom - TILE_PAD - 4, max_w, 4, prog, ink, 0.26)
        return
    if v == "wide":
        tile_header(ctx, tile, "NOW PLAYING")
        if media.available:
            gx = r.right - TILE_PAD - 4
            if playing:
                icons.pause(ctx, gx, r.y + 22, 9, ink, 0.9)
            else:
                icons.play(ctx, gx + 1.5, r.y + 22, 9, ink, 0.9)
        left_w = r.w * 0.58 - TILE_PAD
        ts, tlines = T.fit_wrap(ctx, title, "bold", 34, left_w, 130, max_lines=3, min_size=18, line_height=1.09, tracking=-0.5)
        y = r.y + 66
        for line in tlines[:3]:
            T.draw_text(ctx, x, y, line, "bold", ts, ink, 1.0, tracking=-0.5)
            y += ts * 1.09
        asize = T.fit_size(ctx, artist, "semibold", 17, left_w, 11)
        T.draw_text(ctx, x, min(y + 8, r.y + 204), artist, "semibold", asize, ink, 0.84)
        ex = r.x + r.w * 0.62
        ew = r.right - TILE_PAD - ex
        icons.music_note(ctx, ex - 14, r.y + 130, 74, ink, 0.18)
        _draw_equalizer(ctx, ex, r.y + 78, ew, 82, state, now, ink, count=14 if ew > 200 else 11, bar_w=7.0, playing=playing)
        prog = state.media_progress(now) if media.available else 0.0
        by = r.y + 194
        tile_progress(ctx, ex, by, ew, 4, prog, ink, 0.26)
        T.draw_text(ctx, ex, by + 22, T.format_clock(state.media_position(now)) if media.available else "--:--", "semibold", 11.5, ink, 0.82)
        T.draw_text(ctx, ex + ew, by + 22, T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--", "semibold", 11.5, ink, 0.82, align="right")
        return
    # medium 2x2
    tile_header(ctx, tile, "NOW PLAYING")
    if media.available:
        gx = r.right - TILE_PAD - 4
        if playing:
            icons.pause(ctx, gx, r.y + 22, 10, ink, 0.9)
        else:
            icons.play(ctx, gx + 1.5, r.y + 22, 10, ink, 0.9)
    icons.music_note(ctx, r.right - TILE_PAD - 62, r.y + 150, 112, ink, 0.18)
    tw = r.w - 2 * TILE_PAD - 64
    ts, tlines = T.fit_wrap(ctx, title, "bold", 32, tw, 110, max_lines=3, min_size=18, line_height=1.08, tracking=-0.4)
    y = r.y + 58
    for line in tlines[:3]:
        T.draw_text(ctx, x, y, line, "bold", ts, ink, 1.0, tracking=-0.4)
        y += ts * 1.08
    if artist:
        amax = max(80, tw)
        alines = T.wrap_text(ctx, artist, "semibold", 16, amax, max_lines=1)
        if alines:
            asize = T.fit_size(ctx, alines[0], "semibold", 16, amax, 9.5)
            T.draw_text(ctx, x, min(y + 8, r.y + 170), alines[0], "semibold", asize, ink, 0.84)
    _draw_equalizer(ctx, x, r.y + 178, r.w * 0.46, 34, state, now, ink, count=12, bar_w=7.0, playing=playing)
    prog = state.media_progress(now) if media.available else 0.0
    by = r.bottom - TILE_PAD - 22
    tile_progress(ctx, x, by, max_w, 4, prog, ink, 0.26)
    T.draw_text(ctx, x, by + 14, T.format_clock(state.media_position(now)) if media.available else "--:--", "semibold", 10.5, ink, 0.82)
    T.draw_text(ctx, r.right - TILE_PAD, by + 14, T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--", "semibold", 10.5, ink, 0.82, align="right")


# ---------------------------------------------------------------------------
# Alternate (flipped) faces
# ---------------------------------------------------------------------------

def _alt_stat_layout(ctx, r, ink, title: str, big: str, sub: str, frac: float, is_small: bool) -> None:
    x = r.x + TILE_PAD
    max_w = r.w - 2 * TILE_PAD
    tile_progress(ctx, x, r.bottom - TILE_PAD - (6 if is_small else 12), max_w, 6 if is_small else 12, frac, ink, 0.24)


def _draw_alt(ctx, tile, state, now, ink) -> None:
    r, rw, rh = tile.rect, tile.rect.w, tile.rect.h
    fill_rect(ctx, r.x, r.y, rw, rh, tile.palette.accent)
    kind = tile.type_name
    v = tile.variant()
    compact = v == "small"
    x = r.x + TILE_PAD
    max_w = rw - 2 * TILE_PAD
    bar_h = 6 if compact else 12
    bar_y = r.bottom - TILE_PAD - bar_h
    if kind in ("cpu", "gpu"):
        pref = "cpu" if kind == "cpu" else "gpu"
        temp, clock, load = state.value(f"{pref}_temp"), state.value(f"{pref}_clock"), max(0.0, min(100.0, state.value(f"{pref}_load")))
        tile_header(ctx, tile, f"{kind} temperature")
        temp_text = f"{temp:.0f}°C" if state.available(f"{pref}_temp") else "—"
        base_size = 50 if compact else 72 if v == "tall" else 104
        size = T.fit_size(ctx, temp_text, "bold", base_size, max_w, 24, tracking=-2.0)
        baseline = r.y + (88 if compact else 156 if v != "tall" else 144)
        T.draw_text(ctx, x, baseline, temp_text, "bold", size, ink, 1.0, tracking=-2.0)
        sub = (f"LOAD {load:.0f}%  ·  CLOCK {clock:.2f} GHz" if state.available(f"{pref}_clock")
               else f"LOAD {load:.0f}%")
        ssize = T.fit_size(ctx, sub, "semibold", 10.5 if compact else 15, max_w, 9, tracking=1.0)
        T.draw_text(ctx, x, baseline + (18 if compact else 30), sub, "semibold", ssize, ink, 0.86, tracking=1.0)
        tile_progress(ctx, x, bar_y, max_w, bar_h, load / 100.0, ink, 0.24)
    elif kind == "ram":
        used, avail, total = state.value("ram_used"), state.value("ram_available"), state.value("ram_total")
        tile_header(ctx, tile, "RAM available")
        avail_text = f"{avail:.1f} GB" if state.available("ram_available") else "—"
        base_size = 50 if compact else 72 if v == "tall" else 104
        size = T.fit_size(ctx, avail_text, "bold", base_size, max_w, 24, tracking=-2.0)
        baseline = r.y + (88 if compact else 156 if v != "tall" else 144)
        T.draw_text(ctx, x, baseline, avail_text, "bold", size, ink, 1.0, tracking=-2.0)
        sub = f"{used:.1f} USED  ·  {total:.1f} GB TOTAL"
        ssize = T.fit_size(ctx, sub, "semibold", 10.5 if compact else 15, max_w, 9, tracking=1.0)
        T.draw_text(ctx, x, baseline + (18 if compact else 30), sub, "semibold", ssize, ink, 0.86, tracking=1.0)
        frac = state.value("ram_percent") / 100.0 if state.available("ram_percent") else 0.0
        tile_progress(ctx, x, bar_y, max_w, bar_h, frac, ink, 0.24)
    elif kind == "network":
        rx, tx = max(0.0, state.value("net_rx")), max(0.0, state.value("net_tx"))
        iface = (state.net_interface or "NETWORK").upper()
        if compact:
            tile_header(ctx, tile, f"{iface} · throughput")
            for i, (val, arrow, label, ok) in enumerate(((rx, "down", "MB/s", state.available("net_rx")), (tx, "up", "MB/s UP", state.available("net_tx")))):
                base = r.y + (62 if i == 0 else 94)
                size = 28 if i == 0 else 20
                cy = base - size * 0.32
                (icons.arrow_down if arrow == "down" else icons.arrow_up)(ctx, x + 6, cy, 10 if i == 0 else 8, ink, 1.0, 2.4)
                txt = f"{val:.2f}" if ok else "—"
                T.draw_text(ctx, x + 21, base, txt, "bold", size, ink, 1.0, tracking=-0.6)
                T.draw_text(ctx, r.right - TILE_PAD, base, label, "semibold", 10, ink, 0.82, align="right")
            return
        tile_header(ctx, tile, f"{iface} · live throughput")
        if v == "tall":
            half = rh
            for i, (val, arrow, label) in enumerate(((rx, "down", "DOWNLOAD"), (tx, "up", "UPLOAD"))):
                oy = r.y + 48 + i * 104
                (icons.arrow_down if arrow == "down" else icons.arrow_up)(ctx, x + 8, oy + 18, 14, ink, 1.0, 3.0)
                T.draw_text(ctx, x + 24, oy + 28, f"{val:.2f}" if state.available(f"net_{'rx' if i == 0 else 'tx'}") else "—",
                            "bold", 32, ink, 1.0, tracking=-1.0)
                T.draw_text(ctx, x, oy + 48, label + " · MB/S", "semibold", 10, ink, 0.80, tracking=1.2)
            return
        half = rw / 2.0
        fill_rect(ctx, r.x + half, r.y + 44, 1, rh - 80, ink, 0.24)
        for i, (val, arrow, label) in enumerate(((rx, "down", "MB/s DOWNLOAD"), (tx, "up", "MB/s UPLOAD"))):
            ox = r.x + (i * half)
            ox_in = ox + TILE_PAD
            (icons.arrow_down if arrow == "down" else icons.arrow_up)(ctx, ox_in + 10, r.y + 92, 20, ink, 1.0, 3.4)
            txt = f"{val:.2f}" if state.available(f"net_{'rx' if i == 0 else 'tx'}") else "—"
            size = T.fit_size(ctx, txt, "bold", 58, half - TILE_PAD * 2 - 40, 26, tracking=-1.2)
            T.draw_text(ctx, ox_in + 36, r.y + 114, txt, "bold", size, ink, 1.0, tracking=-1.2)
            T.draw_text(ctx, ox_in, r.y + 152, label, "semibold", 12, ink, 0.84, tracking=1.2)
        T.draw_text(ctx, x, r.bottom - TILE_PAD, "AUTO-SCALED SPARKLINES · 20 S WINDOW", "semibold", 10, ink, 0.68, tracking=1.2)
    elif kind == "clock":
        dt = datetime.now()
        days = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
        mons = ("JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER")
        tile_header(ctx, tile, days[dt.weekday()], "calendar")
        if compact:
            T.draw_text(ctx, x, r.y + 76, str(dt.day), "bold", 50, ink, 1.0, tracking=-1.5)
            dw = T.text_width(ctx, str(dt.day), "bold", 50, -1.5)
            T.draw_text(ctx, x + dw + 10, r.y + 62, mons[dt.month - 1][:3], "bold", 18, ink, 0.96)
            T.draw_text(ctx, x + dw + 10, r.y + 82, str(dt.year), "semibold", 14, ink, 0.82)
            T.draw_text(ctx, x, r.y + 102, f"{dt:%H:%M}", "bold", 19, ink, 0.95)
            return
        big_size = 96 if v in ("medium", "wide") else 76
        T.draw_text(ctx, x, r.y + 158, str(dt.day), "bold", big_size, ink, 1.0, tracking=-2.0)
        dw = T.text_width(ctx, str(dt.day), "bold", big_size, -2.0)
        mx = x + dw + 14
        T.draw_text(ctx, mx, r.y + 112, mons[dt.month - 1][:3], "bold", 26, ink, 0.96, tracking=0.8)
        T.draw_text(ctx, mx, r.y + 144, str(dt.year), "semibold", 20, ink, 0.82, tracking=1.0)
        T.draw_text(ctx, x, r.y + 202, f"{dt:%H:%M}", "bold", 38, ink, 0.95, tracking=-1.0)
        sec = dt.second + dt.microsecond / 1_000_000.0
        tile_progress(ctx, x, bar_y, max_w, bar_h, sec / 60.0, ink, 0.24)
    elif kind == "media":
        media = state.media
        tile_header(ctx, tile, "NOW PLAYING")
        if media.available:
            gx = r.right - TILE_PAD - 4
            if media.playing:
                icons.pause(ctx, gx, r.y + 22, 9, ink, 0.92)
            else:
                icons.play(ctx, gx + 1.5, r.y + 22, 9, ink, 0.92)
        title = (media.title.strip() or "Nothing playing") if media.available else "Nothing playing"
        artist = (media.artist.strip() or "") if media.available else "Start a player on this PC"
        for sfx in (" - Topic", " - VEVO"):
            if artist.endswith(sfx):
                artist = artist[: -len(sfx)].rstrip()
        if compact:
            ts, lines = T.fit_wrap(ctx, title, "bold", 19, max_w, 36, max_lines=2, min_size=12, line_height=1.12, tracking=-0.3)
            y = r.y + 46
            for ln in lines[:2]:
                T.draw_text(ctx, x, y, ln, "bold", ts, ink, 1.0, tracking=-0.3)
                y += ts * 1.12
            T.draw_text(ctx, x, r.y + 88, artist, "semibold", 10.5, ink, 0.84)
            _draw_equalizer(ctx, x, r.y + 96, max_w, 16, state, now, ink, count=13, bar_w=5.5, playing=media.playing)
            return
        if v == "tall":
            ts, lines = T.fit_wrap(ctx, title, "bold", 30, max_w, 126, max_lines=4, min_size=16, line_height=1.08, tracking=-0.4)
            y = r.y + 54
            for ln in lines[:4]:
                T.draw_text(ctx, x, y, ln, "bold", ts, ink, 1.0, tracking=-0.4)
                y += ts * 1.08
            asize = T.fit_size(ctx, artist, "semibold", 14, max_w, 9)
            T.draw_text(ctx, x, min(y + 8, r.y + 188), artist, "semibold", asize, ink, 0.84)
            _draw_equalizer(ctx, x, r.y + 196, max_w, 26, state, now, ink, count=14, bar_w=6.0, playing=media.playing)
        else:
            icons.music_note(ctx, r.right - TILE_PAD - 58, r.y + 138, 96, ink, 0.20)
            ts, lines = T.fit_wrap(ctx, title, "bold", 32, max_w - 60, 120, max_lines=3, min_size=16, line_height=1.08, tracking=-0.4)
            y = r.y + 58
            for ln in lines[:3]:
                T.draw_text(ctx, x, y, ln, "bold", ts, ink, 1.0, tracking=-0.4)
                y += ts * 1.08
            asize = T.fit_size(ctx, artist, "semibold", 15, max_w - 60, 9.5)
            T.draw_text(ctx, x, min(y + 8, r.y + 180), artist, "semibold", asize, ink, 0.84)
            _draw_equalizer(ctx, x, r.y + 186, max_w * 0.52, 20, state, now, ink, count=14, bar_w=6.0, playing=media.playing)


def draw_tile_face(ctx: cairo.Context, tile, state, now: float, alt: bool = False) -> None:
    """Draw one Metro tile face (primary or alternate) using the WP8.1 renderer."""
    metro_tiles.draw_metro_face(ctx, tile, state, now, alt=alt)


def draw_tile_with_flip(ctx: cairo.Context, tile, state, now: float, edit_mode: bool = False) -> None:
    """Render a tile with its staggered Metro live-tile flip/slide timer."""
    metro_tiles.draw_metro_tile_with_flip(ctx, tile, state, now, edit_mode=edit_mode)
