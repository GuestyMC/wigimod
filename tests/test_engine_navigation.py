import json
import shutil
from pathlib import Path

from wigimod.core.engine import Engine, NullInput, PAGE_SLIDE_S
from wigimod.core.geometry import load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.input import InputEvent, TouchSample
from wigimod.platforms.virtual import VirtualDisplay
from wigimod.ui.dashboard import DashboardView
from wigimod.ui.details import create_detail
from wigimod.ui.text import load_fonts

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"
TWO = ROOT / "config" / "dashboard-2page.example.json"
CPU_C = (152, 236)
GPU_C = (392, 236)
BROWSER_C = (632, 236)
CLOCK_C = (872, 236)
RAM_C = (152, 460)
NET_C = (392, 460)
MEDIA_C = (752, 460)


def make_engine(cfg_path=MAIN, display=None, start=True):
    cfg = load_config(cfg_path)
    state = DashboardState(cfg)
    eng = Engine(cfg, state, display or VirtualDisplay(), NullInput())
    if start:
        eng._show_dashboard(eng._start_page_index(), 4)
    return eng


def inject(engine, kind, x, y, t):
    engine._handle_event(InputEvent(kind, x, y, x, y), t)


def test_tap_tile_opens_detail_and_back_swipe_closes():
    eng = make_engine()
    inject(eng, "tap", *CPU_C, 1.0)
    assert eng.detail is not None and eng.detail.tile_type == "cpu"
    assert eng._current_scene_id.startswith("detail:") and eng._current_plan.slot == 1
    inject(eng, "swipe_right", 390, 300, 2.0)
    assert eng.detail is None
    assert eng._current_scene_id == "dash:start" and eng._current_plan.slot == 2


def test_back_button_and_status_strip_fps_toggle():
    eng = make_engine()
    inject(eng, "tap", *GPU_C, 1.0)
    assert eng.detail is not None
    inject(eng, "tap", 40, 40, 2.0)
    assert eng.detail is None
    before = eng.state.show_fps
    # FPS chip and time live in the WP status strip (right side).
    inject(eng, "tap", 980, 13, 3.0)
    assert eng.detail is None and eng.state.show_fps is (not before)
    inject(eng, "tap", 980, 13, 3.5)
    assert eng.state.show_fps is before
    # The clock tile itself opens its detail; detail top-right still toggles FPS.
    inject(eng, "tap", *CLOCK_C, 4.0)
    assert eng.detail is not None and eng.detail.tile_type == "clock"
    inject(eng, "tap", 980, 30, 5.0)
    assert eng.detail is not None and eng.state.show_fps is (not before)


def test_gutter_taps_do_nothing():
    eng = make_engine()
    inject(eng, "tap", 410, 100, 1.0)
    assert eng.detail is None


def test_main_mirror_page_via_swipe_and_status_page_dots():
    eng = make_engine(start=False)
    # Fresh engine boots on the Start/home page, not the leftmost Desktop page.
    assert eng.pages[0].id == "desktop"
    assert eng.page_idx == 1 and eng._current_scene_id == "dash:start"
    assert eng._current_plan.slot == 2
    assert eng._start_page_index() == 1
    inject(eng, "swipe_right", 600, 300, 0.5)
    assert eng.page_idx == 0 and eng._current_scene_id == "dash:desktop"
    assert eng._current_plan.slot == 0
    inject(eng, "swipe_left", 600, 300, 1.0)
    assert eng.page_idx == 1 and eng._current_scene_id == "dash:start"
    assert eng._current_plan.slot == 2
    inject(eng, "swipe_left", 600, 300, 2.0)
    assert eng.page_idx == 2 and eng._current_scene_id == "dash:world"
    inject(eng, "swipe_left", 600, 300, 2.4)
    assert eng.page_idx == 3 and eng._current_scene_id == "dash:browser"
    assert eng._current_plan.slot == 1
    inject(eng, "swipe_left", 600, 300, 2.5)  # wraps back to leftmost desktop page
    assert eng.page_idx == 0 and eng._current_scene_id == "dash:desktop"
    # Page dots live on tile pages; tapping them advances to the next page.
    inject(eng, "swipe_left", 600, 300, 2.8)
    assert eng.page_idx == 1 and eng._current_scene_id == "dash:start"
    inject(eng, "tap", 512, 13, 3.0)
    assert eng.page_idx == 2 and eng._current_scene_id == "dash:world"
    inject(eng, "tap", 512, 13, 3.5)
    assert eng.page_idx == 3 and eng._current_scene_id == "dash:browser"


