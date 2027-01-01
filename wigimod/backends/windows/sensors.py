"""Sensor provider for the Windows widget bridge + lightweight native fallback.

WigiDash Manager owns HWiNFO sensor collection.  The widget adapter forwards
mapped HWiNFO readings as JSON on the bridge control pipe; this provider keeps
the latest values and exposes them through the same SensorProvider contract as
the Linux hwmon provider.  When running standalone on Windows it also fills
CPU load/RAM/CPU model/core count via Win32 APIs so the dashboard is useful
even before the Manager widget sends its first HWiNFO sample.
"""
from __future__ import annotations

import ctypes
import logging
import os
import time
from typing import Any

from ...core.rtsched import promote_current_thread
from ...platforms.sensors import SensorProvider, SensorReading

log = logging.getLogger("wigimod.windows.sensors")

# SensorReading fields accepted from the bridge (and aliases used by older
# widget adapter builds).
_FIELD_ALIASES = {
    "ram_used_pct": "ram_percent",
    "ram_used_percent": "ram_percent",
    "ram_used_mb": "ram_used_gb",
    "ram_total_mb": "ram_total_gb",
    "ram_available_mb": "ram_available_gb",
    "cpu_temp": "cpu_temp_c",
    "cpu_load": "cpu_load_pct",
    "cpu_clock": "cpu_clock_mhz",
    "gpu_temp": "gpu_temp_c",
    "gpu_load": "gpu_load_pct",
    "gpu_clock": "gpu_clock_mhz",
    "gpu_mem_used": "gpu_mem_used_mb",
    "gpu_mem_total": "gpu_mem_total_mb",
    "net_rx": "net_rx_bps",
    "net_tx": "net_tx_bps",
}
_NUMERIC_FIELDS = {
    "cpu_temp_c", "cpu_load_pct", "cpu_clock_mhz", "cpu_clock_max_mhz",
    "gpu_temp_c", "gpu_load_pct", "gpu_clock_mhz", "gpu_mem_clock_mhz",
    "gpu_mem_used_mb", "gpu_mem_total_mb", "ram_total_gb", "ram_used_gb",
    "ram_available_gb", "ram_percent", "net_rx_bps", "net_tx_bps",
    "net_rx_total", "net_tx_total",
}
_STRING_FIELDS = {"cpu_name", "gpu_name", "net_interface"}
_INT_FIELDS = {"cpu_cores", "cpu_threads"}


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _FileTime(ctypes.Structure):
    _fields_ = [("lo", ctypes.c_uint32), ("hi", ctypes.c_uint32)]

    def value(self) -> int:
        return (int(self.hi) << 32) | int(self.lo)


class WindowsSystemMetrics:
    """Small Win32 fallback (CPU load, RAM, core counts, CPU name/clock)."""

    def __init__(self) -> None:
        self.ok = False
        self._kernel32 = None
        self._prev_times: tuple[int, int, int] | None = None
        self.cpu_name = ""
        self.cpu_clock_max_mhz = 0.0
        if os.name != "nt":
            return
        try:
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            self._kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(_FileTime)] * 3
            self._kernel32.GetSystemTimes.restype = ctypes.c_int
            self._kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
            self._kernel32.GlobalMemoryStatusEx.restype = ctypes.c_int
            try:
                import winreg  # type: ignore[import-not-found]
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                    try:
                        self.cpu_name = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
                    except Exception:
                        pass
                    try:
                        self.cpu_clock_max_mhz = float(winreg.QueryValueEx(key, "~MHz")[0])
                    except Exception:
                        pass
            except Exception:
                pass
            self.ok = True
        except Exception as exc:
            log.debug("Win32 system metrics unavailable: %s", exc)
            self.ok = False

    def read(self) -> dict[str, Any]:
        if not self.ok:
            return {}
        out: dict[str, Any] = {}
        if self.cpu_name:
            out["cpu_name"] = self.cpu_name
        try:
            import os as _os
            out["cpu_cores"] = int(_os.cpu_count() or 0)
            out["cpu_threads"] = int(_os.cpu_count() or 0)
        except Exception:
            pass
        if self.cpu_clock_max_mhz > 0:
            out["cpu_clock_max_mhz"] = self.cpu_clock_max_mhz
            out["cpu_clock_mhz"] = self.cpu_clock_max_mhz
        try:
            idle, kernel, user = _FileTime(), _FileTime(), _FileTime()
            if self._kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                cur = (idle.value(), kernel.value(), user.value())
                if self._prev_times is not None:
                    di = cur[0] - self._prev_times[0]
                    dk = cur[1] - self._prev_times[1]
                    du = cur[2] - self._prev_times[2]
                    # GetSystemTimes: kernel time includes idle time, so
                    # total = kernel + user and busy = total - idle.
                    total = dk + du
                    if total > 0:
                        busy_delta = max(0, total - di)
                        busy = max(0.0, min(100.0, 100.0 * busy_delta / total))
                        out["cpu_load_pct"] = busy
                self._prev_times = cur
        except Exception:
            pass
        try:
            ms = _MemoryStatusEx()
            ms.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if self._kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)) and ms.ullTotalPhys:
                total_gb = ms.ullTotalPhys / (1024.0 ** 3)
                avail_gb = ms.ullAvailPhys / (1024.0 ** 3)
                used_gb = max(0.0, total_gb - avail_gb)
                out["ram_total_gb"] = total_gb
                out["ram_available_gb"] = avail_gb
                out["ram_used_gb"] = used_gb
                out["ram_percent"] = 100.0 * used_gb / total_gb
        except Exception:
            pass
        return out


