import json
from pathlib import Path

from PIL import Image

from wigimod.core.engine import Engine, NullInput
from wigimod.core.geometry import load_config
from wigimod.core.paths import (recording_request_path, recording_status_path,
                               screenshot_request_path, screenshot_result_path)
from wigimod.core.state import DashboardState
from wigimod.platforms.virtual import VirtualDisplay

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"


def test_control_panel_screenshot_request_saves_current_frame(tmp_path, monkeypatch):
    monkeypatch.setenv("WIGIMOD_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("WIGIMOD_SCREENSHOT_DIR", str(tmp_path / "shots"))
    cfg = load_config(MAIN)
    eng = Engine(cfg, DashboardState(cfg), VirtualDisplay(), NullInput())
    eng._show_dashboard(eng._start_page_index(), 4)
    eng._render_frame(1.0, set())
    eng.surface.flush()
    eng.last_snapshot = bytes(eng.surface.get_data())

    req = screenshot_request_path()
    req.parent.mkdir(parents=True, exist_ok=True)
    req.write_text(json.dumps({"id": "shot-1"}))
    eng._poll_screenshot_request(10.0)
    res = json.loads(screenshot_result_path().read_text())
    assert res["id"] == "shot-1" and res["ok"] is True
    out = Path(res["path"])
    assert out.exists() and out.parent == tmp_path / "shots"
    assert out.name.startswith("wigidash-") and out.suffix == ".png"
    with Image.open(out) as im:
        assert im.size == (1024, 600)
    assert not req.exists()

    # Replaying the same request id is ignored; a new id writes a new PNG.
    req.write_text(json.dumps({"id": "shot-1"}))
    eng._poll_screenshot_request(11.0)
    assert len(list((tmp_path / "shots").glob("*.png"))) == 1
    req.write_text(json.dumps({"id": "shot-2"}))
    eng._poll_screenshot_request(12.0)
    res2 = json.loads(screenshot_result_path().read_text())
    assert res2["id"] == "shot-2" and res2["ok"] is True
    assert len(list((tmp_path / "shots").glob("*.png"))) == 2

def test_control_panel_screen_recording_start_stop_writes_mp4(tmp_path, monkeypatch):
    import time
    monkeypatch.setenv("WIGIMOD_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("WIGIMOD_VIDEO_DIR", str(tmp_path / "videos"))
    cfg = load_config(MAIN)
    eng = Engine(cfg, DashboardState(cfg), VirtualDisplay(), NullInput())
    eng._show_dashboard(eng._start_page_index(), 4)
    req = recording_request_path()
    req.parent.mkdir(parents=True, exist_ok=True)
    # Start request.
    req.write_text(json.dumps({"id": "rec-start", "action": "start", "max_seconds": 30}))
    eng._last_recording_check = -1e9
    eng._poll_recording_request(10.0)
    assert not req.exists()
    status = json.loads(recording_status_path().read_text())
    assert status["state"] == "recording" and status["id"] == "rec-start"
    out = Path(status["path"])
    assert out.parent == tmp_path / "videos" and out.suffix == ".mp4"
    # Feed several rendered frames through the live record path.
    for i in range(6):
        eng._render_frame(10.1 + i / 60.0, set())
        eng.surface.flush()
        snapshot = bytes(eng.surface.get_data())
        eng.last_snapshot = snapshot
        eng._feed_live_recording(snapshot)
    time.sleep(0.05)
    # Stop request; encoder finalizes in a background thread.
    req.write_text(json.dumps({"id": "rec-stop", "action": "stop"}))
    eng._last_recording_check = -1e9
    eng._poll_recording_request(10.5)
    deadline = time.time() + 8.0
    while time.time() < deadline:
        status = json.loads(recording_status_path().read_text())
        if status.get("state") in ("saved", "error") and status.get("id") == "rec-stop":
            break
        time.sleep(0.05)
    assert status["state"] == "saved", status
    assert status["id"] == "rec-stop" and status["frames"] >= 6
    assert out.exists() and out.stat().st_size > 0
    assert eng._live_recorder is None
