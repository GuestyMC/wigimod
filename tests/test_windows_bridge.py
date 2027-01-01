from __future__ import annotations

import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time

import pytest

from wigimod.core.geometry import Rect
from wigimod.platforms.display import ScenePlan, Region
from wigimod.platforms.input import TouchSample
from wigimod.backends.windows.bridge_display import BridgeDisplayBackend
from wigimod.backends.windows.bridge_input import BridgeInputSource
from wigimod.backends.windows.media import WindowsMediaProvider
from wigimod.backends.windows.sensors import WindowsSensorProvider

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"


def test_bridge_display_crops_and_frames_only_changed_snapshots():
    out = io.BytesIO()
    disp = BridgeDisplayBackend(1024, 600, 4, stream=out, max_fps=240)
    snap = bytearray(1024 * 600 * 4)
    for i in range(len(snap)):
        snap[i] = (i * 17) & 0xFF
    # Paint a marker in the inactive border; crop must exclude it.
    snap[0] = 0xAA
    snap[-1] = 0xAA
    disp.start()
    try:
        plan = ScenePlan(key="dash:start", slot=2,
                         regions=(Region("page", Rect(4, 4, 1016, 592), True),), inset=4)
        disp.submit("dash:start", plan, bytes(snap))
        deadline = time.monotonic() + 2.0
        while disp.stats().frames_sent < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        # Identical snapshot is not resent at 60 fps.
        disp.submit("dash:start", plan, bytes(snap))
        time.sleep(0.08)
        assert disp.stats().frames_sent == 1
        # RequestUpdate forces one identical frame out.
        disp.set_paused(True)
        disp.request_frame()
        deadline = time.monotonic() + 2.0
        while disp.stats().frames_sent < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert disp.stats().frames_sent == 2
        # Change one active pixel while asleep; waking flushes the new frame.
        snap[(4 * 1024 + 4) * 4] ^= 0x5A
        disp.submit("dash:start", plan, bytes(snap))
        time.sleep(0.05)
        assert disp.stats().frames_sent == 2
        disp.set_paused(False)
        deadline = time.monotonic() + 2.0
        while disp.stats().frames_sent < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert disp.stats().frames_sent == 3
        assert disp.stats().connected and disp.stats().page == 2
        frames = []
        data = out.getvalue()
        off = 0
        while off + 16 <= len(data):
            length, w, h, seq = struct.unpack_from("<IIII", data, off)
            off += 16
            payload = data[off:off + length]
            off += length
            assert w == 1016 and h == 592 and length == 1016 * 592 * 4
            frames.append((seq, payload))
        assert len(frames) == 3
        assert frames[0][1][0] == ((4 * 1024 + 4) * 4 * 17) & 0xFF
        assert frames[0][1] != frames[2][1]
        # Controls are queued in order for Engine.poll_control.
        disp.push_control("tap", 210, 155)
        disp.push_control("long_press", 10.4, 20.6)
        assert disp.poll_control() == [("tap", 210, 155), ("long_press", 10, 21)]
    finally:
        disp.stop()


def test_bridge_display_paused_does_not_send_but_wake_requests_frame():
    out = io.BytesIO()
    disp = BridgeDisplayBackend(1024, 600, 4, stream=out, max_fps=240)
    plan = ScenePlan(key="dash:start", slot=0, regions=(), inset=4)
    snap = bytes(1024 * 600 * 4)
    disp.start()
    try:
        disp.set_paused(True)
        disp.submit("dash:start", plan, snap)
        time.sleep(0.08)
        assert disp.stats().frames_sent == 0
        disp.set_paused(False)
        deadline = time.monotonic() + 2.0
        while disp.stats().frames_sent < 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert disp.stats().frames_sent >= 1
    finally:
        disp.stop()


