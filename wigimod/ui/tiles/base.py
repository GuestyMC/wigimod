"""Shared tile machinery and flat Metro drawing primitives."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Iterable, Sequence

import cairo

from ...core.geometry import DashboardConfig, Grid, Rect, TileSpec
from ...core.state import DashboardState, HistoryPoint
from ...platforms.display import Region
from .. import text as T
from ..theme import ACCENTS, PALETTES, Palette, WHITE, make_palette, resolve_tile_accent

# Windows 8 / Metro layout constants.  Tiles share one internal padding value
# so every headline, caption and rule lines up across the page; the page grid
# itself uses 10 px gutters (two 5 px sub-units) and 22 px outer margins.
TILE_PAD = 16
TILE_HEADER_BASELINE = 27.0


def rgb(ctx: cairo.Context, color: tuple[float, float, float], alpha: float = 1.0) -> None:
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)


def fill_rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, color, alpha: float = 1.0) -> None:
    rgb(ctx, color, alpha)
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def stroke_rect(ctx: cairo.Context, x: float, y: float, w: float, h: float, color, alpha: float = 1.0, width: float = 1.0) -> None:
    rgb(ctx, color, alpha)
    ctx.set_line_width(width)
    ctx.rectangle(x, y, w, h)
    ctx.stroke()


def fill_circle(ctx: cairo.Context, cx: float, cy: float, r: float, color, alpha: float = 1.0) -> None:
    rgb(ctx, color, alpha)
    ctx.new_path()
    ctx.arc(cx, cy, r, 0.0, math.tau)
    ctx.fill()


def ring_gauge(
    ctx: cairo.Context,
    cx: float,
    cy: float,
    radius: float,
    thickness: float,
    fraction: float,
    color,
    track_alpha: float = 0.24,
    alpha: float = 1.0,
) -> None:
    """Flat ring gauge: butt-capped arc, translucent solid track, no glow."""
    fraction = max(0.0, min(1.0, fraction))
    ctx.save()
    ctx.new_path()
    ctx.set_line_width(thickness)
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    rgb(ctx, color, track_alpha * alpha)
    ctx.arc(cx, cy, radius, 0.0, math.tau)
    ctx.stroke()
    if fraction > 0.0005:
        rgb(ctx, color, alpha)
        start = -math.pi / 2.0
        end = start + math.tau * fraction
        ctx.arc(cx, cy, radius, start, end)
        ctx.stroke()
    ctx.restore()


@dataclass(frozen=True)
class SparklineStyle:
    line_width: float = 2.5
    fill_alpha: float = 0.16
    baseline_alpha: float = 0.22


def draw_sparkline(
    ctx: cairo.Context,
    x: float,
    y: float,
    w: float,
    h: float,
    points: Sequence[tuple[float, float]],
    color,
    *,
    vmax: float,
    style: SparklineStyle = SparklineStyle(),
    alpha: float = 1.0,
    dot: bool = True,
) -> None:
    """Draw a clean flat sparkline.

    `points` are (x_fraction 0..1, value) in draw order; values map 0..vmax to
    the bottom..top of the box.  A solid low-alpha fill sits under the line.
    """
    vmax = max(vmax, 1e-9)
    if not points:
        return
    ctx.save()
    ctx.rectangle(x, y, w, h)
    ctx.clip()
    # faint baseline
    rgb(ctx, color, style.baseline_alpha * alpha)
    ctx.set_line_width(1.0)
    ctx.move_to(x, y + h - 0.5)
    ctx.line_to(x + w, y + h - 0.5)
    ctx.stroke()

    def xy(pt: tuple[float, float]) -> tuple[float, float]:
        px = x + max(0.0, min(1.0, pt[0])) * w
        py = y + h - 1.0 - max(0.0, min(1.0, pt[1] / vmax)) * (h - 2.0)
        return px, py

    coords = [xy(p) for p in points]
    if len(coords) >= 2 and style.fill_alpha > 0:
        rgb(ctx, color, style.fill_alpha * alpha)
        ctx.move_to(coords[0][0], y + h)
        for px, py in coords:
            ctx.line_to(px, py)
        ctx.line_to(coords[-1][0], y + h)
        ctx.close_path()
        ctx.fill()

    if len(coords) >= 2:
        rgb(ctx, color, alpha)
        ctx.set_line_width(style.line_width)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.move_to(*coords[0])
        for px, py in coords[1:]:
            ctx.line_to(px, py)
        ctx.stroke()
    if dot:
        lx, ly = coords[-1]
        fill_circle(ctx, lx, ly, max(2.0, style.line_width + 0.7), color, alpha)
    ctx.restore()


def history_points(
    history: Iterable[HistoryPoint],
    now: float,
    window_s: float,
    x0: float,
    x1: float,
) -> list[tuple[float, float]]:
    """Map (t, value) history to (x_fraction, value) over a trailing window."""
    pts = list(history)
    if not pts:
        return []
    out: list[tuple[float, float]] = []
    span = max(1e-6, window_s)
    for p in pts:
        age = now - p.t
        if age < -0.05 or age > span:
            continue
        out.append((1.0 - max(0.0, age) / span, p.value))
    return out


def trailing(value: float) -> float:
    """Sub-pixel trail for the live edge of a scrolling sparkline."""
    return value - math.floor(value)


class Tile:
    """Base class for every dashboard tile module.

    A tile owns its base region (static content) and zero or more live overlay
    regions (continuously animated content).  Rearranging the grid only changes
    `spec.col/row/cols/rows`; no tile code depends on a particular slot.
    """

    type_name = "tile"
    title = "TILE"

    def __init__(self, spec: TileSpec, grid: Grid, config: DashboardConfig) -> None:
        self.spec = spec
        self.grid = grid
        self.config = config
        self.rect = spec.rect(grid)
        self.options = dict(spec.options)
        accent = resolve_tile_accent(config, self.type_name, self.options, tile_id=self.spec.id)
        self.palette: Palette = make_palette(self.type_name, accent)
        self.ink: tuple[float, float, float] = self.palette.ink
        self._first_base = True
        # Staggered live-tile flip schedule (seconds); views add a per-index offset.
        self.flip_period = float(getattr(self, "flip_period", 13.0))
        self.flip_offset = float(getattr(self, "flip_offset", 0.0))
        self.alt_hold = float(getattr(self, "alt_hold", 4.4))
        self.flip_duration = float(getattr(self, "flip_duration", 0.42))

    def variant(self) -> str:
        if self.spec.cols == 1 and self.spec.rows == 1:
            return "small"
        if self.spec.cols == 1:
            return "tall"
        if self.spec.cols >= 3:
            return "wide"
        return "medium"

    # -- region declarations ----------------------------------------------
    def regions(self) -> list[Region]:
        # The Linux transport streams one full-page framebuffer region; tile
        # plans are only metadata for region-capable backends/tests.
        return [Region(self.spec.id, self.rect, dynamic=True)]

    def live_regions(self) -> list[Region]:
        return []

    def draw_face(self, ctx: cairo.Context, state: DashboardState, now: float, alt: bool = False) -> None:
        self.draw_base(ctx, state, now, set())
        self.draw_live(ctx, state, now, set())

    # -- rendering ---------------------------------------------------------
    def render_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        if self._first_base:
            dirty.add(self.spec.id)
        self.draw_base(ctx, state, now, dirty)
        self._first_base = False

    def draw_base(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        fill_rect(ctx, self.rect.x, self.rect.y, self.rect.w, self.rect.h, self.palette.accent)

    def render_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        self.draw_live(ctx, state, now, dirty)

    def draw_live(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str]) -> None:
        pass

    # -- interaction -------------------------------------------------------
    def tap(self, x: float, y: float) -> str | None:
        """Return 'detail' to open this tile's detail view, or None."""
        return "detail"


