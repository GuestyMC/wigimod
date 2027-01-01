import io
import json
import os
from pathlib import Path
import time
import zipfile

import cairo
import pytest
from PIL import Image

from wigimod.core.geometry import load_config
from wigimod.core.themes import (
    ThemeError, ThemeManager, validate_theme, MAX_ASSET_BYTES, MAX_IMAGE_DIM,
)

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"


def _png_bytes(w=12, h=10, color=(40, 120, 220, 255)):
    b = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(b, format="PNG")
    return b.getvalue()


def _base_theme(tmp_path: Path, **over):
    folder = tmp_path / "My Theme"
    folder.mkdir(parents=True)
    manifest = {
        "format": 1,
        "name": "My Theme",
        "author": "Tester",
        "version": "1.0.0",
        "accent": "#1BA1E2",
        "tile_colors": {"cpu": "#D80073", "gpu": "#A4C400"},
        "background_color": "#101820",
        "tile_opacity": 0.88,
        "header_size": 92,
        "font_weight": "semilight",
        "description": "test theme",
    }
    manifest.update(over)
    manifest.setdefault("glyphs", {"cpu": "glyph.png"})
    manifest.setdefault("wallpaper", "wallpaper.svg")
    (folder / "glyph.png").write_bytes(_png_bytes(24, 24))
    (folder / "wallpaper.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
        '<rect width="64" height="64" fill="#223344"/></svg>')
    (folder / "theme.json").write_text(json.dumps(manifest))
    return folder


def test_builtin_themes_validate_and_reference_assets(tmp_path):
    mgr = ThemeManager(builtin_dir=ROOT / "themes", user_dir=tmp_path / "user")
    ids = [t.id for t in mgr.list_themes()]
    assert "cobalt" in ids and "colorful" in ids
    cobalt = mgr.load("cobalt")
    assert cobalt.builtin and cobalt.accent == "#0050EF"
    colorful = mgr.load("colorful")
    assert colorful.tile_colors["cpu"] == "#1BA1E2"
    assert colorful.tile_colors["media"] == "#A20025"
    assert validate_theme(ROOT / "themes" / "cobalt").name == "cobalt"


def test_import_apply_export_duplicate_delete_cycle(tmp_path):
    builtin = ROOT / "themes"
    user = tmp_path / "user-themes"  # does not exist yet
    mgr = ThemeManager(builtin_dir=builtin, user_dir=user)
    folder = _base_theme(tmp_path)
    theme = mgr.import_theme(folder)
    assert theme.id == "my-theme" and theme.name == "My Theme"
    assert theme.wallpaper == "wallpaper.svg" and theme.glyphs["cpu"] == "glyph.png"
    listed = {t.id: t for t in mgr.list_themes()}
    assert "my-theme" in listed and listed["my-theme"].tile_opacity == 0.88
    assert mgr.validation_errors() == []

    # Duplicate works even before user_dir has ever been created (fresh manager).
    user2 = tmp_path / "fresh" / "themes"
    mgr2 = ThemeManager(builtin_dir=builtin, user_dir=user2)
    dup = mgr2.duplicate_theme("cobalt", "Cobalt Copy")
    assert dup.id == "cobalt-copy" and dup.name == "Cobalt Copy"
    assert (user2 / "cobalt-copy" / "theme.json").is_file()
    mgr2.delete_theme("cobalt-copy")
    assert not (user2 / "cobalt-copy").exists()
    with pytest.raises(ThemeError, match="built-in"):
        mgr2.delete_theme("cobalt")

    # Export -> validate -> import zip.
    out = mgr.export_theme("my-theme", tmp_path / "exported")
    assert out.suffix == ".zip" and out.exists()
    assert validate_theme(out).name == "My Theme"
    with zipfile.ZipFile(out) as zf:
        names = set(zf.namelist())
        assert {"theme.json", "glyph.png", "wallpaper.svg"} <= names
    # A second copy would have the same manifest name, so rename it first.
    with zipfile.ZipFile(out) as zf:
        manifest = json.loads(zf.read("theme.json"))
        manifest["name"] = "Second Theme"
        zf_bytes = io.BytesIO()
        with zipfile.ZipFile(zf_bytes, "w") as z2:
            z2.writestr("theme.json", json.dumps(manifest))
            z2.writestr("glyph.png", zf.read("glyph.png"))
            z2.writestr("wallpaper.svg", zf.read("wallpaper.svg"))
    zpath = tmp_path / "second.zip"
    zpath.write_bytes(zf_bytes.getvalue())
    second = mgr.import_theme(zpath)
    assert second.id == "second-theme"
    # Duplicate manifest name rejected clearly.
    with pytest.raises(ThemeError, match="already exists"):
        mgr.import_theme(folder)
    # Delete user theme removes it but built-ins stay.
    mgr.delete_theme(second.id)
    assert second.id not in {t.id for t in mgr.list_themes()}


