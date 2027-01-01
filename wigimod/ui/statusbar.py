"""Minimal Windows Phone status strip: edit/start action, page dots, clock + FPS."""
from __future__ import annotations

from datetime import datetime

import cairo

from ..core.geometry import DashboardConfig
from ..core.state import DashboardState
from . import icons
from . import text as T
from .theme import background_color, ink_on_background


def _baseline(config: DashboardConfig) -> float:
    return config.status_height * 0.5 + 4.2


def draw_status_bar(ctx: cairo.Context, config: DashboardConfig, state: DashboardState, now: float,
                    page_idx: int, page_count: int, *, mirror: bool = False,
                    back_label: str | None = None) -> None:
    w, sh = config.width, config.status_height
    margin = config.grid.margin_x
    bg = background_color(config.background)
    ink = ink_on_background(config.background)
    ctx.set_source_rgb(bg[0], bg[1], bg[2])
    ctx.rectangle(0, 0, w, sh)
    ctx.fill()
    cy = sh * 0.5
    baseline = _baseline(config)

    # Left: action (edit or back/start), lowercase.
    if mirror or back_label:
        icons.back_arrow(ctx, margin + 6, cy, 12, ink, 0.92, width=2.2)
        label = (back_label or "start").lower()
        T.draw_text(ctx, margin + 20, baseline, label, "semibold", 11.5, ink, 0.92)
    else:
        for gx in range(2):
            for gy in range(2):
                ctx.set_source_rgba(ink[0], ink[1], ink[2], 0.9)
                ctx.rectangle(margin + gx * 7, cy - 5.5 + gy * 6.5, 5, 4.5)
                ctx.fill()
        T.draw_text(ctx, margin + 19, baseline, "edit", "semibold", 11.5, ink, 0.92)

    # Centre: page dots on the 5 px grid.
    if page_count > 1:
        cx = w / 2.0
        step = 14.0
        x0 = cx - (page_count - 1) * step / 2.0
        for i in range(page_count):
            a = 0.92 if i == (page_idx % page_count) else 0.28
            ctx.set_source_rgba(ink[0], ink[1], ink[2], a)
            ctx.new_path()
            ctx.arc(x0 + i * step, cy, 2.6, 0, 6.2832)
            ctx.fill()

    # Right: time, optional live FPS readout, lowercase.
    right = w - margin
    dt = datetime.now()
    time_text = T.format_clock_time(dt, bool(getattr(config, "hour12", False)))
    tw = T.draw_text(ctx, right, baseline, time_text, "semibold", 12.5, ink, 0.95, align="right")
    if state.show_fps:
        fps = state.fps_text().lower().replace("fps", "fps")
        T.draw_text(ctx, right - tw - 14, baseline, fps, "semibold", 11.0, ink, 0.72, align="right")


def status_action(x: float, y: float, config: DashboardConfig, page_count: int, *, mirror: bool = False) -> str | None:
    if y > config.status_height:
        return None
    w = config.width
    margin = config.grid.margin_x
    if x <= margin + 84:
        return "go_start" if mirror else "edit"
    if page_count > 1 and abs(x - w / 2.0) <= max(36.0, page_count * 9.0):
        return "page_next"
    if x >= w - margin - 190:
        return "toggle_fps"
    return None
