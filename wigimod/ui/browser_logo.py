"""Legacy Microsoft Edge-style browser mark for WigiMod.

The raster silhouette (`assets/browser-mark-512.png`) is used as a Cairo mask
so the mark renders crisply in the original #0078D7 blue or tinted to the
dashboard's on-accent ink on tiles, splash screens and the browser app bar.
"""
from __future__ import annotations

from functools import lru_cache

import cairo

from ..core.paths import assets_dir


@lru_cache(maxsize=1)
def _mark_surface() -> cairo.ImageSurface:
    return cairo.ImageSurface.create_from_png(str(assets_dir() / "browser-mark-512.png"))


def draw_browser_logo(ctx: cairo.Context, cx: float, cy: float, size: float,
                      *, color=None, alpha: float = 1.0) -> None:
    """Draw the legacy Edge-style mark inside a `size` square centred at (cx, cy).

    With `color=None` the original Edge blue artwork is painted; passing an
    RGB tuple masks the same silhouette in that colour (used for white Metro
    ink on coloured tiles/splashes).
    """
    surf = _mark_surface()
    w, h = surf.get_width(), surf.get_height()
    scale = float(size) / max(w, h)
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(scale, scale)
    ctx.translate(-w / 2.0, -h / 2.0)
    if color is None:
        ctx.set_source_surface(surf, 0.0, 0.0)
        ctx.get_source().set_filter(cairo.FILTER_GOOD)
        ctx.paint_with_alpha(alpha)
    else:
        ctx.set_source_rgba(color[0], color[1], color[2], alpha)
        ctx.mask_surface(surf, 0.0, 0.0)
    ctx.restore()


def draw_browser_emblem(ctx: cairo.Context, cx: float, cy: float, size: float,
                        ink=(1.0, 1.0, 1.0), orbit=None,
                        ink_alpha: float = 1.0, orbit_alpha: float = 0.92) -> None:
    """Compatibility wrapper: draw the mark tinted to `ink`."""
    draw_browser_logo(ctx, cx, cy, size, color=ink, alpha=ink_alpha)
