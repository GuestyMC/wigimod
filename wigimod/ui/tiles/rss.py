"""RSS/Atom news tile: rotating Metro headlines with slide transition and top-stories flip face."""
from __future__ import annotations

import math
from urllib.parse import urlparse

import cairo

from ...core.animation import clamp, ease_in_out_cubic
from .. import icons
from .. import text as T
from ..weather_art import relative_age
from .base import TILE_PAD, Tile, fill_rect, tile_header, tile_progress, tile_rule


def _domain(link: str) -> str:
    try:
        host = urlparse(link).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


class RssTile(Tile):
    type_name = "rss"
    title = "NEWS"
    flip_offset = 5.6
    flip_period = 13.7

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._shown_idx = 0
        self._slide_from = 0
        self._slide_start = -1e9
        self._feed_key = None
        self._n = 0
        self._layout_cache: dict = {}
        self._size_cache: dict = {}

    def _feed(self, state):
        return state.resolve_feed(self.options.get("source"))

    def _wrap(self, ctx, text, weight, size, max_width, max_height, max_lines, min_size, line_height, tracking):
        key = (text, weight, size, round(max_width, 2), round(max_height, 2), max_lines, min_size, line_height, tracking)
        res = self._layout_cache.get(key)
        if res is None:
            if len(self._layout_cache) > 320:
                self._layout_cache.clear()
            res = T.fit_wrap(ctx, text, weight, size, max_width, max_height, max_lines=max_lines,
                             min_size=min_size, line_height=line_height, tracking=tracking)
            self._layout_cache[key] = res
        return res

    def _fit(self, ctx, text, weight, size, max_width, min_size, tracking=0.0):
        key = (text, weight, size, round(max_width, 2), min_size, tracking)
        res = self._size_cache.get(key)
        if res is None:
            if len(self._size_cache) > 320:
                self._size_cache.clear()
            res = T.fit_size(ctx, text, weight, size, max_width, min_size, tracking=tracking)
            self._size_cache[key] = res
        return res

    def _interval(self) -> float:
        try:
            return max(3.0, min(60.0, float(self.options.get("rotate_s", 7.0))))
        except (TypeError, ValueError):
            return 7.0

    def _placeholder(self, ctx, feed, ink) -> None:
        r = self.rect
        name = (feed.name if feed is not None else "") or "NEWS"
        tile_header(ctx, self, name, "RSS")
        x = r.x + TILE_PAD
        cx = r.x + r.w / 2.0
        small = self.variant() == "small"
        if feed is None:
            msg, hint = "No feed configured", "Add RSS sources in Control Panel"
        elif feed.error:
            msg, hint = "Feed unavailable", "Retrying automatically"
        else:
            msg, hint = "Loading stories…", "RSS / Atom"
        icons.rss(ctx, cx, r.y + (54 if small else 104), 46 if small else 76, ink, 0.38)
        if small:
            T.draw_text(ctx, x, r.y + 92, msg, "semibold", 12, ink, 0.9)
            T.draw_text(ctx, x, r.bottom - TILE_PAD, hint, "semibold", 9.5, ink, 0.65)
            return
        T.draw_text(ctx, cx, r.y + 174, msg, "semibold", 18, ink, 0.92, align="center")
        T.draw_text(ctx, cx, r.y + 198, hint, "semibold", 11.5, ink, 0.72, align="center")

    def _rotation(self, feed, now: float) -> tuple[int, float]:
        items = feed.items if feed is not None else ()
        n = len(items)
        if n == 0:
            return 0, 0.0
        interval = self._interval()
        stagger = (self.flip_offset * 0.41) % interval
        t = max(0.0, now) + stagger
        idx = int(t // interval) % n
        frac = (t % interval) / interval
        key = (id(feed), n, items[0].title if n else "")
        if key != self._feed_key:
            self._feed_key = key
            self._shown_idx = idx
            self._slide_from = idx
            self._slide_start = -1e9
        elif idx != self._shown_idx:
            self._slide_from = self._shown_idx
            self._shown_idx = idx
            self._slide_start = now
        if now < self._slide_start:
            self._slide_start = -1e9
        return idx, frac

    def draw_face(self, ctx: cairo.Context, state, now: float, alt: bool = False) -> None:
        r = self.rect
        ink = self.ink
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.palette.accent)
        feed = self._feed(state)
        items = feed.items if feed is not None else ()
        if not items:
            self._placeholder(ctx, feed, ink)
            return
        if alt:
            self._draw_top_stories(ctx, feed, ink)
            return
        idx, frac = self._rotation(feed, now)
        if self.variant() == "small":
            self._draw_small(ctx, feed, idx, frac, now, ink)
        elif self.variant() == "tall":
            self._draw_tall(ctx, feed, idx, frac, now, ink)
        elif self.variant() == "wide":
            self._draw_wide(ctx, feed, idx, frac, now, ink)
        else:
            self._draw_medium(ctx, feed, idx, frac, now, ink)

    # -- helpers -----------------------------------------------------------
    def _meta_text(self, item) -> str:
        age = relative_age(item.published_ts, item.published)
        dom = _domain(item.link)
        parts = [p for p in (age, dom) if p]
        return "  ·  ".join(parts)

    def _draw_headline(self, ctx, item, x, top, w, max_h, max_size, max_lines, ink, alpha=1.0, line_height=1.10,
                       tracking=-0.4, weight="bold", min_size=12.0):
        size, lines = self._wrap(ctx, item.title, weight, max_size, w, max_h, max_lines, min_size, line_height, tracking)
        y = top
        for ln in lines:
            T.draw_text(ctx, x, y + size * 0.84, ln, weight, size, ink, alpha, tracking=tracking)
            y += size * line_height
        return size, lines

    def _slide_block(self, ctx, feed, idx, now, x, top, w, h, max_size, max_lines, ink, line_height=1.10,
                     tracking=-0.4, min_size=12.0):
        items = feed.items
        n = len(items)
        cur = items[idx % n]
        prev = items[self._slide_from % n]
        p = clamp((now - self._slide_start) / 0.42) if n > 1 else 1.0
        ctx.save()
        ctx.rectangle(x, top, w, h)
        ctx.clip()
        if p < 1.0 and prev.title != cur.title:
            e = ease_in_out_cubic(p)
            shift = h + 8.0
            ctx.save()
            ctx.translate(0, -e * shift)
            self._draw_headline(ctx, prev, x, top, w, h, max_size, max_lines, ink, 1.0 - 0.25 * e,
                                line_height=line_height, tracking=tracking, min_size=min_size)
            ctx.restore()
            ctx.save()
            ctx.translate(0, (1.0 - e) * shift)
            self._draw_headline(ctx, cur, x, top, w, h, max_size, max_lines, ink, 0.75 + 0.25 * e,
                                line_height=line_height, tracking=tracking, min_size=min_size)
            ctx.restore()
        else:
            self._draw_headline(ctx, cur, x, top, w, h, max_size, max_lines, ink, 1.0,
                                line_height=line_height, tracking=tracking, min_size=min_size)
        ctx.restore()

    def _meta(self, ctx, item, x, baseline, w, ink, *, icon: bool = True) -> None:
        text = self._meta_text(item)
        if icon:
            icons.rss(ctx, x + 5, baseline - 4, 10, ink, 0.72)
            x += 16
            w -= 16
        size = self._fit(ctx, text, "semibold", 10.5, w, 8, tracking=1.1)
        T.draw_text(ctx, x, baseline, text, "semibold", size, ink, 0.74, tracking=1.1)

    # -- primary faces -----------------------------------------------------
    def _draw_small(self, ctx, feed, idx, frac, now, ink) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        w = r.w - 2 * TILE_PAD
        item = feed.items[idx % len(feed.items)]
        tile_header(ctx, self, feed.name, "CACHED" if feed.stale else f"{idx + 1}/{len(feed.items)}")
        top = r.y + 40
        self._slide_block(ctx, feed, idx, now, x, top, w, 46, 21, 3, ink, line_height=1.10, tracking=-0.3, min_size=11.5)
        meta_y = r.y + 101
        self._meta(ctx, item, x, meta_y, w, ink, icon=False)
        bar_y = r.bottom - TILE_PAD - 3
        tile_progress(ctx, x, bar_y, w, 3, frac, ink, 0.24)

    def _draw_tall(self, ctx, feed, idx, frac, now, ink) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        w = r.w - 2 * TILE_PAD
        item = feed.items[idx % len(feed.items)]
        tile_header(ctx, self, feed.name, "CACHED" if feed.stale else f"{idx + 1}/{len(feed.items)}")
        top = r.y + 44
        h = 164
        self._slide_block(ctx, feed, idx, now, x, top, w, h, 30, 6, ink, line_height=1.12, tracking=-0.5, min_size=16)
        meta_y = r.y + 232
        self._meta(ctx, item, x, meta_y, w, ink)
        bar_y = r.bottom - TILE_PAD - 5
        tile_progress(ctx, x, bar_y, w, 5, frac, ink, 0.24)

    def _draw_medium(self, ctx, feed, idx, frac, now, ink) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        w = r.w - 2 * TILE_PAD
        item = feed.items[idx % len(feed.items)]
        tile_header(ctx, self, feed.name, "CACHED" if feed.stale else f"{idx + 1}/{len(feed.items)}")
        top = r.y + 46
        h = 104
        self._slide_block(ctx, feed, idx, now, x, top, w, h, 35, 3, ink, line_height=1.08, tracking=-0.8, min_size=18)
        meta_y = r.bottom - TILE_PAD - 24
        if item.summary:
            s_top = top + h + 8
            s_h = max(16.0, meta_y - 12 - s_top)
            ssize, slines = self._wrap(ctx, item.summary, "semibold", 13.5, w, s_h, 2, 10.0, 1.22, 0.0)
            yy = s_top
            for ln in slines[:2]:
                T.draw_text(ctx, x, yy + ssize * 0.86, ln, "semibold", ssize, ink, 0.78)
                yy += ssize * 1.22
        self._meta(ctx, item, x, meta_y, w, ink)
        bar_y = r.bottom - TILE_PAD - 4
        tile_progress(ctx, x, bar_y, w, 4, frac, ink, 0.24)

    def _draw_wide(self, ctx, feed, idx, frac, now, ink) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        w_total = r.w - 2 * TILE_PAD
        items = feed.items
        n = len(items)
        item = items[idx % n]
        tile_header(ctx, self, feed.name, "CACHED" if feed.stale else f"{idx + 1}/{n}")
        left_w = w_total * 0.56
        right_x = x + left_w + 18
        right_w = r.right - TILE_PAD - right_x
        fill_rect(ctx, x + left_w + 7, r.y + 44, 1, r.h - 44 - TILE_PAD, ink, 0.22)
        top = r.y + 48
        h = 112
        self._slide_block(ctx, feed, idx, now, x, top, left_w, h, 39, 3, ink, line_height=1.08, tracking=-0.9, min_size=20)
        meta_y = r.bottom - TILE_PAD - 26
        if item.summary:
            s_top = top + h + 8
            s_h = max(16.0, meta_y - 12 - s_top)
            ssize, slines = self._wrap(ctx, item.summary, "semibold", 13.5, left_w, s_h, 2, 10.0, 1.22, 0.0)
            yy = s_top
            for ln in slines[:2]:
                T.draw_text(ctx, x, yy + ssize * 0.86, ln, "semibold", ssize, ink, 0.78)
                yy += ssize * 1.22
        self._meta(ctx, item, x, meta_y, left_w, ink)
        bar_y = r.bottom - TILE_PAD - 4
        tile_progress(ctx, x, bar_y, left_w, 4, frac, ink, 0.24)

        # "Also" rail: next three headlines with numbers, aligned to a 60 px row module.
        T.draw_text(ctx, right_x, r.y + 52, "ALSO", "semibold", 10, ink, 0.68, tracking=1.4)
        other = [items[(idx + k) % n] for k in range(1, min(n, 4))]
        rows = max(1, len(other))
        row_area_top = r.y + 64
        row_h = min(58.0, (r.bottom - TILE_PAD - row_area_top) / 3.0)
        for k, ot in enumerate(other[:3]):
            ry = row_area_top + k * row_h
            T.draw_text(ctx, right_x, ry + 14, f"0{k + 1}", "bold", 11, ink, 0.58, tracking=0.5)
            size, lines = self._wrap(ctx, ot.title, "semibold", 14, right_w - 24, row_h - 12, 2, 9.5, 1.15, -0.1)
            yy = ry + 4
            for ln in lines[:2]:
                T.draw_text(ctx, right_x + 24, yy + size * 0.86, ln, "semibold", size, ink, 0.92, tracking=-0.1)
                yy += size * 1.15
            if k < len(other[:3]) - 1:
                tile_rule(ctx, right_x, ry + row_h - 4, right_w, ink, 0.16)

    # -- alternate face: top stories ---------------------------------------
    def _draw_top_stories(self, ctx, feed, ink) -> None:
        r = self.rect
        x = r.x + TILE_PAD
        w = r.w - 2 * TILE_PAD
        items = feed.items
        tile_header(ctx, self, feed.name, "TOP STORIES")
        if self.variant() == "small":
            y = r.y + 40
            for i, it in enumerate(items[:2]):
                size, lines = self._wrap(ctx, it.title, "semibold", 12.5, w, 28, 2, 9, 1.15, -0.1)
                T.draw_text(ctx, x, y, f"{i + 1}", "bold", 10, ink, 0.55)
                yy = y - 2
                for ln in lines[:2]:
                    T.draw_text(ctx, x + 14, yy + size * 0.86, ln, "semibold", size, ink, 0.94, tracking=-0.1)
                    yy += size * 1.15
                y += 36
            return
        if self.variant() == "tall":
            y = r.y + 42
            row_h = 50.0
            for i, it in enumerate(items[:4]):
                T.draw_text(ctx, x, y + 12, f"0{i + 1}", "bold", 11, ink, 0.55)
                size, lines = self._wrap(ctx, it.title, "semibold", 15, w - 26, row_h - 12, 2, 9.5, 1.14, -0.1)
                yy = y + 2
                for ln in lines[:2]:
                    T.draw_text(ctx, x + 26, yy + size * 0.86, ln, "semibold", size, ink, 0.94, tracking=-0.1)
                    yy += size * 1.14
                if i < 3:
                    tile_rule(ctx, x, y + row_h - 5, w, ink, 0.16)
                y += row_h
            return
        if self.variant() == "wide":
            col_gap = 22.0
            col_w = (w - col_gap) / 2.0
            fill_rect(ctx, x + col_w + col_gap / 2.0 - 0.5, r.y + 42, 1, r.h - 42 - TILE_PAD, ink, 0.20)
            row_h = (r.h - 42 - TILE_PAD - 8) / 3.0
            for i, it in enumerate(items[:6]):
                col = i // 3
                row = i % 3
                cx = x + col * (col_w + col_gap)
                ry = r.y + 48 + row * row_h
                T.draw_text(ctx, cx, ry + 12, f"0{i + 1}", "bold", 11, ink, 0.55)
                size, lines = self._wrap(ctx, it.title, "semibold", 15.5, col_w - 26, row_h - 16, 2, 10, 1.14, -0.1)
                yy = ry + 2
                for ln in lines[:2]:
                    T.draw_text(ctx, cx + 26, yy + size * 0.86, ln, "semibold", size, ink, 0.94, tracking=-0.1)
                    yy += size * 1.14
            return
        # medium 2x2: five rows
        y = r.y + 42
        row_h = (r.h - 42 - TILE_PAD - 4) / 5.0
        for i, it in enumerate(items[:5]):
            T.draw_text(ctx, x, y + 12, f"0{i + 1}", "bold", 11, ink, 0.55)
            size, lines = self._wrap(ctx, it.title, "semibold", 15, w - 26, row_h - 12, 2, 9.5, 1.14, -0.1)
            yy = y + 1
            for ln in lines[:2]:
                T.draw_text(ctx, x + 26, yy + size * 0.86, ln, "semibold", size, ink, 0.94, tracking=-0.1)
                yy += size * 1.14
            if i < 4:
                tile_rule(ctx, x, y + row_h - 4, w, ink, 0.16)
            y += row_h