def test_two_tile_pages_rearranged_by_config():
    two = make_engine(TWO)
    inject(two, "swipe_left", 600, 300, 1.0)
    assert two.page_idx == 1 and two._current_scene_id == "dash:system" and two._current_plan.slot == 2
    inject(two, "tap", 206, 455, 2.0)  # CPU bottom-left on page 2
    assert two.detail is not None and two.detail.tile_type == "cpu"
    inject(two, "swipe_right", 400, 300, 2.5)
    assert two.detail is None and two.page_idx == 1
    inject(two, "swipe_right", 400, 300, 3.0)
    assert two.page_idx == 0 and two._current_scene_id == "dash:start"


def test_media_detail_transport_buttons_dispatch_controls():
    eng = make_engine()
    calls = []
    class StubMedia:
        def control(self, action):
            calls.append(action)
    eng.media = StubMedia()
    from wigimod.platforms.media import MediaState
    md = MediaState(available=True, player="Test", title="Song", artist="Artist", playback_status="Playing", position_s=1, length_s=10, can_control=True)
    eng.state.apply_media_update(99, md, None, 1.0)
    inject(eng, "tap", *MEDIA_C, 1.0)
    assert eng.detail is not None and eng.detail.tile_type == "media"
    detail = eng.detail
    cr = detail._controls_rect
    for x, expected in ((cr.x + 120, "previous"), (cr.x + 280, "play_pause"), (cr.x + 440, "next")):
        inject(eng, "tap", x, cr.y + cr.h / 2, 2.0)
        assert calls[-1] == expected
    assert len(calls) == 3
    calls.clear()
    eng.state.apply_media_update(100, MediaState(available=False), None, 3.0)
    inject(eng, "tap", cr.x + 280, cr.y + cr.h / 2, 3.0)
    assert calls == []


def test_media_detail_volume_controls_dispatch_and_render():
    from wigimod.platforms.media import MediaState
    import cairo
    eng = make_engine()
    calls = []
    class StubMedia:
        def control(self, action): calls.append(action)
    eng.media = StubMedia()
    md = MediaState(available=True, player="Test", title="Long title that wraps nicely", artist="Artist",
                    playback_status="Playing", position_s=1, length_s=10, can_control=True, volume=0.50)
    eng.state.apply_media_update(200, md, None, 1.0)
    inject(eng, "tap", *MEDIA_C, 1.0)
    detail = eng.detail
    assert detail is not None and detail.tile_type == "media"
    assert any(r.id == "volume" for r in detail.regions)
    rects = detail._volume_buttons()
    expected = {"media_volume_down": "volume_down", "media_volume_mute": "mute",
                "media_volume_up": "volume_up"}
    for idx, (name, action) in enumerate(expected.items()):
        r = rects[name]
        inject(eng, "tap", r.x + r.w / 2, r.y + r.h / 2, 2.0 + idx * 0.5)
        assert calls[-1] == action
    # Render the detail; title/descenders and volume controls must not error.
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    ctx = cairo.Context(surf)
    detail.frame(ctx, eng.state, 3.0, set())
    # No volume metadata: controls are hidden and the right-side area does not
    # steal transport taps in the usual button positions.
    eng.state.apply_media_update(201, MediaState(available=True, title="Song", artist="Artist",
                                                playback_status="Playing", length_s=10,
                                                can_control=True, volume=None), None, 3.5)
    assert detail.handle_tap(rects["media_volume_up"].x + 10, rects["media_volume_up"].y + 10, eng.state) is None
    cr = detail._controls_rect
    inject(eng, "tap", cr.x + 120, cr.y + cr.h / 2, 4.0)
    assert calls[-1] == "previous"


def test_touch_samples_flow_into_navigation():
    eng = make_engine()
    t0 = 100.0
    for kind, x, y, dt in (("down", CPU_C[0], CPU_C[1], 0.0), ("up", CPU_C[0], CPU_C[1], 0.05)):
        eng.input._offer(TouchSample(kind, x, y, t0 + dt))
    eng._drain_input(t0 + 0.2)
    assert eng.detail is None  # tap waits out the lift grace window
    eng._drain_input(t0 + 0.35)
    assert eng.detail is not None and eng.detail.tile_type == "cpu"
    for kind, x, y, dt in (("down", 420, 300, 1.0), ("down", 500, 300, 1.05), ("up", 500, 300, 1.08)):
        eng.input._offer(TouchSample(kind, x, y, t0 + dt))
    eng._drain_input(t0 + 1.1)
    assert eng.detail is None


