"""Full-screen detail views opened by tapping a tile.

Every detail uses the same Metro language as the dashboard: full-colour page
panel inset on the black/white canvas, a light page title, captions tracking
on the 20 px grid and flat rings/bars/sparklines.  A hardware page wipe opens
and closes the view; a swipe to the right or the BACK button returns.
"""
from __future__ import annotations

from datetime import datetime
import math
import time

import cairo

from ..core.animation import TimedFlip, clamp, damp, ease_in_out_cubic
from ..core.geometry import DashboardConfig, Rect
from ..core.state import DashboardState, HistoryPoint
from ..platforms.display import Region, ScenePlan
from ..platforms.media import MediaState
from . import icons
from . import text as T
from .weather_art import (
    day_label,
    describe_symbol,
    draw_weather_symbol,
    hour_label,
    precip_text,
    temp_text,
    temp_unit,
    updated_label,
    wind_dir,
    wind_text,
)
from .theme import background_color, draw_page_background, make_palette
from .tiles.base import TILE_PAD, draw_sparkline, fill_circle, fill_rect, history_points, ring_gauge, SparklineStyle, tile_rule
from .tiles.clock import DAY_NAMES, MONTH_NAMES
from .tiles.media import clean_artist, display_track, layout_track
from .tiles.network import WINDOW_S, nice_ceiling, streaming_points
from .tiles.sensor import sensor_fraction
from .tiles.rss import _domain

REST_BARS = (7, 12, 9, 15, 11, 18, 13, 20, 12, 17, 10, 14, 8, 16, 11, 19, 13, 21, 12, 18, 10, 15, 9, 13, 8, 12, 10, 17, 11, 16, 9, 14)
BAR_COUNT = len(REST_BARS)
DETAIL_PAD = 20


def draw_graph(ctx: cairo.Context, rect: Rect, pts, vmax: float, *, color=None, alpha: float = 1.0, line: float = 2.6) -> None:
    color = color or (1.0, 1.0, 1.0)
    draw_sparkline(
        ctx, rect.x, rect.y, rect.w, rect.h, pts, color, vmax=max(vmax, 1e-6),
        style=SparklineStyle(line_width=line, fill_alpha=0.15, baseline_alpha=0.20), alpha=alpha,
    )


class DetailView:
    tile_type = "abstract"

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        self.tile = tile
        self.config = config
        self.state = state
        self.token = token
        self.tile_id = tile.spec.id
        self.palette = tile.palette
        self.ink = tile.palette.ink
        self.accent = self.palette.accent
        # Detail views keep a classic 980x538 full panel so every detail
        # layout stays spacious below the large lowercase title.
        self.base_rect = Rect(22, 40, config.width - 44, config.height - 62)
        self.key = f"detail:{token}:{self.tile_type}:{self.tile_id}"
        self._live: list[Region] = self.build_live_regions()
        self._regions: tuple[Region, ...] = (Region("base", self.base_rect, dynamic=False), *self._live)
        self._header_key = None
        self._first = True
        self._last_now = time.monotonic()

    # -- scene plumbing ----------------------------------------------------
    @property
    def regions(self) -> tuple[Region, ...]:
        return self._regions

    def plan(self, transition: int) -> ScenePlan:
        return ScenePlan(key=self.key, slot=1, regions=self._regions, inset=self.config.active_inset, transition=transition)

    def build_live_regions(self) -> list[Region]:
        return []

    def frame(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str], **_kw) -> None:
        draw_page_background(ctx, self.config, self.config.width, self.config.height)
        br = self.base_rect
        fill_rect(ctx, br.x, br.y, br.w, br.h, self.accent)
        self.draw_base(ctx, state, now, dirty)
        self.draw_live(ctx, state, now, dirty)

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        pass

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        pass

    def handle_tap(self, x: float, y: float, state: DashboardState) -> str | None:
        if self.hit_back(x, y):
            return "back"
        if self.hit_fps(x, y):
            return "toggle_fps"
        return None

    def hit_back(self, x: float, y: float) -> bool:
        br = self.base_rect
        return x <= br.x + 170 and y <= br.y + 68

    def hit_fps(self, x: float, y: float) -> bool:
        br = self.base_rect
        return x >= br.right - 104 and y <= br.y + 68

    def hit_refresh(self, x: float, y: float) -> bool:
        br = self.base_rect
        return br.right - 246 <= x <= br.right - 112 and br.y <= y <= br.y + 68

    def _round_button(self, ctx: cairo.Context, rect: Rect, glyph: str, *, alpha: float = 0.94) -> None:
        cx, cy = rect.x + rect.w / 2.0, rect.y + rect.h / 2.0
        radius = min(rect.w, rect.h) / 2.0
        ctx.save()
        ctx.set_source_rgba(self.ink[0], self.ink[1], self.ink[2], alpha * 0.85)
        ctx.set_line_width(1.6)
        ctx.new_path()
        ctx.arc(cx, cy, radius, 0.0, math.tau)
        ctx.stroke()
        if glyph == "back":
            icons.back_arrow(ctx, cx, cy, radius * 0.72, self.ink, alpha, width=2.2)
        elif glyph == "refresh":
            icons.refresh(ctx, cx, cy, radius * 0.95, self.ink, alpha, width=1.8)
        elif glyph == "prev":
            a = math.pi
            ctx.set_source_rgba(self.ink[0], self.ink[1], self.ink[2], alpha)
            ctx.set_line_width(2.0)
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            ctx.move_to(cx + 4, cy - 6)
            ctx.line_to(cx - 3, cy)
            ctx.line_to(cx + 4, cy + 6)
            ctx.stroke()
        elif glyph == "next":
            ctx.set_source_rgba(self.ink[0], self.ink[1], self.ink[2], alpha)
            ctx.set_line_width(2.0)
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            ctx.move_to(cx - 4, cy - 6)
            ctx.line_to(cx + 3, cy)
            ctx.line_to(cx - 4, cy + 6)
            ctx.stroke()
        ctx.restore()

    def _draw_refresh(self, ctx: cairo.Context) -> None:
        br = self.base_rect
        rect = Rect(br.right - 168, br.y + 18, 36, 36)
        self._round_button(ctx, rect, "refresh")

    # -- shared chrome -----------------------------------------------------
    def _chrome(self, ctx: cairo.Context, state: DashboardState, title: str, subtitle: str, dirty: set[str]) -> None:
        br = self.base_rect
        fps = state.fps_text() if state.show_fps else ""
        key = (title, subtitle, fps)
        if self._first:
            dirty.add("base")
            self._first = False
            self._header_key = key
        elif key != self._header_key:
            self._header_key = key
            dirty.add("base")
        # Metro app-bar button (round outlined) + lowercase label.
        back = Rect(br.x + 12, br.y + 8, 38, 38)
        self._round_button(ctx, back, "back")
        T.draw_text(ctx, br.x + 58, br.y + 33, "back", "semibold", 12.5, self.ink, 0.90)
        if fps:
            T.draw_text(ctx, br.right - DETAIL_PAD, br.y + 34, fps.lower(), "semibold", 11.5, self.ink, 0.78, align="right")
        title_text = str(title).strip().lower()
        ctx.save()
        ctx.rectangle(br.x, br.y + 46, br.w, 74)
        ctx.clip()
        T.draw_text(ctx, br.x + DETAIL_PAD, br.y + 108, title_text, "light", 76, self.ink, 0.99, tracking=-2.5)
        ctx.restore()
        sub_text = str(subtitle).strip().lower()
        sub_size = T.fit_size(ctx, sub_text, "semibold", 12.5, br.w - 2 * DETAIL_PAD, 8.5)
        T.draw_text(ctx, br.x + DETAIL_PAD + 1, br.y + 132, sub_text, "semibold", sub_size, self.ink, 0.74)


