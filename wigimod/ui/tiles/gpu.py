"""GPU tile: emerald 2x2 live tile, mirrored layout, flat ring gauge."""
from __future__ import annotations

import cairo

from ...platforms.display import Region
from ...core.geometry import Rect
from .. import text as T
from .base import TILE_PAD, Tile, fill_rect, ring_gauge, tile_header, tile_rule


class GpuTile(Tile):
    type_name = "gpu"
    title = "GPU"
    flip_offset = 4.4
    flip_period = 12.5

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
        return Rect(r.x + TILE_PAD, r.y + 18, 170, r.h - 46)

    def live_regions(self) -> list[Region]:
        return [Region(f"{self.spec.id}.live", self.live_rect, dynamic=True)]

    def _sync_counters(self, state) -> None:
        seq = state.sensor_seq
        if seq == self._last_seq:
            return
        first = self._last_seq < 0
        self._last_seq = seq
        if state.available("gpu_load"):
            self._load.set_target(state.target("gpu_load"), snap=first)
        if first or self._last_slow_seq < 0 or seq - self._last_slow_seq >= 2:
            self._last_slow_seq = seq
            if state.available("gpu_temp"):
                self._temp.set_target(state.target("gpu_temp"), snap=first)
            if state.available("gpu_clock"):
                self._clock.set_target(state.target("gpu_clock"), snap=first)

    def _name_lines(self, state) -> tuple[str, str]:
        short = state.gpu_short_name()
        parts = short.split()
        if parts and parts[0] in ("RTX", "GTX"):
            brand = "NVIDIA GEFORCE " + parts[0]
            model = " ".join(parts[1:]) if len(parts) > 1 else ""
            return brand, model or short
        if parts and parts[0] == "RADEON":
            brand = "AMD RADEON " + (parts[1] if len(parts) > 1 else "")
            model = " ".join(parts[2:]) if len(parts) > 2 else " ".join(parts[1:])
            return brand, model or short
        if len(parts) >= 2:
            return " ".join(parts[:-1]), parts[-1]
        return "GRAPHICS", short

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        meta = (state.gpu_short_name(), round(state.value("gpu_mem_total")) if state.available("gpu_mem_total") else None)
        if self._last_meta is not None and meta != self._last_meta:
            dirty.add(self.spec.id)
        self._last_meta = meta
        tile_header(ctx, self, "GRAPHICS", "LIVE")
        x = r.x + 204
        T.draw_text(ctx, x, r.y + 82, "GPU", "bold", 66, self.ink, 1.0, tracking=-1.0)
        brand, model = self._name_lines(state)
        brand_size = T.fit_size(ctx, brand, "semibold", 12, 166, 8.5, tracking=1.5)
        T.draw_text(ctx, x + 1, r.y + 106, brand, "semibold", brand_size, self.ink, 0.80, tracking=1.5)
        model_size = T.fit_size(ctx, model, "bold", 34, 166, 18, tracking=-0.3)
        T.draw_text(ctx, x, r.y + 142, model, "bold", model_size, self.ink, 1.0, tracking=-0.3)
        if state.available("gpu_mem_total"):
            foot = f"{state.value('gpu_mem_total'):.0f} GB VRAM"
        else:
            foot = "GRAPHICS MONITOR"
        foot_size = T.fit_size(ctx, foot, "semibold", 11.5, 166, 8.5, tracking=1.1)
        T.draw_text(ctx, x + 1, r.bottom - TILE_PAD - 2, foot, "semibold", foot_size, self.ink, 0.80, tracking=1.1)

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        self._sync_counters(state)
        lr = self.live_rect
        r = self.rect
        fill_rect(ctx, lr.x, lr.y, lr.w, lr.h, self.palette.accent)
        dt = getattr(state, "last_dt", 1 / 60.0)
        cx = lr.x + lr.w / 2.0
        cy = r.y + 102.0
        load = max(0.0, min(100.0, state.value("gpu_load")))
        ring_gauge(ctx, cx, cy, 58.0, 10.0, load / 100.0, self.ink, track_alpha=0.24, alpha=1.0)
        if state.available("gpu_load"):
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
        col1, col2 = lr.x + lr.w * 0.25, lr.x + lr.w * 0.75
        T.draw_value_unit(ctx, self._temp, col1, r.y + 210, 24, "°C", 14, state.available("gpu_temp"), dt=dt)
        T.draw_text(ctx, col1, r.y + 230, "TEMP", "semibold", 10, self.ink, 0.78, tracking=1.4, align="center")
        T.draw_value_unit(ctx, self._clock, col2, r.y + 210, 23, "GHz", 12, state.available("gpu_clock"), dt=dt)
        T.draw_text(ctx, col2, r.y + 230, "CLOCK", "semibold", 10, self.ink, 0.78, tracking=1.4, align="center")
