"""Generic sensor tile: any supported live reading on a resizable Metro tile."""
from __future__ import annotations

from dataclasses import dataclass

import cairo

from .. import text as T
from ..theme import ACCENTS, make_palette, resolve_tile_accent
from .base import TILE_PAD, Tile, fill_rect, ring_gauge, tile_header, tile_progress


@dataclass(frozen=True)
class SensorSpec:
    key: str       # option value and metric key
    metric: str    # DashboardState metric name
    label: str
    short: str
    unit: str
    decimals: int
    group: str     # default accent group
    scale: str = "percent"  # percent | fixed | total | auto


SENSORS: tuple[SensorSpec, ...] = (
    SensorSpec("cpu_load", "cpu_load", "CPU LOAD", "CPU", "%", 0, "cpu", "percent"),
    SensorSpec("cpu_temp", "cpu_temp", "CPU TEMP", "TEMP", "°C", 0, "cpu", "percent"),
    SensorSpec("cpu_clock", "cpu_clock", "CPU CLOCK", "CLOCK", "GHz", 2, "cpu", "fixed"),
    SensorSpec("gpu_load", "gpu_load", "GPU LOAD", "GPU", "%", 0, "gpu", "percent"),
    SensorSpec("gpu_temp", "gpu_temp", "GPU TEMP", "TEMP", "°C", 0, "gpu", "percent"),
    SensorSpec("gpu_clock", "gpu_clock", "GPU CLOCK", "CLOCK", "GHz", 2, "gpu", "fixed"),
    SensorSpec("gpu_mem_used", "gpu_mem_used", "GPU VRAM", "VRAM", "GB", 1, "gpu", "total"),
    SensorSpec("ram_percent", "ram_percent", "RAM USED", "RAM", "%", 0, "ram", "percent"),
    SensorSpec("ram_used", "ram_used", "RAM USED", "RAM", "GB", 1, "ram", "total"),
    SensorSpec("net_rx", "net_rx", "DOWNLOAD", "DOWN", "MB/s", 2, "network", "auto"),
    SensorSpec("net_tx", "net_tx", "UPLOAD", "UP", "MB/s", 2, "network", "auto"),
)
SENSOR_BY_KEY: dict[str, SensorSpec] = {s.key: s for s in SENSORS}
SENSOR_MAX = {"cpu_clock": 6.0, "gpu_clock": 3.0, "cpu_temp": 100.0, "gpu_temp": 100.0}


def sensor_spec(key: str | None) -> SensorSpec:
    return SENSOR_BY_KEY.get(str(key or ""), SENSORS[0])


def sensor_total_key(spec: SensorSpec) -> str:
    if spec.key == "gpu_mem_used":
        return "gpu_mem_total"
    return "ram_total"


def sensor_fraction(spec: SensorSpec, state, value: float) -> float:
    if spec.scale == "percent":
        return max(0.0, min(1.0, value / 100.0))
    if spec.scale == "fixed":
        return max(0.0, min(1.0, value / SENSOR_MAX.get(spec.key, 10.0)))
    if spec.scale == "total":
        total_key = sensor_total_key(spec)
        total = state.value(total_key) if state.available(total_key) else 0.0
        return max(0.0, min(1.0, value / total)) if total > 0 else 0.0
    return max(0.0, min(1.0, value / max(0.5, abs(value) * 1.5 + 0.01)))