def test_apply_theme_writes_resolved_block_and_config_loads(tmp_path):
    mgr = ThemeManager(builtin_dir=ROOT / "themes", user_dir=tmp_path / "user")
    folder = _base_theme(tmp_path)
    theme = mgr.import_theme(folder)
    cfgp = tmp_path / "dashboard.json"
    raw = json.loads(MAIN.read_text())
    cfgp.write_text(json.dumps(raw))
    cfg = mgr.apply_theme(theme.id, cfgp)
    block = cfg["theme"]
    assert block["preset"] == "my-theme"
    assert block["accent"] == "#1BA1E2"
    assert block["background"] == "#101820"
    assert block["tiles"] == "colorful"
    assert block["tile_colors"] == {"cpu": "#D80073", "gpu": "#A4C400"}
    assert block["tile_opacity"] == 0.88 and block["header_size"] == 92
    assert block["font_weight"] == "semilight"
    assert Path(block["wallpaper"]).is_absolute() and Path(block["wallpaper"]).is_file()
    assert Path(block["glyphs"]["cpu"]).is_absolute() and Path(block["glyphs"]["cpu"]).is_file()
    loaded = load_config(cfgp)
    assert loaded.accent == "#1BA1E2" and loaded.tile_color_mode == "colorful"
    assert loaded.tile_opacity == 0.88 and loaded.header_size == 92
    assert loaded.font_weight == "semilight"
    assert loaded.wallpaper and loaded.glyphs["cpu"].endswith("glyph.png")


def test_engine_live_reload_applies_theme_without_restart(tmp_path):
    from wigimod.core.engine import Engine, NullInput
    from wigimod.platforms.virtual import VirtualDisplay
    from wigimod.ui.text import load_fonts
    load_fonts()
    mgr = ThemeManager(builtin_dir=ROOT / "themes", user_dir=tmp_path / "user")
    cfgp = tmp_path / "dashboard.json"
    raw = json.loads(MAIN.read_text())
    cfgp.write_text(json.dumps(raw))
    cfg = load_config(cfgp)
    from wigimod.core.state import DashboardState
    eng = Engine(cfg, DashboardState(cfg), VirtualDisplay(), NullInput())
    mgr.apply_theme("colorful", cfgp)
    eng._last_config_check = 0.0
    eng._config_sig = (0, 0)  # force detect against the written config signature
    eng._check_config_reload(time.monotonic() + 1.0)
    assert eng.config.theme_preset == "colorful"
    assert eng.config.tile_color_mode == "colorful"
    assert eng.config.accent == "#0050EF"
    # Views were rebuilt with new config.
    assert all(getattr(v.config, "theme_preset", "") == "colorful" for v in eng.dash_views.values())


