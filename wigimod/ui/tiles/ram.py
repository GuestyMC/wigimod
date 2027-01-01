"""RAM tile: bold percentage, used/total and a flat horizontal bar gauge."""
from __future__ import annotations

import cairo

from ...platforms.display import Region
from ...core.geometry import Rect
from .. import text as T
from .base import TILE_PAD, Tile, fill_rect, tile_header, tile_rule


class RamTile(Tile):
    type_name = "ram"
    title = "MEMORY"
    flip_offset = 6.8
    flip_period = 13.5

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._pct = T.RollingCounter(0, 3)
        self._used = T.RollingCounter(1, 5)
        self._last_seq = -1
        self._last_slow_seq = -1

    @property
    def pct_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + TILE_PAD, r.y + 38, r.w - 2 * TILE_PAD, 118)

    @property
    def foot_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + TILE_PAD, r.y + 166, r.w - 2 * TILE_PAD, r.h - 166 - TILE_PAD)

    def live_regions(self) -> list[Region]:
        return [
            Region(f"{self.spec.id}.pct", self.pct_rect, dynamic=True),
            Region(f"{self.spec.id}.foot", self.foot_rect, dynamic=True),
        ]

    def _sync_counters(self, state) -> None:
        seq = state.sensor_seq
        if seq == self._last_seq:
            return
        first = self._last_seq < 0
        self._last_seq = seq
        if first or self._last_slow_seq < 0 or seq - self._last_slow_seq >= 2:
            self._last_slow_seq = seq
            if state.available("ram_percent"):
                self._pct.set_target(state.target("ram_percent"), snap=first)
            if state.available("ram_used"):
                self._used.set_target(state.target("ram_used"), snap=first)

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        tile_header(ctx, self, "MEMORY", "SYSTEM")

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        self._sync_counters(state)
        dt = getattr(state, "last_dt", 1 / 60.0)
        r = self.rect
        pr = self.pct_rect
        fill_rect(ctx, pr.x, pr.y, pr.w, pr.h, self.palette.accent)
        pct = max(0.0, min(100.0, state.value("ram_percent")))
        baseline = r.y + 144.0
        x = r.x + TILE_PAD
        if state.available("ram_percent"):
            self._pct.advance(dt)
            num_w = self._pct.width(ctx, "bold", 92)
            self._pct.draw(ctx, x, baseline, "bold", 92, self.ink, dt=dt, advance_state=False)
            T.draw_text(ctx, x + num_w + 4, baseline, "%", "semibold", 38, self.ink, 0.95)
        else:
            T.draw_text(ctx, x, baseline, "—", "bold", 84, self.ink, 0.85)

        fr = self.foot_rect
        fill_rect(ctx, fr.x, fr.y, fr.w, fr.h, self.palette.accent)
        used_base = r.y + 184.0
        x = r.x + TILE_PAD
        if state.available("ram_used"):
            self._used.advance(dt)
            w = self._used.width(ctx, "bold", 28)
            self._used.draw(ctx, x, used_base, "bold", 28, self.ink, dt=dt, advance_state=False)
            x += w + 6.0
            T.draw_text(ctx, x, used_base, "GB", "semibold", 14, self.ink, 0.95)
            x += T.text_width(ctx, "GB", "semibold", 14) + 7.0
            T.draw_text(ctx, x, used_base, "USED", "semibold", 10, self.ink, 0.78, tracking=1.4)
        else:
            T.draw_text(ctx, x, used_base, "—", "bold", 28, self.ink, 0.85)
        right_text = ""
        if state.available("ram_available"):
            right_text = f"{state.value('ram_available'):.1f} GB FREE"
        elif state.available("ram_total"):
            right_text = f"OF {state.value('ram_total'):.1f} GB"
        if right_text:
            sz = T.fit_size(ctx, right_text, "semibold", 12, pr.w * 0.45, 9, tracking=1.2)
            T.draw_text(ctx, r.right - TILE_PAD, used_base, right_text, "semibold", sz, self.ink, 0.80,
                        tracking=1.2, align="right")

        # Flat bar gauge, sharp corners, aligned to the tile's internal padding.
        bx, by, bw, bh = r.x + TILE_PAD, r.bottom - TILE_PAD - 18, r.w - 2 * TILE_PAD, 18
        fill_rect(ctx, bx, by, bw, bh, self.ink, 0.25)
        frac = max(0.0, min(1.0, pct / 100.0)) if state.available("ram_percent") else 0.0
        if frac > 0:
            fill_rect(ctx, bx, by, max(1.0, bw * frac), bh, self.ink, 1.0)
