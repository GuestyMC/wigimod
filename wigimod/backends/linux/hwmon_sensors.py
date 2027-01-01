"""Linux sensor collection for WigiMod.

Everything here is plain /proc, /sys (hwmon, cpufreq, amdgpu) and, for NVIDIA
GPUs, the nvidia-smi query interface.  Reads are slow-path only: they run on
the SensorService thread at 1-2 Hz and never touch the render loop.
"""
from __future__ import annotations

import glob
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from ...platforms.sensors import SensorProvider, SensorReading

_EXCLUDED_IFACE = re.compile(r"^(lo|docker\d*|veth|virbr|br-|tun|tap|wg|zt|tailscale|podman|cni|flannel|kube|vboxnet|vmnet)")
_CPU_HWMON_PREFERENCE = ("k10temp", "zenpower", "coretemp", "cpu_thermal", "soc_thermal")


def _read_text(path: str | os.PathLike[str]) -> str:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def _read_int(path: str | os.PathLike[str]) -> int | None:
    try:
        return int(_read_text(path).strip().split()[0])
    except Exception:
        return None


def _find_cpu_hwmon() -> tuple[str, str] | None:
    found: dict[str, tuple[str, str]] = {}
    for h in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            name = _read_text(Path(h) / "name").strip()
        except Exception:
            continue
        for prefix in ("temp1_input", "temp2_input", "temp3_input"):
            p = Path(h) / prefix
            if p.exists():
                found.setdefault(name, (name, str(p)))
                break
    for wanted in _CPU_HWMON_PREFERENCE:
        if wanted in found:
            return found[wanted]
    return None


def _find_hwmon_by_name(*names: str) -> Path | None:
    for h in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            n = _read_text(Path(h) / "name").strip()
        except Exception:
            continue
        if n in names:
            return Path(h)
    return None