# ===========================================================================
# CPU / GPU
# ===========================================================================

class _ComputeDetail(DetailView):
    metric_prefix = "cpu"

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        self._load = T.RollingCounter(0, 3)
        self._temp = T.RollingCounter(0, 3)
        self._clock = T.RollingCounter(2, 4)
        self._last_seq = -1
        self._last_slow_seq = -1

    def _sync_counters(self, state: DashboardState) -> None:
        seq = state.sensor_seq
        if seq == self._last_seq:
            return
        first = self._last_seq < 0
        self._last_seq = seq
        p = self.metric_prefix
        key = f"{p}_load"
        if state.available(key):
            self._load.set_target(state.target(key), snap=first)
        if first or self._last_slow_seq < 0 or seq - self._last_slow_seq >= 2:
            self._last_slow_seq = seq
            for key, counter in ((f"{p}_temp", self._temp), (f"{p}_clock", self._clock)):
                if state.available(key):
                    counter.set_target(state.target(key), snap=first)

    @property
    def _ring_rect(self) -> Rect:
        return Rect(self.base_rect.x + 58, self.base_rect.y + 188, 292, 292)

    @property
    def _temp_rect(self) -> Rect:
        return Rect(self.base_rect.x + 376, self.base_rect.y + 164, 250, 130)

    @property
    def _clock_rect(self) -> Rect:
        return Rect(self.base_rect.x + 376, self.base_rect.y + 304, 320, 108)

    @property
    def _hist_rect(self) -> Rect:
        return Rect(self.base_rect.x + 376, self.base_rect.y + 438, 584, 68)

    def build_live_regions(self) -> list[Region]:
        return [
            Region("ring", self._ring_rect, dynamic=True),
            Region("temp", self._temp_rect, dynamic=True),
            Region("clock", self._clock_rect, dynamic=True),
            Region("hist", self._hist_rect, dynamic=True),
        ]

    def _subtitle(self, state: DashboardState) -> str:
        raise NotImplementedError

    def _title(self) -> str:
        raise NotImplementedError

    def _footer(self, state: DashboardState) -> str:
        raise NotImplementedError

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        self._chrome(ctx, state, self._title(), self._subtitle(state), dirty)
        x = br.x + 376
        T.draw_text(ctx, x, br.y + 426, "load history  ·  last 20 s", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        T.draw_text(ctx, br.x + DETAIL_PAD, br.y + br.h - 16, self._footer(state), "semibold", 10.5, self.ink, 0.64, tracking=1.35)

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        dt = getattr(state, "last_dt", 1 / 60.0)
        prefix = self.metric_prefix
        self._sync_counters(state)

        rr = self._ring_rect
        fill_rect(ctx, rr.x, rr.y, rr.w, rr.h, self.accent)
        cx, cy = rr.x + rr.w / 2.0, rr.y + rr.h / 2.0
        load = max(0.0, min(100.0, state.value(f"{prefix}_load")))
        ring_gauge(ctx, cx, cy, 122.0, 18.0, load / 100.0, self.ink, track_alpha=0.24)
        if state.available(f"{prefix}_load"):
            self._load.advance(dt)
            num_w = self._load.width(ctx, "bold", 72)
            pct_w = T.text_width(ctx, "%", "semibold", 30)
            gap = 3.0
            x0 = cx - (num_w + gap + pct_w) / 2.0
            self._load.draw(ctx, x0, cy + 16, "bold", 72, self.ink, dt=dt, advance_state=False)
            T.draw_text(ctx, x0 + num_w + gap, cy + 16, "%", "semibold", 30, self.ink, 0.94)
        else:
            T.draw_text(ctx, cx, cy + 12, "—", "bold", 60, self.ink, 0.85, align="center")
        T.draw_text(ctx, cx, cy + 52, f"{self._title()} LOAD", "semibold", 11.5, self.ink, 0.80, tracking=1.8, align="center")

        tr = self._temp_rect
        fill_rect(ctx, tr.x, tr.y, tr.w, tr.h, self.accent)
        T.draw_text(ctx, tr.x, tr.y + 22, "temperature", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        T.draw_value_unit(ctx, self._temp, tr.x + 2, tr.y + 98, 66, "°C", 26,
                          state.available(f"{prefix}_temp"), dt=dt, align="left")

        cr = self._clock_rect
        fill_rect(ctx, cr.x, cr.y, cr.w, cr.h, self.accent)
        T.draw_text(ctx, cr.x, cr.y + 20, "core clock", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        T.draw_value_unit(ctx, self._clock, cr.x + 2, cr.y + 82, 54, "GHz", 22,
                          state.available(f"{prefix}_clock"), dt=dt, align="left")

        hr = self._hist_rect
        fill_rect(ctx, hr.x, hr.y, hr.w, hr.h, self.accent)
        pts = history_points(state.history(f"{prefix}_load"), now, 20.0, 0, 1)
        if pts:
            pts = pts + [(1.0, load)]
        draw_graph(ctx, Rect(hr.x + 2, hr.y + 8, hr.w - 4, hr.h - 14), pts, 100.0, color=self.ink)


class CpuDetail(_ComputeDetail):
    tile_type = "cpu"
    metric_prefix = "cpu"

    def _title(self) -> str:
        return "cpu"

    def _subtitle(self, state: DashboardState) -> str:
        bits = [state.cpu_short_name() or "processor"]
        if state.cpu_cores:
            bits.append(f"{state.cpu_cores} CORES / {state.cpu_threads} THREADS")
        return "  ·  ".join(bits)

    def _footer(self, state: DashboardState) -> str:
        return "hwmon k10temp / coretemp  ·  cpufreq  ·  sensor 2 hz  ·  render 60 fps"


class GpuDetail(_ComputeDetail):
    tile_type = "gpu"
    metric_prefix = "gpu"

    def _title(self) -> str:
        return "gpu"

    def _subtitle(self, state: DashboardState) -> str:
        bits = [state.gpu_short_name() or "graphics"]
        if state.available("gpu_mem_total"):
            bits.append(f"{state.value('gpu_mem_used'):.1f} / {state.value('gpu_mem_total'):.1f} GB VRAM")
        return "  ·  ".join(bits)

    def _footer(self, state: DashboardState) -> str:
        return "nvidia-smi / hwmon  ·  core clock  ·  sensor 2 hz  ·  render 60 fps"


# ===========================================================================
# RAM
# ===========================================================================

class RamDetail(DetailView):
    tile_type = "ram"

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        self._pct = T.RollingCounter(0, 3)
        self._used = T.RollingCounter(1, 5)
        self._avail = T.RollingCounter(1, 5)
        self._total = T.RollingCounter(1, 5)
        self._last_seq = -1
        self._last_slow_seq = -1

    def _sync_counters(self, state: DashboardState) -> None:
        seq = state.sensor_seq
        if seq == self._last_seq:
            return
        first = self._last_seq < 0
        self._last_seq = seq
        if first or self._last_slow_seq < 0 or seq - self._last_slow_seq >= 2:
            self._last_slow_seq = seq
            for key, counter in (("ram_percent", self._pct), ("ram_used", self._used), ("ram_available", self._avail), ("ram_total", self._total)):
                if state.available(key):
                    counter.set_target(state.target(key), snap=first)

    @property
    def _pct_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 154, 350, 152)

    @property
    def _used_rect(self) -> Rect:
        return Rect(self.base_rect.x + 400, self.base_rect.y + 166, 216, 80)

    @property
    def _avail_rect(self) -> Rect:
        return Rect(self.base_rect.x + 640, self.base_rect.y + 166, 228, 80)

    @property
    def _total_rect(self) -> Rect:
        return Rect(self.base_rect.x + 400, self.base_rect.y + 266, 240, 84)

    @property
    def _bar_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 360, self.base_rect.w - 2 * DETAIL_PAD, 40)

    @property
    def _hist_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 436, self.base_rect.w - 2 * DETAIL_PAD, 62)

    def build_live_regions(self) -> list[Region]:
        return [
            Region("pct", self._pct_rect, dynamic=True),
            Region("used", self._used_rect, dynamic=True),
            Region("avail", self._avail_rect, dynamic=True),
            Region("total", self._total_rect, dynamic=True),
            Region("bar", self._bar_rect, dynamic=True),
            Region("hist", self._hist_rect, dynamic=True),
        ]

    def _subtitle(self, state: DashboardState) -> str:
        total = f"{state.value('ram_total'):.1f} GB TOTAL" if state.available("ram_total") else "physical memory"
        return f"PHYSICAL RAM  ·  {total}  ·  1.0 GB = 1024 MB"

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        self._chrome(ctx, state, "memory", self._subtitle(state), dirty)
        T.draw_text(ctx, br.x + DETAIL_PAD, br.y + 426, "usage history  ·  last 20 s", "semibold", 10.5, self.ink, 0.76, tracking=1.5)
        T.draw_text(ctx, br.right - DETAIL_PAD, br.y + br.h - 16, "meminfo  ·  memavailable", "semibold", 9.5, self.ink, 0.58, tracking=1.25, align="right")

    def _value(self, ctx: cairo.Context, counter: T.RollingCounter, rc: Rect, *,
               size: float, unit: str, unit_size: float, available: bool, dt: float) -> None:
        fill_rect(ctx, rc.x, rc.y, rc.w, rc.h, self.accent)
        T.draw_value_unit(ctx, counter, rc.x + 2, rc.y + rc.h - 8, size, unit, unit_size, available, dt=dt, align="left")

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        dt = getattr(state, "last_dt", 1 / 60.0)
        self._sync_counters(state)
        pr = self._pct_rect
        fill_rect(ctx, pr.x, pr.y, pr.w, pr.h, self.accent)
        pct = max(0.0, min(100.0, state.value("ram_percent")))
        baseline = pr.y + 134
        if state.available("ram_percent"):
            self._pct.advance(dt)
            w = self._pct.width(ctx, "bold", 126)
            x0 = pr.x + 2
            self._pct.draw(ctx, x0, baseline, "bold", 126, self.ink, dt=dt, advance_state=False)
            T.draw_text(ctx, x0 + w + 4, baseline, "%", "semibold", 48, self.ink, 0.95)
        else:
            T.draw_text(ctx, pr.x + 4, baseline, "—", "bold", 104, self.ink, 0.85)

        self._value(ctx, self._used, self._used_rect, size=36, unit="gb", unit_size=16,
                    available=state.available("ram_used"), dt=dt)
        self._value(ctx, self._avail, self._avail_rect, size=36, unit="gb", unit_size=16,
                    available=state.available("ram_available"), dt=dt)
        self._value(ctx, self._total, self._total_rect, size=36, unit="gb", unit_size=16,
                    available=state.available("ram_total"), dt=dt)
        T.draw_text(ctx, self._used_rect.x, self._used_rect.y + 22, "used", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        T.draw_text(ctx, self._avail_rect.x, self._avail_rect.y + 22, "available", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        T.draw_text(ctx, self._total_rect.x, self._total_rect.y + 22, "total", "semibold", 10.5, self.ink, 0.78, tracking=1.5)

        bar = self._bar_rect
        fill_rect(ctx, bar.x, bar.y, bar.w, bar.h, self.accent)
        bx, by, bw, bh = bar.x, bar.y + 8, bar.w, 22
        fill_rect(ctx, bx, by, bw, bh, self.ink, 0.25)
        if state.available("ram_percent"):
            fill_rect(ctx, bx, by, max(1.0, bw * clamp(pct / 100.0)), bh, self.ink, 1.0)

        hr = self._hist_rect
        fill_rect(ctx, hr.x, hr.y, hr.w, hr.h, self.accent)
        pts = history_points(state.history("ram_percent"), now, 20.0, 0, 1)
        if pts:
            pts = pts + [(1.0, pct)]
        draw_graph(ctx, Rect(hr.x + 2, hr.y + 6, hr.w - 4, hr.h - 10), pts, 100.0, color=self.ink)


# ===========================================================================
# Network
# ===========================================================================

class NetworkDetail(DetailView):
    tile_type = "network"

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        self._rx = T.RollingCounter(2, 5)
        self._tx = T.RollingCounter(2, 5)
        self._scale_rx = 0.0
        self._scale_tx = 0.0
        self._last_seq = -1
        self._last_slow_seq = -1

    def _sync_counters(self, state: DashboardState) -> None:
        seq = state.sensor_seq
        if seq == self._last_seq:
            return
        first = self._last_seq < 0
        self._last_seq = seq
        if first or self._last_slow_seq < 0 or seq - self._last_slow_seq >= 2:
            self._last_slow_seq = seq
            if state.available("net_rx"):
                self._rx.set_target(max(0.0, state.target("net_rx")), snap=first)
            if state.available("net_tx"):
                self._tx.set_target(max(0.0, state.target("net_tx")), snap=first)

    @property
    def _rx_rate_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 160, 320, 114)

    @property
    def _tx_rate_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 300, 320, 114)

    @property
    def _rx_graph_rect(self) -> Rect:
        return Rect(self.base_rect.x + 388, self.base_rect.y + 164, 572, 136)

    @property
    def _tx_graph_rect(self) -> Rect:
        return Rect(self.base_rect.x + 388, self.base_rect.y + 316, 572, 136)

    def build_live_regions(self) -> list[Region]:
        return [
            Region("rx_rate", self._rx_rate_rect, dynamic=True),
            Region("tx_rate", self._tx_rate_rect, dynamic=True),
            Region("rx_graph", self._rx_graph_rect, dynamic=True),
            Region("tx_graph", self._tx_graph_rect, dynamic=True),
        ]

    def _subtitle(self, state: DashboardState) -> str:
        raw = state.net_interface or ""
        iface = raw.upper() if raw else "network"
        return f"{iface}  ·  LIVE THROUGHPUT  ·  20 S SCROLLING WINDOW  ·  MB/S"

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        self._chrome(ctx, state, "network", self._subtitle(state), dirty)
        x = br.x + DETAIL_PAD
        tile_rule(ctx, x, br.y + 280, 320, self.ink, 0.22)
        T.draw_text(ctx, x, br.y + br.h - 44, "shared bytes/s  ·  proc net dev  ·  smoothed at 60 fps", "semibold", 10, self.ink, 0.62, tracking=1.25)
        T.draw_text(ctx, x, br.y + br.h - 22, "auto scale  ·  real-time smoothed samples  ·  sensor 2 hz", "semibold", 10, self.ink, 0.62, tracking=1.25)

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        dt = getattr(state, "last_dt", 1 / 60.0)
        self._sync_counters(state)
        rx = max(0.0, state.value("net_rx"))
        tx = max(0.0, state.value("net_tx"))
        rx_ok, tx_ok = state.available("net_rx"), state.available("net_tx")
        rrr = self._rx_rate_rect
        fill_rect(ctx, rrr.x, rrr.y, rrr.w, rrr.h, self.accent)
        T.draw_text(ctx, rrr.x + 24, rrr.y + 26, "download", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        icons.arrow_down(ctx, rrr.x + 8, rrr.y + 76, 18, self.ink, 1.0, 3.2)
        T.draw_value_unit(ctx, self._rx, rrr.x + 26, rrr.y + 94, 56, "MB/s", 20, rx_ok, dt=dt, align="left")
        trr = self._tx_rate_rect
        fill_rect(ctx, trr.x, trr.y, trr.w, trr.h, self.accent)
        T.draw_text(ctx, trr.x + 24, trr.y + 26, "upload", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        icons.arrow_up(ctx, trr.x + 8, trr.y + 76, 18, self.ink, 1.0, 3.2)
        T.draw_value_unit(ctx, self._tx, trr.x + 26, trr.y + 94, 56, "MB/s", 20, tx_ok, dt=dt, align="left")

        hist_rx = state.history("net_rx")
        hist_tx = state.history("net_tx")
        rx_vals = [p.value for p in hist_rx if 0 <= now - p.t <= WINDOW_S]
        tx_vals = [p.value for p in hist_tx if 0 <= now - p.t <= WINDOW_S]
        rx_target = nice_ceiling(max([0.25] + rx_vals + [rx]) * 1.12)
        tx_target = nice_ceiling(max([0.15] + tx_vals + [tx]) * 1.12)
        if self._scale_rx <= 0:
            self._scale_rx = rx_target
        if self._scale_tx <= 0:
            self._scale_tx = tx_target
        self._scale_rx = damp(self._scale_rx, rx_target, dt, 0.65)
        self._scale_tx = damp(self._scale_tx, tx_target, dt, 0.65)

        rgr = self._rx_graph_rect
        fill_rect(ctx, rgr.x, rgr.y, rgr.w, rgr.h, self.accent)
        draw_graph(ctx, Rect(rgr.x + 8, rgr.y + 12, rgr.w - 16, rgr.h - 22), streaming_points(hist_rx, now, rx, WINDOW_S), self._scale_rx, color=self.ink)
        T.draw_text(ctx, rgr.x + rgr.w - 4, rgr.y + 22, f"PEAK {self._scale_rx:.2f} MB/s", "semibold", 10, self.ink, 0.76, tracking=1.2, align="right")

        tgr = self._tx_graph_rect
        fill_rect(ctx, tgr.x, tgr.y, tgr.w, tgr.h, self.accent)
        draw_graph(ctx, Rect(tgr.x + 8, tgr.y + 12, tgr.w - 16, tgr.h - 24), streaming_points(hist_tx, now, tx, WINDOW_S), self._scale_tx, color=self.ink)
        T.draw_text(ctx, tgr.x + tgr.w - 4, tgr.y + 22, f"PEAK {self._scale_tx:.2f} MB/s", "semibold", 10, self.ink, 0.76, tracking=1.2, align="right")


# ===========================================================================
# Clock
# ===========================================================================

class ClockDetail(DetailView):
    tile_type = "clock"
    hour12 = False

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        self._time_flip = TimedFlip("", duration=0.40, direction=1)
        opts = getattr(tile, "options", {}) or {}
        self.hour12 = bool(opts["hour12"]) if "hour12" in opts else bool(getattr(config, "hour12", False))

    def _time_text(self, dt: datetime) -> str:
        return T.format_clock_time(dt, self.hour12)

    @property
    def _face_rect(self) -> Rect:
        return Rect(self.base_rect.x + 66, self.base_rect.y + 176, 304, 304)

    @property
    def _digital_rect(self) -> Rect:
        return Rect(self.base_rect.x + 424, self.base_rect.y + 178, 536, 150)

    def build_live_regions(self) -> list[Region]:
        return [
            Region("face", self._face_rect, dynamic=True),
            Region("digital", self._digital_rect, dynamic=True),
        ]

    def _subtitle(self, dt: datetime) -> str:
        return f"{DAY_NAMES[dt.weekday()].title()}  ·  {dt.day} {MONTH_NAMES[dt.month - 1]} {dt.year}  ·  24-HOUR LOCAL TIME"

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        dt = datetime.now()
        self._chrome(ctx, state, "clock", self._subtitle(dt), dirty)
        x = br.x + 428
        T.draw_text(ctx, x, br.y + 176, "local time", "semibold", 10.5, self.ink, 0.78, tracking=1.5)
        T.draw_text(ctx, x, br.y + 402, DAY_NAMES[dt.weekday()], "bold", 32, self.ink, 1.0, tracking=0.9)
        T.draw_text(ctx, x, br.y + 440, f"{dt.day} {MONTH_NAMES[dt.month - 1]} {dt.year}", "semibold", 21, self.ink, 0.84, tracking=1.1)
        T.draw_text(ctx, x, br.y + br.h - 18, "analog face  ·  sweep seconds  ·  hardware wipe transition", "semibold", 10, self.ink, 0.62, tracking=1.3)
        self._last_dt_day = dt.date()

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        dt = datetime.now()
        if getattr(self, "_last_dt_day", None) not in (None, dt.date()):
            dirty.add("base")
        fr = self._face_rect
        fill_rect(ctx, fr.x, fr.y, fr.w, fr.h, self.accent)
        cx, cy = fr.x + fr.w / 2.0, fr.y + fr.h / 2.0
        sec = dt.second + dt.microsecond / 1_000_000.0
        minute = dt.minute + sec / 60.0
        hour = (dt.hour % 12) + minute / 60.0
        r_outer = 130.0
        ring_gauge(ctx, cx, cy, r_outer, 7.0, sec / 60.0, self.ink, track_alpha=0.24)
        for i in range(12):
            a = -math.pi / 2.0 + i * math.tau / 12.0
            r0 = 98.0 if i % 3 == 0 else 102.0
            r1 = 114.0
            ctx.set_source_rgba(self.ink[0], self.ink[1], self.ink[2], 0.70)
            ctx.set_line_width(3.0 if i % 3 == 0 else 1.8)
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            ctx.move_to(cx + math.cos(a) * r0, cy + math.sin(a) * r0)
            ctx.line_to(cx + math.cos(a) * r1, cy + math.sin(a) * r1)
            ctx.stroke()

        def hand(angle_deg: float, length: float, width: float, alpha: float) -> None:
            a = math.radians(angle_deg - 90.0)
            ctx.set_source_rgba(self.ink[0], self.ink[1], self.ink[2], alpha)
            ctx.set_line_width(width)
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            ctx.move_to(cx - math.cos(a) * 12.0, cy - math.sin(a) * 12.0)
            ctx.line_to(cx + math.cos(a) * length, cy + math.sin(a) * length)
            ctx.stroke()

        hand(hour * 30.0, 62.0, 10.5, 1.0)
        hand(minute * 6.0, 92.0, 6.0, 1.0)
        hand(sec * 6.0, 104.0, 2.6, 0.95)
        fill_circle(ctx, cx, cy, 8.0, self.ink, 1.0)
        fill_circle(ctx, cx, cy, 2.8, self.accent, 1.0)

        dr = self._digital_rect
        fill_rect(ctx, dr.x, dr.y, dr.w, dr.h, self.accent)
        text = self._time_text(dt)
        if not self._time_flip.current:
            self._time_flip.current = text
            self._time_flip.previous = text
        else:
            self._time_flip.set(text, now, animate=True)
        clip = Rect(dr.x + 4, dr.y + 4, dr.w - 12, dr.h - 8)
        ctx.save()
        ctx.rectangle(clip.x, clip.y, clip.w, clip.h)
        ctx.clip()
        p = self._time_flip.progress(now)
        base_y = dr.y + 114
        if p < 1.0 and self._time_flip.previous != self._time_flip.current:
            e = ease_in_out_cubic(p)
            T.draw_text(ctx, dr.x + 22, base_y - e * 96, self._time_flip.previous, "bold", 96, self.ink, 1.0 - 0.25 * e, tracking=-2.0)
            T.draw_text(ctx, dr.x + 22, base_y + (1.0 - e) * 96, self._time_flip.current, "bold", 96, self.ink, 0.75 + 0.25 * e, tracking=-2.0)
        else:
            T.draw_text(ctx, dr.x + 22, base_y, self._time_flip.current, "bold", 96, self.ink, 1.0, tracking=-2.0)
        ctx.restore()


# ===========================================================================
# Media
# ===========================================================================

class MediaDetail(DetailView):
    tile_type = "media"

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        self._current = ("", "")
        self._previous = ("", "")
        self._flip_start = -1e9
        self._flip_duration = 0.44
        self._eq = [float(h) for h in REST_BARS]
        self._header_media = None
        self._ctrl_state = None

    @property
    def _track_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 154, 632, 138)

    @property
    def _eq_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 300, self.base_rect.w - 2 * DETAIL_PAD, 70)

    @property
    def _progress_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 378, self.base_rect.w - 2 * DETAIL_PAD, 36)

    @property
    def _controls_rect(self) -> Rect:
        return Rect(self.base_rect.x + 210, self.base_rect.y + 424, 560, 78)

    @property
    def _volume_rect(self) -> Rect:
        return Rect(self.base_rect.right - DETAIL_PAD - 160, self.base_rect.y + 424, 160, 78)

    def _volume_buttons(self) -> dict[str, Rect]:
        vr = self._volume_rect
        y = vr.y + 30
        return {
            "media_volume_down": Rect(vr.x, y, 48, 44),
            "media_volume_mute": Rect(vr.x + 56, y, 48, 44),
            "media_volume_up": Rect(vr.x + 112, y, 48, 44),
        }

    def build_live_regions(self) -> list[Region]:
        return [
            Region("track", self._track_rect, dynamic=True),
            Region("eq", self._eq_rect, dynamic=True),
            Region("progress", self._progress_rect, dynamic=True),
            Region("controls", self._controls_rect, dynamic=True),
            Region("volume", self._volume_rect, dynamic=True),
        ]

    def _subtitle(self, state: DashboardState) -> str:
        m = state.media
        return f"MPRIS2  ·  {m.player.upper() if m.player else 'NO ACTIVE PLAYER'}  ·  TAP TRANSPORT BUTTONS BELOW"

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        self._chrome(ctx, state, "now playing", self._subtitle(state), dirty)
        icons.music_note(ctx, br.x + 862, br.y + 246, 150, self.ink, 0.20)

    def _draw_track(self, ctx: cairo.Context, title: str, artist: str, top: float, alpha: float = 1.0) -> None:
        tr = self._track_rect
        max_w = tr.w - 8
        max_h = tr.h - 4
        lay = None
        for tsize, asize in ((44.0, 22.0), (40.0, 21.0), (36.0, 20.0), (32.0, 18.0), (28.0, 16.0), (24.0, 15.0)):
            tlines = T.wrap_text(ctx, title, "bold", tsize, max_w, 3)
            alines = T.wrap_text(ctx, artist, "semibold", asize, max_w, 2)
            tstep, astep = tsize * 1.07, asize * 1.24
            gap = 8.0 if tlines and alines else 0.0
            total = len(tlines) * tstep + gap + len(alines) * astep
            if total <= max_h:
                lay = (tsize, asize, tstep, astep, gap, tlines, alines)
                break
        if lay is None:
            lay = (22.0, 14.0, 22.0 * 1.07, 14.0 * 1.24, 5.0,
                   T.wrap_text(ctx, title, "bold", 22.0, max_w, 3), T.wrap_text(ctx, artist, "semibold", 14.0, max_w, 2))
        tsize, asize, tstep, astep, gap, tlines, alines = lay
        y = top
        for ln in tlines:
            T.draw_text(ctx, tr.x + 2, y + tsize * 0.84, ln, "bold", tsize, self.ink, alpha, tracking=-0.5)
            y += tstep
        y += gap
        for ln in alines:
            T.draw_text(ctx, tr.x + 2, y + asize * 0.84, ln, "semibold", asize, self.ink, alpha * 0.85)
            y += astep

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        dt = getattr(state, "last_dt", 1 / 60.0)
        media = state.media
        title, artist = display_track(media)

        tr = self._track_rect
        fill_rect(ctx, tr.x, tr.y, tr.w, tr.h, self.accent)
        if (title, artist) != self._current:
            if not self._current[0] and not self._current[1]:
                self._current = (title, artist)
                self._previous = self._current
            else:
                self._previous = self._current
                self._current = (title, artist)
                self._flip_start = now
        ctx.save()
        ctx.rectangle(tr.x + 2, tr.y + 2, tr.w - 4, tr.h - 4)
        ctx.clip()
        p = clamp((now - self._flip_start) / self._flip_duration)
        if p < 1.0 and self._previous != self._current:
            e = ease_in_out_cubic(p)
            shift = 140.0
            self._draw_track(ctx, self._previous[0], self._previous[1], tr.y + 4 - e * shift, 1.0 - 0.25 * e)
            self._draw_track(ctx, self._current[0], self._current[1], tr.y + 4 + (1.0 - e) * shift, 0.75 + 0.25 * e)
        else:
            self._draw_track(ctx, self._current[0], self._current[1], tr.y + 4)
        ctx.restore()

        er = self._eq_rect
        fill_rect(ctx, er.x, er.y, er.w, er.h, self.accent)
        bar_w = 18.0
        area_x = er.x + 8.0
        area_w = er.w - 16.0
        gap = (area_w - BAR_COUNT * bar_w) / (BAR_COUNT - 1)
        bottom = er.y + er.h - 5.0
        max_h = 54.0
        phase = now * 2.2
        for i in range(BAR_COUNT):
            if media.playing:
                wave = (0.5 + 0.5 * math.sin(phase * 1.55 + i * 0.61)) * (0.42 + 0.58 * abs(math.sin(phase * 0.68 + i * 0.29 + 1.1)))
                target = 7.0 + (max_h - 7.0) * clamp(wave * 1.16)
            else:
                target = float(REST_BARS[i] + 4)
            self._eq[i] = damp(self._eq[i], target, dt, 0.08 if media.playing else 0.16)
            h = max(5.0, min(max_h, self._eq[i]))
            fill_rect(ctx, area_x + i * (bar_w + gap), bottom - h, bar_w, h, self.ink, 1.0 if media.available else 0.50)

        pr = self._progress_rect
        fill_rect(ctx, pr.x, pr.y, pr.w, pr.h, self.accent)
        x, w = pr.x + 4.0, pr.w - 8.0
        by, bh = pr.y + 4.0, 5.0
        progress = state.media_progress(now) if media.available else 0.0
        fill_rect(ctx, x, by, w, bh, self.ink, 0.26)
        if progress > 0:
            fill_rect(ctx, x, by, max(1.0, w * progress), bh, self.ink, 1.0)
        elapsed = T.format_clock(state.media_position(now)) if media.available else "--:--"
        length = T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--"
        T.draw_text(ctx, x, by + 27, elapsed, "semibold", 13, self.ink, 0.86)
        T.draw_text(ctx, x + w, by + 27, length, "semibold", 13, self.ink, 0.86, align="right")

        cr = self._controls_rect
        fill_rect(ctx, cr.x, cr.y, cr.w, cr.h, self.accent)
        enabled = media.available and media.can_control
        alpha = 0.96 if enabled else 0.35
        cy = cr.y + cr.h / 2.0
        icons.skip_prev(ctx, cr.x + 110, cy, 32, self.ink, alpha)
        if media.playing:
            icons.pause(ctx, cr.x + 280, cy, 40, self.ink, alpha)
        else:
            icons.play(ctx, cr.x + 281, cy, 40, self.ink, alpha)
        icons.skip_next(ctx, cr.x + 450, cy, 32, self.ink, alpha)
        if media.volume is not None:
            self._draw_volume(ctx, media)

    def _draw_volume(self, ctx: cairo.Context, media: MediaState) -> None:
        vr = self._volume_rect
        fill_rect(ctx, vr.x, vr.y, vr.w, vr.h, self.accent)
        vol = max(0.0, min(1.0, float(media.volume if media.volume is not None else 0.0)))
        enabled = media.available and media.can_control
        alpha = 0.96 if enabled else 0.35
        T.draw_text(ctx, vr.x, vr.y + 15, "volume", "semibold", 10.5, self.ink, 0.80 * alpha, tracking=1.2)
        T.draw_text(ctx, vr.right, vr.y + 15, f"{int(round(vol * 100))}%", "semibold", 10.5,
                    self.ink, 0.88 * alpha, align="right")
        # Volume bar.
        by, bh = vr.y + 21, 4
        fill_rect(ctx, vr.x, by, vr.w, bh, self.ink, 0.24 * alpha)
        if vol > 0.001:
            fill_rect(ctx, vr.x, by, max(2.0, vr.w * vol), bh, self.ink, 0.96 * alpha)
        muted = vol <= 0.005
        for action, rect in self._volume_buttons().items():
            fill_rect(ctx, rect.x, rect.y, rect.w, rect.h, (0.0, 0.0, 0.0), 0.18 * alpha)
            cx_, cy_ = rect.x + rect.w / 2.0, rect.y + rect.h / 2.0
            if action == "media_volume_down":
                icons.minus(ctx, cx_, cy_, 20, self.ink, alpha, width=2.6)
            elif action == "media_volume_up":
                icons.plus(ctx, cx_, cy_, 20, self.ink, alpha, width=2.6)
            else:
                icons.volume(ctx, cx_, cy_, 24, self.ink, alpha, muted=muted)

    def handle_tap(self, x: float, y: float, state: DashboardState) -> str | None:
        action = super().handle_tap(x, y, state)
        if action:
            return action
        br = self.base_rect
        media = state.media
        if media.available and media.volume is not None:
            for name, rect in self._volume_buttons().items():
                if rect.contains(x, y):
                    return name
        cr = self._controls_rect
        cx = cr.x + cr.w / 2.0
        if (br.y + 396 <= y <= br.bottom and br.x + 96 <= x <= br.right - 96
                and media.available):
            if x <= cx - 80:
                return "media_previous"
            if x <= cx + 80:
                return "media_play_pause"
            return "media_next"
        return None


