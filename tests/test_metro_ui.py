from pathlib import Path
import json
import shutil

import cairo
import numpy as np
import pytest

from wigimod.core.engine import Engine, NullInput, TURNSTILE_S
from wigimod.core.geometry import Grid, Rect, TileSpec, load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.input import InputEvent, TouchSample
from wigimod.platforms.virtual import VirtualDisplay
from wigimod.ui.dashboard import DashboardView
from wigimod.ui.faces import draw_tile_face
from wigimod.ui.text import load_fonts

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"


def _ctx():
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    return surf, cairo.Context(surf)


def _arr(surf):
    surf.flush()
    return np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(600, surf.get_stride() // 4, 4)


def _engine(cfg_path=MAIN):
    cfg = load_config(cfg_path)
    st = DashboardState(cfg)
    eng = Engine(cfg, st, VirtualDisplay(), NullInput())
    eng._show_dashboard(eng._start_page_index(), 4)
    return eng, cfg, st


def _render(eng, now):
    eng._render_frame(now, set())
    eng.surface.flush()
    eng.last_snapshot = bytes(eng.surface.get_data())
    return eng.last_snapshot


def test_theme_uses_one_picked_accent_and_multicolor_is_optional(tmp_path):
    load_fonts()
    raw = json.loads(MAIN.read_text())
    raw["theme"] = {"background": "black", "accent": "#0050EF", "tiles": "accent"}
    base = tmp_path / "base.json"
    base.write_text(json.dumps(raw))
    cfg = load_config(base)
    assert cfg.accent == "#0050EF" and cfg.tile_color_mode == "accent"
    view = DashboardView(cfg.pages[1], cfg, DashboardState(cfg))
    assert {t.palette.accent_hex for t in view.tiles} == {"#0050EF"}
    # Explicit per-tile override wins over the global accent.
    raw["theme"] = {"background": "black", "accent": "#FA6800", "tiles": "accent"}
    raw["pages"][1]["tiles"][0].setdefault("options", {})["accent"] = "#008A00"
    p = tmp_path / "accent.json"
    p.write_text(json.dumps(raw))
    cfg2 = load_config(p)
    v2 = DashboardView(cfg2.pages[1], cfg2, DashboardState(cfg2))
    accents = {t.spec.id: t.palette.accent_hex for t in v2.tiles}
    assert accents["cpu"] == "#008A00"
    assert accents["gpu"] == "#FA6800" and accents["clock"] == "#FA6800"
    # Optional colorful theme gives each tile its own WP accent and white ink.
    raw["theme"] = {"background": "black", "accent": "#FA6800", "tiles": "colorful"}
    raw["pages"][1]["tiles"][0]["options"].pop("accent", None)
    p.write_text(json.dumps(raw))
    cfg3 = load_config(p)
    assert cfg3.tile_color_mode == "colorful"
    v3 = DashboardView(cfg3.pages[1], cfg3, DashboardState(cfg3))
    colors = {t.spec.id: t.palette.accent_hex for t in v3.tiles}
    assert len(set(colors.values())) == 7
    from wigimod.ui.theme import _hue_dist
    start_tiles = cfg3.pages[1].tiles
    for a in start_tiles:
        for b in start_tiles:
            if a.id >= b.id:
                continue
            from wigimod.ui.theme import _tiles_adjacent
            if _tiles_adjacent(a, b):
                assert _hue_dist(colors[a.id], colors[b.id]) >= 35.0
    for c in colors.values():
        assert c in {"#1BA1E2", "#D80073", "#A4C400", "#FA6800", "#AA00FF", "#00ABA9",
                     "#A20025", "#F0A30A", "#0050EF"}
    # white ink on the whole colorful palette
    from wigimod.ui.theme import ink_for, COLORFUL_HEX
    for hx in COLORFUL_HEX:
        assert ink_for(hx) == (1.0, 1.0, 1.0)


def test_pivot_title_band_renders_active_white_and_muted_peers():
    load_fonts()
    cfg = load_config(MAIN)
    st = DashboardState(cfg)
    view = DashboardView(cfg.pages[1], cfg, st)
    surf, ctx = _ctx()
    view.frame(ctx, st, 0.2, set(), page_idx=1, page_count=3)
    arr = _arr(surf)
    band = arr[34:130, :, :]
    # Active title is white; inactive pivot words are muted gray on black.
    bright = int((band[..., :3].min(axis=2) > 200).sum())
    muted = int(((band[..., :3].min(axis=2) > 35) & (band[..., :3].max(axis=2) < 170)).sum())
    assert bright > 500 and muted > 1000
    # Titles extend all the way to the right panel edge (bleed off the canvas).
    assert int((arr[40:130, 1010:1024, :3].max(axis=2) > 40).sum()) > 0


def test_tile_press_tilts_toward_finger_and_releases(tmp_path):
    load_fonts()
    raw = json.loads(MAIN.read_text())
    raw["pages"][1]["tiles"] = [{"id": "cpu", "type": "cpu", "col": 0, "row": 0, "cols": 2, "rows": 2}]
    p = tmp_path / "press.json"
    p.write_text(json.dumps(raw))
    cfg = load_config(p)
    st = DashboardState(cfg)
    view = DashboardView(cfg.pages[1], cfg, st)
    surf, ctx = _ctx()
    view.frame(ctx, st, 1.0, set(), page_idx=1, page_count=3)
    rest = bytes(surf.get_data())
    tile = view.tiles[0]
    view.set_press(tile.spec.id, tile.rect.x + 24, tile.rect.y + 24)
    t = 1.0
    for _ in range(15):
        t += 1 / 60.0
        view.frame(ctx, st, t, set(), page_idx=1, page_count=3)
    pressed = bytes(surf.get_data())
    assert pressed != rest
    view.clear_press()
    for _ in range(30):
        t += 1 / 60.0
        view.frame(ctx, st, t, set(), page_idx=1, page_count=3)
    released = bytes(surf.get_data())
    assert released != pressed
    # The pressed state settles back to the resting render at the same time.
    surf2, ctx2 = _ctx()
    view2 = DashboardView(cfg.pages[1], cfg, st)
    view2.frame(ctx2, st, t, set(), page_idx=1, page_count=3)
    assert released == bytes(surf2.get_data())


def test_engine_press_tilt_tracks_touch_and_clears_on_up():
    load_fonts()
    eng, cfg, st = _engine()
    view = eng.dash_views[eng.page_idx]
    tile = view.tiles[0]
    eng.input._offer(TouchSample("down", tile.rect.x + 30, tile.rect.y + 30, 1.0))
    eng._drain_input(1.0)
    assert view._press_tile == tile.spec.id
    eng.input._offer(TouchSample("down", tile.rect.x + 50, tile.rect.y + 40, 1.02))
    eng._drain_input(1.02)
    assert view._press_xy == (tile.rect.x + 50, tile.rect.y + 40)
    eng.input._offer(TouchSample("up", tile.rect.x + 50, tile.rect.y + 40, 1.08))
    eng._drain_input(1.08)
    assert view._press_tile is None


def test_turnstile_opening_tile_animates_and_settles_on_detail():
    load_fonts()
    eng, cfg, st = _engine()
    old = _render(eng, 1.0)
    tile = eng.dash_views[eng.page_idx].tiles[0]
    cx, cy = tile.rect.x + tile.rect.w / 2, tile.rect.y + tile.rect.h / 2
    eng._handle_event(InputEvent("tap", cx, cy, 1.1), 1.1)
    assert eng.detail is not None and eng._current_plan.slot == 1
    assert eng._turnstile is not None
    first = _render(eng, 1.11)
    assert first != old
    ts = eng._turnstile
    mid = _render(eng, (ts.start or 1.11) + 0.12)
    assert eng._turnstile is ts and mid != first
    _render(eng, (ts.start or 1.11) + TURNSTILE_S + 0.02)
    assert eng._turnstile is None and eng.detail is not None
    # Opening cancels any page-slide motion cleanly.
    assert eng._page_slide is None


def test_static_tiles_render_byte_identical_frames_for_row_band_diffing():
    load_fonts()
    cfg = load_config(MAIN)
    st = DashboardState(cfg)
    # A page with one CPU tile and no clock/second sweep is static at rest.
    raw = json.loads(MAIN.read_text())
    raw["pages"][1]["tiles"] = [{"id": "cpu", "type": "cpu", "col": 0, "row": 0, "cols": 2, "rows": 2}]
    p = Path("/tmp/opencode/metro_static_cfg.json")
    p.write_text(json.dumps(raw))
    try:
        c2 = load_config(p)
    finally:
        p.unlink()
    st2 = DashboardState(c2)
    view = DashboardView(c2.pages[1], c2, st2)
    surf, ctx = _ctx()
    # Pick times inside the primary hold so no flip is in progress.
    view.frame(ctx, st2, 0.2, set(), page_idx=1, page_count=2)
    a = bytes(surf.get_data())
    view.frame(ctx, st2, 0.3, set(), page_idx=1, page_count=2)
    b = bytes(surf.get_data())
    assert a == b


def test_grid_is_squareish_strict_metro_grid():
    g = Grid()
    assert (g.cols, g.rows, g.unit_w, g.unit_h, g.gutter, g.margin_x, g.margin_y) == (8, 4, 112, 104, 8, 36, 128)
    # Identical gaps between all adjacent cells.
    r0 = g.cell_rect(0, 0, 2, 2)
    r1 = g.cell_rect(2, 0, 2, 2)
    assert r1.x - r0.right == g.gutter
    r2 = g.cell_rect(0, 2, 2, 2)
    assert r2.y - r0.bottom == g.gutter


def test_draw_fit_ellipsizes_instead_of_overflowing_max_width():
    from wigimod.ui import metro_tiles as M
    load_fonts()
    surf, ctx = _ctx()
    long_title = "Gothamchess is just unstoppable // #gothamchess #wittyalien #chess"
    width = M._draw_fit(ctx, 10, 40, long_title, (1.0, 1.0, 1.0), max_w=120.0)
    assert 0 < width <= 121.0
    # Rendering a wide media tile with a very long title keeps all ink inside the tile.
    raw = json.loads(MAIN.read_text())
    raw["pages"][1]["tiles"] = [{"id": "media", "type": "media", "col": 0, "row": 0, "cols": 4, "rows": 2}]
    p = Path("/tmp/opencode/media_long_title.json")
    p.write_text(json.dumps(raw))
    try:
        cfg2 = load_config(p)
    finally:
        p.unlink()
    st2 = DashboardState(cfg2)
    from wigimod.platforms.media import MediaState
    st2.apply_media_update(1, MediaState(available=True, player="Test",
        title=long_title, artist="Millison Hotard", playback_status="Playing",
        position_s=0, length_s=26, can_control=True), None, 1.0)
    view = DashboardView(cfg2.pages[1], cfg2, st2)
    surf2, ctx2 = _ctx()
    # Alt face wide uses _draw_fit for the title/artist row.
    view.frame(ctx2, st2, 2.0, set(), page_idx=1, page_count=2)
    surf2.flush()
    arr = np.frombuffer(surf2.get_data(), dtype=np.uint8).reshape(600, surf2.get_stride() // 4, 4)
    tile = view.tiles[0]
    # Nothing bright bleeds into the black gutter to the right of the tile.
    gutter = arr[tile.rect.y:tile.rect.bottom, tile.rect.right + 2:min(1024, tile.rect.right + 8), :3]
    assert int(gutter.max()) < 20
