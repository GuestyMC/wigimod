"""Small flat vector glyphs (no icon font, no bitmaps, platform independent)."""
from __future__ import annotations

import cairo


def _setup(ctx: cairo.Context, color, alpha: float, width: float, cap=cairo.LINE_CAP_BUTT) -> None:
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    ctx.set_line_width(width)
    ctx.set_line_cap(cap)
    ctx.set_line_join(cairo.LINE_JOIN_MITER)


def arrow_down(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 2.6) -> None:
    """Chunky Metro download arrow: stem + solid triangular head."""
    s = size
    _setup(ctx, color, alpha, width)
    ctx.move_to(cx, cy - s * 0.55)
    ctx.line_to(cx, cy + s * 0.12)
    ctx.stroke()
    ctx.move_to(cx - s * 0.42, cy - s * 0.12)
    ctx.line_to(cx, cy + s * 0.46)
    ctx.line_to(cx + s * 0.42, cy - s * 0.12)
    ctx.close_path()
    ctx.fill()


def arrow_up(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 2.6) -> None:
    s = size
    _setup(ctx, color, alpha, width)
    ctx.move_to(cx, cy + s * 0.55)
    ctx.line_to(cx, cy - s * 0.12)
    ctx.stroke()
    ctx.move_to(cx - s * 0.42, cy + s * 0.12)
    ctx.line_to(cx, cy - s * 0.46)
    ctx.line_to(cx + s * 0.42, cy + s * 0.12)
    ctx.close_path()
    ctx.fill()


def back_arrow(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 3.6) -> None:
    """Left arrow with a straight stem, Metro-style."""
    s = size
    _setup(ctx, color, alpha, width)
    ctx.move_to(cx + s * 0.55, cy)
    ctx.line_to(cx - s * 0.45, cy)
    ctx.stroke()
    ctx.move_to(cx - s * 0.05, cy - s * 0.42)
    ctx.line_to(cx - s * 0.48, cy)
    ctx.line_to(cx - s * 0.05, cy + s * 0.42)
    ctx.stroke()


def chevron_right(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 3.2) -> None:
    s = size
    _setup(ctx, color, alpha, width)
    ctx.move_to(cx - s * 0.22, cy - s * 0.48)
    ctx.line_to(cx + s * 0.28, cy)
    ctx.line_to(cx - s * 0.22, cy + s * 0.48)
    ctx.stroke()


def play(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0) -> None:
    s = size
    _setup(ctx, color, alpha, 1.0)
    ctx.move_to(cx - s * 0.32, cy - s * 0.5)
    ctx.line_to(cx + s * 0.52, cy)
    ctx.line_to(cx - s * 0.32, cy + s * 0.5)
    ctx.close_path()
    ctx.fill()


def pause(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0) -> None:
    s = size
    _setup(ctx, color, alpha, 1.0)
    w = s * 0.26
    gap = s * 0.16
    ctx.rectangle(cx - gap - w, cy - s * 0.5, w, s)
    ctx.rectangle(cx + gap, cy - s * 0.5, w, s)
    ctx.fill()


def skip_next(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0) -> None:
    s = size
    _setup(ctx, color, alpha, 1.0)
    ctx.move_to(cx - s * 0.55, cy - s * 0.46)
    ctx.line_to(cx + s * 0.08, cy)
    ctx.line_to(cx - s * 0.55, cy + s * 0.46)
    ctx.close_path()
    ctx.fill()
    ctx.rectangle(cx + s * 0.22, cy - s * 0.48, s * 0.2, s * 0.96)
    ctx.fill()


def skip_prev(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0) -> None:
    s = size
    _setup(ctx, color, alpha, 1.0)
    ctx.move_to(cx + s * 0.55, cy - s * 0.46)
    ctx.line_to(cx - s * 0.08, cy)
    ctx.line_to(cx + s * 0.55, cy + s * 0.46)
    ctx.close_path()
    ctx.fill()
    ctx.rectangle(cx - s * 0.42, cy - s * 0.48, s * 0.2, s * 0.96)
    ctx.fill()


def music_note(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0) -> None:
    s = size
    _setup(ctx, color, alpha, 1.0)
    # two joined quavers, built from flat blocks and circles
    ctx.rectangle(cx - s * 0.2, cy - s * 0.5, s * 0.14, s * 0.75)
    ctx.rectangle(cx + s * 0.3, cy - s * 0.58, s * 0.14, s * 0.75)
    ctx.fill()
    ctx.move_to(cx - s * 0.2, cy - s * 0.5)
    ctx.line_to(cx + s * 0.44, cy - s * 0.62)
    ctx.line_to(cx + s * 0.44, cy - s * 0.42)
    ctx.line_to(cx - s * 0.2, cy - s * 0.3)
    ctx.close_path()
    ctx.fill()
    ctx.arc(cx - s * 0.25, cy + s * 0.3, s * 0.21, 0, 6.2832)
    ctx.fill()
    ctx.arc(cx + s * 0.25, cy + s * 0.22, s * 0.21, 0, 6.2832)
    ctx.fill()


