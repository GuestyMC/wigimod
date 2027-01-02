"""Full-bleed extra virtual monitor page with a small floating START chip."""
from __future__ import annotations

import cairo

from ..core.geometry import DashboardConfig, PageSpec, Rect
from ..core.state import DashboardState
from ..platforms.display import Region
from . import icons
from . import text as T
from .keyboard import MetroKeyboard
from .theme import background_color, draw_page_background, make_palette
from .tiles.base import fill_rect


class MirrorView:
    def __init__(self, page: PageSpec, config: DashboardConfig, state: DashboardState, source=None) -> None:
        self.page = page
        self.config = config
        self.state = state
        self.source = source
        inset = int(config.active_inset)
        self.rect = Rect(inset, inset, config.width - 2 * inset, config.height - 2 * inset)
        self._surface = None
        self._surface_seq = -1
        self._surface_bytes: bytes | None = None
        self._first_frame_at: float | None = None
        self.palette = make_palette("mirror", "#0050EF", background="#000000")
        self.keyboard = MetroKeyboard(self.rect, accent=self.palette.accent)
        self._chip = Rect(self.rect.x + 12, self.rect.bottom - 56, 132, 42)
        self._pointer_chip = Rect(self._chip.right + 16, self._chip.y, 142, 42)
        self._cursor: tuple[float, float, bool] | None = None
        self._host_cursor: tuple[float, float] | None = None
        self.regions_meta = (Region(page.id, self.rect, dynamic=True),)

    @property
    def regions(self):
        return self.regions_meta

    @property
    def has_frame(self) -> bool:
        return self._surface is not None

    def in_pointer_chip(self, x: float, y: float) -> bool:
        c = self._pointer_chip
        r = self.rect
        return (c.x - 6) <= x <= (c.right + 6) and (c.y - 8) <= y <= r.bottom

    def in_exit_chip(self, x: float, y: float) -> bool:
        # Generous finger-sized targets; both chips extend all the way to the
        # panel's left/bottom active edges so corner touches still register.
        c = self._chip
        r = self.rect
        start = r.x <= x <= (c.right + 6) and (c.y - 8) <= y <= r.bottom
        return start or self.in_pointer_chip(x, y)

    def set_cursor(self, nx: float, ny: float, active: bool = True) -> None:
        self._cursor = (max(0.0, min(1.0, float(nx))), max(0.0, min(1.0, float(ny))), bool(active))

    def clear_cursor(self) -> None:
        self._cursor = None

    # -- desktop on-screen keyboard ---------------------------------------
    @property
    def keyboard_open(self) -> bool:
        return self.keyboard.open

    def open_keyboard(self) -> None:
        self.keyboard.open_keyboard()

    def close_keyboard(self) -> None:
        self.keyboard.close_keyboard()

    def keyboard_area_contains(self, x: float, y: float) -> bool:
        return self.keyboard.contains(x, y)

    def on_keyboard_sample(self, sample, now: float) -> None:
        self.keyboard.on_sample(sample, now, self._emit_key)

    def _emit_key(self, key: str) -> None:
        kb = self.keyboard
        if key == "close":
            kb.close_keyboard()
            return
        if key == "shift":
            kb.shift = not kb.shift
            kb._compute_keys()
            return
        if key == "sym":
            kb.layer = "123"
            kb.shift = False
            kb._compute_keys()
            return
        if key == "abc":
            kb.layer = "abc"
            kb.shift = False
            kb._compute_keys()
            return
        source = self.source
        if key == "del":
            if source is not None and hasattr(source, "key_special"):
                try:
                    source.key_special("backspace")
                except Exception:
                    pass
            return
        if key == "enter":
            if source is not None and hasattr(source, "key_special"):
                try:
                    source.key_special("enter")
                except Exception:
                    pass
            return
        if key == "space":
            ch = " "
        elif len(key) == 1:
            if kb.layer == "abc" and kb.shift and key.isalpha():
                ch = key.upper()
            else:
                ch = key
            if kb.layer == "abc" and key.isalpha():
                kb.shift = False
                kb._compute_keys()
        else:
            return
        if source is not None and hasattr(source, "key_char"):
            try:
                source.key_char(ch)
            except Exception:
                pass

    def _ensure_surface(self, now: float) -> None:
        if self.source is None:
            return
        seq, frame = self.source.latest()
        if frame is None:
            return
        if seq != self._surface_seq or self._surface is None:
            if self._surface is None or len(self._surface_bytes or b"") != len(frame):
                buf = bytearray(frame)
                self._surface_bytes = buf
                self._surface = cairo.ImageSurface.create_for_data(
                    buf, cairo.FORMAT_RGB24, self.source.width, self.source.height, self.source.width * 4)
            else:
                self._surface_bytes[:] = frame
                self._surface.mark_dirty()
            self._surface_seq = seq
            if self._first_frame_at is None:
                self._first_frame_at = now

    def _draw_chip(self, ctx: cairo.Context) -> None:
        c = self._chip
        fill_rect(ctx, c.x, c.y, c.w, c.h, (0.0, 0.0, 0.0), 0.72)
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.72)
        ctx.set_line_width(1.4)
        ctx.rectangle(c.x + 0.7, c.y + 0.7, c.w - 1.4, c.h - 1.4)
        ctx.stroke()
        cy = c.y + c.h / 2.0
        icons.back_arrow(ctx, c.x + 24, cy, 14, (1.0, 1.0, 1.0), 0.98, width=2.4)
        T.draw_text(ctx, c.x + 44, cy + 4.8, "start", "semibold", 12.0, (1.0, 1.0, 1.0), 0.96)
        pc = self._pointer_chip
        fill_rect(ctx, pc.x, pc.y, pc.w, pc.h, (0.0, 0.0, 0.0), 0.72)
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.72)
        ctx.set_line_width(1.4)
        ctx.rectangle(pc.x + 0.7, pc.y + 0.7, pc.w - 1.4, pc.h - 1.4)
        ctx.stroke()
        # Flat pointer glyph (small arrow in a circle) + label.
        ctx.save()
        ctx.set_source_rgba(1.0, 1.0, 1.0, 0.96)
        ctx.set_line_width(2.0)
        ctx.arc(pc.x + 23, cy, 9.0, 0.0, 6.2832)
        ctx.stroke()
        ctx.move_to(pc.x + 23, cy - 5.5); ctx.line_to(pc.x + 23, cy + 5.5); ctx.stroke()
        ctx.move_to(pc.x + 17.5, cy); ctx.line_to(pc.x + 28.5, cy); ctx.stroke()
        ctx.restore()
        T.draw_text(ctx, pc.x + 40, cy + 4.8, "pointer", "semibold", 11.8, (1.0, 1.0, 1.0), 0.96)

    def _draw_arrow(self, ctx: cairo.Context, nx: float, ny: float, *,
                    scale: float = 1.0, ring: bool = False, fill_alpha: float = 0.98) -> None:
        cx = self.rect.x + float(nx) * self.rect.w
        cy = self.rect.y + float(ny) * self.rect.h
        ctx.save()
        ctx.rectangle(self.rect.x, self.rect.y, self.rect.w, self.rect.h)
        ctx.clip()
        pts = [(0.0, 0.0), (0.0, 22.0), (5.6, 16.8), (10.0, 26.0), (14.2, 24.0),
               (9.8, 14.8), (17.2, 14.8)]
        ctx.save()
        ctx.translate(cx, cy)
        if scale != 1.0:
            ctx.scale(scale, scale)
        ctx.set_line_join(cairo.LINE_JOIN_MITER)
        ctx.new_path()
        ctx.move_to(*pts[0])
        for p in pts[1:]:
            ctx.line_to(*p)
        ctx.close_path()
        ctx.set_source_rgba(0.0, 0.0, 0.0, 0.82)
        ctx.set_line_width(4.4)
        ctx.stroke_preserve()
        ctx.set_source_rgba(1.0, 1.0, 1.0, fill_alpha)
        ctx.fill_preserve()
        ctx.set_source_rgba(0.05, 0.05, 0.05, 0.92)
        ctx.set_line_width(1.2)
        ctx.stroke()
        if ring:
            ctx.arc(0.0, 0.0, 14.0, 0.0, 6.2832)
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.35)
            ctx.set_line_width(1.5)
            ctx.stroke()
        ctx.restore()
        ctx.restore()

    def _draw_cursor(self, ctx: cairo.Context) -> None:
        # Host pointer captured from the virtual monitor's cursor metadata.
        if self._host_cursor is not None:
            hx, hy = self._host_cursor
            self._draw_arrow(ctx, hx, hy, scale=1.0, ring=False, fill_alpha=0.98)
        if self._cursor is not None:
            nx, ny, active = self._cursor
            self._draw_arrow(ctx, nx, ny, scale=1.0 if active else 0.88,
                             ring=active, fill_alpha=0.98 if active else 0.86)

    def frame(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str], *,
              page_idx: int = 0, page_count: int = 1) -> None:
        self.state = state
        draw_page_background(ctx, self.config, self.config.width, self.config.height)
        source = self.source
        if source is not None and hasattr(source, "take_textfield_event"):
            try:
                if source.take_textfield_event() and not self.keyboard.open:
                    self.keyboard.open_keyboard()
            except Exception:
                pass
        self.keyboard.update(now)
        self._ensure_surface(now)
        # Poll the host pointer metadata regardless of whether a new video
        # frame arrived: Mutter 50 stops emitting frames on pointer motion, but
        # its cursor metadata still arrives on zero-size PipeWire buffers.
        self._host_cursor = None
        if self.source is not None and hasattr(self.source, "cursor"):
            try:
                visible, hx, hy = self.source.cursor()
            except Exception:
                visible, hx, hy = False, 0.0, 0.0
            if visible:
                sw = max(1, int(getattr(self.source, "width", self.rect.w)))
                sh = max(1, int(getattr(self.source, "height", self.rect.h)))
                nx = max(0.0, min(1.0, float(hx) / sw))
                ny = max(0.0, min(1.0, float(hy) / sh))
                self._host_cursor = (nx, ny)
        r = self.rect
        if self._surface is not None:
            ctx.save()
            ctx.rectangle(r.x, r.y, r.w, r.h)
            ctx.clip()
            ctx.set_source_surface(self._surface, r.x, r.y)
            ctx.paint()
            ctx.restore()
            if self._first_frame_at is not None and now - self._first_frame_at < 6.0:
                label = "EXTRA MONITOR  ·  TOUCHSCREEN ENABLED  ·  TAP START TO EXIT"
                tw = T.text_width(ctx, label, "semibold", 12.0, 0.8)
                fill_rect(ctx, r.x + 116, r.bottom - 42, tw + 26, 28, (0.0, 0.0, 0.0), 0.62)
                T.draw_text(ctx, r.x + 129, r.bottom - 22, label, "semibold", 12.0, (1.0, 1.0, 1.0), 0.92, tracking=0.8)
        else:
            pal = self.palette
            # Theme accent colours the desktop placeholder too.
            try:
                from .theme import hex_rgb
                pal = make_palette("mirror", getattr(self.config, "accent", pal.accent_hex) or pal.accent_hex)
            except Exception:
                pass
            fill_rect(ctx, r.x, r.y, r.w, r.h, pal.accent)
            ink = pal.ink
            ctx.save()
            ctx.rectangle(r.x, r.y, r.w, r.h)
            ctx.clip()
            T.draw_text(ctx, r.x + 22, r.y + 228, "desktop", "light", 290, ink, 1.0, tracking=-7.0)
            ctx.restore()
            import os as _os
            if self.source is None and _os.name == "nt":
                msg = "extra desktop mirror is not available on windows"
                hint = "swipe to the start or world tiles · use the Windows widget bridge"
            elif self.source is None:
                msg = "desktop mirror source is disabled in this layout"
                hint = "set the page's mirror.source to \"portal\" to enable screen capture."
            elif self.source.alive:
                msg = "waiting for extra-monitor + touchscreen permission…"
                hint = "approve the gnome prompt once — it creates a 1016×592 virtual monitor you can touch."
            else:
                msg = "extra monitor is not active — tap to request access"
                hint = "approve the gnome prompt once; the permission is remembered for next time."
            T.draw_text(ctx, r.x + 34, r.y + 296, msg, "semibold", 19, ink, 0.92)
            T.draw_text(ctx, r.x + 34, r.y + 326, hint, "semibold", 13, ink, 0.78)
            T.draw_text(ctx, r.x + 34, r.y + r.h - 114,
                        "extra monitor  ·  1016×592  ·  touchscreen  ·  region-diff streaming",
                        "semibold", 11.5, ink, 0.72)
        self._draw_chip(ctx)
        self._draw_cursor(ctx)
        self.keyboard.draw(ctx)

    def hit(self, x: float, y: float):
        return None

    def status_hit(self, x: float, y: float, page_count: int) -> str | None:
        if self.in_pointer_chip(x, y):
            return "warp_pointer"
        if self.in_exit_chip(x, y):
            return "go_start"
        return None

    def handle_tap(self, x: float, y: float, state: DashboardState) -> str | None:
        if (self._surface is None and self.source is not None and not self.source.alive
                and self.rect.contains(x, y) and not self.in_exit_chip(x, y)):
            return "mirror_retry"
        return None
