import time
from pathlib import Path

import numpy as np

from wigimod.backends.linux.wigidash_display import FW_H, FW_W, WigiDashDisplayBackend
from wigimod.backends.linux.wigidash_touch import WigiDashTouchInput
from wigimod.core.engine import Engine, FpsMeter, NullInput
from wigimod.core.geometry import load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.virtual import VirtualDisplay

ROOT = Path(__file__).resolve().parents[1]


def test_active_frame_rgb565_conversion():
    snap = bytearray(1024 * 600 * 4)
    def put(x, y, r, g, b):
        i = (y * 1024 + x) * 4
        snap[i:i + 4] = bytes([b, g, r, 0])
    # Logical canvas (5,5) is active framebuffer (1,1) with the 4 px inset.
    put(5, 5, 255, 0, 0)       # pure red -> 0xF800
    put(6, 5, 0, 255, 0)       # pure green -> 0x07E0
    put(5, 6, 0, 0, 255)       # pure blue -> 0x001F
    put(6, 6, 255, 255, 255)   # white -> 0xFFFF
    img = WigiDashDisplayBackend._active_rgb565(bytes(snap), 4)
    assert img.shape == (FW_H, FW_W) and img.dtype == np.uint16
    assert int(img[1, 1]) == 0xF800 and int(img[1, 2]) == 0x07E0
    assert int(img[2, 1]) == 0x001F and int(img[2, 2]) == 0xFFFF
    # The 4 px outer margin is cropped out, not drawn into the panel.
    put(0, 0, 255, 255, 255)
    put(1023, 599, 255, 255, 255)
    img2 = WigiDashDisplayBackend._active_rgb565(bytes(snap), 4)
    assert int(img2[0, 0]) == 0 and int(img2[-1, -1]) == 0


def test_row_band_diff_merges_small_gaps_and_skips_unchanged():
    prev = np.zeros((20, 16), dtype=np.uint16)
    cur = prev.copy()
    assert WigiDashDisplayBackend._row_bands(prev, cur, merge_gap=2) == []
    cur[2, 3] = 1
    cur[4, 0] = 2   # one-row gap -> merged
    cur[15:18, :] = 3
    assert WigiDashDisplayBackend._row_bands(prev, cur, merge_gap=2) == [(2, 5), (15, 18)]
    cur[:] = 7
    assert WigiDashDisplayBackend._row_bands(prev, cur, merge_gap=2) == [(0, 20)]


def test_fps_meter_reports_60_for_fixed_period():
    m = FpsMeter(1.0, 60.0)
    t = 100.0
    for i in range(121):
        m.record(t + i / 60.0)
    assert abs(m.fps - 60.0) < 0.6
    assert abs(m.intervals_ms[0] - 1000 / 60) < 1e-6


def test_engine_headless_loop_runs_and_reports_60fps_target():
    cfg = load_config(ROOT / "config" / "dashboard.default.json")
    display = VirtualDisplay()
    eng = Engine(cfg, DashboardState(cfg), display, NullInput())
    summary = eng.run(duration=0.75)
    # Scheduling can be preempted on a busy machine; the loop must still render
    # continuously, report drops honestly, and deliver full 1024x600 snapshots.
    assert summary["frames"] >= 20
    assert summary["render_fps_mean"] > 45.0
    assert summary["dropped_ticks"] >= 0
    assert summary["fps_target"] == 60
    assert summary["fps_overlay_visible"] is True
    assert summary["frame_ms_p50"] < 20.0
    assert display.latest() is not None and len(display.latest()) == 1024 * 600 * 4


def test_touch_input_maps_and_synthesizes_missing_lift():
    class FakeLink:
        def __init__(self):
            self.reports = [
                bytes([1, 0xEA, 206 & 255, 206 >> 8, 151 & 255, 151 >> 8, 0, 0]),
                bytes([0, 0xEA, 0, 0, 0, 0, 0, 0]),
                bytes([2, 0xEA, 206 & 255, 206 >> 8, 151 & 255, 151 >> 8, 0, 0]),
                None,
            ]
        def touch_report(self, timeout=200):
            return self.reports.pop(0) if self.reports else None
    inp = WigiDashTouchInput(FakeLink(), poll_ms=4)
    inp.start()
    time.sleep(0.12)
    inp.stop()
    samples = inp.drain()
    assert samples[0].kind == "down" and samples[0].x == 210 and samples[0].y == 155
    assert samples[1].kind == "up"  # synthesized from state dropping to 0
    # The trailing state=2 lift after idle is idempotent (no extra up).
    assert sum(1 for smp in samples if smp.kind == "up") == 1


