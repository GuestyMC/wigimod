"""Network tile: download/upload rates and smoothly scrolling sparklines."""
from __future__ import annotations

import math

import cairo

from ...core.animation import clamp, damp
from ...core.geometry import Rect
from ...platforms.display import Region
from .. import icons
from .. import text as T
from .base import SparklineStyle, TILE_PAD, Tile, draw_sparkline, fill_rect, tile_header, tile_rule

WINDOW_S = 20.0


def nice_ceiling(value: float) -> float:
    if value <= 0:
        return 0.25
    exp = math.floor(math.log10(value))
    base = 10.0 ** exp
    frac = value / base
    steps = (1.0, 2.0, 2.5, 5.0, 10.0)
    for s in steps:
        if frac <= s + 1e-9:
            return s * base
    return 10.0 * base


def streaming_points(history, now: float, live_value: float, window_s: float = WINDOW_S) -> list[tuple[float, float]]:
    """History mapped onto a trailing time window plus the live smoothed edge."""
    pts: list[tuple[float, float]] = []
    for p in history:
        age = now - p.t
        if age < -0.02 or age > window_s:
            continue
        pts.append((1.0 - max(0.0, age) / window_s, p.value))
    if pts:
        pts.append((1.0, live_value))
    return pts


class NetworkTile(Tile):
    type_name = "network"
    title = "NETWORK"
    flip_offset = 2.5
    flip_period = 10.5

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._scale_rx = 0.0
        self._scale_tx = 0.0
        self._last_iface = ""
        self._rx = T.RollingCounter(2, 5)
        self._tx = T.RollingCounter(2, 5)
        self._last_seq = -1
        self._last_slow_seq = -1

    @property
    def down_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + TILE_PAD, r.y + 40, r.w - 2 * TILE_PAD, 96)

    @property
    def up_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + TILE_PAD, r.y + 144, r.w - 2 * TILE_PAD, r.h - 144 - TILE_PAD)

    def live_regions(self) -> list[Region]:
        return [
            Region(f"{self.spec.id}.down", self.down_rect, dynamic=True),
            Region(f"{self.spec.id}.up", self.up_rect, dynamic=True),
        ]

    def _iface_label(self, state) -> str:
        label = self.options.get("interface_label")
        if label:
            return str(label).upper()
        raw = state.net_interface or ""
        if raw.upper().startswith("WLAN") or raw.lower().startswith("wl"):
            return "WLAN"
        if raw.upper().startswith("ETH") or raw.lower().startswith("en"):
            return "ETHERNET"
        return raw.upper() or "NET"

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        iface = self._iface_label(state)
        tile_header(ctx, self, "NETWORK", iface)
        if iface != self._last_iface:
            self._last_iface = iface
            dirty.add(self.spec.id)
        tile_rule(ctx, r.x + TILE_PAD, r.y + 136, r.w - 2 * TILE_PAD, self.ink, 0.20)

    def _sync_counters(self, state) -> None:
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

    def _draw_rate(self, ctx: cairo.Context, counter: T.RollingCounter, x: float, baseline: float, label: str,
                   available: bool, arrow: str, arrow_cy: float, dt: float) -> None:
        if arrow == "down":
            icons.arrow_down(ctx, x + 8, arrow_cy, 14, self.ink, 1.0, 2.8)
        else:
            icons.arrow_up(ctx, x + 8, arrow_cy, 14, self.ink, 1.0, 2.8)
        x0 = x + 23.0
        if available:
            counter.advance(dt)
            w = counter.width(ctx, "bold", 30)
            counter.draw(ctx, x0, baseline, "bold", 30, self.ink, dt=dt, advance_state=False)
            T.draw_text(ctx, x0 + w + 5.0, baseline, "MB/s", "semibold", 13, self.ink, 0.92)
        else:
            T.draw_text(ctx, x0, baseline, "—", "bold", 28, self.ink, 0.85)
        r = self.rect
        T.draw_text(ctx, r.right - TILE_PAD, baseline - 4, label, "semibold", 10, self.ink, 0.78,
                    tracking=1.4, align="right")

    def _draw_graph(self, ctx: cairo.Context, rect: Rect, history, now: float, live: float, scale: float,
                    color=None, alpha: float = 1.0) -> None:
        color = color or self.ink
        pts = streaming_points(history, now, live, WINDOW_S)
        draw_sparkline(
            ctx, rect.x, rect.y, rect.w, rect.h, pts, color,
            vmax=max(scale, 1e-6),
            style=SparklineStyle(line_width=2.4, fill_alpha=0.15, baseline_alpha=0.20),
            alpha=alpha,
        )

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        self._sync_counters(state)
        dt = getattr(state, "last_dt", 1 / 60.0)
        r = self.rect
        rx_vals = [p.value for p in state.history("net_rx") if 0 <= now - p.t <= WINDOW_S]
        tx_vals = [p.value for p in state.history("net_tx") if 0 <= now - p.t <= WINDOW_S]
        rx_live = state.value("net_rx")
        tx_live = state.value("net_tx")
        rx_target = nice_ceiling(max([0.25] + rx_vals + [rx_live]) * 1.12)
        tx_target = nice_ceiling(max([0.15] + tx_vals + [tx_live]) * 1.12)
        if self._scale_rx <= 0:
            self._scale_rx = rx_target
        if self._scale_tx <= 0:
            self._scale_tx = tx_target
        self._scale_rx = damp(self._scale_rx, rx_target, dt, 0.75)
        self._scale_tx = damp(self._scale_tx, tx_target, dt, 0.75)

        dr = self.down_rect
        fill_rect(ctx, dr.x, dr.y, dr.w, dr.h, self.palette.accent)
        self._draw_rate(ctx, self._rx, r.x + TILE_PAD, r.y + 76, "DOWNLOAD", state.available("net_rx"),
                        "down", r.y + 66, dt)
        self._draw_graph(ctx, Rect(r.x + TILE_PAD, r.y + 86, r.w - 2 * TILE_PAD, 42),
                         state.history("net_rx"), now, rx_live, self._scale_rx)

        ur = self.up_rect
        fill_rect(ctx, ur.x, ur.y, ur.w, ur.h, self.palette.accent)
        self._draw_rate(ctx, self._tx, r.x + TILE_PAD, r.y + 180, "UPLOAD", state.available("net_tx"),
                        "up", r.y + 170, dt)
        self._draw_graph(ctx, Rect(r.x + TILE_PAD, r.y + 190, r.w - 2 * TILE_PAD, r.bottom - TILE_PAD - (r.y + 190)),
                         state.history("net_tx"), now, tx_live, self._scale_tx, alpha=0.95)