def test_long_press_enters_customize_mode_and_done_saves(tmp_path):
    cfg_file = tmp_path / "dashboard.json"
    shutil.copy(MAIN, cfg_file)
    eng = make_engine(cfg_file)
    assert eng.editor is None
    inject(eng, "long_press", CPU_C[0], CPU_C[1], 1.0)
    assert eng.editor is not None
    ed = eng.editor
    before = len(ed.tiles)
    old_accent = (ed.tiles[0].get("options") or {}).get("accent")
    # recolor first tile, resize second tile, unpin third, restore theme toggle
    ed.set_accent(ed.tiles[0]["id"], "#FA6800")
    assert ed.tiles[0]["options"]["accent"] == "#FA6800"
    old_size = (ed.tiles[1]["cols"], ed.tiles[1]["rows"])
    ed.resize_tile(ed.tiles[1]["id"])
    assert (ed.tiles[1]["cols"], ed.tiles[1]["rows"]) != old_size
    unpinned_id = ed.tiles[2]["id"]
    ed.unpin_tile(unpinned_id)
    assert len(ed.tiles) == before - 1 and len(ed.unpinned) == 1
    # gallery: add a sensor tile bound to GPU temperature, then pin the unpinned tile back via helper
    assert ed.add_template("sensor", "gpu_temp") is True
    assert any(t["type"] == "sensor" and t["options"]["sensor"] == "gpu_temp" for t in ed.tiles)
    assert ed.restore_unpinned(0) is True
    assert any(t["id"] == unpinned_id for t in ed.tiles)
    ed.toggle_background()
    assert ed.background == "white"
    # DONE saves to the same JSON file and reloads the runtime layout
    ed.save()
    saved = json.loads(cfg_file.read_text())
    start_idx = next(i for i, p in enumerate(saved["pages"]) if p["id"] == "start")
    assert saved["theme"]["background"] == "white"
    ids = [t["id"] for t in saved["pages"][start_idx]["tiles"]]
    assert unpinned_id in ids and any(t["type"] == "sensor" for t in saved["pages"][start_idx]["tiles"])
    assert saved["pages"][start_idx]["tiles"][0]["options"]["accent"] == "#FA6800"
    assert eng.editor is None
    assert eng.config.background == "white"
    assert len(eng.dash_views[start_idx].tiles) == len(saved["pages"][start_idx]["tiles"])


def _check_regions(regions, plan_inset=4):
    assert 0 < len(regions) <= 20
    ids = [r.id for r in regions]
    assert len(ids) == len(set(ids)), f"duplicate region ids {ids}"
    for r in regions:
        rc = r.rect
        x, y = rc.x - plan_inset, rc.y - plan_inset
        assert rc.w > 0 and rc.h > 0
        assert x >= 0 and y >= 0 and x + rc.w <= 1016 and y + rc.h <= 592, f"region {r.id} outside active area: {rc}"


def test_region_plans_fit_active_framebuffer_and_stay_under_20():
    load_fonts()
    cfg = load_config(MAIN)
    state = DashboardState(cfg)
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    view = DashboardView(cfg.page(start_idx), cfg, state)
    _check_regions(view.regions)
    assert len(view.regions) == 7
    for tile in view.tiles:
        if tile.type_name == "browser":
            # Browser tile launches the full-screen BrowserView, not a DetailView.
            assert tile.tap(tile.rect.x + 10, tile.rect.y + 10) == "open_browser"
            continue
        detail = create_detail(tile, cfg, state, 1)
        _check_regions(detail.regions)
        plan = detail.plan(2)
        assert plan.slot == 1 and 0 < len(plan.regions) <= 20
        assert plan.regions[0].id == "base"
        assert any(r.dynamic for r in plan.regions[1:])


def _render_engine(eng, now):
    eng._render_frame(now, set())
    eng.surface.flush()
    eng.last_snapshot = bytes(eng.surface.get_data())
    return eng.last_snapshot