# ---------------------------------------------------------------------------
# Shared Metro tile chrome helpers
# ---------------------------------------------------------------------------

def tile_header(
    ctx: cairo.Context,
    tile,
    left: str,
    right: str = "",
    ink=None,
    *,
    alpha: float = 0.88,
) -> None:
    """Draw the small uppercase caption row every tile shares.

    Both captions sit on the same baseline (TILE_PAD + caption cap height) and
    align to the tile's internal left/right padding so text never wanders from
    tile to tile.
    """
    r = tile.rect
    ink = tile.ink if ink is None else ink
    x0, x1 = r.x + TILE_PAD, r.right - TILE_PAD
    total = r.w - 2 * TILE_PAD
    baseline = r.y + TILE_HEADER_BASELINE
    right_w = 0.0
    if right:
        rlabel = right.upper()
        rsize = T.fit_size(ctx, rlabel, "semibold", 11.0, total * 0.46, 7.5, tracking=1.2)
        right_w = T.text_width(ctx, rlabel, "semibold", rsize, 1.2)
        T.draw_text(ctx, x1, baseline, rlabel, "semibold", rsize, ink, alpha * 0.86, tracking=1.2, align="right")
    if left:
        label = left.upper()
        avail = max(24.0, total - (right_w + 12.0 if right_w else 0.0))
        size = T.fit_size(ctx, label, "semibold", 12.0, avail, 8.0, tracking=1.3)
        T.draw_text(ctx, x0, baseline, label, "semibold", size, ink, alpha, tracking=1.3)


def tile_rule(ctx: cairo.Context, x: float, y: float, w: float, ink, alpha: float = 0.24, thickness: float = 1.0) -> None:
    fill_rect(ctx, x, y, w, thickness, ink, alpha)


def tile_progress(ctx: cairo.Context, x: float, y: float, w: float, h: float, fraction: float, ink, alpha: float = 0.26) -> None:
    fill_rect(ctx, x, y, w, h, ink, alpha)
    f = max(0.0, min(1.0, fraction))
    if f > 0:
        fill_rect(ctx, x, y, max(1.0, w * f), h, ink, 1.0)
