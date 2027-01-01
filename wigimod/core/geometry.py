"""WigiMod grid geometry and configuration loading.

All geometry is expressed in the logical 1024x600 canvas.  The layout follows
the Windows 8 / Metro grid: a 20 px unit with 5 px sub-units, 10 px gutters
between hard-edged tiles and a generous outer silhouette margin.  On this
1024x600 panel that works out to a 5x4 grid of 188x127 tiles (386x264 for 2x2),
10 px gutters and 22 px outer margins left/right/bottom, with a 30 px status
strip and a 40 px top margin so the tile content starts on a consistent line.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import json
import re


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def inset(self, dx: int, dy: int | None = None) -> "Rect":
        dy = dx if dy is None else dy
        return Rect(self.x + dx, self.y + dy, self.w - 2 * dx, self.h - 2 * dy)

    def offset(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px < self.right and self.y <= py < self.bottom

    def clip(self, x: int, y: int, w: int, h: int) -> "Rect":
        return Rect(x, y, w, h)

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.w, self.h)


@dataclass(frozen=True)
class Grid:
    cols: int = 8
    rows: int = 4
    unit_w: int = 112
    unit_h: int = 104
    gutter: int = 8
    margin_x: int = 36
    margin_y: int = 128

    def cell_rect(self, col: int, row: int, cols: int = 1, rows: int = 1) -> Rect:
        if col < 0 or row < 0 or cols < 1 or rows < 1 or col + cols > self.cols or row + rows > self.rows:
            raise ValueError(f"tile at ({col},{row}) {cols}x{rows} does not fit a {self.cols}x{self.rows} grid")
        x = self.margin_x + col * (self.unit_w + self.gutter)
        y = self.margin_y + row * (self.unit_h + self.gutter)
        w = cols * self.unit_w + (cols - 1) * self.gutter
        h = rows * self.unit_h + (rows - 1) * self.gutter
        return Rect(x, y, w, h)

    @property
    def content_rect(self) -> Rect:
        x = self.margin_x
        y = self.margin_y
        w = self.cols * self.unit_w + (self.cols - 1) * self.gutter
        h = self.rows * self.unit_h + (self.rows - 1) * self.gutter
        return Rect(x, y, w, h)


@dataclass(frozen=True)
class TileSpec:
    """One entry of a page in dashboard.json; the module is looked up by type."""
    id: str
    type: str
    col: int
    row: int
    cols: int
    rows: int
    options: dict[str, Any]

    def rect(self, grid: Grid) -> Rect:
        return grid.cell_rect(self.col, self.row, self.cols, self.rows)


@dataclass(frozen=True)
class PageSpec:
    id: str
    title: str
    tiles: tuple[TileSpec, ...]
    kind: str = "tiles"
    options: dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self):
        if self.options is None:
            object.__setattr__(self, "options", {})


@dataclass(frozen=True)
class DashboardConfig:
    width: int
    height: int
    active_inset: int
    grid: Grid
    fps: int
    show_fps: bool
    sensor_hz: float
    network_interfaces: Any
    media_hz: float
    input: dict[str, Any]
    brightness: int
    device_push_hz: int
    transitions: dict[str, int]
    pages: tuple[PageSpec, ...]
    background: str = "black"
    status_height: int = 30
    source_path: Path | None = None
    content: dict[str, Any] = field(default_factory=dict)
    live_flip: bool = True
    accent: str = "#0050EF"
    tile_color_mode: str = "accent"
    hour12: bool = False
    theme_preset: str = ""
    theme_tile_colors: dict[str, str] = field(default_factory=dict)
    tile_opacity: float = 1.0
    header_size: int | None = None
    font_weight: str = "light"
    wallpaper: str | None = None
    glyphs: dict[str, str] = field(default_factory=dict)
    browser_home: str = "https://duckduckgo.com/"

    def page(self, index: int = 0) -> PageSpec:
        return self.pages[index % len(self.pages)]


def load_config(path: str | Path) -> DashboardConfig:
    path = Path(path).expanduser().resolve()
    raw = json.loads(path.read_text())

    canvas = raw.get("canvas", {})
    width = int(canvas.get("width", 1024))
    height = int(canvas.get("height", 600))
    inset = int(canvas.get("active_inset", 4))

    g = raw.get("grid", {})
    grid = Grid(
        cols=int(g.get("cols", 8)),
        rows=int(g.get("rows", 4)),
        unit_w=int(g.get("unit_w", 112)),
        unit_h=int(g.get("unit_h", 104)),
        gutter=int(g.get("gutter", 8)),
        margin_x=int(g.get("margin_x", 36)),
        margin_y=int(g.get("margin_y", 128)),
    )

    render = raw.get("render", {})
    sensors = raw.get("sensors", {})
    media = raw.get("media", {})
    display = raw.get("display", {})

    pages_raw = raw.get("pages") or []
    if not pages_raw:
        raise ValueError("config has no pages")
    pages: list[PageSpec] = []
    seen_ids: set[str] = set()
    for pi, p in enumerate(pages_raw):
        tiles: list[TileSpec] = []
        occupied: dict[tuple[int, int], str] = {}
        for ti, t in enumerate(p.get("tiles", [])):
            tid = str(t.get("id") or f"{t.get('type', 'tile')}-{ti}")
            if tid in seen_ids:
                raise ValueError(f"duplicate tile id {tid!r}")
            seen_ids.add(tid)
            spec = TileSpec(
                id=tid,
                type=str(t["type"]),
                col=int(t.get("col", 0)),
                row=int(t.get("row", 0)),
                cols=int(t.get("cols", 1)),
                rows=int(t.get("rows", 1)),
                options=dict(t.get("options") or {}),
            )
            rect = spec.rect(grid)
            if rect.x < 0 or rect.y < 0 or rect.right > width or rect.bottom > height:
                raise ValueError(f"tile {tid!r} falls outside the canvas")
            for rr in range(spec.row, spec.row + spec.rows):
                for cc in range(spec.col, spec.col + spec.cols):
                    if (cc, rr) in occupied:
                        raise ValueError(f"tile {tid!r} overlaps {occupied[(cc, rr)]!r} at cell ({cc},{rr})")
                    occupied[(cc, rr)] = tid
            tiles.append(spec)
        kind = str(p.get("kind", "tiles"))
        if kind not in ("tiles", "mirror", "browser"):
            raise ValueError(f"unknown page kind {kind!r}")
        page_options = dict(p.get("mirror") or {}) if kind == "mirror" else dict(p.get("browser") or {})
        pages.append(PageSpec(id=str(p.get("id", f"page-{pi + 1}")), title=str(p.get("title", "")), tiles=tuple(tiles), kind=kind, options=page_options))

    fps = int(render.get("fps", 60))
    if fps != 60:
        raise ValueError("WigiMod's scheduler is locked to 60 fps; render.fps must be 60")

    sensor_hz = float(sensors.get("poll_hz", 2.0))
    if not 1.0 <= sensor_hz <= 2.0:
        raise ValueError("sensors.poll_hz must be between 1.0 and 2.0 Hz")

    transitions = {"open": 2, "back": 3, "page": 0, "page_reverse": 1, **dict(display.get("transition") or {})}
    push_hz = int(display.get("device_push_hz", 30))
    if not 1 <= push_hz <= 30:
        raise ValueError("display.device_push_hz must be between 1 and 30")

    theme = raw.get("theme") or {}
    background = str(theme.get("background", "black")).strip().lower()
    if background not in ("black", "white") and not re.fullmatch(r"#[0-9a-f]{6}", background):
        raise ValueError("theme.background must be 'black', 'white' or a #RRGGBB colour")
    accent = str(theme.get("accent", "#0050EF")).strip().upper()
    if not accent.startswith("#"):
        accent = "#" + accent
    if not re.fullmatch(r"#[0-9A-F]{6}", accent):
        raise ValueError("theme.accent must be a #RRGGBB colour")
    tile_color_mode = str(theme.get("tiles", "accent")).lower()
    if tile_color_mode in ("multicolor", "colorful"):
        tile_color_mode = "colorful"
    elif tile_color_mode != "accent":
        raise ValueError("theme.tiles must be 'accent' or 'colorful'")
    theme_preset = str(theme.get("preset", "") or "")[:64]
    theme_tile_colors: dict[str, str] = {}
    tc_raw = theme.get("tile_colors") or {}
    if not isinstance(tc_raw, dict):
        raise ValueError("theme.tile_colors must be an object")
    if len(tc_raw) > 64:
        raise ValueError("theme.tile_colors has too many entries")
    for k, v in tc_raw.items():
        key = str(k).strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", key):
            raise ValueError(f"invalid theme.tile_colors key {k!r}")
        hx = str(v).strip().upper()
        if not hx.startswith("#"):
            hx = "#" + hx
        if not re.fullmatch(r"#[0-9A-F]{6}", hx):
            raise ValueError(f"theme.tile_colors[{key!r}] must be a #RRGGBB colour")
        theme_tile_colors[key] = hx
    try:
        tile_opacity = float(theme.get("tile_opacity", 1.0))
    except (TypeError, ValueError):
        raise ValueError("theme.tile_opacity must be a number") from None
    if not 0.4 <= tile_opacity <= 1.0:
        raise ValueError("theme.tile_opacity must be between 0.4 and 1.0")
    header_size = theme.get("header_size")
    if header_size is not None:
        try:
            header_size = int(header_size)
        except (TypeError, ValueError):
            raise ValueError("theme.header_size must be an integer") from None
        if not 48 <= header_size <= 120:
            raise ValueError("theme.header_size must be between 48 and 120")
    font_weight = str(theme.get("font_weight", "light")).lower()
    if font_weight not in ("light", "semilight", "regular"):
        raise ValueError("theme.font_weight must be light, semilight or regular")
    base_dir = path.parent

    def _resolve_asset(value, what: str) -> str:
        sval = str(value or "").strip()
        if not sval:
            raise ValueError(f"{what} must be a path")
        pp = Path(sval).expanduser()
        if not pp.is_absolute():
            pp = base_dir / pp
        return str(pp)

    wallpaper = None
    if theme.get("wallpaper"):
        wallpaper = _resolve_asset(theme.get("wallpaper"), "theme.wallpaper")
    glyphs: dict[str, str] = {}
    glyphs_raw = theme.get("glyphs") or {}
    if not isinstance(glyphs_raw, dict):
        raise ValueError("theme.glyphs must be an object")
    if len(glyphs_raw) > 32:
        raise ValueError("theme.glyphs has too many entries")
    for k, v in glyphs_raw.items():
        gk = str(k).strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", gk):
            raise ValueError(f"invalid theme.glyphs key {k!r}")
        glyphs[gk] = _resolve_asset(v, f"theme.glyphs[{gk!r}]")
    # preserve wallpaper/glyph visibility in dark theme when no explicit color
    # Global 12-hour clock option: canonical key is clock.hour12, while older
    # or shorthand layouts may put it in time.hour12 / render.hour12 / hour12.
    clock_raw = raw.get("clock") if isinstance(raw.get("clock"), dict) else {}
    time_raw = raw.get("time") if isinstance(raw.get("time"), dict) else {}
    if "hour12" in clock_raw:
        hour12 = bool(clock_raw.get("hour12"))
    elif "hour12" in time_raw:
        hour12 = bool(time_raw.get("hour12"))
    elif "hour12" in render:
        hour12 = bool(render.get("hour12"))
    else:
        hour12 = bool(raw.get("hour12", False))
    status = raw.get("status") or {}
    browser_cfg = raw.get("browser") if isinstance(raw.get("browser"), dict) else {}
    browser_home = str(browser_cfg.get("home", browser_cfg.get("homepage", "https://duckduckgo.com/")) or "").strip()
    if len(browser_home) > 2048:
        raise ValueError("browser.home is too long")
    from ..platforms.content import normalize_content_config
    content = normalize_content_config(raw.get("content"))

    return DashboardConfig(
        width=width,
        height=height,
        active_inset=inset,
        grid=grid,
        fps=fps,
        show_fps=bool(render.get("show_fps", True)),
        sensor_hz=sensor_hz,
        network_interfaces=sensors.get("network_interfaces", "auto"),
        media_hz=float(media.get("poll_hz", 1.0)),
        input=dict(raw.get("input") or {}),
        brightness=int(display.get("brightness", 80)),
        device_push_hz=push_hz,
        transitions={k: int(v) for k, v in transitions.items()},
        pages=tuple(pages),
        background=background,
        status_height=int(status.get("height", 30)),
        source_path=path,
        content=content,
        live_flip=bool(render.get("live_flip", True)),
        accent=accent,
        tile_color_mode=tile_color_mode,
        hour12=hour12,
        theme_preset=theme_preset,
        theme_tile_colors=theme_tile_colors,
        tile_opacity=tile_opacity,
        header_size=header_size,
        font_weight=font_weight,
        wallpaper=wallpaper,
        glyphs=glyphs,
        browser_home=browser_home,
    )