def test_page_swipe_slides_with_parallax_and_settles_on_new_page():
    eng = make_engine(start=True)
    start_idx = eng.page_idx
    world_idx = next(i for i, p in enumerate(eng.pages) if p.id == "world")
    old = _render_engine(eng, 1.0)
    eng._handle_event(InputEvent("swipe_left", 600, 300, 600, 300), 1.1)
    assert eng.page_idx == world_idx and eng._current_scene_id == "dash:world"
    slide = eng._page_slide
    assert slide is not None and slide.direction == 1 and slide.start is None
    # The first animation frame is the untouched old page (p=0), so the
    # hardware page switch is seamless.
    first = _render_engine(eng, 1.0 + 1 / 60.0)
    assert slide.start is not None and first == old
    # Mid-slide composites the outgoing page and the incoming page.
    mid = _render_engine(eng, slide.start + 0.10)
    assert eng._page_slide is slide and mid != old
    # After the slide duration the animation ends on the full new page, which
    # matches a normal render of that page.
    end_t = slide.start + PAGE_SLIDE_S + 0.02
    end = _render_engine(eng, end_t)
    assert eng._page_slide is None
    # Final frame shows World's weather tile (accent fill) instead of Start's
    # CPU tile, and differs from the frozen outgoing page.
    import numpy as np
    arr = np.frombuffer(end, dtype=np.uint8).reshape(600, 1024, 4)
    weather_tile = next(t for t in eng.dash_views[world_idx].tiles if t.type_name == "weather")
    weather_rect = weather_tile.rect
    px = arr[weather_rect.y + 8, weather_rect.x + 8]
    ar, ag, ab = (int(round(c * 255)) for c in weather_tile.palette.accent)
    assert abs(int(px[0]) - ab) <= 4 and abs(int(px[1]) - ag) <= 4 and abs(int(px[2]) - ar) <= 4
    assert end != old
    assert start_idx != world_idx


def test_page_swipe_reverse_and_wrap_direction_and_no_hardware_wipe():
    class RecordingDisplay(VirtualDisplay):
        def __init__(self):
            super().__init__()
            self.shows = []
        def show_scene(self, scene_id, plan, transition=4):
            super().show_scene(scene_id, plan, transition)
            self.shows.append((scene_id, plan, transition))

    disp = RecordingDisplay()
    eng = make_engine(display=disp, start=True)
    _render_engine(eng, 1.0)
    # Swipe right from Start -> Desktop enters from the left (reverse).
    eng._handle_event(InputEvent("swipe_right", 400, 300, 400, 300), 1.1)
    assert eng.page_idx == 0 and eng._page_slide is not None
    assert eng._page_slide.direction == -1
    assert disp.shows[-1][0] == "dash:desktop" and disp.shows[-1][2] == 4
    assert eng._current_plan.transition == 4
    slide = eng._page_slide
    _render_engine(eng, 1.12)
    slide = eng._page_slide
    assert slide is not None
    _render_engine(eng, slide.start + PAGE_SLIDE_S + 0.02)
    assert eng._page_slide is None
    # Swipe right from the leftmost page wraps to the last page, entering left.
    eng._handle_event(InputEvent("swipe_right", 400, 300, 400, 300), 2.0)
    assert eng.page_idx == len(eng.pages) - 1 and eng._page_slide is not None
    assert eng._page_slide.direction == -1
    eng._handle_event(InputEvent("swipe_left", 600, 300, 600, 300), 2.01)
    # Back-to-back navigation during a slide snaps rather than stacking slides.
    assert eng._page_slide is None
    # And a forward wrap from the last page enters from the right.
    eng._handle_event(InputEvent("swipe_left", 600, 300, 600, 300), 2.02)
    assert eng.page_idx == 0 and eng._page_slide is None or eng._page_slide.direction == 1


def test_page_slide_cancelled_by_detail_and_not_used_for_jumps():
    eng = make_engine(start=True)
    _render_engine(eng, 1.0)
    eng._show_dashboard(eng._start_page_index(), 4)  # same page: no slide
    assert eng._page_slide is None
    eng._show_dashboard(2, 4)  # explicit jump: no slide
    assert eng._page_slide is None
    eng._show_dashboard(1, 4)
    _render_engine(eng, 2.0)
    eng._handle_event(InputEvent("swipe_left", 600, 300, 600, 300), 2.1)
    assert eng._page_slide is not None
    tile_id = next(iter(eng.dash_views[eng.page_idx].by_id))
    eng._open_detail(tile_id)
    assert eng._page_slide is None and eng.detail is not None
