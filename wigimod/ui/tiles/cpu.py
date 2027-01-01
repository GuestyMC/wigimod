"""CPU tile: cobalt 2x2 live tile with flat ring gauge and Metro typography."""
from __future__ import annotations

import cairo

from ...platforms.display import Region
from ...core.geometry import Rect
from .. import text as T
from .base import TILE_PAD, Tile, fill_rect, ring_gauge, tile_header, tile_rule

SECONDARY = 0.80


class CpuTile(Tile):
    type_name = "cpu"
    title = "CPU"
    flip_offset = 0.6
    flip_period = 11.0

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._load = T.RollingCounter(0, 3)
        self._temp = T.RollingCounter(0, 3)
        self._clock = T.RollingCounter(1, 4)
        self._last_seq = -1
        self._last_slow_seq = -1
        self._last_meta = None

    @property
    def live_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + 200, r.y + 18, r.w - 200 - TILE_PAD, r.h - 46)

    def live_regions(self) -> list[Region]:
        return [Region(f"{self.spec.id}.live", self.live_rect, dynamic=True)]

    def _sync_counters(self, state) -> None:
        seq = state.sensor_seq
        if seq == self._last_seq:
            return
        first = self._last_seq < 0
        self._last_seq = seq
        if state.available("cpu_load"):
            self._load.set_target(state.target("cpu_load"), snap=first)
        # Secondary readouts update once per second; the ring carries the 60 fps motion.
        if first or self._last_slow_seq < 0 or seq - self._last_slow_seq >= 2:
            self._last_slow_seq = seq
            if state.available("cpu_temp"):
                self._temp.set_target(state.target("cpu_temp"), snap=first)
            if state.available("cpu_clock"):
                self._clock.set_target(state.target("cpu_clock"), snap=first)

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        meta = (state.cpu_short_name(), state.cpu_cores, state.cpu_threads)
        if self._last_meta is not None and meta != self._last_meta:
            dirty.add(self.spec.id)
        self._last_meta = meta
        tile_header(ctx, self, "PROCESSOR", "LIVE")
        x = r.x + TILE_PAD
        T.draw_text(ctx, x, r.y + 82, "CPU", "bold", 66, self.ink, 1.0, tracking=-1.0)
        short = state.cpu_short_name()
        parts = short.split()
        prefix, model = "", short
        if len(parts) >= 2 and any(ch.isdigit() for ch in parts[-1]) and len(parts[-1]) <= 8:
            model = parts[-1]
            prefix = " ".join(parts[:-1])
            if not prefix.startswith("AMD") and not prefix.startswith("INTEL"):
                prefix = "AMD " + prefix
        label = prefix if prefix else "PROCESSOR"
        size = T.fit_size(ctx, label, "semibold", 12, 168, 9, tracking=1.6)
        T.draw_text(ctx, x + 1, r.y + 106, label, "semibold", size, self.ink, SECONDARY, tracking=1.6)
        model_size = T.fit_size(ctx, model, "bold", 34, 168, 18, tracking=-0.3)
        T.draw_text(ctx, x, r.y + 142, model, "bold", model_size, self.ink, 1.0, tracking=-0.3)
        if state.cpu_cores and state.cpu_threads:
            foot = f"{state.cpu_cores} CORES  ·  {state.cpu_threads} THREADS"
        else:
            foot = "PROCESSOR MONITOR"
        foot_size = T.fit_size(ctx, foot, "semibold", 11.5, 168, 8.5, tracking=1.1)
        T.draw_text(ctx, x + 1, r.bottom - TILE_PAD - 2, foot, "semibold", foot_size, self.ink, 0.80, tracking=1.1)

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        self._sync_counters(state)
        lr = self.live_rect
        r = self.rect
        fill_rect(ctx, lr.x, lr.y, lr.w, lr.h, self.palette.accent)
        dt = getattr(state, "last_dt", 1 / 60.0)
        cx = lr.x + lr.w / 2.0
        cy = r.y + 102.0
        load = max(0.0, min(100.0, state.value("cpu_load")))
        ring_gauge(ctx, cx, cy, 58.0, 10.0, load / 100.0, self.ink, track_alpha=0.24, alpha=1.0)
        if state.available("cpu_load"):
            self._load.advance(dt)
            num_w = self._load.width(ctx, "bold", 38)
            pct_w = T.text_width(ctx, "%", "semibold", 18)
            gap = 2.0
            x0 = cx - (num_w + gap + pct_w) / 2.0
            self._load.draw(ctx, x0, cy + 11, "bold", 38, self.ink, dt=dt, advance_state=False)
            T.draw_text(ctx, x0 + num_w + gap, cy + 11, "%", "semibold", 18, self.ink, 0.94)
        else:
            T.draw_text(ctx, cx, cy + 10, "—", "bold", 36, self.ink, 0.85, align="center")
        T.draw_text(ctx, cx, cy + 31, "LOAD", "semibold", 10, self.ink, 0.82, tracking=1.7, align="center")

        tile_rule(ctx, lr.x, r.y + 178, lr.w, self.ink, 0.26)
        temp_ok = state.available("cpu_temp")
        clock_ok = state.available("cpu_clock")
        col1, col2 = lr.x + lr.w * 0.25, lr.x + lr.w * 0.75
        T.draw_value_unit(ctx, self._temp, col1, r.y + 210, 24, "°C", 14, temp_ok, dt=dt)
        T.draw_text(ctx, col1, r.y + 230, "TEMP", "semibold", 10, self.ink, 0.78, tracking=1.4, align="center")
        T.draw_value_unit(ctx, self._clock, col2, r.y + 210, 23, "GHz", 12, clock_ok, dt=dt)
        T.draw_text(ctx, col2, r.y + 230, "CLOCK", "semibold", 10, self.ink, 0.78, tracking=1.4, align="center")
