"""Clock/date tile: classic Metro flip clock with a continuous seconds sweep."""
from __future__ import annotations

from datetime import datetime

import cairo

from ...core.animation import TimedFlip, ease_in_out_cubic, ease_out_cubic
from ...core.geometry import Rect
from ...platforms.display import Region
from .. import text as T
from .base import TILE_PAD, Tile, fill_rect, tile_header, tile_progress

DAY_NAMES = ("MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY")
MONTH_NAMES = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


class ClockTile(Tile):
    type_name = "clock"
    title = "CLOCK"
    flip_offset = 11.2
    flip_period = 14.5

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._time_flip = TimedFlip("", duration=0.44, direction=1)
        self._date_flip = TimedFlip("", duration=0.44, direction=1)
        self._last_header = ""
        self._last_date_key = ""
        self._time_size = 68.0

    @property
    def sec_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + TILE_PAD, r.bottom - TILE_PAD - 4, r.w - 2 * TILE_PAD, 4)

    def live_regions(self) -> list[Region]:
        return [Region(f"{self.spec.id}.sec", self.sec_rect, dynamic=True)]

    def _hour12(self) -> bool:
        if "hour12" in self.options:
            return bool(self.options.get("hour12"))
        return bool(getattr(self.config, "hour12", False))

    def _format_time(self, dt: datetime) -> str:
        if self._hour12():
            h = dt.hour % 12 or 12
            return f"{h}:{dt.minute:02d}"
        return f"{dt:%H:%M}"

    def _draw_time(self, ctx: cairo.Context, y: float, time_str: str, x: float, size: float, alpha: float = 1.0) -> None:
        T.draw_text(ctx, x, y, time_str, "bold", size, self.ink, alpha, tracking=-1.8)

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        dt = datetime.now()
        day = DAY_NAMES[dt.weekday()]
        header_key = day
        if header_key != self._last_header:
            self._last_header = header_key
            dirty.add(self.spec.id)
        tile_header(ctx, self, day, "12H" if self._hour12() else "24H")

        # Time with classic live-tile slide/flip on minute change.
        time_str = self._format_time(dt)
        date_key = f"{dt.day}-{dt.month}-{dt.year}"
        self._time_flip.set(time_str, now, animate=bool(self._time_flip.current))
        self._date_flip.set(date_key, now, animate=bool(self._date_flip.current))
        if not self._time_flip.current:
            self._time_flip.current = time_str
            self._time_flip.previous = time_str
            self._date_flip.current = date_key
            self._date_flip.previous = date_key
            self._last_date_key = date_key

        max_w = r.w - 2 * TILE_PAD
        self._time_size = T.fit_size(ctx, "23:59", "bold", 70, max_w, 42, tracking=-1.8)

        clip = Rect(r.x + TILE_PAD, r.y + 42, max_w, 88)
        ctx.save()
        ctx.rectangle(clip.x, clip.y, clip.w, clip.h)
        ctx.clip()
        p = self._time_flip.progress(now)
        baseline = r.y + 112.0
        if p < 1.0 and self._time_flip.previous != self._time_flip.current:
            dirty.add(self.spec.id)
            e = ease_in_out_cubic(p)
            shift = 82.0
            self._draw_time(ctx, baseline - e * shift, self._time_flip.previous, r.x + TILE_PAD, self._time_size, alpha=1.0 - 0.25 * e)
            self._draw_time(ctx, baseline + (1.0 - e) * shift, self._time_flip.current, r.x + TILE_PAD, self._time_size, alpha=0.75 + 0.25 * e)
        else:
            self._draw_time(ctx, baseline, self._time_flip.current, r.x + TILE_PAD, self._time_size)
        ctx.restore()

        # Calendar date, with a small flip if the day rolls over while running.
        clip_d = Rect(r.x + TILE_PAD, r.y + 146, max_w, 78)
        ctx.save()
        ctx.rectangle(clip_d.x, clip_d.y, clip_d.w, clip_d.h)
        ctx.clip()
        date_baseline = r.y + 204.0
        pd = self._date_flip.progress(now)
        if pd < 1.0 and self._date_flip.previous != self._date_flip.current:
            dirty.add(self.spec.id)
            e = ease_out_cubic(pd)
            self._draw_date(ctx, dt, date_baseline - e * 78.0, 1.0 - 0.25 * e)
            self._draw_date(ctx, dt, date_baseline + (1.0 - e) * 78.0, 0.75 + 0.25 * e)
        else:
            self._draw_date(ctx, dt, date_baseline)
        ctx.restore()

    def _draw_date(self, ctx: cairo.Context, dt: datetime, baseline: float, alpha: float = 1.0) -> None:
        r = self.rect
        # Fixed 96 px day column keeps month/year locked to one rail on every date.
        day_size = T.fit_size(ctx, str(dt.day), "bold", 72, 88, 40, tracking=-2.0)
        T.draw_text(ctx, r.x + TILE_PAD, baseline, str(dt.day), "bold", day_size, self.ink, alpha, tracking=-2.0)
        cx = r.x + TILE_PAD + 96
        T.draw_text(ctx, cx, baseline - 30, MONTH_NAMES[dt.month - 1], "bold", 21, self.ink, alpha * 0.98, tracking=0.6)
        T.draw_text(ctx, cx, baseline, str(dt.year), "semibold", 16.5, self.ink, alpha * 0.82, tracking=1.0)

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        sr = self.sec_rect
        fill_rect(ctx, sr.x, sr.y, sr.w, sr.h, self.palette.accent)
        dt = datetime.now()
        sec = dt.second + dt.microsecond / 1_000_000.0
        tile_progress(ctx, sr.x, sr.y, sr.w, sr.h, sec / 60.0, self.ink)