def test_windows_sensor_provider_maps_bridge_values_and_aliases():
    prov = WindowsSensorProvider(native_fallback=False)
    assert prov.read(0.5).cpu_load_pct is None
    prov.update({
        "cpu_temp": 61.5, "cpu_load": 22.0, "cpu_clock_mhz": 4525.0,
        "gpu_temp_c": 55.2, "gpu_load_pct": 30.0, "gpu_mem_used_mb": "2048",
        "ram_used_pct": 44.4, "ram_total_mb": 32768, "ram_used_mb": 8192,
        "net_rx": 1048576.0, "net_tx_bps": 512000.0, "cpu_name": "Test CPU",
        "not_a_field": 123, "cpu_cores": 16,
    })
    r = prov.read(0.5)
    assert r.cpu_temp_c == 61.5 and r.cpu_load_pct == 22.0 and r.cpu_clock_mhz == 4525.0
    assert r.gpu_temp_c == 55.2 and r.gpu_load_pct == 30.0 and r.gpu_mem_used_mb == 2048.0
    assert r.ram_percent == 44.4 and r.ram_total_gb == 32.0 and r.ram_used_gb == 8.0
    assert r.net_rx_bps == 1048576.0 and r.net_tx_bps == 512000.0
    assert r.cpu_name == "Test CPU" and r.cpu_cores == 16
    # A later batch only updates provided fields.
    prov.update({"cpu_load": 33.0})
    r2 = prov.read(0.5)
    assert r2.cpu_load_pct == 33.0 and r2.cpu_temp_c == 61.5
    # Bad values are ignored.
    prov.update({"cpu_load": "nan", "gpu_temp_c": None})
    assert prov.read(0.5).cpu_load_pct == 33.0


def test_windows_media_provider_bridge_updates_and_control_fallback():
    actions = []
    prov = WindowsMediaProvider(on_control=actions.append, native=False)
    assert not prov.read(time.monotonic()).available
    prov.update({
        "available": True, "player": "Spotify", "title": "Song", "artist": "Artist",
        "album": "Album", "playback_status": "playing", "position_s": 12.5,
        "length_s": 201.0, "can_control": True,
    })
    m = prov.read(time.monotonic())
    assert m.available and m.title == "Song" and m.artist == "Artist"
    assert m.playback_status == "Playing" and m.position_s == 12.5 and m.length_s == 201.0
    prov.control("play_pause")
    prov.control("next")
    prov.control("bogus")
    assert actions == ["play_pause", "next"]
    prov.update({"available": False})
    assert not prov.read(time.monotonic()).available


def test_bridge_input_source_maps_raw_touch_messages():
    inp = BridgeInputSource()
    inp.feed_touch("touch_down", 100, 120)
    inp.feed_touch("touch_move", 110, 125)
    inp.feed_touch("touch_up", 111, 126)
    samples = inp.drain()
    assert [s.kind for s in samples] == ["down", "down", "up"]
    assert samples[0].x == 100 and samples[1].x == 110 and samples[2].x == 111


