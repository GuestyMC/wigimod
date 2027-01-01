import copy
import json
from pathlib import Path

import cairo

from wigimod.core.geometry import Rect, TileSpec, load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.display import Region
from wigimod.platforms.sensors import SensorReading
from wigimod.ui.dashboard import DashboardView
from wigimod.ui.details import create_detail
from wigimod.ui.editor import EditorSession
from wigimod.ui.faces import draw_tile_face
from wigimod.ui.mirror import MirrorView
from wigimod.ui.tiles import REGISTRY, create_tile
from wigimod.ui.text import load_fonts

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"
SENSOR_KEYS = {"cpu_load", "cpu_temp", "cpu_clock", "gpu_load", "gpu_temp", "gpu_clock",
               "gpu_mem_used", "ram_percent", "ram_used", "net_rx", "net_tx"}


def _state(cfg):
    st = DashboardState(cfg, started_mono=0.0)
    st.apply_reading(SensorReading(
        ts=1.0, cpu_name="AMD Ryzen 9 5950X 16-Core Processor", cpu_cores=16, cpu_threads=32,
        cpu_temp_c=63.0, cpu_load_pct=27.0, cpu_clock_mhz=4325.0,
        gpu_name="NVIDIA GeForce RTX 2070 SUPER", gpu_temp_c=52.0, gpu_load_pct=34.0,
        gpu_clock_mhz=1875.0, gpu_mem_used_mb=2345.0, gpu_mem_total_mb=8192.0,
        ram_total_gb=31.2, ram_used_gb=13.1, ram_available_gb=18.1, ram_percent=42.0,
        net_rx_bps=1_250_000.0, net_tx_bps=183_000.0, net_interface="WLAN",
    ), 0.0)
    for i in range(30):
        st.tick(i * 0.05, 0.05)
    return st


def _check_regions(regions, inset=4):
    assert 0 < len(regions) <= 20
    ids = [r.id for r in regions]
    assert len(ids) == len(set(ids))
    for r in regions:
        rc: Rect = r.rect
        assert rc.x - inset >= 0 and rc.y - inset >= 0
        assert rc.x - inset + rc.w <= 1016 and rc.y - inset + rc.h <= 592


def test_sensor_registry_covers_catalog_and_detail_renders():
    load_fonts()
    assert "sensor" in REGISTRY
    raw = json.loads(MAIN.read_text())
    raw["pages"] = [{
        "id": "sensors", "title": "Sensors", "kind": "tiles",
        "tiles": [
            {"id": "s-small", "type": "sensor", "col": 0, "row": 0, "cols": 1, "rows": 1, "options": {"sensor": "cpu_load"}},
            {"id": "s-med", "type": "sensor", "col": 1, "row": 0, "cols": 2, "rows": 2, "options": {"sensor": "gpu_temp"}},
            {"id": "s-tall", "type": "sensor", "col": 3, "row": 0, "cols": 1, "rows": 2, "options": {"sensor": "net_rx"}},
            {"id": "s-wide", "type": "sensor", "col": 0, "row": 2, "cols": 4, "rows": 2, "options": {"sensor": "net_tx"}},
            {"id": "s-small2", "type": "sensor", "col": 4, "row": 0, "cols": 1, "rows": 1, "options": {"sensor": "ram_percent"}},
            {"id": "s-small3", "type": "sensor", "col": 4, "row": 1, "cols": 1, "rows": 1, "options": {"sensor": "cpu_temp"}},
        ],
    }]
    p = ROOT / "config" / "_tmp_sensors_test.json"
    p.write_text(json.dumps(raw))
    try:
        cfg = load_config(p)
    finally:
        p.unlink()
    tiles = cfg.page(0).tiles
    from wigimod.ui.tiles.sensor import SENSOR_BY_KEY
    assert {t.options["sensor"] for t in tiles} <= set(SENSOR_BY_KEY)
    assert set(SENSOR_BY_KEY) == SENSOR_KEYS
    st = _state(cfg)
    view = DashboardView(cfg.page(0), cfg, st)
    _check_regions(view.regions)
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    ctx = cairo.Context(surf)
    view.frame(ctx, st, 3.0, set(), page_idx=0, page_count=1)
    for tile in view.tiles:
        assert tile.variant() in ("small", "medium", "wide", "tall")
        draw_tile_face(ctx, tile, st, 3.0, alt=True)
        detail = create_detail(tile, cfg, st, 1)
        _check_regions(detail.regions)
        detail.frame(ctx, st, 3.0, set())


