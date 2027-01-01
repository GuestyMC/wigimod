"""Dashboard tile page: Metro pivot headers, live tiles with press tilt, status strip."""
from __future__ import annotations

import cairo

from ..core.animation import clamp, damp
from ..core.geometry import DashboardConfig, PageSpec
from ..core.state import DashboardState
from ..platforms.display import Region
from . import text as T
from .faces import draw_tile_with_flip
from .statusbar import draw_status_bar, status_action
from .theme import draw_page_background, ink_on_background, theme_font_weight
from .tiles import create_tile
from .tiles.base import Tile, fill_rect


class DashboardView:
    def __init__(self, page: PageSpec, config: DashboardConfig, state: DashboardState) -> None:
        self.page = page
        self.config = config
        self.state = state
        self.tiles: list[Tile] = [create_tile(spec, config.grid, config) for spec in page.tiles]
        self.by_id: dict[str, Tile] = {t.spec.id: t for t in self.tiles}
        # Stagger flip phases per tile index so duplicates never flip together.
        for i, tile in enumerate(self.tiles):
            tile.flip_offset = (tile.flip_offset + i * 2.17) % tile.flip_period
        self._regions: tuple[Region, ...] = tuple(reg for t in self.tiles for reg in t.regions())
        # Metro press tilt (animated toward the finger).
        self._press_tile: str | None = None
        self._press_xy: tuple[float, float] = (0.0, 0.0)
        self._press_amt = 0.0
        self._last_now: float | None = None
        self._pivot_rects: list[tuple[int, tuple[float, float, float, float]]] = []

    @property
    def regions(self) -> tuple[Region, ...]:
        return self._regions

    # -- press tilt --------------------------------------------------------
    def set_press(self, tile_id: str | None, x: float = 0.0, y: float = 0.0) -> None:
        if tile_id is None:
            self.clear_press()
            return
        self._press_tile = tile_id
        self._press_xy = (float(x), float(y))

    def clear_press(self) -> None:
        self._press_tile = None

    # -- pivot header ------------------------------------------------------
    def _draw_pivot(self, ctx: cairo.Context, page_idx: int, page_count: int) -> None:
        cfg = self.config
        ink = ink_on_background(cfg.background)
        top = cfg.status_height
        band = max(48.0, cfg.grid.margin_y - cfg.status_height)
        size = float(cfg.header_size) if getattr(cfg, "header_size", None) else max(44.0, min(86.0, band * 0.82))
        weight = theme_font_weight(cfg)
        baseline = top + size * 0.94
        x = float(cfg.grid.margin_x)
        gap = max(46.0, size * 0.78)
        y_clip_top = max(0.0, baseline - size * 0.98)
        y_clip_h = min(cfg.grid.margin_y - top + 2.0, baseline + size * 0.28 - y_clip_top)
        ctx.save()
        ctx.rectangle(0, y_clip_top, cfg.width, y_clip_h)
        ctx.clip()
        rects: list[tuple[int, tuple[float, float, float, float]]] = []
        n = page_count
        for i in range(n + 5):
            idx = (page_idx + i) % n
            title = (self._page_titles[idx] if idx < len(self._page_titles) else "") or cfg.pages[idx].title or cfg.pages[idx].id
            title = str(title).strip().lower()
            active = i == 0
            tw = T.draw_text(ctx, x, baseline, title, weight, size, ink,
                             1.0 if active else 0.30, tracking=-1.5)
            rects.append((idx, (x, top, tw, band)))
            x += tw + gap
            if x > cfg.width + 80:
                break
        self._pivot_rects = rects
        ctx.restore()

    def _draw_status(self, ctx: cairo.Context, state: DashboardState, now: float,
                     page_idx: int, page_count: int) -> None:
        draw_status_bar(ctx, self.config, state, now, page_idx, page_count)

    # -- frame -------------------------------------------------------------
    def frame(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str], *,
              page_idx: int = 0, page_count: int = 1) -> None:
        """Uniform scene interface shared with DetailView/MirrorView."""
        self.state = state
        dt = 1.0 / 60.0 if self._last_now is None else max(0.0, min(0.1, now - self._last_now))
        self._last_now = now
        target = 1.0 if self._press_tile else 0.0
        self._press_amt = damp(self._press_amt, target, dt, 0.045)
        if target == 0.0 and self._press_amt < 0.015:
            self._press_amt = 0.0
        self._page_titles = [str(p.title or p.id).strip().lower() for p in self.config.pages]
        draw_page_background(ctx, self.config, self.config.width, self.config.height)
        self._draw_pivot(ctx, page_idx, page_count)
        live_flip = bool(getattr(self.config, "live_flip", True))
        for tile in self.tiles:
            amt = self._press_amt if tile.spec.id == self._press_tile else 0.0
            if amt > 0.001:
                self._draw_tilted_tile(ctx, tile, state, now, edit_mode=not live_flip, amt=amt)
            else:
                draw_tile_with_flip(ctx, tile, state, now, edit_mode=not live_flip)
        self._draw_status(ctx, state, now, page_idx, page_count)

    def _draw_tilted_tile(self, ctx: cairo.Context, tile: Tile, state: DashboardState, now: float,
                          *, edit_mode: bool, amt: float) -> None:
        r = tile.rect
        cx, cy = r.x + r.w / 2.0, r.y + r.h / 2.0
        px, py = self._press_xy
        dx = clamp((px - cx) / max(1.0, r.w / 2.0), -1.0, 1.0)
        dy = clamp((py - cy) / max(1.0, r.h / 2.0), -1.0, 1.0)
        ctx.save()
        ctx.translate(cx + dx * 4.5 * amt, cy + dy * 4.5 * amt)
        ctx.scale(1.0 - 0.050 * amt, 1.0 - 0.050 * amt)
        # Subtle skew gives the flat tile a physical tilt toward the finger.
        ctx.transform(cairo.Matrix(1.0, -dy * 0.045 * amt, -dx * 0.045 * amt, 1.0, 0.0, 0.0))
        ctx.rotate((dx * 0.012 - dy * 0.014) * amt)
        ctx.translate(-cx, -cy)
        draw_tile_with_flip(ctx, tile, state, now, edit_mode=edit_mode)
        ctx.set_source_rgba(0.0, 0.0, 0.0, 0.05 * amt)
        ctx.rectangle(r.x, r.y, r.w, r.h)
        ctx.fill()
        ctx.restore()

    def render(self, ctx: cairo.Context, now: float, dirty: set[str]) -> None:
        self.frame(ctx, self.state, now, dirty)

    def hit(self, x: float, y: float) -> Tile | None:
        for tile in self.tiles:
            if tile.rect.contains(x, y):
                return tile
        return None

    def status_hit(self, x: float, y: float, page_count: int) -> str | None:
        action = status_action(x, y, self.config, page_count)
        if action is not None:
            return action
        if self.config.status_height <= y < self.config.grid.margin_y:
            for idx, (rx, ry, rw, rh) in self._pivot_rects:
                if rx <= x <= rx + rw and ry <= y <= ry + rh:
                    return f"go_page:{idx}"
        return None