# ===========================================================================
# Generic sensor
# ===========================================================================

class SensorDetail(DetailView):
    tile_type = "sensor"

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        self.spec = tile.sensor
        self._counter = T.RollingCounter(self.spec.decimals, 6)
        self._last_seq = -1

    @property
    def _ring_rect(self) -> Rect:
        return Rect(self.base_rect.x + 54, self.base_rect.y + 170, 300, 300)

    @property
    def _hist_rect(self) -> Rect:
        return Rect(self.base_rect.x + 392, self.base_rect.y + 224, 568, 210)

    def build_live_regions(self) -> list[Region]:
        return [Region("ring", self._ring_rect, dynamic=True), Region("hist", self._hist_rect, dynamic=True)]

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        val = state.value(self.spec.metric) if state.available(self.spec.metric) else None
        sub = f"LIVE READING  ·  {self.spec.unit or 'VALUE'}  ·  {tile_accent(self)}"
        self._chrome(ctx, state, self.spec.label, sub, dirty)
        T.draw_text(ctx, br.x + 392, br.y + 206, "reading history  ·  last 20 s", "semibold", 10.5, self.ink, 0.78, tracking=1.4)
        T.draw_text(ctx, br.x + DETAIL_PAD, br.y + br.h - 16, "generic sensor tile  ·  detail view  ·  region-diff streaming", "semibold", 10, self.ink, 0.62, tracking=1.25)

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        dt = getattr(state, "last_dt", 1 / 60.0)
        if state.sensor_seq != self._last_seq:
            first = self._last_seq < 0
            self._last_seq = state.sensor_seq
            if state.available(self.spec.metric):
                self._counter.set_target(state.target(self.spec.metric), snap=first)
        rr = self._ring_rect
        fill_rect(ctx, rr.x, rr.y, rr.w, rr.h, self.accent)
        cx, cy = rr.x + rr.w / 2, rr.y + rr.h / 2
        val = state.value(self.spec.metric) if state.available(self.spec.metric) else 0.0
        frac = sensor_fraction(self.spec, state, val)
        ring_gauge(ctx, cx, cy, 122.0, 18.0, frac, self.ink, track_alpha=0.24)
        self._counter.advance(dt)
        T.draw_value_unit(ctx, self._counter, cx, cy + 14, 54, self.spec.unit, 22, state.available(self.spec.metric),
                          dt=dt, color=self.ink, align="center", advance=False)
        T.draw_text(ctx, cx, cy + 52, self.spec.short, "semibold", 11.5, self.ink, 0.80, tracking=1.8, align="center")
        hr = self._hist_rect
        fill_rect(ctx, hr.x, hr.y, hr.w, hr.h, self.accent)
        metric_hist = self.spec.metric if self.spec.metric in state.metrics else None
        pts = history_points(state.history(metric_hist), now, 20.0, 0, 1) if metric_hist else []
        if pts and metric_hist:
            pts = pts + [(1.0, val)]
            vmax = 100.0 if self.spec.scale == "percent" else max(1e-6, max(v for _, v in pts) * 1.15)
            draw_graph(ctx, Rect(hr.x + 8, hr.y + 12, hr.w - 16, hr.h - 24), pts, vmax, color=self.ink)


