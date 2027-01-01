"""Media tile: now-playing card with classic Metro slide flip and live equalizer."""
from __future__ import annotations

import math

import cairo

from ...core.animation import clamp, damp, ease_in_out_cubic
from ...core.geometry import Rect
from ...platforms.display import Region
from .. import icons
from .. import text as T
from .base import TILE_PAD, Tile, fill_rect, tile_header, tile_progress

EQ_BARS = 13
REST_HEIGHTS = (7, 13, 9, 16, 11, 20, 13, 18, 10, 15, 8, 12, 6)


def clean_artist(artist: str, ) -> str:
    if not artist:
        return ""
    for suffix in (" - Topic", " - VEVO", "VEVO"):
        if artist.endswith(suffix):
            artist = artist[: -len(suffix)].rstrip()
    return artist.strip()


def display_track(media) -> tuple[str, str]:
    if not media.available:
        return "Nothing playing", "Start a player on this PC"
    title = media.title.strip() or "Unknown title"
    artist = clean_artist(media.artist) or (media.album.strip() if media.album else "") or media.player or "Unknown artist"
    return title, artist


def layout_track(ctx: cairo.Context, title: str, artist: str, max_w: float, max_h: float) -> dict:
    for tsize, asize in ((26.0, 15.0), (24.0, 14.5), (22.0, 14.0), (20.0, 13.0), (18.0, 12.5)):
        tlines = T.wrap_text(ctx, title, "bold", tsize, max_w, max_lines=3)
        alines = T.wrap_text(ctx, artist, "semibold", asize, max_w, max_lines=2)
        tstep = tsize * 1.07
        astep = asize * 1.24
        gap = 7.0 if tlines and alines else 0.0
        total = len(tlines) * tstep + gap + len(alines) * astep
        if total <= max_h:
            return {"tsize": tsize, "asize": asize, "tlines": tlines, "alines": alines, "tstep": tstep, "astep": astep, "gap": gap, "total": total}
    return {"tsize": 18.0, "asize": 12.5, "tlines": T.wrap_text(ctx, title, "bold", 18.0, max_w, 3),
            "alines": T.wrap_text(ctx, artist, "semibold", 12.5, max_w, 2), "tstep": 18.0 * 1.07,
            "astep": 12.5 * 1.24, "gap": 5.0, "total": max_h}


