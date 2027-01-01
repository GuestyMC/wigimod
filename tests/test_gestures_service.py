import time

from wigimod.platforms.input import GestureRecognizer, InputEvent, TouchSample
from wigimod.platforms.sensors import SensorReading, SensorService, SensorProvider


def feed(rec, samples, settle=1.0):
    out = []
    for t, kind, x, y in samples:
        out += rec.feed(TouchSample(kind, x, y, t), t)
    out += rec.tick(samples[-1][0] + settle)
    return out


def test_short_still_touch_becomes_a_tap_only_after_grace():
    rec = GestureRecognizer(lift_grace_s=0.09)
    assert rec.feed(TouchSample("down", 200, 150, 0.0), 0.0) == []
    assert rec.feed(TouchSample("down", 202, 151, 0.05), 0.05) == []
    assert rec.feed(TouchSample("up", 202, 151, 0.08), 0.08) == []
    assert rec.tick(0.10) == []  # inside grace window
    ev = rec.tick(0.20)
    assert len(ev) == 1 and ev[0].kind == "tap" and (ev[0].x, ev[0].y) == (200.0, 150.0)


def test_swipe_fires_once_and_a_bounced_lift_does_not_make_a_tap():
    rec = GestureRecognizer()
    ev = []
    # finger down, drag left; a spurious lift midway must not cancel the swipe
    ev += feed(rec, [
        (0.00, "down", 600, 300), (0.03, "down", 560, 301), (0.05, "up", 560, 301),
        (0.08, "down", 520, 302), (0.11, "down", 480, 303), (0.14, "down", 430, 303),
        (0.16, "down", 380, 303), (0.18, "up", 380, 303),
    ])
    assert [e.kind for e in ev] == ["swipe_left"]
    assert ev[0].x0 == 600 and ev[0].y0 == 300


def test_horizontal_swipe_right_and_rejections():
    rec = GestureRecognizer()
    ev = feed(rec, [(0.0, "down", 200, 300), (0.05, "down", 300, 305), (0.1, "up", 300, 305)])
    assert [e.kind for e in ev] == ["swipe_right"]
    # vertical drag is not a horizontal swipe; a long still hold is a long-press, never a tap
    assert feed(GestureRecognizer(), [(0.0, "down", 300, 100), (0.1, "down", 310, 300), (0.2, "up", 310, 300)]) == []
    held = feed(GestureRecognizer(), [(0.0, "down", 300, 100), (1.4, "down", 300, 100), (1.45, "up", 300, 100)])
    assert [e.kind for e in held] == ["long_press"]


def test_two_taps_in_a_row():
    rec = GestureRecognizer()
    ev = feed(rec, [(0.0, "down", 100, 100), (0.05, "up", 100, 100), (0.5, "down", 400, 400), (0.55, "up", 400, 400)], settle=0.2)
    # second feed's grace settles before the second touch only after enough time;
    # the second tap settles with the 0.2s tail
    assert [e.kind for e in ev] == ["tap", "tap"]
    assert [(e.x, e.y) for e in ev] == [(100, 100), (400, 400)]


class _FlakyProvider(SensorProvider):
    def __init__(self):
        self.calls = 0

    def read(self, interval_s: float) -> SensorReading:
        self.calls += 1
        if self.calls == 2:
            raise OSError("sensor vanished")
        return SensorReading(ts=self.calls, cpu_temp_c=40.0 + self.calls)


def test_sensor_service_keeps_last_good_reading_on_failure():
    svc = SensorService(_FlakyProvider(), poll_hz=2.0)
    svc.start()
    try:
        deadline = time.monotonic() + 2.0
        seen_error = None
        while time.monotonic() < deadline:
            u = svc.latest()
            if u.error and u.failures >= 1:
                seen_error = u
                break
            time.sleep(0.02)
        assert seen_error is not None
        # Failed read publishes the previous good reading, not None or a crash.
        assert seen_error.reading is not None and seen_error.reading.cpu_temp_c is not None
        # The next successful poll clears the error while keeping telemetry flowing.
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and svc.latest().error is not None:
            time.sleep(0.02)
        assert svc.latest().error is None and svc.latest().reading is not None
    finally:
        svc.stop()


def test_sensor_service_enforces_1_to_2_hz():
    for bad in (0.5, 0.99, 2.01, 5.0):
        try:
            SensorService(_FlakyProvider(), poll_hz=bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"poll_hz={bad} should be rejected")
    assert SensorService(_FlakyProvider(), poll_hz=1.3).interval == 1.3 ** -1


def test_media_control_wakes_immediately_and_is_optimistic():
    from wigimod.platforms.media import MediaService, MediaProvider, MediaState
    calls = []
    class FakeProvider(MediaProvider):
        def __init__(self):
            self.flipped = False
        def read(self, now):
            status = "Paused" if self.flipped else "Playing"
            return MediaState(available=True, title="Track", playback_status=status)
        def control(self, action):
            calls.append(action)
            self.flipped = True
    prov = FakeProvider()
    svc = MediaService(prov, poll_hz=0.5)
    svc.start()
    try:
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            _, st, _ = svc.latest()
            if st.available:
                break
            time.sleep(0.01)
        assert svc.latest()[1].playing
        t0 = time.monotonic()
        svc.control("play_pause")
        # optimistic state flips immediately
        assert svc.latest()[1].playback_status == "Paused"
        while time.monotonic() - t0 < 0.35 and not calls:
            time.sleep(0.005)
        assert calls == ["play_pause"]
        assert time.monotonic() - t0 < 0.3
    finally:
        svc.stop()