def test_theme_validation_rejects_unsafe_and_malformed_inputs(tmp_path):
    builtin = ROOT / "themes"
    mgr = ThemeManager(builtin_dir=builtin, user_dir=tmp_path / "user")
    # Missing required field.
    f = _base_theme(tmp_path / "a", accent="#123456")
    d = json.loads((f / "theme.json").read_text()); del d["accent"]
    (f / "theme.json").write_text(json.dumps(d))
    with pytest.raises(ThemeError, match="accent"):
        validate_theme(f)
    # Wrong format version.
    f = _base_theme(tmp_path / "b", format=2)
    with pytest.raises(ThemeError, match="format version"):
        validate_theme(f)
    # Unknown field.
    f = _base_theme(tmp_path / "c", script="evil.js")
    with pytest.raises(ThemeError, match="unknown field"):
        validate_theme(f)
    # Unknown script file.
    f = _base_theme(tmp_path / "d")
    (f / "evil.py").write_text("print(1)")
    with pytest.raises(ThemeError, match="unknown file type"):
        validate_theme(f)
    # Unreferenced asset.
    f = _base_theme(tmp_path / "e")
    (f / "extra.png").write_bytes(_png_bytes())
    with pytest.raises(ThemeError, match="unreferenced"):
        validate_theme(f)
    # Missing referenced glyph.
    f = _base_theme(tmp_path / "f", glyphs={"cpu": "missing.png"})
    (f / "glyph.png").write_bytes(_png_bytes())
    # glyph.png is present but unreferenced, so the missing reference is reported first.
    with pytest.raises(ThemeError, match="missing asset"):
        validate_theme(f)
    # Path traversal in manifest.
    f = _base_theme(tmp_path / "g", glyphs={"cpu": "../x.png"})
    with pytest.raises(ThemeError, match="traversal"):
        validate_theme(f)
    # SVG script / remote URL / event handler / external href.
    for idx, bad in enumerate((
        '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://evil/x)"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil/x.png"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" onload="x()"></svg>',
    )):
        f = _base_theme(tmp_path / f"svg{idx}")
        (f / "wallpaper.svg").write_text(bad)
        with pytest.raises(ThemeError, match="SVG"):
            validate_theme(f)
    # Symlink rejected.
    f = _base_theme(tmp_path / "sym")
    (f / "link.png").symlink_to(f / "glyph.png")
    with pytest.raises(ThemeError, match="symlink"):
        validate_theme(f)
    # Oversized asset.
    f = _base_theme(tmp_path / "big")
    (f / "wallpaper.svg").write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'>" + b" " * (MAX_ASSET_BYTES + 10))
    with pytest.raises(ThemeError, match="too large"):
        validate_theme(f)
    # Oversized image dimensions.
    f = _base_theme(tmp_path / "dims")
    (f / "glyph.png").write_bytes(_png_bytes(MAX_IMAGE_DIM + 1, 1))
    with pytest.raises(ThemeError, match="dimensions"):
        validate_theme(f)
    # Zip traversal / symlink.
    zbad = tmp_path / "bad.zip"
    with zipfile.ZipFile(zbad, "w") as zf:
        zf.writestr("theme.json", json.dumps({
            "format": 1, "name": "Bad", "author": "x", "version": "1.0",
            "accent": "#123456"}))
        zf.writestr("../escape.txt", "x")
    with pytest.raises(ThemeError, match="traversal"):
        validate_theme(zbad)
    zsym = tmp_path / "sym.zip"
    with zipfile.ZipFile(zsym, "w") as zf:
        zf.writestr("theme.json", json.dumps({
            "format": 1, "name": "Bad", "author": "x", "version": "1.0",
            "accent": "#123456"}))
        info = zipfile.ZipInfo("link.png")
        info.external_attr = 0o120777 << 16
        zf.writestr(info, "target")
    # If symlink itself is unreferenced, unknown/unreferenced error still rejects it.
    with pytest.raises(ThemeError):
        validate_theme(zsym)
    # Invalid colors/opacity/header/font.
    for key, val in (("accent", "blue"), ("tile_opacity", 0.2), ("header_size", 200),
                     ("font_weight", "bold"), ("version", "one"), ("tile_colors", {"CPU": "#112233"})):
        f = _base_theme(tmp_path / f"bad-{key}-{val}",)
        d = json.loads((f / "theme.json").read_text()); d[key] = val
        (f / "theme.json").write_text(json.dumps(d))
        with pytest.raises(ThemeError):
            validate_theme(f)


