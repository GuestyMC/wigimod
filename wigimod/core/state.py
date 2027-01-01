"""Dashboard state: latest sensor/media snapshots and 60 fps smoothed values.

Sensor and media updates arrive on their own cadence (1-2 Hz); this object is
only ever touched by the render thread.  Targets change on sensor ticks, while
`tick(dt)` advances every animated value at 60 fps so the display never snaps.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import math
import time

from .animation import Smoothed
from .geometry import DashboardConfig
from ..platforms.content import ContentSnapshot, ContentUpdate
from ..platforms.media import MediaState
from ..platforms.sensors import SensorReading


@dataclass
class HistoryPoint:
    t: float
    value: float


@dataclass
class Metric:
    smoothed: Smoothed
    history: deque[HistoryPoint] = field(default_factory=deque)

    @property
    def value(self) -> float:
        return self.smoothed.value

    @property
    def available(self) -> bool:
        return self.smoothed.available


_TAUS = {
    "cpu_load": 0.30,
    "cpu_temp": 0.55,
    "cpu_clock": 0.35,
    "gpu_load": 0.30,
    "gpu_temp": 0.55,
    "gpu_clock": 0.35,
    "gpu_mem_clock": 0.40,
    "gpu_mem_used": 0.40,
    "gpu_mem_total": 0.40,
    "ram_percent": 0.40,
    "ram_used": 0.40,
    "ram_total": 0.40,
    "ram_available": 0.40,
    "net_rx": 0.28,
    "net_tx": 0.28,
}


class DashboardState:
    def __init__(self, config: DashboardConfig, started_mono: float | None = None) -> None:
        self.config = config
        self.started_mono = time.monotonic() if started_mono is None else started_mono
        self.metrics: dict[str, Metric] = {name: Metric(Smoothed(0.0, tau)) for name, tau in _TAUS.items()}
        self.cpu_name = ""
        self.cpu_cores = 0
        self.cpu_threads = 0
        self.cpu_clock_max_mhz = 0.0
        self.gpu_name = ""
        self.net_interface = ""
        self.sensor_ts = 0.0
        self.sensor_seq = 0
        self.sensor_error: str | None = None
        self.sensor_failures = 0
        self.sensor_read_seconds = 0.0
        self.sensor_errors: tuple[str, ...] = ()
        self.frames_in_flight: dict[str, int] = {}
        self.media_seq = 0
        self.media = MediaState()
        self.media_error: str | None = None
        self.media_history: deque[tuple[float, float]] = deque(maxlen=120)  # (t, progress)
        self.media_loaded_mono = 0.0
        self.content = ContentSnapshot()
        self.content_seq = 0
        self.last_content_seq = -1
        self.content_error: str | None = None
        self.content_updated_mono = 0.0
        self.show_fps = config.show_fps
        self.fps_render = 60.0
        self.fps_tx = 0.0
        self.tx_mbps = 0.0
        self.now = self.started_mono
        self.last_dt = 1 / 60.0
        self.last_sensor_seq = -1
        self.last_media_seq = -1
        self._last_media_key: tuple[str, str, str, str] | None = None

    # -- ingestion ---------------------------------------------------------
    def apply_sensor_update(self, update, now: float) -> bool:
        if update.seq == self.last_sensor_seq:
            return False
        self.last_sensor_seq = update.seq
        self.sensor_error = update.error
        self.sensor_failures = update.failures
        self.sensor_read_seconds = update.read_seconds
        if update.reading is not None:
            self.apply_reading(update.reading, now)
        return True

    def apply_reading(self, r: SensorReading, now: float) -> None:
        self.sensor_seq += 1
        self.sensor_ts = r.ts or now
        self.sensor_errors = r.errors
        if r.cpu_name:
            self.cpu_name = r.cpu_name
        if r.cpu_cores:
            self.cpu_cores = r.cpu_cores
        if r.cpu_threads:
            self.cpu_threads = r.cpu_threads
        if r.cpu_clock_max_mhz:
            self.cpu_clock_max_mhz = r.cpu_clock_max_mhz
        if r.gpu_name:
            self.gpu_name = r.gpu_name
        if r.net_interface:
            self.net_interface = r.net_interface

        m = self.metrics

        # Histories store the *displayed* (smoothed) value at each sensor tick.
        # That keeps a scrolling graph continuous: the sample that just landed
        # equals the live edge it replaces.
        for name in ("cpu_load", "cpu_temp", "cpu_clock", "gpu_load", "gpu_temp", "gpu_clock",
                     "ram_percent", "net_rx", "net_tx"):
            metric = m[name]
            metric.history.append(HistoryPoint(now, metric.smoothed.value))
            while len(metric.history) > 240:
                metric.history.popleft()

        m["cpu_load"].smoothed.set_target(r.cpu_load_pct)
        m["cpu_temp"].smoothed.set_target(r.cpu_temp_c)
        m["cpu_clock"].smoothed.set_target(None if r.cpu_clock_mhz is None else r.cpu_clock_mhz / 1000.0)
        m["gpu_load"].smoothed.set_target(r.gpu_load_pct)
        m["gpu_temp"].smoothed.set_target(r.gpu_temp_c)
        m["gpu_clock"].smoothed.set_target(None if r.gpu_clock_mhz is None else r.gpu_clock_mhz / 1000.0)
        m["gpu_mem_clock"].smoothed.set_target(None if r.gpu_mem_clock_mhz is None else r.gpu_mem_clock_mhz / 1000.0)
        m["gpu_mem_used"].smoothed.set_target(None if r.gpu_mem_used_mb is None else r.gpu_mem_used_mb / 1024.0)
        m["gpu_mem_total"].smoothed.set_target(None if r.gpu_mem_total_mb is None else r.gpu_mem_total_mb / 1024.0)
        m["ram_percent"].smoothed.set_target(r.ram_percent)
        m["ram_used"].smoothed.set_target(r.ram_used_gb)
        m["ram_total"].smoothed.set_target(r.ram_total_gb)
        m["ram_available"].smoothed.set_target(r.ram_available_gb)
        m["net_rx"].smoothed.set_target(None if r.net_rx_bps is None else r.net_rx_bps / 1_000_000.0)
        m["net_tx"].smoothed.set_target(None if r.net_tx_bps is None else r.net_tx_bps / 1_000_000.0)

    def apply_media_update(self, seq: int, media: MediaState, error: str | None, now: float) -> bool:
        if seq == self.last_media_seq:
            return False
        self.last_media_seq = seq
        self.media_error = error
        self.media = media
        self.media_seq = seq
        key = (media.player, media.title, media.artist, media.album)
        if key != self._last_media_key:
            self._last_media_key = key
            self.media_loaded_mono = now
            self.media_history.clear()
        return True

    def apply_content_update(self, update: ContentUpdate, now: float) -> bool:
        if update.seq == self.last_content_seq:
            return False
        self.last_content_seq = update.seq
        self.content = update.content
        self.content_seq = update.seq
        self.content_error = update.error
        if update.published_mono > 0:
            self.content_updated_mono = update.published_mono or now
        return True

    def resolve_weather(self, location_id: str | None):
        weather = self.content.weather
        if location_id and location_id in weather:
            return weather[location_id]
        if weather:
            return next(iter(weather.values()))
        return None

    def resolve_feed(self, source_id: str | None):
        feeds = self.content.feeds
        if source_id and source_id in feeds:
            return feeds[source_id]
        if feeds:
            return next(iter(feeds.values()))
        return None

    # -- per-frame ---------------------------------------------------------
    def tick(self, now: float, dt: float) -> None:
        self.now = now
        dt = max(0.0, min(dt, 0.25))
        self.last_dt = dt
        for metric in self.metrics.values():
            metric.smoothed.tick(dt)
        self._append_media_history(now)

    def _append_media_history(self, now: float) -> None:
        pos = self.media_position(now)
        self.media_history.append((now, pos))

    def media_position(self, now: float) -> float:
        m = self.media
        if not m.available:
            return 0.0
        pos = m.position_s
        if m.playing and m.updated_mono > 0:
            pos += max(0.0, now - m.updated_mono)
        if m.length_s > 0:
            pos = min(pos, m.length_s)
        return max(0.0, pos)

    def media_progress(self, now: float) -> float:
        m = self.media
        if not m.available or m.length_s <= 0:
            return 0.0
        return max(0.0, min(1.0, self.media_position(now) / m.length_s))

    # -- convenient accessors ---------------------------------------------
    def value(self, name: str) -> float:
        return self.metrics[name].value

    def available(self, name: str) -> bool:
        return self.metrics[name].available

    def target(self, name: str) -> float:
        return self.metrics[name].smoothed.target

    def history(self, name: str) -> deque[HistoryPoint]:
        return self.metrics[name].history

    def fps_text(self) -> str:
        return f"{int(round(self.fps_render))} FPS"

    def cpu_short_name(self) -> str:
        name = self.cpu_name or "PROCESSOR"
        # "AMD Ryzen 9 5950X 16-Core Processor" -> "RYZEN 9 5950X"
        n = name
        for prefix in ("AMD ", "Intel(R) ", "Intel ", "Core(TM) "):
            if n.startswith(prefix):
                n = n[len(prefix):]
        for suffix in (" 16-Core Processor", " 12-Core Processor", " 8-Core Processor", " 6-Core Processor",
                       " 4-Core Processor", " 24-Core Processor", " 32-Core Processor", " CPU", " Processor"):
            if n.endswith(suffix):
                n = n[: -len(suffix)]
        return n.strip().upper() or "PROCESSOR"

    def gpu_short_name(self) -> str:
        name = self.gpu_name or "GRAPHICS"
        for prefix in ("NVIDIA GeForce ", "NVIDIA ", "AMD Radeon ", "AMD ", "Intel(R) ", "Intel "):
            if name.startswith(prefix):
                name = name[len(prefix):]
        return name.strip().upper() or "GRAPHICS"
