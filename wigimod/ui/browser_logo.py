"""Original WigiMod browser mark (IE/Edge-inspired lowercase e + swoosh).

The mark is drawn with Cairo so the tile, browser splash, app-bar favicon and
generated SVG/PNG assets all share the exact same geometry.
"""
from __future__ import annotations

import math

import cairo


def draw_browser_emblem(ctx: cairo.Context, cx: float, cy: float, size: float,
                        ink=(1.0, 1.0, 1.0), orbit=(0.52, 0.82, 1.0),
                        ink_alpha: float = 1.0, orbit_alpha: float = 0.92) -> None:
    """Draw the e-and-swoosh mark inside a `size` square centred at (cx, cy).

    The lowercase e is an open circular loop with a crossbar; a light orbit
    swoosh arcs underneath it, echoing classic Internet Explorer / Edge marks
    while remaining an original WigiMod drawing.
    """
    s = float(size) / 256.0
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(s, s)
    # IE-like orbit swoosh under the e.
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_width(14.0)
    ctx.set_source_rgba(orbit[0], orbit[1], orbit[2], orbit_alpha)
    ctx.new_path()
    ctx.arc(0.0, 6.0, 88.0, math.radians(28.0), math.radians(152.0))
    ctx.stroke()
    ctx.restore()
    # Lowercase e: open circular loop + crossbar.
    ctx.save()
    ctx.set_line_cap(cairo.LINE_CAP_ROUND)
    ctx.set_line_join(cairo.LINE_JOIN_ROUND)
    ctx.set_line_width(24.0)
    ctx.set_source_rgba(ink[0], ink[1], ink[2], ink_alpha)
    ctx.new_path()
    ctx.arc(0.0, 0.0, 58.0, math.radians(48.0), math.radians(352.0))
    ctx.stroke()
    ctx.new_path()
    ctx.move_to(-62.0, -4.0)
    ctx.line_to(62.0, -4.0)
    ctx.stroke()
    ctx.restore()
    ctx.restore()


def draw_browser_logo(ctx: cairo.Context, cx: float, cy: float, size: float,
                      *, rounded: bool = True) -> None:
    """Draw a standalone rounded-square blue browser app logo."""
    s = float(size) / 256.0
    half = size / 2.0
    ctx.save()
    ctx.translate(cx - half, cy - half)
    ctx.scale(s, s)
    if rounded:
        x, y, w, h, r = 8.0, 8.0, 240.0, 240.0, 56.0
        ctx.new_sub_path()
        ctx.arc(x + w - r, y + r, r, -math.pi / 2, 0.0)
        ctx.arc(x + w - r, y + h - r, r, 0.0, math.pi / 2)
        ctx.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        ctx.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        ctx.close_path()
        g = cairo.LinearGradient(24.0, 16.0, 236.0, 244.0)
        g.add_color_stop_rgb(0.0, 0.10, 0.56, 0.96)
        g.add_color_stop_rgb(1.0, 0.0, 0.31, 0.94)
        ctx.set_source(g)
        ctx.fill()
    else:
        ctx.set_source_rgb(0.0, 0.31, 0.94)
        ctx.rectangle(0, 0, 256, 256)
        ctx.fill()
    draw_browser_emblem(ctx, 128.0, 128.0, 196.0,
                        ink=(1.0, 1.0, 1.0), orbit=(0.55, 0.86, 1.0))
    ctx.restore()