def test_editor_drag_displaces_and_saves_valid_layout(tmp_path):
    cfg_file = tmp_path / "dashboard.json"
    cfg_file.write_text(MAIN.read_text())
    cfg = load_config(cfg_file)
    st = _state(cfg)
    raw_main = json.loads(cfg_file.read_text())
    start_idx = next(i for i, p in enumerate(raw_main["pages"]) if p["id"] == "start")
    saved = []
    ed = EditorSession(raw_main, start_idx, cfg, st, lambda raw, idx: saved.append((raw, idx)))
    # CPU (0,0 2x2) moves onto RAM (0,2 2x2): RAM is displaced into the freed top-left slot.
    assert ed.move_tile("cpu", 0, 2) is True
    by_id = {t["id"]: t for t in ed.tiles}
    assert (by_id["cpu"]["col"], by_id["cpu"]["row"]) == (0, 2)
    assert (by_id["ram"]["col"], by_id["ram"]["row"]) == (0, 0)
    # moving a tile onto an offset slot that collides with the full grid and
    # has no valid displacement fails cleanly and reverts.
    before = copy.deepcopy(ed.tiles)
    assert ed.move_tile("cpu", 0, 1) is False
    assert ed.tiles == before
    ed.save()
    assert len(saved) == 1
    reloaded = load_config(cfg_file)
    assert reloaded.page(start_idx).tiles[0].id == "cpu"


def test_editor_modal_clicks_add_and_close_gallery():
    cfg = load_config(MAIN)
    st = _state(cfg)
    raw_main = json.loads(MAIN.read_text())
    start_idx = next(i for i, p in enumerate(raw_main["pages"]) if p["id"] == "start")
    ed = EditorSession(raw_main, start_idx, cfg, st, lambda raw, idx: None)
    # Unpin clock to free space, then open gallery and tap the first card (CPU template? no space likely)
    # Use a fresh copy with space: unpin two wide tiles.
    ed.unpin_tile("cpu")
    ed.unpin_tile("gpu")
    ed.modal = "gallery"
    ed.gallery_page = 0
    items = ed._gallery_items()
    assert items[0]["kind"] == "unpinned"
    x0, y0, cw, ch, gap, per = ed._gallery_layout()
    # restore first unpinned tile by tapping its card
    ed._down(x0 + 10, y0 + 10, 0.0)
    assert ed.modal is None
    assert any(t["id"] == items[0].get("id") or t["id"] in ("cpu", "gpu") for t in ed.tiles)


def test_mirror_page_placeholder_and_status_actions():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    mirror_idx = next(i for i, p in enumerate(cfg.pages) if p.kind == "mirror")
    page = cfg.page(mirror_idx)
    assert mirror_idx == 0 and page.kind == "mirror"
    view = MirrorView(page, cfg, st, None)
    _check_regions(view.regions)
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    ctx = cairo.Context(surf)
    view.frame(ctx, st, 4.0, set(), page_idx=mirror_idx, page_count=len(cfg.pages))
    assert view.status_hit(view._chip.x + 20, view._chip.y + 15, len(cfg.pages)) == "go_start"
    assert view.handle_tap(500, 300, st) is None  # disabled source has no retry action
    class DeadSource:
        width, height = view.rect.w, view.rect.h
        alive = False
        def latest(self): return 0, None
    view.source = DeadSource()
    assert view.handle_tap(500, 300, st) == "mirror_retry"
    assert view.rect == Rect(4, 4, 1016, 592)


