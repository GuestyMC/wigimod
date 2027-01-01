import copy
import json
from pathlib import Path

import pytest

from wigimod.core.geometry import Grid, Rect, load_config

ROOT = Path(__file__).resolve().parents[1]


def test_grid_matches_physical_canvas_with_status_strip():
    g = Grid()
    # Square-ish 8x4 Metro grid (112x108 units, 8 px gutters, 36 px outer
    # margins) leaves a tall pivot-title band under the 30 px status strip.
    assert g.cell_rect(0, 0) == Rect(36, 128, 112, 104)
    assert g.cell_rect(1, 0) == Rect(156, 128, 112, 104)
    assert g.cell_rect(7, 3) == Rect(876, 464, 112, 104)
    assert g.cell_rect(0, 0, 2, 2) == Rect(36, 128, 232, 216)
    assert g.cell_rect(6, 0, 2, 2) == Rect(756, 128, 232, 216)
    assert g.cell_rect(0, 2, 4, 2) == Rect(36, 352, 472, 216)
    assert g.content_rect == Rect(36, 128, 952, 440)
    # real bottom margin below the grid
    assert 600 - g.content_rect.bottom >= 24
    with pytest.raises(ValueError):
        g.cell_rect(7, 0, 2, 1)


def test_main_config_layout():
    cfg = load_config(ROOT / "config" / "dashboard.default.json")
    assert cfg.width == 1024 and cfg.height == 600 and cfg.active_inset == 4
    assert cfg.background in ("black", "#000000") and cfg.status_height == 30
    assert cfg.accent.startswith("#") and len(cfg.accent) == 7
    assert cfg.tile_color_mode in ("accent", "colorful")
    assert cfg.hour12 is False
    assert cfg.fps == 60 and cfg.show_fps is True and cfg.live_flip is True
    assert 1.0 <= cfg.sensor_hz <= 2.0
    assert len(cfg.pages) == 4
    assert [p.kind for p in cfg.pages] == ["mirror", "tiles", "tiles", "browser"]
    assert cfg.pages[0].id == "desktop" and cfg.pages[1].id == "start" and cfg.pages[2].id == "world"
    assert cfg.pages[3].id == "browser" and cfg.pages[3].title == "browser"
    page = cfg.pages[1]
    rects = {t.type: t.rect(cfg.grid) for t in page.tiles}
    assert set(rects) == {"cpu", "gpu", "browser", "clock", "ram", "network", "media"}
    assert rects["cpu"] == Rect(36, 128, 232, 216)
    assert rects["gpu"] == Rect(276, 128, 232, 216)
    assert rects["browser"] == Rect(516, 128, 232, 216)
    assert rects["clock"] == Rect(756, 128, 232, 216)
    assert rects["ram"] == Rect(36, 352, 232, 216)
    assert rects["network"] == Rect(276, 352, 232, 216)
    assert rects["media"] == Rect(516, 352, 472, 216)
    world = {t.id: t for t in cfg.pages[2].tiles}
    assert world["weather"].rect(cfg.grid) == Rect(36, 128, 472, 216)
    assert world["news-bbc"].rect(cfg.grid) == Rect(516, 128, 232, 216)
    assert world["news-hn"].rect(cfg.grid) == Rect(756, 128, 232, 216)
    assert world["weather-wide"].rect(cfg.grid) == Rect(36, 352, 472, 216)
    assert world["clock-world"].rect(cfg.grid) == Rect(516, 352, 472, 216)
    assert cfg.content["locations"][0]["id"] == "home"
    assert [s["id"] for s in cfg.content["sources"]] == ["bbc", "hn", "verge"]
    assert cfg.live_flip is True


def test_two_page_example_rearranges_without_code():
    cfg = load_config(ROOT / "config" / "dashboard-2page.example.json")
    assert len(cfg.pages) == 2 and all(p.kind == "tiles" for p in cfg.pages)
    second = {t.type: t.rect(cfg.grid) for t in cfg.pages[1].tiles}
    assert second["ram"] == Rect(36, 128, 232, 216)
    assert second["network"] == Rect(276, 128, 472, 216)
    assert second["clock"] == Rect(756, 128, 232, 216)
    assert second["cpu"] == Rect(36, 352, 232, 216)
    assert second["gpu"] == Rect(276, 352, 232, 216)
    assert second["media"] == Rect(516, 352, 472, 216)


def test_white_theme_is_valid(tmp_path):
    raw = json.loads((ROOT / "config" / "dashboard.default.json").read_text())
    raw["theme"]["background"] = "white"
    p = tmp_path / "white.json"
    p.write_text(json.dumps(raw))
    assert load_config(p).background == "white"
    raw["theme"]["background"] = "blue"
    p.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="black.*white"):
        load_config(p)
    raw["theme"] = {"background": "black", "accent": "blue"}
    p.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="accent"):
        load_config(p)
    raw["theme"] = {"background": "black", "accent": "#0050EF", "tiles": "rainbow"}
    p.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="tiles"):
        load_config(p)


def test_config_rejects_overlap_and_bad_sensor_rate(tmp_path):
    raw = json.loads((ROOT / "config" / "dashboard.default.json").read_text())
    bad = copy.deepcopy(raw)
    start_idx = next(i for i, pg in enumerate(bad["pages"]) if pg["id"] == "start")
    bad["pages"][start_idx]["tiles"][1]["col"] = 1
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="overlaps"):
        load_config(p)
    bad2 = copy.deepcopy(raw)
    bad2["sensors"]["poll_hz"] = 10
    p2 = tmp_path / "bad2.json"
    p2.write_text(json.dumps(bad2))
    with pytest.raises(ValueError, match="between 1.0 and 2.0"):
        load_config(p2)


def test_device_push_cap_is_bounded_to_30hz(tmp_path):
    cfg = load_config(ROOT / "config" / "dashboard.default.json")
    assert cfg.device_push_hz == 30
    raw = json.loads((ROOT / "config" / "dashboard.default.json").read_text())
    raw["display"]["device_push_hz"] = 60
    p = tmp_path / "fast.json"
    p.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="between 1 and 30"):
        load_config(p)