def rss(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0) -> None:
    """Flat RSS glyph: one dot plus two quarter-circle waves from bottom-left."""
    s = size
    ox, oy = cx - s * 0.40, cy + s * 0.40
    ctx.save()
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    ctx.set_line_width(max(1.4, s * 0.14))
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    for rad in (s * 0.48, s * 0.86):
        ctx.new_sub_path()
        ctx.arc(ox, oy, rad, -1.5708, 0.0)
        ctx.stroke()
    ctx.arc(ox, oy, max(1.5, s * 0.11), 0.0, 6.2832)
    ctx.fill()
    ctx.restore()


def globe(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 1.8) -> None:
    """Flat Metro globe glyph: circle + meridian ellipse + equator."""
    s = size
    r = s * 0.38
    ctx.save()
    _setup(ctx, color, alpha, max(1.4, width))
    ctx.new_path()
    ctx.arc(cx, cy, r, 0.0, 6.2832)
    ctx.stroke()
    ctx.save()
    ctx.translate(cx, cy)
    ctx.scale(r * 0.46, r)
    ctx.new_path()
    ctx.arc(0.0, 0.0, 1.0, 0.0, 6.2832)
    ctx.restore()
    ctx.stroke()
    ctx.move_to(cx - r, cy)
    ctx.line_to(cx + r, cy)
    ctx.stroke()
    ctx.restore()


def refresh(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 2.0) -> None:
    """Circular refresh arrow (Metro thin stroke)."""
    s = size
    r = s * 0.40
    ctx.save()
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    ctx.set_line_width(width)
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    ctx.new_sub_path()
    ctx.arc(cx, cy, r, -2.55, 2.55)
    ctx.stroke()
    # Arrow head at the open end (upper right).
    import math
    a = -2.55
    hx, hy = cx + math.cos(a) * r, cy + math.sin(a) * r
    ctx.move_to(hx - math.cos(a) * s * 0.15, hy - math.sin(a) * s * 0.15)
    ctx.line_to(hx + s * 0.17, hy - s * 0.03)
    ctx.line_to(hx + s * 0.01, hy + s * 0.17)
    ctx.close_path()
    ctx.fill()
    ctx.restore()

def minus(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 2.4) -> None:
    s = size
    _setup(ctx, color, alpha, width)
    ctx.move_to(cx - s * 0.45, cy)
    ctx.line_to(cx + s * 0.45, cy)
    ctx.stroke()


def plus(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, width: float = 2.4) -> None:
    s = size
    _setup(ctx, color, alpha, width)
    ctx.move_to(cx - s * 0.45, cy)
    ctx.line_to(cx + s * 0.45, cy)
    ctx.move_to(cx, cy - s * 0.45)
    ctx.line_to(cx, cy + s * 0.45)
    ctx.stroke()


def volume(ctx: cairo.Context, cx: float, cy: float, size: float, color, alpha: float = 1.0, muted: bool = False) -> None:
    s = size
    _setup(ctx, color, alpha, max(1.5, s * 0.06))
    ctx.move_to(cx - s * 0.46, cy - s * 0.16)
    ctx.line_to(cx - s * 0.20, cy - s * 0.16)
    ctx.line_to(cx + s * 0.05, cy - s * 0.42)
    ctx.line_to(cx + s * 0.05, cy + s * 0.42)
    ctx.line_to(cx - s * 0.20, cy + s * 0.16)
    ctx.line_to(cx - s * 0.46, cy + s * 0.16)
    ctx.close_path()
    ctx.fill()
    if muted:
        ctx.set_line_width(max(1.8, s * 0.09))
        ctx.move_to(cx + s * 0.20, cy - s * 0.18)
        ctx.line_to(cx + s * 0.48, cy + s * 0.18)
        ctx.move_to(cx + s * 0.48, cy - s * 0.18)
        ctx.line_to(cx + s * 0.20, cy + s * 0.18)
        ctx.stroke()
    else:
        ctx.set_line_width(max(1.5, s * 0.065))
        for radius in (0.20, 0.38):
            ctx.new_sub_path()
            ctx.arc(cx + s * 0.08, cy, s * radius, -0.85, 0.85)
            ctx.stroke()
