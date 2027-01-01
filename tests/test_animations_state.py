import math
from pathlib import Path

from wigimod.core.animation import Smoothed, TimedFlip, damp, ease_out_cubic
from wigimod.core.geometry import load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.media import MediaState
from wigimod.platforms.sensors import SensorReading

ROOT = Path(__file__).resolve().parents[1]


def test_damp_is_frame_rate_independent():
    a = 0.0
    b = 0.0
    for _ in range(60):
        a = damp(a, 100.0, 1 / 60.0, 0.3)
    for _ in range(30):
        b = damp(b, 100.0, 1 / 30.0, 0.3)
    assert abs(a - b) < 1e-6
    assert 0.0 < a < 100.0
    assert abs(a - 100.0 * (1 - math.exp(-1 / 0.3))) < 1e-6


def test_smoothed_never_snaps_and_handles_missing_values():
    s = Smoothed(0.0, 0.25)
    s.set_target(80.0)
    assert s.available and s.value == 0.0
    seen = []
    for _ in range(120):
        seen.append(s.tick(1 / 60))
    assert all(seen[i] <= seen[i + 1] + 1e-12 for i in range(len(seen) - 1))
    assert 0.0 < seen[0] < 10.0  # first frame moves a little, not 80
    assert seen[0] < seen[30] < seen[-1]
    assert abs(s.value - 80.0) < 0.5
    before = s.target
    s.set_target(None)  # a failed sensor read leaves the last target alone
    assert s.target == before and s.available


def test_timed_flip_progress_and_easing():
    f = TimedFlip("old", duration=0.4)
    assert not f.set("old", 10.0)
    assert f.set("new", 10.0)
    assert f.progress(10.0) == 0.0
    assert 0.0 < f.progress(10.2) < 1.0
    assert f.progress(10.4) == 1.0
    assert ease_out_cubic(0) == 0 and ease_out_cubic(1) == 1 and ease_out_cubic(0.5) > 0.5


def test_dashboard_state_smooths_toward_latest_reading():
    cfg = load_config(ROOT / "config" / "dashboard.default.json")
    st = DashboardState(cfg, started_mono=0.0)
    st.apply_reading(SensorReading(ts=1.0, cpu_load_pct=20.0, cpu_temp_c=50.0, ram_percent=40.0, net_rx_bps=1_000_000), 1.0)
    for i in range(60):
        st.tick(1.0 + i / 60, 1 / 60)
    old = st.value("cpu_load")
    assert 1.0 < old < 19.9
    # A new reading only moves targets; the rendered value glides from where it was.
    st.apply_reading(SensorReading(ts=2.0, cpu_load_pct=80.0, cpu_temp_c=None, ram_percent=40.0, net_rx_bps=None), 2.0)
    assert st.value("cpu_load") == old
    st.tick(2.0, 1 / 60)
    moved = st.value("cpu_load")
    assert old < moved < 80.0
    assert abs((moved - old) - (80.0 - old) * (1 - math.exp(-(1 / 60) / 0.30))) < 1e-9
    # Missing fields keep their previous target and availability.
    assert st.available("cpu_temp") and st.target("cpu_temp") == 50.0
    assert st.available("net_rx") and abs(st.target("net_rx") - 1.0) < 1e-9
    for _ in range(240):
        st.tick(2.0 + 1.0, 1 / 60)
    assert 78.0 < st.value("cpu_load") <= 80.0


def test_media_position_advances_only_while_playing():
    cfg = load_config(ROOT / "config" / "dashboard.default.json")
    st = DashboardState(cfg, started_mono=0.0)
    md = MediaState(available=True, title="T", artist="A", playback_status="Playing", position_s=10.0, length_s=100.0, updated_mono=5.0)
    st.apply_media_update(1, md, None, 5.0)
    assert abs(st.media_position(5.0) - 10.0) < 1e-9
    assert abs(st.media_position(8.0) - 13.0) < 1e-9
    paused = MediaState(available=True, title="T", artist="A", playback_status="Paused", position_s=10.0, length_s=100.0, updated_mono=5.0)
    st.apply_media_update(2, paused, None, 5.0)
    assert st.media_position(9.0) == 10.0
