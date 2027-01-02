"""Reusable Metro on-screen keyboard overlay for the extra-monitor desktop."""
from __future__ import annotations

import math

import cairo

from ..core.animation import clamp, ease_out_cubic
from ..core.geometry import Rect
from . import text as T
from .tiles.base import fill_rect

PANEL_H = 224
HEADER_H = 44
WHITE = (1.0, 1.0, 1.0)
KEY_BG = (0.245, 0.245, 0.245)
KEY_SPECIAL = (0.175, 0.175, 0.175)
KEY_PRESSED = (0.42, 0.42, 0.42)


class MetroKeyboard:
    """Slide-up QWERTY + 123 keyboard anchored to a view rectangle.

    The owner forwards raw touch samples via :meth:`on_sample` and receives
    key ids through the ``emit`` callback (single characters plus the special
    ids ``shift``, ``sym``, ``abc``, ``del``, ``space``, ``enter``, ``close``).
    """

    def __init__(self, rect: Rect, accent: tuple[float, float, float] = (0.075, 0.443, 0.776)) -> None:
        self.rect = rect
        self.accent = accent
        self.panel = Rect(rect.x, rect.bottom - PANEL_H, rect.w, PANEL_H)
        self.header = Rect(rect.x, self.panel.y - HEADER_H, rect.w, HEADER_H)
        self.overlay = Rect(rect.x, self.header.y, rect.w, rect.bottom - self.header.y)
        self.open = False
        self.anim = 0.0
        self.layer = "abc"
        self.shift = False
        self.key_rects: list[tuple[str, str, str, Rect]] = []
        self._pressed = False
        self._pressed_key: str | None = None
        self._press_start = (0.0, 0.0, 0.0)
        self._last_key_activation: tuple[float, float, float, str] | None = None
        self._last_now: float | None = None

    # -- geometry/state ----------------------------------------------------
    @property
    def close_rect(self) -> Rect:
        return Rect(self.header.right - 52, self.header.y + 4, 44, HEADER_H - 8)

    def contains(self, x: float, y: float) -> bool:
        return self.open and self.overlay.contains(x, y)

    def open_keyboard(self) -> None:
        self.open = True
        self.layer = "abc"
        self.shift = False
        self._pressed = False
        self._pressed_key = None
        self._compute_keys()

    def close_keyboard(self) -> None:
        self.open = False
        self._pressed = False
        self._pressed_key = None

    def update(self, now: float) -> None:
        dt = 1.0 / 60.0 if self._last_now is None else max(0.0, min(0.1, now - self._last_now))
        self._last_now = now
        target = 1.0 if self.open else 0.0
        self.anim = self.anim + (target - self.anim) * min(1.0, dt * 14.0)
        if abs(target - self.anim) < 0.002:
            self.anim = target
        if self.open or self.anim > 0.001:
            self._compute_keys()
        else:
            self.key_rects = []

    def _key_layout(self) -> list[list[tuple[str, str, float, str]]]:
        if self.layer == "123":
            return [
                [(c, c, 1.0, "normal") for c in "1234567890"],
                [(c, c, 1.0, "normal") for c in ["-", "/", ":", ";", "(", ")", "$", "&", "@", '"']],
                [(".", ".", 1.0, "normal"), (",", ",", 1.0, "normal"), ("_", "_", 1.0, "normal"),
                 ("?", "?", 1.0, "normal"), ("!", "!", 1.0, "normal"), ("'", "'", 1.0, "normal"),
                 ("+", "+", 1.0, "normal"), ("=", "=", 1.0, "normal"), ("%", "%", 1.0, "normal"),
                 ("del", "del", 1.5, "special")],
                [("abc", "abc", 1.5, "special"), ("#", "#", 1.0, "normal"), ("space", "space", 4.0, "normal"),
                 ("~", "~", 1.0, "normal"), ("enter", "enter", 2.5, "go")],
            ]
        upper = self.shift
        row0 = [(c, c.upper() if upper else c, 1.0, "normal") for c in "qwertyuiop"]
        row1 = [(c, c.upper() if upper else c, 1.0, "normal") for c in "asdfghjkl"]
        row2 = [("shift", "shift", 1.4, "special")] + [
            (c, c.upper() if upper else c, 1.0, "normal") for c in "zxcvbnm"
        ] + [("del", "del", 1.6, "special")]
        row3 = [("sym", "123", 1.4, "special"), (",", ",", 1.0, "normal"),
                ("space", "space", 4.2, "normal"), (".", ".", 1.0, "normal"),
                ("enter", "enter", 2.4, "go")]
        return [row0, row1, row2, row3]

    def _compute_keys(self) -> None:
        self.key_rects = []
        rows = self._key_layout()
        r = self.panel
        gap = 7.0
        key_h = 45.0
        top = r.y + 11.0
        margin = 8.0
        avail_w = r.w - 2 * margin
        for ri, row in enumerate(rows):
            total_w = sum(w for _, _, w, _ in row)
            units = (avail_w - gap * (len(row) - 1)) / total_w
            x = r.x + margin
            y = top + ri * (key_h + gap)
            for kid, label, weight, kind in row:
                kw = units * weight
                self.key_rects.append((kid, label, kind, Rect(int(round(x)), int(round(y)),
                                                               int(round(kw)), int(round(key_h)))))
                x += kw + gap

    def _find_key(self, x: float, y: float) -> str | None:
        for kid, _label, _kind, rect in self.key_rects:
            if rect.contains(x, y):
                return kid
        return None

    def target_at(self, x: float, y: float) -> str | None:
        if not self.open:
            return None
        if self.close_rect.contains(x, y):
            return "close"
        return self._find_key(x, y)

    def key_rect(self, kid: str) -> Rect | None:
        for key, _label, _kind, rect in self.key_rects:
            if key == kid:
                return rect
        return None

    # -- input -------------------------------------------------------------
    def _allow_key(self, now: float, x: float, y: float, key: str) -> bool:
        last = self._last_key_activation
        if (last is not None and now - last[0] < 0.11 and last[3] == key
                and abs(x - last[1]) < 24 and abs(y - last[2]) < 24):
            return False
        self._last_key_activation = (now, x, y, key)
        return True

    def on_sample(self, sample, now: float, emit) -> None:
        if not self.open and not self._pressed:
            return
        if sample.kind == "down":
            if not self._pressed:
                self._pressed = True
                x, y = float(sample.x), float(sample.y)
                self._press_start = (x, y, now)
                self._pressed_key = self.target_at(x, y)
            else:
                if self._pressed_key is not None:
                    sx, sy, _t = self._press_start
                    if math.hypot(float(sample.x) - sx, float(sample.y) - sy) > 32.0:
                        self._pressed_key = None
        elif sample.kind == "up" and self._pressed:
            self._pressed = False
            key, self._pressed_key = self._pressed_key, None
            if key is None:
                return
            sx, sy, _t = self._press_start
            x, y = float(sample.x), float(sample.y)
            # Ignore zero-coordinate lifts; otherwise require the lift to stay
            # near the pressed key.
            if x > 0.01 or y > 0.01:
                if math.hypot(x - sx, y - sy) > 44.0:
                    return
                if key != "close" and not self.close_rect.contains(x, y):
                    hit = self.target_at(x, y)
                    if hit != key:
                        return
            if self._allow_key(now, sx, sy, key):
                emit(key)

    # -- drawing -----------------------------------------------------------
    def _draw_close(self, ctx: cairo.Context, alpha: float) -> None:
        r = self.close_rect
        cx, cy = r.x + r.w / 2.0, r.y + r.h / 2.0
        ctx.save()
        ctx.new_path()
        ctx.set_source_rgba(1, 1, 1, 0.88 * alpha)
        ctx.set_line_width(1.6)
        ctx.arc(cx, cy, 13.0, 0, 6.2832)
        ctx.stroke()
        ctx.set_line_width(2.0)
        ctx.move_to(cx - 5, cy - 5)
        ctx.line_to(cx + 5, cy + 5)
        ctx.move_to(cx + 5, cy - 5)
        ctx.line_to(cx - 5, cy + 5)
        ctx.stroke()
        ctx.restore()

    def draw(self, ctx: cairo.Context) -> None:
        if not self.open and self.anim <= 0.001:
            return
        ease = ease_out_cubic(clamp(self.anim))
        r = self.rect
        fill_rect(ctx, r.x, r.y, r.w, r.h, (0.0, 0.0, 0.0), 0.30 * ease)
        off = (1.0 - ease) * (PANEL_H + HEADER_H)
        ctx.save()
        ctx.translate(0, off)
        hr = self.header
        fill_rect(ctx, hr.x, hr.y, hr.w, hr.h, (0.10, 0.10, 0.10), 0.98 * ease)
        fill_rect(ctx, hr.x, hr.y, hr.w, 1, (0.32, 0.32, 0.32), ease)
        label = "desktop keyboard  ·  typing to focused text box"
        lsize = T.fit_size(ctx, label, "semibold", 12.5, hr.w - 112, 9.5, tracking=0.4)
        T.draw_text(ctx, hr.x + 18, hr.y + 27.5, label, "semibold", lsize, WHITE, 0.88 * ease, tracking=0.4)
        self._draw_close(ctx, ease)
        pr = self.panel
        fill_rect(ctx, pr.x, pr.y, pr.w, pr.h, (0.13, 0.13, 0.13), 0.99 * ease)
        fill_rect(ctx, pr.x, pr.y, pr.w, 1, (0.30, 0.30, 0.30), ease)
        for kid, label, kind, rect in self.key_rects:
            pressed = self._pressed_key == kid
            if kind == "go":
                base = self.accent
                col = WHITE
                alpha = 0.96
            elif kind == "special":
                base = KEY_SPECIAL
                col = WHITE
                alpha = 0.95
            else:
                base = KEY_BG
                col = WHITE
                alpha = 0.97
            if pressed:
                base = (0.28, 0.48, 0.72) if kind == "go" else KEY_PRESSED
            fill_rect(ctx, rect.x, rect.y, rect.w, rect.h, base, alpha * ease)
            if not pressed:
                fill_rect(ctx, rect.x, rect.bottom - 2, rect.w, 2, (0.0, 0.0, 0.0), 0.25 * ease)
            if kid == "shift":
                sx, sy = rect.x + rect.w * 0.32, rect.y + rect.h / 2.0
                ctx.save()
                ctx.set_source_rgba(1, 1, 1, 0.92 * ease)
                ctx.set_line_width(2.0)
                ctx.move_to(sx - 6, sy + 1)
                ctx.line_to(sx, sy - 6)
                ctx.line_to(sx + 6, sy + 1)
                ctx.stroke()
                ctx.move_to(sx, sy - 6)
                ctx.line_to(sx, sy + 7)
                ctx.stroke()
                ctx.restore()
                T.draw_text(ctx, rect.x + rect.w * 0.48, rect.y + 28, "shift", "semibold", 9.5,
                            col, (1.0 if self.shift else 0.86) * ease, tracking=0.8)
                if self.shift:
                    fill_rect(ctx, rect.x, rect.bottom - 4, rect.w, 4, self.accent, 0.95 * ease)
            elif kid == "del":
                lsize = T.fit_size(ctx, label, "semibold", 12.5, rect.w - 12, 8)
                T.draw_text(ctx, rect.x + rect.w / 2, rect.y + 27.5, label, "semibold", lsize,
                            col, 0.95 * ease, tracking=0.8, align="center")
            elif kid == "space":
                T.draw_text(ctx, rect.x + rect.w / 2, rect.y + 27.5, "space", "semibold", 10.0,
                            col, 0.72 * ease, tracking=2.0, align="center")
            else:
                size = 17.5 if len(label) == 1 else 12.5
                T.draw_text(ctx, rect.x + rect.w / 2, rect.y + 29.0, label, "semibold", size,
                            col, 0.98 * ease, align="center", tracking=0.9 if len(label) > 1 else 0.0)
        ctx.restore()