# ===========================================================================
# Weather (MET Norway)
# ===========================================================================

class WeatherDetail(DetailView):
    tile_type = "weather"

    @property
    def _now_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 150, self.base_rect.w - 2 * DETAIL_PAD, 172)

    @property
    def _hourly_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 326, self.base_rect.w - 2 * DETAIL_PAD, 108)

    @property
    def _daily_rect(self) -> Rect:
        return Rect(self.base_rect.x + DETAIL_PAD, self.base_rect.y + 440, self.base_rect.w - 2 * DETAIL_PAD, 74)

    def build_live_regions(self) -> list[Region]:
        return [
            Region("now", self._now_rect, dynamic=True),
            Region("hourly", self._hourly_rect, dynamic=True),
            Region("daily", self._daily_rect, dynamic=True),
        ]

    def _snap(self, state: DashboardState):
        return state.resolve_weather(self.tile.options.get("location"))

    def _units(self, snap) -> str:
        return str(self.tile.options.get("units") or (snap.units if snap is not None else "metric"))

    def _subtitle(self, snap, units) -> str:
        if snap is None or snap.temp_c is None:
            return "met norway  ·  locationforecast 2.0  ·  loading forecast"
        cond = describe_symbol(snap.symbol).label.upper()
        bits = [cond, "met norway", "locationforecast 2.0", f"UPDATED {updated_label(snap.updated_iso)}",
                "imperial" if temp_unit(units) == "°F" else "metric"]
        if snap.stale:
            bits.insert(0, "cached")
        return "  ·  ".join(bits)

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        snap = self._snap(state)
        units = self._units(snap)
        title = (snap.name if snap is not None and snap.name else "weather").upper()
        self._chrome(ctx, state, title, self._subtitle(snap, units), dirty)
        self._draw_refresh(ctx)

    def handle_tap(self, x: float, y: float, state: DashboardState) -> str | None:
        action = super().handle_tap(x, y, state)
        if action:
            return action
        if self.hit_refresh(x, y):
            return "refresh_content"
        return None

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        br = self.base_rect
        ink = self.ink
        nr, hr, dr = self._now_rect, self._hourly_rect, self._daily_rect
        for rc in (nr, hr, dr):
            fill_rect(ctx, rc.x, rc.y, rc.w, rc.h, self.accent)
        snap = self._snap(state)
        if snap is None or snap.temp_c is None:
            cx = br.x + br.w / 2.0
            draw_weather_symbol(ctx, cx, nr.y + 52, 78, "cloudy", ink, 0.45)
            if snap is not None and snap.error:
                msg, hint = "Forecast unavailable", "The next automatic refresh will retry"
            else:
                msg, hint = "Loading MET Norway forecast…", "Locationforecast 2.0 · background refresh"
            T.draw_text(ctx, cx, nr.y + 124, msg, "semibold", 22, ink, 0.92, align="center")
            T.draw_text(ctx, cx, nr.y + 150, hint, "semibold", 12, ink, 0.72, align="center")
            return
        units = self._units(snap)
        cond = describe_symbol(snap.symbol)
        x0 = nr.x

        # Current conditions: huge temperature left, stats middle, glyph right.
        temp = temp_text(snap.temp_c, units, unit=True)
        tsize = T.fit_size(ctx, temp, "bold", 100, 296, 50, tracking=-3.0)
        T.draw_text(ctx, x0 + 4, nr.y + 114, temp, "bold", tsize, ink, 1.0, tracking=-3.0)
        csize = T.fit_size(ctx, cond.label, "semibold", 21, 300, 13)
        T.draw_text(ctx, x0 + 6, nr.y + 146, cond.label, "semibold", csize, ink, 0.92)
        if snap.high_c is not None and snap.low_c is not None:
            hl = f"HIGH {temp_text(snap.high_c, units)}   LOW {temp_text(snap.low_c, units)}"
            T.draw_text(ctx, x0 + 6, nr.y + 169, hl, "semibold", 12.5, ink, 0.82, tracking=1.0)

        sx = x0 + 332
        col_w = 170
        wind_txt = wind_text(snap.wind_speed_ms, units)
        wd = wind_dir(snap.wind_dir_deg)
        stats = (
            ("wind", f"{wind_txt} {wd}".strip() if snap.wind_speed_ms is not None else "—"),
            ("humidity", f"{snap.humidity:.0f}%" if snap.humidity is not None else "—"),
            ("pressure", f"{snap.pressure_hpa:.0f} hPa" if snap.pressure_hpa is not None else "—"),
            ("cloud cover", f"{snap.cloud_pct:.0f}%" if snap.cloud_pct is not None else "—"),
        )
        for i, (label, val) in enumerate(stats):
            cx = sx + (i % 2) * col_w
            row = i // 2
            T.draw_text(ctx, cx, nr.y + (26 if row == 0 else 94), label, "semibold", 10, ink, 0.72, tracking=1.35)
            vs = T.fit_size(ctx, val, "bold", 26, col_w - 12, 13, tracking=-0.3)
            T.draw_text(ctx, cx, nr.y + (60 if row == 0 else 128), val, "bold", vs, ink, 0.96, tracking=-0.3)
        icon_cx = br.right - DETAIL_PAD - 92
        icon_cy = nr.y + 86
        draw_weather_symbol(ctx, icon_cx, icon_cy, 150, cond.kind, ink, 0.96, cond.night)

        # Hourly strip (8 columns).
        hourly = snap.hourly[:8]
        tile_rule(ctx, hr.x, hr.y, hr.w, ink, 0.20)
        T.draw_text(ctx, hr.x + 2, hr.y + 22, "hourly forecast  ·  next 8 hours", "semibold", 10, ink, 0.72, tracking=1.35)
        if hourly:
            colw = hr.w / len(hourly)
            for i, h in enumerate(hourly):
                cx = hr.x + colw * (i + 0.5)
                c = describe_symbol(h.symbol)
                T.draw_text(ctx, cx, hr.y + 46, hour_label(h.time_iso, bool(getattr(self.config, "hour12", False))), "semibold", 11.5, ink, 0.80, align="center")
                draw_weather_symbol(ctx, cx, hr.y + 68, 28, c.kind, ink, 0.92, c.night)
                T.draw_text(ctx, cx, hr.y + 96, temp_text(h.temp_c, units), "bold", 17, ink, 0.98, align="center")
                if h.precip_mm > 0.05:
                    T.draw_text(ctx, cx, hr.y + 108, precip_text(h.precip_mm, units), "semibold", 9, ink, 0.72, align="center")

        # Daily outlook (next 4 days).
        days = list(snap.daily[:4])
        tile_rule(ctx, dr.x, dr.y, dr.w, ink, 0.20)
        T.draw_text(ctx, dr.x + 2, dr.y + 18, "daily outlook  ·  next 4 days", "semibold", 10, ink, 0.72, tracking=1.35)
        if days:
            colw = dr.w / max(4, len(days))
            for i, d in enumerate(days):
                cx = dr.x + colw * i
                c = describe_symbol(d.symbol)
                draw_weather_symbol(ctx, cx + 14, dr.y + 49, 26, c.kind, ink, 0.92, c.night)
                T.draw_text(ctx, cx + 34, dr.y + 42, day_label(d.date_iso, i), "semibold", 10.5, ink, 0.76, tracking=1.2)
                hi = temp_text(d.temp_max_c, units)
                lo = temp_text(d.temp_min_c, units)
                T.draw_text(ctx, cx + 34, dr.y + 64, f"{hi} / {lo}", "bold", 19, ink, 0.96, tracking=-0.3)
                if d.precip_mm > 0.05:
                    T.draw_text(ctx, cx + colw - 14, dr.y + 64, precip_text(d.precip_mm, units), "semibold", 10, ink, 0.72, align="right")
        else:
            T.draw_text(ctx, dr.x + 2, dr.y + 48, "No extended outlook in the current MET Norway response.", "semibold", 12, ink, 0.72)


