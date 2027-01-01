"""Sensor abstraction and the dedicated polling thread.

No backend call ever happens on the render thread.  A SensorService runs the
provider at 1-2 Hz on its own daemon thread and publishes immutable updates;
the engine only ever reads the latest update.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
import threading
import time

from ..core.rtsched import promote_current_thread


@dataclass(frozen=True)
class SensorReading:
    ts: float = 0.0
    cpu_name: str = ""
    cpu_cores: int = 0
    cpu_threads: int = 0
    cpu_temp_c: float | None = None
    cpu_load_pct: float | None = None
    cpu_clock_mhz: float | None = None
    cpu_clock_max_mhz: float | None = None
    gpu_name: str = ""
    gpu_temp_c: float | None = None
    gpu_load_pct: float | None = None
    gpu_clock_mhz: float | None = None
    gpu_mem_clock_mhz: float | None = None
    gpu_mem_used_mb: float | None = None
    gpu_mem_total_mb: float | None = None
    ram_total_gb: float | None = None
    ram_used_gb: float | None = None
    ram_available_gb: float | None = None
    ram_percent: float | None = None
    net_rx_bps: float | None = None
    net_tx_bps: float | None = None
    net_rx_total: float | None = None
    net_tx_total: float | None = None
    net_interface: str = ""
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class SensorUpdate:
    seq: int
    reading: SensorReading | None
    error: str | None
    published_mono: float
    failures: int = 0
    read_seconds: float = 0.0


class SensorProvider(ABC):
    """Collect one snapshot.  Implementations must not touch rendering."""

    def describe(self) -> str:
        return self.__class__.__name__

    @abstractmethod
    def read(self, interval_s: float) -> SensorReading:
        raise NotImplementedError

    def close(self) -> None:
        pass


class SensorService:
    """Polls a provider on a dedicated thread and publishes the latest snapshot."""

    def __init__(self, provider: SensorProvider, poll_hz: float = 2.0) -> None:
        if not 1.0 <= poll_hz <= 2.0:
            raise ValueError("sensor polling must stay in the 1-2 Hz band")
        self.provider = provider
        self.poll_hz = float(poll_hz)
        self.interval = 1.0 / self.poll_hz
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest = SensorUpdate(0, None, None, 0.0)
        self._failures = 0
        self._seq = 0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="wigimod-sensors", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        try:
            self.provider.close()
        except Exception:
            pass

    def latest(self) -> SensorUpdate:
        with self._lock:
            return self._latest

    def _publish(self, update: SensorUpdate) -> None:
        with self._lock:
            self._latest = update

    def _run(self) -> None:
        promote_current_thread()
        next_t = time.monotonic() + 0.05
        last_good: SensorReading | None = None
        while not self._stop.is_set():
            t0 = time.monotonic()
            started = time.perf_counter()
            try:
                reading = self.provider.read(self.interval)
                elapsed = time.perf_counter() - started
                self._failures = 0
                last_good = reading
                self._seq += 1
                self._publish(SensorUpdate(self._seq, reading, None, time.monotonic(), 0, elapsed))
            except Exception as exc:  # a failed read never blocks or crashes the UI
                elapsed = time.perf_counter() - started
                self._failures += 1
                self._seq += 1
                stale = None
                if last_good is not None:
                    stale = replace(last_good, errors=last_good.errors + (f"read failed: {exc}",))
                self._publish(SensorUpdate(self._seq, stale, f"{type(exc).__name__}: {exc}", time.monotonic(), self._failures, elapsed))
            next_t += self.interval
            now = time.monotonic()
            if next_t < now - self.interval:
                next_t = now + self.interval  # do not burst after a stall
            delay = next_t - now
            if delay > 0:
                self._stop.wait(delay)