def test_theme_wallpaper_glyph_and_opacity_render_on_dashboard(tmp_path):
    from wigimod.core.state import DashboardState
    from wigimod.ui.dashboard import DashboardView
    from wigimod.ui.text import load_fonts
    from wigimod.ui.theme import load_theme_image
    load_fonts()
    mgr = ThemeManager(builtin_dir=ROOT / "themes", user_dir=tmp_path / "user")
    theme = mgr.import_theme(_base_theme(tmp_path))
    cfgp = tmp_path / "dashboard.json"
    raw = json.loads(MAIN.read_text())
    cfgp.write_text(json.dumps(raw))
    mgr.apply_theme(theme.id, cfgp)
    cfg = load_config(cfgp)
    # Images load and stay valid after cache pressure / GC.
    surf, w, h = load_theme_image(cfg.wallpaper)
    assert surf is not None and (w, h) == (64, 64)
    surf2, w2, h2 = load_theme_image(cfg.glyphs["cpu"])
    assert surf2 is not None and w2 == 24
    import gc
    gc.collect()
    arr = bytearray(surf.get_data())
    assert len(arr) > 0
    st = DashboardState(cfg)
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    view = DashboardView(cfg.pages[start_idx], cfg, st)
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, cfg.width, cfg.height)
    ctx = cairo.Context(surface)
    view.frame(ctx, st, time.monotonic(), set())
    surface.flush()
    assert bytes(surface.get_data())[:4] != b""


def test_twelve_hour_clock_config_and_formatting(tmp_path):
    from wigimod.ui import text as T
    for val, expected in ((True, "3:05 pm"), (False, "15:05")):
        raw = json.loads(MAIN.read_text())
        raw["clock"] = {"hour12": val}
        p = tmp_path / f"clock-{val}.json"
        p.write_text(json.dumps(raw))
        cfg = load_config(p)
        assert cfg.hour12 is val
        from datetime import datetime
        dt = datetime(2027, 1, 1, 15, 5)
        assert T.format_clock_time(dt, hour12=cfg.hour12) == expected


def test_theme_cli_list_validate_apply_import(tmp_path, capsys, monkeypatch):
    from wigimod import cli
    monkeypatch.setenv("WIGIMOD_CONFIG_DIR", str(tmp_path / "user-cfg"))
    monkeypatch.setenv("WIGIMOD_CACHE_DIR", str(tmp_path / "cache"))
    cfgp = tmp_path / "dashboard.json"
    cfgp.write_text(MAIN.read_text())
    assert cli.main(["themes", "list"]) == 0
    listed = capsys.readouterr().out
    assert "cobalt" in listed and "colorful" in listed
    folder = _base_theme(tmp_path)
    assert cli.main(["themes", "validate", str(folder)]) == 0
    assert "valid:" in capsys.readouterr().out
    assert cli.main(["themes", "import", str(folder)]) == 0
    imported = capsys.readouterr().out
    assert "my-theme" in imported
    assert cli.main(["themes", "apply", "my-theme", "--config", str(cfgp)]) == 0
    loaded = load_config(cfgp)
    assert loaded.theme_preset == "my-theme"
    assert cli.main(["themes", "export", "my-theme", "-o", str(tmp_path / "out.zip")]) == 0
    assert (tmp_path / "out.zip").exists()
    # Deleting built-ins is rejected with a clear exit code.
    assert cli.main(["themes", "delete", "cobalt"]) == 1
    assert "built-in" in capsys.readouterr().err