# ===========================================================================
# RSS / News
# ===========================================================================

class RssDetail(DetailView):
    tile_type = "rss"
    ROWS_PER_PAGE = 5

    def __init__(self, tile, config: DashboardConfig, state: DashboardState, token: int) -> None:
        super().__init__(tile, config, state, token)
        inset = int(config.active_inset)
        self.base_rect = Rect(inset, inset, config.width - 2 * inset, config.height - 2 * inset)
        self._live = self.build_live_regions()
        self._regions = (Region("base", self.base_rect, dynamic=False), *self._live)
        self.page = 0

    def _feed(self, state: DashboardState):
        return state.resolve_feed(self.tile.options.get("source"))

    @property
    def _list_rect(self) -> Rect:
        return Rect(self.base_rect.x + 24, self.base_rect.y + 156,
                    self.base_rect.w - 48, self.base_rect.h - 156 - 96)

    def build_live_regions(self) -> list[Region]:
        return [Region("stories", self._list_rect, dynamic=True)]

    def _subtitle(self, feed) -> str:
        if feed is None or not feed.items:
            if feed is not None and feed.error:
                return "feed unavailable  ·  retrying automatically"
            return "rss feed  ·  loading stories"
        bits = [f"{len(feed.items)} stories"]
        if feed.stale:
            bits.append("cached")
        bits.append("tap a story to open in the browser")
        return "  ·  ".join(bits)

    def _pages(self, feed) -> int:
        n = len(feed.items) if feed is not None else 0
        return max(1, (n + self.ROWS_PER_PAGE - 1) // self.ROWS_PER_PAGE)

    def _draw_refresh(self, ctx: cairo.Context) -> None:
        # News has its round outlined app-bar buttons at the bottom.
        pass

    def _chrome(self, ctx: cairo.Context, state, title: str, subtitle: str, dirty: set[str]) -> None:
        br = self.base_rect
        fps = state.fps_text() if state.show_fps else ""
        key = (title, subtitle, fps, self.page)
        if self._first:
            dirty.add("base")
            self._first = False
            self._header_key = key
        elif key[:3] != (self._header_key or (None, None, None))[:3]:
            self._header_key = key
            dirty.add("base")
        title_text = str(title).strip().lower()
        ctx.save()
        ctx.rectangle(br.x, br.y, br.w, 116)
        ctx.clip()
        T.draw_text(ctx, br.x + 26, br.y + 96, title_text, "light", 96, self.ink, 1.0, tracking=-3.5)
        ctx.restore()
        sub_text = str(subtitle).strip().lower()
        T.draw_text(ctx, br.x + 28, br.y + 126, sub_text, "semibold", 12.5, self.ink, 0.76)
        if fps:
            T.draw_text(ctx, br.right - 26, br.y + 38, fps.lower(), "semibold", 11.5, self.ink, 0.78, align="right")

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        feed = self._feed(state)
        title = (feed.name if feed is not None and feed.name else "news")
        self._chrome(ctx, state, title, self._subtitle(feed), dirty)

    def _rows_geometry(self):
        br = self.base_rect
        x = br.x + 28
        w = br.w - 56
        top = br.y + 156
        row_h = 66.0
        return x, w, top, row_h

    def _appbar_cy(self) -> float:
        return self.base_rect.bottom - 40.0

    def _nav_rects(self):
        br = self.base_rect
        cy = self._appbar_cy()
        cx = br.x + br.w / 2.0
        prev_r = Rect(int(cx - 116), int(cy - 18), 36, 36)
        next_r = Rect(int(cx + 80), int(cy - 18), 36, 36)
        return prev_r, next_r

    def _appbar_back_rect(self) -> Rect:
        br = self.base_rect
        cy = self._appbar_cy()
        return Rect(int(br.x + 24), int(cy - 18), 36, 36)

    def _appbar_refresh_rect(self) -> Rect:
        br = self.base_rect
        cy = self._appbar_cy()
        return Rect(int(br.right - 60), int(cy - 18), 36, 36)

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        ink = self.ink
        feed = self._feed(state)
        lr = self._list_rect
        fill_rect(ctx, lr.x, lr.y, lr.w, lr.h, self.accent)
        items = feed.items if feed is not None else ()
        if not items:
            cx = lr.x + lr.w / 2.0
            icons.rss(ctx, cx, lr.y + 110, 72, ink, 0.34)
            if feed is not None and feed.error:
                msg, hint = "feed unavailable", "the next automatic refresh will retry"
            else:
                msg, hint = "loading stories…", "fetching the rss/atom feed in the background"
            T.draw_text(ctx, cx, lr.y + 184, msg, "light", 34, ink, 0.94, align="center")
            T.draw_text(ctx, cx, lr.y + 208, hint, "semibold", 12.5, ink, 0.72, align="center")
        else:
            pages = self._pages(feed)
            self.page = max(0, min(pages - 1, self.page))
            start = self.page * self.ROWS_PER_PAGE
            page_items = items[start:start + self.ROWS_PER_PAGE]
            x, w, top, row_h = self._rows_geometry()
            for i, it in enumerate(page_items):
                ry = top + i * row_h
                idx = start + i + 1
                T.draw_text(ctx, x, ry + 24, f"{idx:02d}", "light", 16, ink, 0.58)
                tw = w - 52
                size, lines = T.fit_wrap(ctx, it.title, "light", 23, tw, 42, max_lines=2, min_size=12,
                                         line_height=1.06, tracking=-0.4)
                yy = ry + 2
                for ln in lines[:2]:
                    T.draw_text(ctx, x + 44, yy + size * 0.86, ln, "light", size, ink, 0.98, tracking=-0.4)
                    yy += size * 1.06
                meta_parts = []
                from .weather_art import relative_age
                age = relative_age(it.published_ts, it.published)
                if age:
                    meta_parts.append(age.lower())
                dom = _domain(it.link)
                if dom:
                    meta_parts.append(dom)
                meta = "  ·  ".join(meta_parts)
                if meta:
                    T.draw_text(ctx, x + 44, ry + 54, meta, "semibold", 10.5, ink, 0.66)
                if i < len(page_items) - 1:
                    tile_rule(ctx, x, ry + row_h - 2, w, ink, 0.15)
        # Bottom app bar: round outlined buttons + pagination.
        br = self.base_rect
        cy = self._appbar_cy()
        back_r = self._appbar_back_rect()
        ref_r = self._appbar_refresh_rect()
        prev_r, next_r = self._nav_rects()
        self._round_button(ctx, back_r, "back")
        self._round_button(ctx, ref_r, "refresh")
        pages = self._pages(feed)
        if self.page > 0:
            self._round_button(ctx, prev_r, "prev", alpha=0.90)
        if self.page < pages - 1:
            self._round_button(ctx, next_r, "next", alpha=0.90)
        cx = br.x + br.w / 2.0
        T.draw_text(ctx, cx, cy + 4.5, f"{self.page + 1} / {pages}", "semibold", 12.0, ink, 0.66, align="center")
        T.draw_text(ctx, br.right - 76, cy + 4.5, "news", "semibold", 11.0, ink, 0.45, align="right")

    def browser_tabs(self, current_url: str, state: DashboardState) -> list[dict] | None:
        feed = self._feed(state)
        if feed is None or not feed.items:
            return None
        items = [it for it in feed.items if it.link][:8]
        if not items:
            return None
        idx = next((i for i, it in enumerate(items) if it.link == current_url), 0)
        ordered = [items[idx]] + [it for i, it in enumerate(items) if i != idx]
        return [{"url": it.link, "title": it.title or _domain(it.link), "source": it.source}
                for it in ordered[:6]]

    def handle_tap(self, x: float, y: float, state: DashboardState) -> str | None:
        action = super().handle_tap(x, y, state)
        if action:
            return action
        if self._appbar_back_rect().contains(x, y):
            return "back"
        if self._appbar_refresh_rect().contains(x, y) or self.hit_refresh(x, y):
            return "refresh_content"
        feed = self._feed(state)
        if feed is None or not feed.items:
            return None
        x0, w, top, row_h = self._rows_geometry()
        if top <= y < top + self.ROWS_PER_PAGE * row_h and x0 <= x <= x0 + w:
            row = int((y - top) // row_h)
            idx = self.page * self.ROWS_PER_PAGE + row
            if 0 <= idx < len(feed.items):
                link = feed.items[idx].link
                if link:
                    return f"browse_url {link}"
            return None
        prev_r, next_r = self._nav_rects()
        if prev_r.contains(x, y):
            self.page = max(0, self.page - 1)
        elif next_r.contains(x, y):
            self.page = min(self._pages(feed) - 1, self.page + 1)
        return None

def tile_accent(tile) -> str:
    return tile.palette.accent_hex


DETAIL_VIEWS: dict[str, type[DetailView]] = {
    "cpu": CpuDetail,
    "gpu": GpuDetail,
    "ram": RamDetail,
    "network": NetworkDetail,
    "clock": ClockDetail,
    "media": MediaDetail,
    "sensor": SensorDetail,
    "weather": WeatherDetail,
    "rss": RssDetail,
}


def create_detail(tile, config: DashboardConfig, state: DashboardState, token: int) -> DetailView:
    cls = DETAIL_VIEWS.get(tile.type_name)
    if cls is None:
        cls = DetailView
        tile_type = tile.type_name
        view = cls.__new__(cls)
        DetailView.__init__(view, tile, config, state, token)
        return view
    return cls(tile, config, state, token)