def test_windows_paths_use_appdata_and_env_overrides(tmp_path, monkeypatch):
    from wigimod.core import paths
    monkeypatch.setenv("WIGIMOD_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("WIGIMOD_CACHE_DIR", str(tmp_path / "cache"))
    assert paths.config_dir() == tmp_path / "cfg"
    assert paths.cache_dir() == tmp_path / "cache"
    assert paths.themes_dir() == tmp_path / "cfg" / "themes"
    cfg = tmp_path / "custom.json"
    cfg.write_text(MAIN.read_text())
    monkeypatch.setenv("WIGIMOD_CONFIG", str(cfg))
    assert paths.default_config_path() == cfg
    monkeypatch.delenv("WIGIMOD_CONFIG")
    # On Linux the local repo config still wins when present.
    assert paths.default_config_path().name == "dashboard.json"


def test_bridge_process_frames_and_json_protocol(tmp_path):
    raw = json.loads(MAIN.read_text())
    # Keep the test completely offline and lightweight.
    raw["content"]["weather"]["locations"] = []
    raw["content"]["feeds"]["sources"] = []
    cfg = tmp_path / "bridge-dashboard.json"
    cfg.write_text(json.dumps(raw))
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["WIGIMOD_CONFIG_DIR"] = str(tmp_path / "cfg")
    env["WIGIMOD_CACHE_DIR"] = str(tmp_path / "cache")
    proc = subprocess.Popen(
        [sys.executable, "-m", "wigimod.bridge", "--config", str(cfg),
         "--duration", "1.0", "--no-content", "--no-browser",
         "--no-native-media", "--no-native-sensors"],
        cwd=str(ROOT), env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        # Send an event + sensor batch immediately; bridge reader is async.
        proc.stdin.write(json.dumps({"type": "sensors", "values": {"cpu_load_pct": 42.0}}).encode() + b"\n")
        proc.stdin.write(json.dumps({"type": "tap", "x": 100, "y": 100}).encode() + b"\n")
        proc.stdin.flush()
        header = proc.stdout.read(16)
        assert len(header) == 16
        length, w, h, seq = struct.unpack("<IIII", header)
        assert (w, h) == (1016, 592)
        assert length == 1016 * 592 * 4
        payload = proc.stdout.read(length)
        assert len(payload) == length
        assert any(b != 0 for b in payload[::4096])
        # stderr contains the ready control line and logs.
        err = proc.stderr.read().decode("utf-8", "replace")
        assert "WIGIMOD-CTL " in err and "bridge ready" in err
        rc = proc.wait(timeout=8)
        assert rc == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=3)


def test_windows_cli_dispatch_headless_preview(tmp_path, monkeypatch):
    """Force the Windows code path on Linux for a headless preview render."""
    import wigimod.cli as cli
    monkeypatch.setattr(cli, "is_windows", lambda: True)
    monkeypatch.setenv("WIGIMOD_CACHE_DIR", str(tmp_path / "cache"))
    out = tmp_path / "preview.png"
    rc = cli.main(["preview", "-c", str(MAIN), "-o", str(out), "--seconds", "0.25",
                   "--no-fps", "--page", "start", "--no-device"])
    assert rc == 0 and out.exists() and out.stat().st_size > 1000


def test_editor_discrete_taps_work_for_windows_widget(tmp_path):
    from wigimod.core.engine import Engine, NullInput
    from wigimod.core.geometry import load_config
    from wigimod.core.state import DashboardState
    from wigimod.platforms.input import InputEvent
    from wigimod.platforms.virtual import VirtualDisplay
    cfg_file = tmp_path / "dashboard.json"
    raw = json.loads(MAIN.read_text())
    raw["theme"] = {"background": "black", "accent": "#0050EF", "tiles": "accent"}
    cfg_file.write_text(json.dumps(raw))
    cfg = load_config(cfg_file)
    eng = Engine(cfg, DashboardState(cfg), VirtualDisplay(), NullInput())
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    eng._show_dashboard(start_idx, 4)
    eng._handle_event(InputEvent("long_press", 100, 180, 100, 180), 1.0)
    assert eng.editor is not None
    ed = eng.editor
    lay = ed._header_layout()
    tx, ty, tw, th = lay["theme_rect"]
    # Tap THEME opens the on-device theme modal; tap outside closes it.
    ed.handle_tap(tx + tw / 2, ty + th / 2, eng.state)
    assert ed.modal == "theme"
    ed.handle_tap(5, 200, eng.state)
    assert ed.modal is None
    # Tap +ADD opens the gallery; tap outside closes it.
    ax, ay, aw, ah = lay["add_rect"]
    ed.handle_tap(ax + aw / 2, ay + ah / 2, eng.state)
    assert ed.modal == "gallery"
    ed.handle_tap(5, 12, eng.state)
    assert ed.modal is None
    # Tap DONE saves through the normal atomic validator path.
    ed.handle_tap(lay["margin"] + 20, lay["center_y"], eng.state)
    assert eng.editor is None
    saved = json.loads(cfg_file.read_text())
    assert saved["theme"]["tiles"] == "accent"