class LinuxSensorProvider(SensorProvider):
    def __init__(self, network_interfaces: str | list[str] | tuple[str, ...] = "auto", *, gpu_enabled: bool = True) -> None:
        self.network_interfaces = network_interfaces
        self.gpu_enabled = gpu_enabled
        self._cpu_temp_file: str | None = None
        self._cpu_hwmon_name = ""
        t = _find_cpu_hwmon()
        if t:
            self._cpu_hwmon_name, self._cpu_temp_file = t
        self._cpu_prev: tuple[int, int] | None = None  # (total, idle)
        self._net_prev: tuple[float, dict[str, tuple[int, int]], dict[str, tuple[int, int]]] | None = None
        self._last_net_label = ""
        self._nvidia_smi = shutil.which("nvidia-smi") if gpu_enabled else None
        self._gpu_backend = "nvidia" if self._nvidia_smi else "none"
        self._amdgpu = _find_hwmon_by_name("amdgpu") if gpu_enabled and not self._nvidia_smi else None
        if self._amdgpu is not None:
            self._gpu_backend = "amdgpu"
        self._gpu_name = ""
        self._nvidia_failures = 0
        self._gpu_polls = 0
        self._amdgpu_card: Path | None = None
        if self._amdgpu is not None:
            self._amdgpu_card = self._amdgpu.resolve().parent
        self._sys = Path("/sys")
        self._cpu_static = self._read_cpu_static()
        self._gpu_static = self._read_gpu_static()

    # -- static info -------------------------------------------------------
    def describe(self) -> str:
        return f"linux-hwmon ({self._cpu_hwmon_name or 'no cpu hwmon'}, gpu={self._gpu_backend})"

    def _read_cpu_static(self) -> dict:
        name = ""
        cores = 0
        threads = os.cpu_count() or 0
        core_ids: set[tuple[str, str]] = set()
        try:
            txt = _read_text("/proc/cpuinfo")
            for block in txt.strip().split("\n\n"):
                kv = {}
                for line in block.splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        kv[k.strip()] = v.strip()
                if not name and kv.get("model name"):
                    name = kv["model name"]
                if "core id" in kv:
                    core_ids.add((kv.get("physical id", "0"), kv["core id"]))
        except Exception:
            pass
        cores = len(core_ids) or (threads // 2 if threads > 1 else threads)
        max_mhz = 0.0
        for p in ("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq",
                  "/sys/devices/system/cpu/cpufreq/policy0/cpuinfo_max_freq"):
            v = _read_int(p)
            if v:
                max_mhz = v / 1000.0
                break
        return {"name": name, "cores": cores, "threads": threads, "max_mhz": max_mhz}

    def _read_gpu_static(self) -> dict:
        if self._gpu_backend == "nvidia" and self._nvidia_smi:
            try:
                out = subprocess.run(
                    [self._nvidia_smi, "--query-gpu=name", "--format=csv,noheader"],
                    capture_output=True, text=True, timeout=1.0, check=False,
                )
                if out.returncode == 0 and out.stdout.strip():
                    return {"name": out.stdout.strip().splitlines()[0].strip()}
            except Exception:
                pass
            return {"name": ""}
        if self._gpu_backend == "amdgpu":
            name = "AMD Radeon"
            return {"name": name}
        return {"name": ""}

    # -- per-poll collectors ----------------------------------------------
    def _read_cpu_temp(self, errors: list[str]) -> float | None:
        if not self._cpu_temp_file:
            return None
        try:
            v = _read_int(self._cpu_temp_file)
            return None if v is None else round(v / 1000.0, 1)
        except Exception as exc:
            errors.append(f"cpu_temp: {exc}")
            return None

    def _read_cpu_load(self, errors: list[str]) -> float | None:
        try:
            line = _read_text("/proc/stat").splitlines()[0]
            fields = [int(x) for x in line.split()[1:]]
            idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
            total = sum(fields[:8]) if len(fields) >= 8 else sum(fields)
            prev = self._cpu_prev
            self._cpu_prev = (total, idle)
            if prev is None:
                return None
            dtotal = total - prev[0]
            didle = idle - prev[1]
            if dtotal <= 0:
                return None
            return max(0.0, min(100.0, 100.0 * (dtotal - didle) / dtotal))
        except Exception as exc:
            errors.append(f"cpu_load: {exc}")
            return None

    def _read_cpu_clock(self, errors: list[str]) -> float | None:
        vals: list[int] = []
        for pattern in ("/sys/devices/system/cpu/cpufreq/policy*/scaling_cur_freq",
                        "/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq"):
            for p in glob.glob(pattern):
                v = _read_int(p)
                if v:
                    vals.append(v)
            if vals:
                break
        if vals:
            return sum(vals) / len(vals) / 1000.0  # kHz -> MHz
        try:
            mhz = [float(m.group(1)) for m in re.finditer(r"cpu MHz\s*:\s*([\d.]+)", _read_text("/proc/cpuinfo"))]
            if mhz:
                return sum(mhz) / len(mhz)
        except Exception as exc:
            errors.append(f"cpu_clock: {exc}")
        return None

    def _read_ram(self, errors: list[str]) -> dict:
        try:
            info: dict[str, int] = {}
            for line in _read_text("/proc/meminfo").splitlines():
                k, _, rest = line.partition(":")
                parts = rest.strip().split()
                if parts:
                    info[k] = int(parts[0])
            total_kb = info.get("MemTotal", 0)
            avail_kb = info.get("MemAvailable", info.get("MemFree", 0))
            if total_kb <= 0:
                return {}
            used_kb = max(0, total_kb - avail_kb)
            gb = 1024.0 * 1024.0
            return {
                "ram_total_gb": total_kb / gb,
                "ram_used_gb": used_kb / gb,
                "ram_available_gb": avail_kb / gb,
                "ram_percent": 100.0 * used_kb / total_kb,
            }
        except Exception as exc:
            errors.append(f"ram: {exc}")
            return {}

    @staticmethod
    def _num(text: str) -> float | None:
        text = text.strip()
        if not text or text.startswith("[") or text.upper() in ("N/A", "NA"):
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def _read_nvidia(self, errors: list[str]) -> dict:
        self._gpu_polls += 1
        if not self._nvidia_smi:
            return {}
        # After repeated failures keep retrying, just less often, so a transient
        # driver hiccup never disables GPU telemetry for the rest of the session.
        if self._nvidia_failures >= 3 and (self._gpu_polls % 4) != 0:
            return {}
        try:
            out = subprocess.run(
                [self._nvidia_smi,
                 "--query-gpu=name,temperature.gpu,utilization.gpu,clocks.sm,clocks.mem,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=0.8, check=False,
            )
            if out.returncode != 0 or not out.stdout.strip():
                raise RuntimeError(out.stderr.strip() or f"exit {out.returncode}")
            line = out.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 7:
                raise RuntimeError("short nvidia-smi reply")
            self._nvidia_failures = 0
            self._gpu_polls = 0
            self._gpu_name = parts[0]
            return {
                "gpu_name": parts[0],
                "gpu_temp_c": self._num(parts[1]),
                "gpu_load_pct": self._num(parts[2]),
                "gpu_clock_mhz": self._num(parts[3]),
                "gpu_mem_clock_mhz": self._num(parts[4]),
                "gpu_mem_used_mb": self._num(parts[5]),
                "gpu_mem_total_mb": self._num(parts[6]),
            }
        except Exception as exc:
            self._nvidia_failures += 1
            errors.append(f"gpu: {exc}")
            return {}

    def _read_amdgpu(self, errors: list[str]) -> dict:
        if self._amdgpu is None or self._amdgpu_card is None:
            return {}
        try:
            out: dict = {"gpu_name": self._gpu_name or "AMD Radeon"}
            t = _read_int(self._amdgpu / "temp1_input")
            if t is not None:
                out["gpu_temp_c"] = t / 1000.0
            busy = _read_int(self._amdgpu_card / "gpu_busy_percent")
            if busy is not None:
                out["gpu_load_pct"] = float(busy)
            used = _read_int(self._amdgpu_card / "mem_info_vram_used")
            total = _read_int(self._amdgpu_card / "mem_info_vram_total")
            if used is not None:
                out["gpu_mem_used_mb"] = used / (1024 * 1024)
            if total is not None:
                out["gpu_mem_total_mb"] = total / (1024 * 1024)
            sclk = self._amdgpu_card / "pp_dpm_sclk"
            if sclk.exists():
                for line in _read_text(sclk).splitlines():
                    if "*" in line:
                        m = re.search(r"(\d+)\s*Mhz", line, re.I)
                        if m:
                            out["gpu_clock_mhz"] = float(m.group(1))
                            break
            return out
        except Exception as exc:
            errors.append(f"gpu: {exc}")
            return {}

    def _read_network(self, errors: list[str], now: float) -> dict:
        try:
            lines = _read_text("/proc/net/dev").splitlines()[2:]
            selected: dict[str, tuple[int, int]] = {}
            configured = self.network_interfaces
            if isinstance(configured, str) and configured.strip().lower() != "auto":
                allowed = {x.strip() for x in configured.split(",") if x.strip()}
            elif isinstance(configured, (list, tuple)):
                allowed = {str(x) for x in configured}
            else:
                allowed = set()
            for line in lines:
                if ":" not in line:
                    continue
                iface, _, rest = line.partition(":")
                iface = iface.strip()
                if allowed:
                    if iface not in allowed:
                        continue
                elif _EXCLUDED_IFACE.match(iface):
                    continue
                cols = rest.split()
                if len(cols) >= 9:
                    selected[iface] = (int(cols[0]), int(cols[8]))
            rx_total = sum(v[0] for v in selected.values())
            tx_total = sum(v[1] for v in selected.values())
            if any(n.startswith("wl") for n in selected):
                label = "WLAN"
            elif any(n.startswith(("en", "eth")) for n in selected):
                label = "ETHERNET"
            elif selected:
                label = "NET"
            else:
                label = "OFFLINE"
            self._last_net_label = label
            prev = self._net_prev
            self._net_prev = (now, selected, {})
            if prev is None:
                return {"net_rx_bps": 0.0, "net_tx_bps": 0.0, "net_rx_total": rx_total, "net_tx_total": tx_total, "net_interface": label}
            pnow, psel, _ = prev
            dt = now - pnow
            if dt <= 0:
                return {"net_rx_bps": 0.0, "net_tx_bps": 0.0, "net_rx_total": rx_total, "net_tx_total": tx_total, "net_interface": label}
            rx_d = sum(max(0, b[0] - a[0]) for n, b in selected.items() if (a := psel.get(n)))
            tx_d = sum(max(0, b[1] - a[1]) for n, b in selected.items() if (a := psel.get(n)))
            return {
                "net_rx_bps": rx_d / dt,
                "net_tx_bps": tx_d / dt,
                "net_rx_total": rx_total,
                "net_tx_total": tx_total,
                "net_interface": label,
            }
        except Exception as exc:
            errors.append(f"net: {exc}")
            return {"net_interface": self._last_net_label or "NET"}

    def read(self, interval_s: float) -> SensorReading:
        errors: list[str] = []
        now = time.monotonic()
        payload: dict = {
            "ts": now,
            "cpu_name": self._cpu_static.get("name", ""),
            "cpu_cores": self._cpu_static.get("cores", 0),
            "cpu_threads": self._cpu_static.get("threads", 0),
            "cpu_clock_max_mhz": self._cpu_static.get("max_mhz", 0.0),
            "cpu_temp_c": self._read_cpu_temp(errors),
            "cpu_load_pct": self._read_cpu_load(errors),
            "cpu_clock_mhz": self._read_cpu_clock(errors),
        }
        if payload["cpu_temp_c"] is None and self._cpu_temp_file is None:
            errors.append("cpu_temp: no hwmon sensor")
        payload.update(self._read_ram(errors))
        if self._gpu_backend == "nvidia":
            payload.update(self._read_nvidia(errors))
        elif self._gpu_backend == "amdgpu":
            payload.update(self._read_amdgpu(errors))
        payload.update(self._read_network(errors, now))
        payload["errors"] = tuple(errors)
        return SensorReading(**payload)
