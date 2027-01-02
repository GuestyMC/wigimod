"""Weather tile: MET Norway current conditions + hourly outlook, resizable Metro tile."""
from __future__ import annotations

import cairo

from .. import text as T
from .base import TILE_PAD, Tile, fill_rect, tile_header, tile_progress, tile_rule
from ..weather_art import (
    describe_symbol,
    draw_weather_symbol,
    hour_label,
    temp_text,
    temp_unit,
    temp_value,
    updated_label,
    wind_dir,
    wind_text,
    day_label,
)


class WeatherTile(Tile):
    type_name = "weather"
    title = "WEATHER"
    flip_offset = 7.4
    flip_period = 13.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

    def _units(self, snap) -> str:
        return str(self.options.get("units") or (snap.units if snap is not None else "metric"))

    def _snap(self, state):
        return state.resolve_weather(self.options.get("location"))

    def _placeholder(self, ctx, state, snap, ink, alt: bool) -> None:
        r = self.rect
        name = (snap.name if snap is not None else "") or str(self.options.get("location") or "Weather")
        tile_header(ctx, self, name, "WEATHER")
        x = r.x + TILE_PAD
        cx = r.x + r.w / 2.0
        small = self.variant() == "small"
        if snap is not None and snap.error and snap.temp_c is None:
            msg = "Forecast unavailable"
            hint = "Will retry automatically"
        else:
            msg = "Loading forecast…"
            hint = "MET Norway · locationforecast"
        if small:
            T.draw_text(ctx, x, r.y + 72, "—", "bold", 40, ink, 0.92)
            T.draw_text(ctx, x, r.y + 94, msg, "semibold", 11.5, ink, 0.86)
            T.draw_text(ctx, x, r.bottom - TILE_PAD, "MET NORWAY", "semibold", 9.5, ink, 0.68, tracking=1.2)
            return
        draw_weather_symbol(ctx, cx, r.y + (102 if self.variant() == "tall" else 118), 74, "cloudy", ink, 0.45)
        baseline = r.y + (r.h * 0.70 if self.variant() == "tall" else 182)
        size = T.fit_size(ctx, msg, "semibold", 18, r.w - 2 * TILE_PAD, 11)
        T.draw_text(ctx, cx, baseline, msg, "semibold", size, ink, 0.92, align="center")
        T.draw_text(ctx, cx, baseline + 22, hint, "semibold", 11.5, ink, 0.72, align="center")

    def draw_face(self, ctx: cairo.Context, state, now: float, alt: bool = False) -> None:
        r = self.rect
        ink = self.ink
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        snap = self._snap(state)
        if snap is None or snap.temp_c is None:
            self._placeholder(ctx, state, snap, ink, alt)
            return
        units = self._units(snap)
        v = self.variant()
        if alt:
            self._draw_alt(ctx, snap, ink, units, v)
            return
        if v == "small":
            self._draw_small(ctx, snap, ink, units)
        elif v == "tall":
            self._draw_tall(ctx, snap, ink, units)
        elif v == "wide":
            self._draw_wide(ctx, snap, ink, units)
        else:
            self._draw_medium(ctx, snap, ink, units)

    # -- primary faces -----------------------------------------------------
    def _draw_small(self, ctx, snap, ink, units) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        tile_header(ctx, self, snap.name or "Weather", "CACHED" if snap.stale else "NOW")
        cond = describe_symbol(snap.symbol)
        draw_weather_symbol(ctx, r.right - TILE_PAD - 24, r.y + 64, 46, cond.kind, ink, 0.96, cond.night)
        temp = temp_text(snap.temp_c, units, unit=False)
        max_w = r.w - 2 * TILE_PAD - 58
        size = T.fit_size(ctx, temp, "bold", 42, max_w, 22, tracking=-1.0)
        tw = T.draw_text(ctx, x, r.y + 72, temp, "bold", size, ink, 1.0, tracking=-1.0)
        unit_letter = "F" if temp_unit(units) == "°F" else "C"
        T.draw_text(ctx, x + tw + 2, r.y + 72, unit_letter, "semibold", 16, ink, 0.90)
        csize = T.fit_size(ctx, cond.label, "semibold", 12, max_w + 10, 8.5)
        T.draw_text(ctx, x, r.y + 93, cond.label, "semibold", csize, ink, 0.90)
        if snap.high_c is not None and snap.low_c is not None:
            hl = f"H {temp_text(snap.high_c, units)}  L {temp_text(snap.low_c, units)}"
            hsize = T.fit_size(ctx, hl, "semibold", 10.5, r.w - 2 * TILE_PAD, 8, tracking=0.6)
            T.draw_text(ctx, x, r.bottom - TILE_PAD, hl, "semibold", hsize, ink, 0.82, tracking=0.6)

    def _draw_tall(self, ctx, snap, ink, units) -> None:
        r = self.rect
        cx = r.x + r.w / 2.0
        conn = describe_symbol(snap.symbol)
        tile_header(ctx, self, snap.name or "Weather", "CACHED" if snap.stale else "NOW")
        draw_weather_symbol(ctx, cx, r.y + 94, 100, conn.kind, ink, 0.96, conn.night)
        temp = temp_text(snap.temp_c, units, unit=True)
        size = T.fit_size(ctx, temp, "bold", 56, r.w - 2 * TILE_PAD, 30, tracking=-1.5)
        T.draw_text(ctx, cx, r.y + 178, temp, "bold", size, ink, 1.0, tracking=-1.5, align="center")
        csize = T.fit_size(ctx, conn.label, "semibold", 13.5, r.w - 2 * TILE_PAD, 9)
        T.draw_text(ctx, cx, r.y + 200, conn.label, "semibold", csize, ink, 0.90, align="center")
        tile_rule(ctx, r.x + TILE_PAD, r.y + 212, r.w - 2 * TILE_PAD, ink, 0.22)
        if snap.high_c is not None and snap.low_c is not None:
            hl = f"H {temp_text(snap.high_c, units)}  ·  L {temp_text(snap.low_c, units)}"
            T.draw_text(ctx, cx, r.y + 232, hl, "semibold", 12, ink, 0.92, tracking=0.5, align="center")
        bits = []
        if snap.wind_speed_ms is not None:
            wd = wind_dir(snap.wind_dir_deg)
            bits.append(f"WIND {wind_text(snap.wind_speed_ms, units)}" + (f" {wd}" if wd else ""))
        if snap.humidity is not None:
            bits.append(f"HUM {snap.humidity:.0f}%")
        if bits:
            line = "  ·  ".join(bits)
            s = T.fit_size(ctx, line, "semibold", 10.5, r.w - 2 * TILE_PAD, 8)
            T.draw_text(ctx, cx, r.bottom - TILE_PAD, line, "semibold", s, ink, 0.78, align="center")

    def _draw_medium(self, ctx, snap, ink, units) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        max_w = r.w - 2 * TILE_PAD
        conn = describe_symbol(snap.symbol)
        tile_header(ctx, self, snap.name or "Weather", "CACHED" if snap.stale else "NOW")
        draw_weather_symbol(ctx, r.right - TILE_PAD - 62, r.y + 100, 122, conn.kind, ink, 0.96, conn.night)
        temp = temp_text(snap.temp_c, units, unit=True)
        size = T.fit_size(ctx, temp, "bold", 74, max_w * 0.60, 38, tracking=-2.0)
        T.draw_text(ctx, x, r.y + 132, temp, "bold", size, ink, 1.0, tracking=-2.0)
        csize = T.fit_size(ctx, conn.label, "semibold", 17.5, max_w * 0.60, 10)
        T.draw_text(ctx, x, r.y + 160, conn.label, "semibold", csize, ink, 0.92)
        if snap.high_c is not None and snap.low_c is not None:
            hl = f"H {temp_text(snap.high_c, units)}  ·  L {temp_text(snap.low_c, units)}"
            T.draw_text(ctx, x, r.y + 186, hl, "semibold", 12, ink, 0.82, tracking=0.6)
        tile_rule(ctx, x, r.y + 198, max_w, ink, 0.22)
        hourly = snap.hourly[:4]
        if hourly:
            cw = max_w / 4.0
            for i, h in enumerate(hourly):
                cx = x + cw * (i + 0.5)
                c = describe_symbol(h.symbol)
                T.draw_text(ctx, cx, r.y + 215, hour_label(h.time_iso, bool(getattr(self.config, "hour12", False))), "semibold", 10.5, ink, 0.80, align="center")
                draw_weather_symbol(ctx, cx, r.y + 232, 22, c.kind, ink, 0.92, c.night)
                ts = temp_text(h.temp_c, units)
                T.draw_text(ctx, cx, r.y + 252, ts, "bold", 15, ink, 0.98, align="center")
        else:
            bits = []
            if snap.wind_speed_ms is not None:
                bits.append(f"WIND {wind_text(snap.wind_speed_ms, units)}")
            if snap.humidity is not None:
                bits.append(f"HUMIDITY {snap.humidity:.0f}%")
            T.draw_text(ctx, x, r.y + 236, "  ·  ".join(bits), "semibold", 12, ink, 0.80)

    def _draw_wide(self, ctx, snap, ink, units) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        max_w = r.w - 2 * TILE_PAD
        conn = describe_symbol(snap.symbol)
        tile_header(ctx, self, snap.name or "Weather", f"UPDATED {updated_label(snap.updated_iso)}")
        left_w = 178.0
        temp = temp_text(snap.temp_c, units, unit=True)
        size = T.fit_size(ctx, temp, "bold", 82, left_w, 42, tracking=-2.0)
        T.draw_text(ctx, x, r.y + 122, temp, "bold", size, ink, 1.0, tracking=-2.0)
        cs, clines = T.fit_wrap(ctx, conn.label, "semibold", 16, left_w, 40, max_lines=2, min_size=10.5, line_height=1.16)
        cy = r.y + 148
        for ln in clines[:2]:
            T.draw_text(ctx, x, cy, ln, "semibold", cs, ink, 0.92)
            cy += cs * 1.16
        if snap.high_c is not None and snap.low_c is not None:
            hl = f"H {temp_text(snap.high_c, units)}  ·  L {temp_text(snap.low_c, units)}"
            T.draw_text(ctx, x, r.y + 198, hl, "semibold", 12, ink, 0.84, tracking=0.5)
        wind_bits = []
        if snap.wind_speed_ms is not None:
            wd = wind_dir(snap.wind_dir_deg)
            wind_bits.append(f"WIND {wind_text(snap.wind_speed_ms, units)}" + (f" {wd}" if wd else ""))
        if snap.humidity is not None:
            wind_bits.append(f"HUM {snap.humidity:.0f}%")
        if wind_bits:
            line = "  ·  ".join(wind_bits)
            s = T.fit_size(ctx, line, "semibold", 11, left_w, 8, tracking=0.4)
            T.draw_text(ctx, x, r.y + 220, line, "semibold", s, ink, 0.78, tracking=0.4)

        div_x = r.x + 212
        fill_rect(ctx, div_x, r.y + 44, 1, r.h - 44 - TILE_PAD, ink, 0.22)
        rx0 = r.x + 230
        rw = r.right - TILE_PAD - rx0
        hourly = snap.hourly[:8]
        if hourly:
            n = max(3, min(8, len(hourly), int(rw // 58)))
            cols = hourly[:n]
            cw = rw / n
            for i, h in enumerate(cols):
                cx = rx0 + cw * (i + 0.5)
                c = describe_symbol(h.symbol)
                T.draw_text(ctx, cx, r.y + 58, hour_label(h.time_iso, bool(getattr(self.config, "hour12", False))), "semibold", 10.5, ink, 0.78, align="center")
                draw_weather_symbol(ctx, cx, r.y + 96, 38, c.kind, ink, 0.92, c.night)
                ts = temp_text(h.temp_c, units)
                T.draw_text(ctx, cx, r.y + 136, ts, "bold", 19, ink, 0.98, align="center")
                if h.precip_mm > 0.05:
                    T.draw_text(ctx, cx, r.y + 154, f"{h.precip_mm:.1f} mm", "semibold", 10, ink, 0.72, align="center")
        tile_rule(ctx, rx0, r.y + 170, rw, ink, 0.20)
        daily = list(snap.daily[1:5]) if len(snap.daily) > 1 else []
        if not daily and snap.daily:
            daily = list(snap.daily[:1])
        if daily:
            n = min(4, len(daily))
            cw = rw / max(4, n)
            for i, d in enumerate(daily[:4]):
                cx = rx0 + cw * (i + 0.5)
                c = describe_symbol(d.symbol)
                T.draw_text(ctx, cx, r.y + 192, day_label(d.date_iso, i + 1), "semibold", 10.5, ink, 0.78, align="center", tracking=1.0)
                draw_weather_symbol(ctx, cx, r.y + 214, 22, c.kind, ink, 0.90, c.night)
                hi = temp_text(d.temp_max_c, units)
                lo = temp_text(d.temp_min_c, units)
                T.draw_text(ctx, cx, r.y + 244, f"{hi} / {lo}", "bold", 14, ink, 0.96, align="center")
        else:
            bits = [f"PRESSURE {snap.pressure_hpa:.0f} hPa"] if snap.pressure_hpa is not None else []
            if snap.cloud_pct is not None:
                bits.append(f"CLOUD {snap.cloud_pct:.0f}%")
            T.draw_text(ctx, rx0, r.y + 214, "  ·  ".join(bits), "semibold", 12, ink, 0.80)

    # -- alternate face: conditions + stats --------------------------------
    def _draw_alt(self, ctx, snap, ink, units, v: str) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        max_w = r.w - 2 * TILE_PAD
        conn = describe_symbol(snap.symbol)
        tile_header(ctx, self, snap.name or "Weather", f"UPDATED {updated_label(snap.updated_iso)}")
        wind_txt = wind_text(snap.wind_speed_ms, units)
        wd = wind_dir(snap.wind_dir_deg)
        wind_val = f"{wind_txt}" + (f" {wd}" if wd else "")
        stats = (
            ("WIND", wind_val if snap.wind_speed_ms is not None else "—"),
            ("HUMIDITY", f"{snap.humidity:.0f}%" if snap.humidity is not None else "—"),
            ("PRESSURE", f"{snap.pressure_hpa:.0f} hPa" if snap.pressure_hpa is not None else "—"),
            ("CLOUD", f"{snap.cloud_pct:.0f}%" if snap.cloud_pct is not None else "—"),
        )
        if v == "small":
            draw_weather_symbol(ctx, r.x + r.w / 2, r.y + 60, 48, conn.kind, ink, 0.95, conn.night)
            T.draw_text(ctx, r.x + r.w / 2, r.y + 90, conn.label, "semibold", 11.5, ink, 0.9, align="center")
            line = f"{stats[0][1]}  ·  {stats[1][0]} {stats[1][1]}"
            s = T.fit_size(ctx, line, "semibold", 10.5, max_w, 7.5)
            T.draw_text(ctx, x, r.bottom - TILE_PAD, line, "semibold", s, ink, 0.82)
            return
        if v == "tall":
            draw_weather_symbol(ctx, r.x + r.w / 2, r.y + 112, 112, conn.kind, ink, 0.96, conn.night)
            cs = T.fit_size(ctx, conn.label, "semibold", 15, max_w, 10)
            T.draw_text(ctx, r.x + r.w / 2, r.y + 184, conn.label, "semibold", cs, ink, 0.94, align="center")
            tile_rule(ctx, x, r.y + 196, max_w, ink, 0.22)
            col_w = max_w / 2.0
            for i, (label, val) in enumerate(stats):
                cxx = x + col_w * (i % 2)
                y = r.y + 212 + (i // 2) * 26
                T.draw_text(ctx, cxx, y, label, "semibold", 8.5, ink, 0.70, tracking=1.2)
                vs = T.fit_size(ctx, val, "bold", 15, col_w - 8, 9)
                T.draw_text(ctx, cxx, y + 16, val, "bold", vs, ink, 0.96)
            return
        # medium / wide
        icon_cx = r.x + (82 if v == "medium" else 96)
        icon_cy = r.y + 116
        icon_size = 104 if v == "medium" else 116
        draw_weather_symbol(ctx, icon_cx, icon_cy, icon_size, conn.kind, ink, 0.96, conn.night)
        tx = r.x + (164 if v == "medium" else 188)
        tw = r.right - TILE_PAD - tx
        temp = temp_text(snap.temp_c, units, unit=True)
        tsize = T.fit_size(ctx, temp, "bold", 46, tw * 0.5, 26, tracking=-1.5)
        T.draw_text(ctx, tx, r.y + 86, temp, "bold", tsize, ink, 1.0, tracking=-1.5)
        cs, lines = T.fit_wrap(ctx, conn.label, "semibold", 20, tw, 60, max_lines=2, min_size=12, line_height=1.16)
        cy = r.y + 116
        for ln in lines[:2]:
            T.draw_text(ctx, tx, cy, ln, "semibold", cs, ink, 0.92)
            cy += cs * 1.16
        if snap.high_c is not None and snap.low_c is not None:
            hl = f"H {temp_text(snap.high_c, units)}  ·  L {temp_text(snap.low_c, units)}"
            T.draw_text(ctx, tx, r.y + 166, hl, "semibold", 12, ink, 0.82, tracking=0.5)
        tile_rule(ctx, x, r.y + 182, max_w, ink, 0.22)
        col_w = max_w / 4.0
        for i, (label, val) in enumerate(stats):
            cx = x + col_w * i
            T.draw_text(ctx, cx, r.y + 204, label, "semibold", 9.5, ink, 0.70, tracking=1.3)
            vs = T.fit_size(ctx, val, "bold", 19, col_w - 10, 10)
            T.draw_text(ctx, cx, r.y + 230, val, "bold", vs, ink, 0.96)
        footer = "MET NORWAY · LOCATIONFORECAST 2.0"
        fs = T.fit_size(ctx, footer, "semibold", 9.5, max_w, 7.5, tracking=1.1)
        T.draw_text(ctx, x, r.bottom - TILE_PAD, footer, "semibold", fs, ink, 0.68, tracking=1.1)