class MediaTile(Tile):
    type_name = "media"
    title = "NOW PLAYING"
    flip_offset = 8.0
    flip_period = 11.5

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._current = ("", "")
        self._previous = ("", "")
        self._flip_start = -1e9
        self._flip_duration = 0.44
        self._last_header = None
        self._eq = [float(h) for h in REST_HEIGHTS]

    @property
    def live_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + 8, r.y + 166, r.w - 16, r.h - 166 - 8)

    def live_regions(self) -> list[Region]:
        return [Region(f"{self.spec.id}.live", self.live_rect, dynamic=True)]

    def tap(self, x: float, y: float) -> str | None:
        r = self.rect
        if x >= r.right - 92 and y <= r.y + 74:
            return "media_play_pause"
        return "detail"

    def _block_rect(self) -> Rect:
        r = self.rect
        return Rect(r.x + TILE_PAD, r.y + 40, r.w - 2 * TILE_PAD, 126)

    def _draw_track(self, ctx: cairo.Context, title: str, artist: str, top: float, alpha: float = 1.0) -> None:
        blk = self._block_rect()
        lay = layout_track(ctx, title, artist, blk.w, blk.h - 4)
        y = top
        for line in lay["tlines"]:
            T.draw_text(ctx, blk.x, y + lay["tsize"] * 0.86, line, "bold", lay["tsize"], self.ink, alpha, tracking=-0.2)
            y += lay["tstep"]
        y += lay["gap"]
        for line in lay["alines"]:
            T.draw_text(ctx, blk.x, y + lay["asize"] * 0.86, line, "semibold", lay["asize"], self.ink, alpha * 0.84)
            y += lay["astep"]

    def draw_base(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        media = state.media
        title, artist = display_track(media)
        header = (media.available, media.playing if media.available else False)
        if header != self._last_header:
            self._last_header = header
            dirty.add(self.spec.id)
        tile_header(ctx, self, "NOW PLAYING")
        gx = r.right - TILE_PAD - 6
        if media.available:
            if media.playing:
                icons.pause(ctx, gx, r.y + 22, 10, self.ink, 0.92)
            else:
                icons.play(ctx, gx + 1.5, r.y + 22, 10, self.ink, 0.92)

        if (title, artist) != self._current:
            if not self._current[0] and not self._current[1]:
                self._current = (title, artist)
                self._previous = self._current
            else:
                self._previous = self._current
                self._current = (title, artist)
                self._flip_start = now
            dirty.add(self.spec.id)

        blk = self._block_rect()
        ctx.save()
        ctx.rectangle(blk.x, blk.y, blk.w, blk.h)
        ctx.clip()
        p = clamp((now - self._flip_start) / self._flip_duration)
        if p < 1.0 and self._previous != self._current:
            dirty.add(self.spec.id)
            e = ease_in_out_cubic(p)
            shift = 126.0
            self._draw_track(ctx, self._previous[0], self._previous[1], blk.y + 4 - e * shift, alpha=1.0 - 0.25 * e)
            self._draw_track(ctx, self._current[0], self._current[1], blk.y + 4 + (1.0 - e) * shift, alpha=0.75 + 0.25 * e)
        else:
            self._draw_track(ctx, self._current[0], self._current[1], blk.y + 4)
        ctx.restore()

    def _draw_eq(self, ctx: cairo.Context, state, now: float) -> None:
        r = self.rect
        media = state.media
        dt = getattr(state, "last_dt", 1 / 60.0)
        area_x = r.x + TILE_PAD
        area_w = r.w - 2 * TILE_PAD
        bar_w = 6.0
        gap = (area_w - EQ_BARS * bar_w) / (EQ_BARS - 1)
        bottom = r.y + 208.0
        max_h = 34.0
        phase = now * 2.35
        for i in range(EQ_BARS):
            if media.playing:
                wave = (0.5 + 0.5 * math.sin(phase * 1.63 + i * 0.83)) * (0.45 + 0.55 * abs(math.sin(phase * 0.71 + i * 0.41 + 1.3)))
                target = 8.0 + (max_h - 8.0) * clamp(wave * 1.15)
            else:
                target = float(REST_HEIGHTS[i])
            self._eq[i] = damp(self._eq[i], target, dt, 0.085 if media.playing else 0.16)
            h = max(4.0, min(max_h, self._eq[i]))
            alpha = 1.0 if media.available else 0.50
            fill_rect(ctx, area_x + i * (bar_w + gap), bottom - h, bar_w, h, self.ink, alpha)

    def draw_live(self, ctx: cairo.Context, state, now: float, dirty: set[str]) -> None:
        lr = self.live_rect
        r = self.rect
        fill_rect(ctx, lr.x, lr.y, lr.w, lr.h, self.palette.accent)
        self._draw_eq(ctx, state, now)

        media = state.media
        x, w = r.x + TILE_PAD, r.w - 2 * TILE_PAD
        by, bh = r.y + 220.0, 4.0
        progress = state.media_progress(now) if media.available else 0.0
        tile_progress(ctx, x, by, w, bh, progress, self.ink, 0.28)
        elapsed = T.format_clock(state.media_position(now)) if media.available else "--:--"
        length = T.format_clock(media.length_s) if media.available and media.length_s > 0 else "--:--"
        T.draw_text(ctx, x, by + 22, elapsed, "semibold", 11.5, self.ink, 0.82)
        T.draw_text(ctx, x + w, by + 22, length, "semibold", 11.5, self.ink, 0.82, align="right")