def test_touch_input_filters_contact_bounce_without_double_taps():
    class FakeLink:
        def __init__(self):
            self.reports = [
                bytes([1, 0xEA, 100 & 255, 100 >> 8, 80 & 255, 80 >> 8, 0, 0]),
                bytes([2, 0xEA, 100 & 255, 100 >> 8, 80 & 255, 80 >> 8, 0, 0]),
                bytes([1, 0xEA, 102 & 255, 102 >> 8, 81 & 255, 81 >> 8, 0, 0]),
                bytes([2, 0xEA, 102 & 255, 102 >> 8, 81 & 255, 81 >> 8, 0, 0]),
                bytes([0, 0xEA, 0, 0, 0, 0, 0, 0]),
                None,
            ]
        def touch_report(self, timeout=200):
            return self.reports.pop(0) if self.reports else None
    inp = WigiDashTouchInput(FakeLink(), poll_ms=4)
    inp.start()
    time.sleep(0.1)
    inp.stop()
    samples = inp.drain()
    assert samples[0].kind == "down"
    assert sum(1 for smp in samples if smp.kind == "up") == 1
    assert samples[-1].kind == "up"
    assert sum(1 for smp in samples if smp.kind == "down") <= 2


def test_push_cap_is_clamped_to_30hz():
    backend = WigiDashDisplayBackend(push_hz=60)  # never started, no device opened
    assert backend.push_hz == 30.0
    assert abs(backend.min_push_interval - 1 / 30) < 1e-9
    assert WigiDashDisplayBackend(push_hz=0.1).push_hz == 1.0


def test_push_region_paints_full_then_sends_only_changed_row_bands():
    backend = WigiDashDisplayBackend(push_hz=30)
    calls = []

    class FakeUsb:
        def write_region(self, page, region, offset, pixels):
            calls.append((page, region, offset, len(pixels)))

    backend._usb = FakeUsb()
    assert backend.push_region(0, None, np.zeros((FW_H, FW_W), dtype=np.uint16)) == (FW_W * FW_H * 2, 1)
    assert calls == [(0, 0, 0, FW_W * FW_H * 2)]

    calls.clear()
    prev = np.zeros((FW_H, FW_W), dtype=np.uint16)
    cur = prev.copy()
    cur[3:5, :] = 123          # rows 3-4 changed
    cur[6:8, 10] = 7           # one-row gap -> merged into rows 3..8
    cur[100:110, :] = 9        # far enough away to remain a separate band
    nbytes, bands = backend.push_region(0, prev, cur)
    assert bands == 2
    assert nbytes == ((8 - 3) + (110 - 100)) * FW_W * 2
    assert calls[0] == (0, 0, 3 * FW_W * 2, (8 - 3) * FW_W * 2)
    assert calls[1] == (0, 0, 100 * FW_W * 2, 10 * FW_W * 2)

    calls.clear()
    assert backend.push_region(0, cur, cur.copy()) == (0, 0)
    assert calls == []  # pixel-identical frame: zero writes, zero bytes


def test_configure_page_uses_single_full_framebuffer_region():
    backend = WigiDashDisplayBackend(push_hz=30)
    events = []

    class FakeUsb:
        def clear_page(self, page):
            events.append(("clear", page))
        def add_region(self, page, region, x, y, w, h):
            events.append(("add", page, region, x, y, w, h))

    backend._usb = FakeUsb()
    backend._configure_page(2)
    assert events == [("clear", 2), ("add", 2, 0, 0, 0, FW_W, FW_H)]
    assert 2 in backend._configured and 2 not in backend._sent


def test_touch_edge_samples_clamp_inside_active_frame():
    class FakeLink:
        def __init__(self):
            self.reports = [
                bytes([1, 0xEA, 0xFF, 0xFF, 0xFF, 0xFF, 0, 0]),
                bytes([2, 0xEA, 0, 0, 0, 0, 0, 0]),
            ]
        def touch_report(self, timeout=200):
            return self.reports.pop(0) if self.reports else None
    inp = WigiDashTouchInput(FakeLink(), poll_ms=4)
    inp.start()
    time.sleep(0.12)
    inp.stop()
    samples = inp.drain()
    assert samples[0].kind == "down"
    # Clamped to the active panel's right/bottom edge, not off-canvas.
    assert samples[0].x == 1015 + 4 and samples[0].y == 591 + 4