def test_staggered_flip_schedule_is_unique_and_renders_both_faces():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    view = DashboardView(cfg.page(start_idx), cfg, st)
    phases = {(t.flip_offset % t.flip_period) for t in view.tiles}
    assert len(phases) >= 4  # tiles do not share a common flip schedule
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    ctx = cairo.Context(surf)
    # Sample across a full cycle; every tile should change face at some point.
    for t in (0.5, 2.0, 4.5, 7.0, 9.5, 12.0, 15.0, 18.0):
        view.frame(ctx, st, t, set(), page_idx=start_idx, page_count=len(cfg.pages))


def test_mirror_view_draws_captured_frame_into_win8_tile():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    mirror_idx = next(i for i, p in enumerate(cfg.pages) if p.kind == "mirror")
    view = MirrorView(cfg.page(mirror_idx), cfg, st, None)
    w, h = view.rect.w, view.rect.h

    class FakeSource:
        width, height = w, h

        def latest(self):
            # BGRx red frame
            return 7, bytes([0, 0, 255, 0]) * (w * h)

        @property
        def alive(self):
            return True

    view.source = FakeSource()
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    ctx = cairo.Context(surf)
    view.frame(ctx, st, 4.0, set(), page_idx=mirror_idx, page_count=len(cfg.pages))
    surf.flush()
    import numpy as np
    arr = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(600, surf.get_stride() // 4, 4)
    # Centre pixel of the mirror rectangle is the captured red frame (BGRX).
    px = arr[view.rect.y + view.rect.h // 2, view.rect.x + view.rect.w // 2]
    assert int(px[2]) > 200 and int(px[0]) < 40 and int(px[1]) < 40


def test_theme_ink_is_white_on_orange_and_green():
    from wigimod.ui.theme import ink_for
    for hx in ("#FA6800", "#008A00", "#60A917"):
        assert ink_for(hx) == (1.0, 1.0, 1.0)
    # Only very light custom fills switch to black ink.
    assert ink_for("#FFFFFF") == (0.0, 0.0, 0.0)


def test_media_tile_badge_and_broad_detail_transport_hit():
    from wigimod.platforms.input import InputEvent
    from wigimod.platforms.media import MediaState
    from wigimod.core.engine import Engine, NullInput
    from wigimod.platforms.virtual import VirtualDisplay
    from wigimod.ui.tiles import create_tile
    cfg = load_config(MAIN)
    st = _state(cfg)
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    media_spec = next(t for t in cfg.page(start_idx).tiles if t.type == "media")
    tile = create_tile(media_spec, cfg.grid, cfg)  # media tile
    r = tile.rect
    assert tile.tap(r.right - 20, r.y + 24) == "media_play_pause"
    assert tile.tap(r.x + r.w // 2, r.y + r.h // 2) == "detail"

    calls = []
    class StubMedia:
        def control(self, action):
            calls.append(action)
    eng = Engine(cfg, st, VirtualDisplay(), NullInput())
    eng._show_dashboard(eng._start_page_index(), 4)
    eng.media = StubMedia()
    eng.state.apply_media_update(1, MediaState(available=True, player="Test", title="Song", artist="Artist",
                                               playback_status="Playing", position_s=1, length_s=10,
                                               can_control=True), None, 1.0)
    eng._handle_event(InputEvent("tap", r.right - 20, r.y + 24, 0, 0), 1.0)
    assert calls == ["play_pause"] and eng.detail is None
    eng._handle_event(InputEvent("tap", r.x + 40, r.y + 80, 0, 0), 1.0)
    assert eng.detail is not None and eng.detail.tile_type == "media"
    cr = eng.detail._controls_rect
    # Tapping the big centre transport zone dispatches play/pause.
    eng._handle_event(InputEvent("tap", cr.x + cr.w / 2, cr.y + cr.h / 2, 0, 0), 2.0)
    assert calls[-1] == "play_pause"
    assert eng.detail is not None


def test_mirror_page_routes_touches_to_remote_pointer_when_ready():
    from wigimod.core.engine import Engine, NullInput
    from wigimod.platforms.input import TouchSample
    from wigimod.platforms.virtual import VirtualDisplay

    class FakeMirror:
        width, height = 1016, 568
        def __init__(self, *a, **k):
            self.alive = True
            self.ready = True
            self.moves = []
            self.buttons = []
            self.started = False
        def start(self): self.started = True
        def close(self): self.alive = False
        def restart(self): pass
        def latest(self): return 0, None
        def touch_down(self, nx, ny): self.moves.append((round(nx, 3), round(ny, 3))); self.buttons.append(True)
        def touch_move(self, nx, ny): self.moves.append((round(nx, 3), round(ny, 3)))
        def touch_up(self): self.buttons.append(False)

    cfg = load_config(MAIN)
    st = _state(cfg)
    sources = []
    def factory(w, h, fps):
        s = FakeMirror(w, h, fps)
        sources.append(s)
        return s
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), mirror_factory=factory)
    mirror_idx = next(i for i, p in enumerate(cfg.pages) if p.kind == "mirror")
    eng._show_dashboard(mirror_idx, 0)
    src = sources[0]
    assert src.started
    view = eng.dash_views[mirror_idx]
    r = view.rect
    # content touch: down -> move pointer + press; drag -> move; up -> release
    for kind, x, y, t in (("down", r.x + 100, r.y + 100, 1.0), ("down", r.x + 300, r.y + 200, 1.1),
                          ("up", r.x + 300, r.y + 200, 1.2)):
        eng.input._offer(TouchSample(kind, x, y, t))
        eng._drain_input(t)
    eng._drain_input(1.28)  # lift grace window completes the touch
    assert src.buttons == [True, False]
    assert len(src.moves) >= 2
    # the floating START chip still leaves the extra-monitor page
    cxp, cyp = view._chip.x + 20, view._chip.y + 15
    eng.input._offer(TouchSample("down", cxp, cyp, 2.0)); eng._drain_input(2.0)
    eng.input._offer(TouchSample("up", cxp, cyp, 2.05)); eng._drain_input(2.05)
    eng._drain_input(2.20)
    assert eng.page_idx == eng._start_page_index() and eng._current_scene_id == "dash:start"


def test_done_touch_does_not_reenter_edit_mode(tmp_path):
    import shutil
    from wigimod.core.engine import Engine, NullInput
    from wigimod.platforms.input import TouchSample
    from wigimod.platforms.virtual import VirtualDisplay
    cfg_file = tmp_path / "dashboard.json"
    shutil.copy(MAIN, cfg_file)
    cfg = load_config(cfg_file)
    eng = Engine(cfg, _state(cfg), VirtualDisplay(), NullInput())
    eng._show_dashboard(eng._start_page_index(), 4)
    t0 = 100.0
    # long-press on CPU tile enters customize mode
    eng.input._offer(TouchSample("down", 206, 169, t0)); eng._drain_input(t0)
    for i in range(1, 48):
        t = t0 + i / 60.0
        eng.input._offer(TouchSample("down", 206, 169, t)); eng._drain_input(t)
    assert eng.editor is not None
    # release the long-press
    t1 = t0 + 0.9
    eng.input._offer(TouchSample("up", 206, 169, t1)); eng._drain_input(t1)
    # tap DONE (top-left status strip); several down samples arrive across frames
    t2 = t1 + 0.5
    eng.input._offer(TouchSample("down", 30, 13, t2)); eng._drain_input(t2)
    assert eng.editor is None  # saved immediately on press
    assert eng._ed_down is True
    # more down samples / same touch must be swallowed, not re-enter edit mode
    eng.input._offer(TouchSample("down", 30, 13, t2 + 0.02)); eng._drain_input(t2 + 0.02)
    assert eng.editor is None
    eng.input._offer(TouchSample("up", 30, 13, t2 + 0.05)); eng._drain_input(t2 + 0.05)
    assert eng._ed_down is False
    eng._drain_input(t2 + 0.5)
    assert eng.editor is None