class WindowsSensorProvider(SensorProvider):
    """Bridges HWiNFO sensor updates (from the widget) into SensorReading."""

    def __init__(self, *, native_fallback: bool = True) -> None:
        self._values: dict[str, Any] = {}
        self._updated_mono = 0.0
        self._lock = __import__("threading").Lock()
        self._fallback = WindowsSystemMetrics() if native_fallback and os.name == "nt" else None
        self._fallback_logged = False
        if self._fallback is not None and not self._fallback.ok:
            self._fallback = None

    def describe(self) -> str:
        if self._fallback is not None:
            return "windows-bridge+hwinfo+win32"
        return "windows-bridge+hwinfo"

    def update(self, values: dict[str, Any] | None) -> None:
        if not isinstance(values, dict):
            return
        clean: dict[str, Any] = {}
        for raw_k, raw_v in values.items():
            k = _FIELD_ALIASES.get(str(raw_k), str(raw_k))
            if k in _INT_FIELDS:
                try:
                    if raw_v is not None:
                        clean[k] = int(float(raw_v))
                except (TypeError, ValueError):
                    pass
                continue
            if k in _NUMERIC_FIELDS:
                try:
                    if raw_v is None:
                        continue
                    v = float(raw_v)
                    if v != v:  # NaN
                        continue
                    # Legacy MB fields converted to GB for the core model.
                    if str(raw_k) == "ram_used_mb":
                        v /= 1024.0
                    elif str(raw_k) == "ram_total_mb":
                        v /= 1024.0
                    elif str(raw_k) == "ram_available_mb":
                        v /= 1024.0
                    clean[k] = v
                except (TypeError, ValueError):
                    continue
            elif k in _STRING_FIELDS and isinstance(raw_v, str):
                clean[k] = raw_v
        if not clean:
            return
        with self._lock:
            self._values.update(clean)
            self._updated_mono = time.monotonic()

    def snapshot_values(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._values)

    def read(self, interval_s: float) -> SensorReading:
        vals: dict[str, Any] = {}
        if self._fallback is not None:
            try:
                vals.update(self._fallback.read())
            except Exception:
                pass
        with self._lock:
            vals.update(self._values)
        # Only pass valid SensorReading fields / ints where required.
        allowed = set(SensorReading.__dataclass_fields__)
        clean: dict[str, Any] = {}
        for k, v in vals.items():
            if k not in allowed or k in ("ts", "errors"):
                continue
            if k in ("cpu_cores", "cpu_threads"):
                try:
                    clean[k] = int(v)
                except Exception:
                    continue
            elif k in _STRING_FIELDS:
                clean[k] = str(v)
            elif k in _NUMERIC_FIELDS:
                try:
                    clean[k] = float(v)
                except Exception:
                    continue
        return SensorReading(ts=time.time(), **clean)