class SensorTile(Tile):
    type_name = "sensor"
    title = "SENSOR"
    flip_offset = 8.6
    flip_period = 12.2

    def __init__(self, spec, grid, config) -> None:
        super().__init__(spec, grid, config)
        self.sensor = sensor_spec(self.options.get("sensor"))
        accent = resolve_tile_accent(config, "sensor", self.options, sensor_group=self.sensor.group,
                                     tile_id=self.spec.id)
        self.palette = make_palette("sensor", accent)
        self.ink = self.palette.ink
        self._value = T.RollingCounter(self.sensor.decimals, 6)
        self._last_seq = -1
        self._last_val = 0.0
        self._auto = 0.0

    def variant(self) -> str:
        if self.spec.cols == 1 and self.spec.rows == 1:
            return "small"
        if self.spec.cols == 1:
            return "tall"
        if self.spec.cols >= 3:
            return "wide"
        return "medium"

    def _fraction(self, state, value: float, dt: float) -> float:
        sp = self.sensor
        if sp.scale == "percent":
            return max(0.0, min(1.0, value / 100.0))
        if sp.scale == "fixed":
            return max(0.0, min(1.0, value / SENSOR_MAX.get(sp.key, 10.0)))
        if sp.scale == "total":
            total_key = sensor_total_key(sp)
            total = state.value(total_key) if state.available(total_key) else 0.0
            return max(0.0, min(1.0, value / total)) if total > 0 else 0.0
        target = max(0.5, max(value * 1.25, self._last_val * 0.8))
        self._auto = target if self._auto <= 0 else self._auto + (target - self._auto) * (1 - 0.693 ** (dt / 0.5))
        return max(0.0, min(1.0, value / max(self._auto, 1e-6)))

    def draw_face(self, ctx: cairo.Context, state, now: float, alt: bool = False) -> None:
        r = self.rect
        spec = self.sensor
        ink = self.ink
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        seq = state.sensor_seq
        if seq != self._last_seq:
            first = self._last_seq < 0
            self._last_seq = seq
            if state.available(spec.metric):
                self._value.set_target(state.target(spec.metric) if spec.metric in state.metrics else state.value(spec.metric), snap=first)
        dt = getattr(state, "last_dt", 1 / 60.0)
        self._value.advance(dt)
        val = state.value(spec.metric) if state.available(spec.metric) else 0.0
        self._last_val = val
        frac = self._fraction(state, val, dt) if state.available(spec.metric) else 0.0
        v = self.variant()
        available = state.available(spec.metric)
        x = r.x + TILE_PAD
        max_w = r.w - 2 * TILE_PAD

        if alt:
            tile_header(ctx, self, spec.label, "ALT")
            big = 40 if v == "small" else 58 if v == "tall" else 66
            baseline = r.y + (r.h * 0.58 if v != "small" else 78)
            T.draw_value_unit(ctx, self._value, x, baseline, big, spec.unit, big * 0.36,
                              available, dt=dt, color=ink, align="left")
            tile_progress(ctx, x, r.bottom - TILE_PAD - 8, max_w, 8, frac, ink)
            return

        if v == "small":
            tile_header(ctx, self, spec.short, spec.unit)
            T.draw_value_unit(ctx, self._value, x, r.y + 78, 36, spec.unit, 13,
                              available, dt=dt, color=ink, align="left", gap=2.0)
            size = T.fit_size(ctx, spec.label, "semibold", 9.5, max_w, 7.5, tracking=1.2)
            T.draw_text(ctx, x, r.y + 95, spec.label, "semibold", size, ink, 0.78, tracking=1.2)
            tile_progress(ctx, x, r.bottom - TILE_PAD - 6, max_w, 6, frac, ink)
            return

        if v == "tall":
            tile_header(ctx, self, spec.label)
            cx, cy, rad = r.x + r.w / 2, r.y + 122, 54.0
            ring_gauge(ctx, cx, cy, rad, 10.0, frac, ink, track_alpha=0.24)
            T.draw_value_unit(ctx, self._value, cx, cy + 12, 34, spec.unit, 13,
                              available, dt=dt, color=ink, align="center", gap=2.0)
            T.draw_text(ctx, cx, r.bottom - TILE_PAD, spec.short, "semibold", 10.5, ink, 0.80, tracking=1.5, align="center")
            return

        if v == "wide":
            tile_header(ctx, self, spec.label, "LIVE")
            cy = r.y + 132.0
            rad = 76.0
            cx = r.right - TILE_PAD - rad - 7.0
            ring_gauge(ctx, cx, cy, rad, 14.0, frac, ink, track_alpha=0.22)
            T.draw_text(ctx, cx, cy + 10, spec.short, "bold", 26, ink, 0.96, tracking=1.1, align="center")
            max_val_w = max(120.0, (cx - rad - 22.0) - x)
            big = T.fit_size(ctx, "100.00", "bold", 88, max_val_w, 42)
            T.draw_value_unit(ctx, self._value, x, r.y + 166, big, spec.unit, big * 0.34,
                              available, dt=dt, color=ink, align="left")
            T.draw_text(ctx, x, r.bottom - TILE_PAD, f"{spec.short}  ·  LIVE SENSOR TILE", "semibold", 10.5, ink, 0.78, tracking=1.4)
            return

        # medium 2x2
        tile_header(ctx, self, spec.label)
        cx, cy, rad = r.x + r.w / 2, r.y + 130, 78.0
        ring_gauge(ctx, cx, cy, rad, 14.0, frac, ink, track_alpha=0.24)
        T.draw_value_unit(ctx, self._value, cx, cy + 14, 44, spec.unit, 17,
                          available, dt=dt, color=ink, align="center", gap=2.0)
        T.draw_text(ctx, cx, r.bottom - TILE_PAD, spec.short, "semibold", 10.5, ink, 0.80, tracking=1.6, align="center")
