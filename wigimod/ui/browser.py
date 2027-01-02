"""Windows 8 / IE Modern clone for reading RSS stories on the touchscreen.

Layout mirrors Windows 8.1 Internet Explorer: the rendered webpage fills the
screen, a dark app bar docks at the bottom with circular Metro buttons (real
per-tab Back/Forward history, Home, refresh, tabs, keyboard), the URL field, and
a slide-up Tabs gallery with page thumbnails.  Tapping the address bar opens a
Windows 8-style on-screen keyboard for typing a new URL.  Launching the view
plays a Metro splash/zoom + app-bar slide animation; tabs, keyboard and page
navigation animate with ease-out motion.
"""
from __future__ import annotations

import math
import time
from urllib.parse import quote_plus, urlparse

import cairo

from ..core.animation import clamp, damp, ease_in_out_cubic, ease_out_cubic
from ..core.geometry import Rect
from ..platforms.browser import PageLoader, PageSnapshot
from ..platforms.display import Region, ScenePlan
from . import icons
from . import text as T
from .browser_logo import draw_browser_emblem, draw_browser_logo
from .theme import background_color, draw_page_background, hex_rgb
from .tiles.base import fill_rect

IE_BLUE = (0.075, 0.443, 0.776)          # default Windows 8 IE blue
APPBAR_BG = (0.090, 0.090, 0.090)
APPBAR_LINE = (0.26, 0.26, 0.26)
BTN_BG = (0.16, 0.16, 0.16)
BTN_PRESSED = (0.24, 0.24, 0.24)
KEY_BG = (0.245, 0.245, 0.245)
KEY_SPECIAL = (0.175, 0.175, 0.175)
KEY_PRESSED = (0.48, 0.32, 0.05)
EDIT_BG = (0.125, 0.125, 0.125)
DARK_TEXT = (0.10, 0.10, 0.10)
GREY_TEXT = (0.36, 0.36, 0.36)
PAGE_BG = (1.0, 1.0, 1.0)
WHITE = (1.0, 1.0, 1.0)

BAR_H = 74
TABS_H = 236
KBD_H = 224
EDIT_H = 46
LAUNCH_S = 0.48
SPLASH_HOLD = 0.20
ENTER_START = 0.18
ENTER_S = 0.32


def _domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return url


def _short_title(title: str, n: int = 28) -> str:
    return title if len(title) <= n else title[: n - 1].rstrip() + "…"


def normalise_url(text: str) -> str:
    """Turn an address/search string into an http(s) URL (or '' when blank)."""
    t = " ".join(str(text or "").strip().split())
    if not t:
        return ""
    if t.lower().startswith(("http://", "https://")):
        return t
    if " " in t or ("." not in t and ":" not in t and t.lower() != "localhost"):
        return "https://duckduckgo.com/?q=" + quote_plus(t)
    if t.lower().startswith("localhost") or t.startswith("127."):
        return "http://" + t
    return "https://" + t


class BrowserView:
    """Pull-style view: Engine creates it for a URL and polls pending actions."""

    raw_touch = True
    tile_type = "browser"

    def __init__(self, url: str, config, state, token: int, loader: PageLoader | None = None,
                 tabs: list[dict] | None = None, exit_on_back: bool = False) -> None:
        self.config = config
        self.state = state
        self.token = token
        self.loader = loader
        self.exit_on_back = bool(exit_on_back)
        self.accent = hex_rgb(str(getattr(config, "accent", "#0050EF") or "#0050EF"))
        self.key = f"browser:{token}"
        inset = int(config.active_inset)
        self.rect = Rect(inset, inset, config.width - 2 * inset, config.height - 2 * inset)
        self._bar = Rect(self.rect.x, self.rect.bottom - BAR_H, self.rect.w, BAR_H)
        self._content = Rect(self.rect.x, self.rect.y, self.rect.w, self.rect.h - BAR_H)
        self._tabs_panel = Rect(self.rect.x, self._bar.y - TABS_H, self.rect.w, TABS_H)
        self._kbd_rect = Rect(self.rect.x, self.rect.bottom - KBD_H, self.rect.w, KBD_H)
        self._edit_rect = Rect(self.rect.x, self._kbd_rect.y - EDIT_H, self.rect.w, EDIT_H)
        self._regions = (Region("page", self.rect, dynamic=True),)

        # Tabs: the clicked story plus up to five sibling stories from its feed.
        self._tabs: list[dict] = []
        provided = tabs or [{"url": url, "title": _domain(url) or "new tab"}]
        seen: set[str] = set()
        for t in provided:
            u = str(t.get("url") or "")
            if not u or u in seen:
                continue
            seen.add(u)
            self._tabs.append({"url": u, "title": str(t.get("title") or _domain(u) or "Tab"),
                               "history": [u], "hist_idx": 0})
            if len(self._tabs) >= 6:
                break
        if str(url) not in seen:
            self._tabs.insert(0, {"url": str(url), "title": _domain(url) or "new tab",
                                  "history": [str(url)], "hist_idx": 0})
            self._tabs = self._tabs[:6]
        self.url = str(url or "").strip()
        self._active_tab = next((i for i, t in enumerate(self._tabs) if t["url"] == self.url), 0)
        if self._tabs:
            tab = self._tabs[self._active_tab]
            tab["url"] = self.url
            tab["history"] = list(tab.get("history") or [self.url])
            tab["hist_idx"] = max(0, min(len(tab["history"]) - 1, int(tab.get("hist_idx", 0))))
            if tab["history"][tab["hist_idx"]] != self.url:
                tab["history"][tab["hist_idx"]] = self.url

        self._state: PageSnapshot = PageSnapshot(self.url, "loading")
        self._request_id = 0
        self._surface: cairo.ImageSurface | None = None
        self._surface_bytes: bytearray | None = None
        self._img_w = 0
        self._img_h = 0
        self._scroll = 0.0
        self._target = 0.0
        self._max_scroll = 0.0
        self._velocity = 0.0
        self._dragging = False
        self._drag_moved = False
        self._press: dict | None = None
        self._pressed_action: str | None = None
        self._pressed_key: str | None = None
        self._pending_action: str | None = None
        self._last_now: float | None = None
        self._born: float | None = None
        self._loaded_at: float | None = None
        self._page_changed_at: float | None = None
        self._url_cache: tuple[tuple[str, float, float], str] | None = None
        self._last_activation: tuple[float, float, float, str] | None = None
        self._last_key_activation: tuple[float, float, float, str] | None = None
        self._last_content_tap: tuple[float, float, float] | None = None
        self._input_grace_until: float = -1e9
        self._content_tap_suppress_until: float = -1e9

        # Overlays / animation state.
        self._tabs_open = False
        self._tabs_anim = 0.0
        self._keyboard_open = False
        self._kbd_anim = 0.0
        self._edit_text = ""
        self._edit_fresh = False
        self._edit_layer = "abc"
        self._edit_shift = False
        self._edit_caret = 0.0
        self._tab_cards: list[tuple[str, Rect]] = []
        self._key_rects: list[tuple[str, str, str, Rect]] = []

        self._request(force=False)
        if not self.url:
            # Blank home/new-tab: show the address keyboard immediately.
            self._open_keyboard(fresh=True)

    # -- scene interface ---------------------------------------------------
    @property
    def regions(self) -> tuple[Region, ...]:
        return self._regions

    def plan(self, transition: int) -> ScenePlan:
        return ScenePlan(key=self.key, slot=1, regions=self._regions, inset=self.config.active_inset, transition=transition)

    def take_action(self) -> str | None:
        act, self._pending_action = self._pending_action, None
        return act

    # -- loader / tabs -----------------------------------------------------
    def _tab_title(self, url: str) -> str:
        return _domain(url) or "new tab"

    def _can_back(self) -> bool:
        if not (0 <= self._active_tab < len(self._tabs)):
            return False
        tab = self._tabs[self._active_tab]
        return int(tab.get("hist_idx", 0)) > 0

    def _can_forward(self) -> bool:
        if not (0 <= self._active_tab < len(self._tabs)):
            return False
        tab = self._tabs[self._active_tab]
        hist = tab.get("history") or []
        return int(tab.get("hist_idx", 0)) + 1 < len(hist)

    def _request(self, *, force: bool) -> None:
        if not self.url:
            self._state = PageSnapshot("", "idle")
            self._surface = None
            return
        if self.loader is None:
            self._state = PageSnapshot(self.url, "error", error="Browser engine is unavailable")
            return
        try:
            self._request_id = self.loader.request(self.url, force=force)
        except Exception as exc:
            self._state = PageSnapshot(self.url, "error", error=f"{type(exc).__name__}: {exc}")
            return
        self._state = PageSnapshot(self.url, "loading", self._request_id)
        self._scroll = self._target = 0.0
        self._velocity = 0.0
        self._loaded_at = None

    def retry(self) -> None:
        if self._keyboard_open:
            self._commit_address()
            return
        self._request(force=True)

    def _navigate_to(self, url: str, *, record: bool = True) -> None:
        url = str(url or "").strip()
        if not url:
            return
        self.url = url
        if not (0 <= self._active_tab < len(self._tabs)):
            self._tabs.append({"url": url, "title": self._tab_title(url),
                               "history": [url], "hist_idx": 0})
            self._active_tab = len(self._tabs) - 1
        tab = self._tabs[self._active_tab]
        hist = list(tab.get("history") or [tab.get("url") or ""])
        idx = max(0, min(len(hist) - 1, int(tab.get("hist_idx", len(hist) - 1))))
        if record:
            hist = hist[:idx + 1]
            if hist == [""]:
                hist = [url]
                idx = 0
            elif hist and hist[-1] == url:
                idx = len(hist) - 1
            else:
                hist.append(url)
                idx = len(hist) - 1
        else:
            hist[idx] = url
        tab["url"] = url
        tab["title"] = self._tab_title(url)
        tab["history"] = hist
        tab["hist_idx"] = idx
        self._surface = None
        self._img_w = self._img_h = 0
        self._max_scroll = 0.0
        self._scroll = self._target = self._velocity = 0.0
        self._request(force=False)
        self._close_keyboard()
        self._tabs_open = False

    def _history_step(self, delta: int) -> bool:
        if not (0 <= self._active_tab < len(self._tabs)):
            return False
        tab = self._tabs[self._active_tab]
        hist = tab.get("history") or [self.url]
        idx = int(tab.get("hist_idx", len(hist) - 1))
        nidx = idx + delta
        if nidx < 0 or nidx >= len(hist):
            return False
        tab["hist_idx"] = nidx
        url = str(hist[nidx] or "")
        tab["url"] = url
        tab["title"] = self._tab_title(url) if url else "new tab"
        self.url = url
        self._surface = None
        self._img_w = self._img_h = 0
        self._max_scroll = 0.0
        self._scroll = self._target = self._velocity = 0.0
        self._tabs_open = False
        if not url:
            self._state = PageSnapshot("", "idle")
            self._request_id = 0
            self._close_keyboard()
            self._open_keyboard(fresh=True)
        else:
            self._close_keyboard()
            self._request(force=False)
        return True

    def _select_tab(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._tabs):
            return
        self._active_tab = idx
        tab = self._tabs[idx]
        hist = tab.setdefault("history", [tab.get("url") or ""])
        hidx = max(0, min(len(hist) - 1, int(tab.get("hist_idx", len(hist) - 1))))
        tab["hist_idx"] = hidx
        self.url = str(hist[hidx] or "") if hist else ""
        tab["url"] = self.url
        self._surface = None
        self._img_w = self._img_h = 0
        self._max_scroll = 0.0
        self._scroll = self._target = self._velocity = 0.0
        self._tabs_open = False
        if not self.url:
            self._state = PageSnapshot("", "idle")
            self._request_id = 0
            self._open_keyboard(fresh=True)
            return
        self._close_keyboard()
        self._request(force=False)

    def _close_tab(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._tabs):
            return
        self._tabs.pop(idx)
        if not self._tabs:
            self._pending_action = "back"
            return
        if idx < self._active_tab:
            self._active_tab -= 1
        elif idx == self._active_tab:
            new_idx = min(idx, len(self._tabs) - 1)
            self._tabs_open = False
            if self._tabs:
                self._select_tab(new_idx)
            else:
                self.url = ""
                self._state = PageSnapshot("", "idle")

    def _new_tab(self) -> None:
        if len(self._tabs) >= 6:
            self._tabs.pop()
        self._tabs.append({"url": "", "title": "new tab", "history": [""], "hist_idx": 0})
        self._active_tab = len(self._tabs) - 1
        self.url = ""
        self._surface = None
        self._img_w = self._img_h = 0
        self._max_scroll = 0.0
        self._state = PageSnapshot("", "idle")
        self._tabs_open = False
        self._open_keyboard(fresh=True)

    # -- keyboard state ----------------------------------------------------
    def _hit_text_field(self, x: float, y: float) -> bool:
        """True when (x, y) lands on a detected DOM text field in the webpage."""
        c = self._content
        if self._state.status != "ready" or not self._state.fields:
            return False
        if not c.contains(x, y):
            return False
        img_w = float(self._img_w or self._state.width or c.w)
        scale = img_w / max(1.0, float(c.w))
        px = (x - c.x) * scale
        py = (y - c.y + self._scroll) * scale
        for fx, fy, fw, fh in self._state.fields:
            if fx - 6.0 <= px <= fx + fw + 6.0 and fy - 6.0 <= py <= fy + fh + 6.0:
                return True
        return False

    def _open_keyboard(self, fresh: bool = True, initial: str | None = None) -> None:
        self._edit_text = (self.url if self.url else "") if initial is None else str(initial)
        self._edit_fresh = bool(self._edit_text) and fresh
        self._edit_layer = "abc"
        self._edit_shift = False
        self._keyboard_open = True
        self._tabs_open = False
        self._edit_caret = 0.0
        self._compute_keys()

    def _close_keyboard(self) -> None:
        self._keyboard_open = False
        self._edit_fresh = False
        self._pressed_key = None

    def _normalise_url(self, text: str) -> str:
        return normalise_url(text)

    def _commit_address(self) -> None:
        url = self._normalise_url(self._edit_text)
        if not url:
            self._close_keyboard()
            return
        self._close_keyboard()
        self._navigate_to(url)

    def _apply_key(self, key: str) -> None:
        if key == "hide":
            self._close_keyboard()
            return
        if key == "shift":
            self._edit_shift = not self._edit_shift
            self._compute_keys()
            return
        if key == "sym":
            self._edit_layer = "123"
            self._edit_shift = False
            self._compute_keys()
            return
        if key == "abc":
            self._edit_layer = "abc"
            self._compute_keys()
            return
        if key == "del":
            if self._edit_fresh:
                self._edit_text = ""
                self._edit_fresh = False
            else:
                self._edit_text = self._edit_text[:-1]
            return
        if key == "go":
            self._commit_address()
            return
        if key == "space":
            ch = " "
        elif len(key) == 1:
            ch = key.upper() if (self._edit_layer == "abc" and self._edit_shift and key.isalpha()) else key
        else:
            return
        if self._edit_fresh:
            self._edit_text = ch
            self._edit_fresh = False
        else:
            self._edit_text += ch
        if self._edit_layer == "abc" and key.isalpha():
            self._edit_shift = False

    def _key_layout(self) -> list[list[tuple[str, str, float, str]]]:
        """Rows of (key_id, label, weight, kind)."""
        if self._edit_layer == "123":
            return [
                [(c, c, 1.0, "normal") for c in "1234567890"],
                [(c, c, 1.0, "normal") for c in ["-", "/", ":", ";", "(", ")", "$", "&", "@", '"']],
                [(".", ".", 1.0, "normal"), (",", ",", 1.0, "normal"), ("_", "_", 1.0, "normal"),
                 ("?", "?", 1.0, "normal"), ("!", "!", 1.0, "normal"), ("'", "'", 1.0, "normal"),
                 ("+", "+", 1.0, "normal"), ("=", "=", 1.0, "normal"), ("%", "%", 1.0, "normal"),
                 ("del", "del", 1.5, "special")],
                [("abc", "abc", 1.5, "special"), ("#", "#", 1.0, "normal"), ("space", "space", 4.0, "normal"),
                 ("~", "~", 1.0, "normal"), ("go", "go", 2.5, "go")],
            ]
        upper = self._edit_shift
        row0 = [(c, c.upper() if upper else c, 1.0, "normal") for c in "qwertyuiop"]
        row1 = [(c, c.upper() if upper else c, 1.0, "normal") for c in "asdfghjkl"]
        row2 = [("shift", "shift", 1.4, "special")] + [
            (c, c.upper() if upper else c, 1.0, "normal") for c in "zxcvbnm"
        ] + [("del", "del", 1.6, "special")]
        row3 = [("sym", "123", 1.4, "special"), ("/", "/", 1.0, "normal"),
                ("space", "space", 4.2, "normal"), (".", ".", 1.0, "normal"),
                ("go", "go", 2.4, "go")]
        return [row0, row1, row2, row3]

    def _compute_keys(self) -> None:
        self._key_rects = []
        if not self._keyboard_open:
            return
        rows = self._key_layout()
        r = self._kbd_rect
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
                self._key_rects.append((kid, label, kind, Rect(int(round(x)), int(round(y)),
                                                               int(round(kw)), int(round(key_h)))))
                x += kw + gap

    def _find_key(self, x: float, y: float) -> str | None:
        for kid, label, kind, rect in self._key_rects:
            if rect.contains(x, y):
                return kid
        return None

    # -- chrome geometry ---------------------------------------------------
    @property
    def _back_rect(self) -> Rect:
        # Hit boxes span the whole app bar, including the panel's left/bottom edges.
        return Rect(self.rect.x, self._bar.y, 58, BAR_H)

    @property
    def _forward_rect(self) -> Rect:
        return Rect(self.rect.x + 58, self._bar.y, 56, BAR_H)

    @property
    def _home_btn_rect(self) -> Rect:
        return Rect(self.rect.x + 114, self._bar.y, 58, BAR_H)

    @property
    def _tabs_btn_rect(self) -> Rect:
        return Rect(self.rect.right - 64, self._bar.y, 64, BAR_H)

    @property
    def _refresh_btn_rect(self) -> Rect:
        return Rect(self.rect.right - 116, self._bar.y, 52, BAR_H)

    @property
    def _kbd_btn_rect(self) -> Rect:
        return Rect(self.rect.right - 166, self._bar.y, 50, BAR_H)

    @property
    def _address_rect(self) -> Rect:
        return Rect(self.rect.x + 214, self._bar.y + 13, self.rect.w - 214 - 180, 48)

    @property
    def _address_hit_rect(self) -> Rect:
        return Rect(self._address_rect.x, self._bar.y, self._address_rect.w, BAR_H)

    @property
    def _hide_kbd_rect(self) -> Rect:
        return Rect(self._edit_rect.right - 48, self._edit_rect.y + 4, 44, EDIT_H - 8)

    def _tabs_plus_rect(self) -> Rect:
        return Rect(self._tabs_panel.right - 104, self._tabs_panel.y + 10, 44, 40)

    def _tabs_more_rect(self) -> Rect:
        return Rect(self._tabs_panel.right - 56, self._tabs_panel.y + 10, 44, 40)

    def _tab_card_rects(self) -> list[tuple[int, Rect, Rect]]:
        """(tab_index, card_rect, close_rect) for visible tabs."""
        out: list[tuple[int, Rect, Rect]] = []
        n = min(len(self._tabs), 6)
        if n <= 0:
            return out
        panel = self._tabs_panel
        margin = 20.0
        gap = 10.0
        cw = min(190.0, (panel.w - 2 * margin - gap * (n - 1)) / n)
        top = panel.y + 46.0
        ch = 152.0
        for i in range(n):
            cx = int(panel.x + margin + i * (cw + gap))
            card = Rect(cx, int(top), int(cw), int(ch))
            close = Rect(card.right - 30, card.bottom - 32, 26, 28)
            out.append((i, card, close))
        return out

    def _retry_rect(self) -> Rect:
        c = self._content
        w, h = 148, 40
        return Rect(int(c.x + (c.w - w) / 2), int(c.y + c.h * 0.62), w, h)

    # -- drawing helpers ---------------------------------------------------
    def _clock(self, now: float) -> float:
        if self._born is None:
            self._born = now
        return now - self._born

    def _circle_icon(self, ctx, cx: float, cy: float, r: float, glyph: str, *, pressed: bool = False,
                     alpha: float = 0.94) -> None:
        ctx.save()
        ctx.new_path()
        if pressed:
            ctx.set_source_rgba(1, 1, 1, 0.14)
            ctx.arc(cx, cy, r + 4, 0, 6.2832)
            ctx.fill()
        ctx.set_source_rgba(1, 1, 1, alpha * 0.88)
        ctx.set_line_width(1.8)
        ctx.arc(cx, cy, r, 0, 6.2832)
        ctx.stroke()
        if glyph == "back":
            icons.back_arrow(ctx, cx, cy, 13, WHITE, alpha, width=2.4)
        elif glyph == "forward":
            ctx.translate(cx, cy)
            ctx.rotate(math.pi)
            icons.back_arrow(ctx, 0, 0, 13, WHITE, alpha, width=2.4)
        elif glyph == "home":
            ctx.set_line_width(2.0)
            ctx.set_line_join(cairo.LINE_JOIN_ROUND)
            ctx.set_source_rgba(1, 1, 1, alpha)
            ctx.move_to(cx, cy - 9)
            ctx.line_to(cx + 8.5, cy - 1.5)
            ctx.line_to(cx + 6.0, cy - 1.5)
            ctx.line_to(cx + 6.0, cy + 8.0)
            ctx.line_to(cx - 6.0, cy + 8.0)
            ctx.line_to(cx - 6.0, cy - 1.5)
            ctx.line_to(cx - 8.5, cy - 1.5)
            ctx.close_path()
            ctx.stroke()
            ctx.move_to(cx - 2.0, cy + 8.0)
            ctx.line_to(cx - 2.0, cy + 2.0)
            ctx.line_to(cx + 2.0, cy + 2.0)
            ctx.line_to(cx + 2.0, cy + 8.0)
            ctx.stroke()
        elif glyph == "refresh":
            icons.refresh(ctx, cx, cy, 15, WHITE, alpha, width=2.0)
        elif glyph == "tabs":
            ctx.set_line_width(1.9)
            ctx.set_source_rgba(1, 1, 1, alpha)
            ctx.rectangle(cx - 8, cy - 6, 11, 9)
            ctx.stroke()
            ctx.rectangle(cx - 4, cy - 2, 11, 9)
            ctx.stroke()
        elif glyph == "keyboard":
            ctx.set_line_width(1.9)
            ctx.set_source_rgba(1, 1, 1, alpha)
            ctx.rectangle(cx - 9, cy - 6, 18, 12)
            ctx.stroke()
            for dx in (-5, -1, 3, 7):
                ctx.move_to(cx + dx, cy - 2)
                ctx.line_to(cx + dx + 1, cy - 2)
                ctx.stroke()
            ctx.move_to(cx - 5, cy + 3)
            ctx.line_to(cx + 5, cy + 3)
            ctx.stroke()
        elif glyph == "plus":
            ctx.set_line_width(2.3)
            ctx.set_source_rgba(1, 1, 1, alpha)
            ctx.move_to(cx - 7, cy)
            ctx.line_to(cx + 7, cy)
            ctx.move_to(cx, cy - 7)
            ctx.line_to(cx, cy + 7)
            ctx.stroke()
        elif glyph == "ellipsis":
            ctx.set_source_rgba(1, 1, 1, alpha)
            for dx in (-6, 0, 6):
                ctx.arc(cx + dx, cy, 1.6, 0, 6.2832)
                ctx.fill()
        elif glyph == "close":
            ctx.set_line_width(2.2)
            ctx.set_source_rgba(1, 1, 1, alpha)
            ctx.move_to(cx - 6, cy - 6)
            ctx.line_to(cx + 6, cy + 6)
            ctx.move_to(cx + 6, cy - 6)
            ctx.line_to(cx - 6, cy + 6)
            ctx.stroke()
        ctx.restore()

    def _fit_url(self, ctx, text: str, max_w: float, size: float = 14.0) -> str:
        key = (text, max_w, size)
        if self._url_cache is not None and self._url_cache[0] == key:
            return self._url_cache[1]
        if T.text_width(ctx, text, "semibold", size) <= max_w:
            out = text
        else:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if T.text_width(ctx, text[:mid].rstrip() + "…", "semibold", size) <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            out = (text[:max(1, lo)].rstrip() or text[:1]) + "…"
        self._url_cache = (key, out)
        return out

    def _fit_edit_tail(self, ctx, text: str, max_w: float, size: float = 15.0) -> tuple[str, float]:
        """Return visible tail of the edited URL plus text width."""
        if T.text_width(ctx, text, "semibold", size) <= max_w:
            return text, T.text_width(ctx, text, "semibold", size)
        lo = 0
        hi = len(text)
        while lo < hi:
            mid = (lo + hi) // 2
            if T.text_width(ctx, text[mid:], "semibold", size) <= max_w:
                hi = mid
            else:
                lo = mid + 1
        vis = "…" + text[max(0, lo - 1):]
        return vis, T.text_width(ctx, vis, "semibold", size)

    # -- page rendering ----------------------------------------------------
    def _draw_loading(self, ctx, now: float) -> None:
        c = self._content
        fill_rect(ctx, c.x, c.y, c.w, c.h, PAGE_BG)
        cx = c.x + c.w / 2.0
        cy = c.y + c.h * 0.42
        sq = 84
        sx, sy = cx - sq / 2.0, cy - sq / 2.0
        draw_browser_logo(ctx, cx, sy + sq / 2.0, sq)
        dom = _domain(self.url) if self.url else "new tab"
        T.draw_text(ctx, cx, sy + sq + 48, dom, "semibold", 24, DARK_TEXT, 0.94, align="center")
        T.draw_text(ctx, cx, sy + sq + 74, "waiting for site…" if self.url else "type an address…",
                    "semibold", 13.5, GREY_TEXT, 0.9, align="center")
        rail_w = 250.0
        rx = cx - rail_w / 2.0
        ry = sy + sq + 102
        fill_rect(ctx, rx, ry, rail_w, 2, (0.86, 0.86, 0.86))
        phase = (now * 0.62) % 1.0
        for i in range(5):
            p = (phase + i * 0.055) % 1.15
            if p > 1.0:
                continue
            fill_rect(ctx, rx + p * (rail_w - 18) + 2, ry - 3, 18, 8, self.accent, 0.96)
        T.draw_text(ctx, cx, ry + 42, "loading page · drag to scroll once it opens", "semibold", 10.5,
                    GREY_TEXT, 0.72, tracking=0.8, align="center")

    def _draw_error(self, ctx, msg: str) -> None:
        c = self._content
        fill_rect(ctx, c.x, c.y, c.w, c.h, PAGE_BG)
        cx = c.x + c.w / 2.0
        top = c.y
        sq = 78
        sx, sy = cx - sq / 2.0, top + c.h * 0.22
        draw_browser_logo(ctx, cx, sy + sq / 2.0, sq)
        T.draw_text(ctx, cx, sy + sq + 52, "This page can’t be displayed", "semibold", 25, DARK_TEXT, 0.95, align="center")
        detail = (msg or "The page did not load.").strip()
        if len(detail) > 110:
            detail = detail[:109] + "…"
        T.draw_text(ctx, cx, sy + sq + 80, detail, "semibold", 12.5, GREY_TEXT, 0.86, align="center")
        rr = self._retry_rect()
        fill_rect(ctx, rr.x, rr.y, rr.w, rr.h, self.accent, 0.98)
        T.draw_text(ctx, rr.x + rr.w / 2.0, rr.y + 25.5, "retry", "semibold", 13, WHITE, 0.98, tracking=1.4, align="center")

    def _draw_page(self, ctx, now: float, enter: float) -> None:
        c = self._content
        fill_rect(ctx, c.x, c.y, c.w, c.h, PAGE_BG)
        if self._surface is not None:
            ctx.save()
            ctx.rectangle(c.x, c.y, c.w, c.h)
            ctx.clip()
            # Subtle Windows 8 page-enter lift for tab switches/reloads.
            if self._page_changed_at is not None:
                pe = ease_out_cubic(clamp((now - self._page_changed_at) / 0.26))
                if pe < 1.0:
                    ctx.translate((1.0 - pe) * 26.0, 0.0)
            ctx.set_source_rgb(1.0, 1.0, 1.0)
            ctx.paint()
            ctx.set_source_surface(self._surface, c.x, c.y - self._scroll)
            ctx.paint()
            ctx.restore()
            if self._max_scroll > 0.5:
                track_h = c.h - 16
                frac = c.h / max(1.0, self._img_h)
                thumb_h = max(28.0, track_h * frac)
                pos = self._scroll / self._max_scroll
                ty = c.y + 8 + pos * (track_h - thumb_h)
                fill_rect(ctx, c.right - 5, c.y + 8, 3, track_h, (0.0, 0.0, 0.0), 0.12)
                fill_rect(ctx, c.right - 5, ty, 3, thumb_h, self.accent, 0.85)
            if self._loaded_at is not None and now - self._loaded_at < 2.6 and self._max_scroll > 0.5:
                hint = "drag to scroll"
                tw = T.text_width(ctx, hint, "semibold", 10, 1.1)
                alpha = clamp(1.0 - max(0.0, now - self._loaded_at - 1.8) / 0.8)
                fill_rect(ctx, c.right - tw - 40, c.bottom - 38, tw + 26, 26, (0.0, 0.0, 0.0), 0.55 * alpha)
                T.draw_text(ctx, c.right - 27, c.bottom - 20.5, hint, "semibold", 10, WHITE, 0.94 * alpha,
                            tracking=1.1, align="right")
        elif self._state.status == "error":
            self._draw_error(ctx, self._state.error)
        elif not self.url:
            # Blank new-tab page.
            fill_rect(ctx, c.x, c.y, c.w, c.h, PAGE_BG)
            cx = c.x + c.w / 2.0
            draw_browser_emblem(ctx, cx, c.y + 126, 132.0,
                                ink=(0.42, 0.63, 0.92), orbit=(0.66, 0.82, 0.97))
            T.draw_text(ctx, cx, c.y + 225, "new tab", "semibold", 25, (0.32, 0.36, 0.40), 0.95, align="center")
            T.draw_text(ctx, cx, c.y + 254, "tap the address bar or use the keyboard button to type a url",
                        "semibold", 12.5, GREY_TEXT, 0.8, align="center")
        else:
            self._draw_loading(ctx, now)

    # -- app bar -----------------------------------------------------------
    def _draw_appbar(self, ctx) -> None:
        b = self._bar
        fill_rect(ctx, b.x, b.y, b.w, b.h, APPBAR_BG)
        fill_rect(ctx, b.x, b.y, b.w, 1, APPBAR_LINE)
        cy = b.y + b.h / 2.0
        back_active = self.exit_on_back or self._tabs_open or self._can_back()
        self._circle_icon(ctx, b.x + 34, cy, 17, "back",
                          pressed=self._pressed_action == "back",
                          alpha=0.94 if back_active else 0.30)
        self._circle_icon(ctx, b.x + 88, cy, 17, "forward",
                          pressed=self._pressed_action == "forward",
                          alpha=0.94 if self._can_forward() else 0.30)
        self._circle_icon(ctx, b.x + 142, cy, 17, "home",
                          pressed=self._pressed_action == "home")
        # Browser favicon tile.
        fx, fy = b.x + 180, cy - 12
        draw_browser_logo(ctx, fx + 12, fy + 12, 24)
        # Address bar (dark field with URL text; tap to edit).
        ar = self._address_rect
        pressed = self._pressed_action == "address"
        fill_rect(ctx, ar.x, ar.y, ar.w, ar.h, (0.20, 0.20, 0.20) if not pressed else (0.27, 0.27, 0.27))
        ctx.set_source_rgba(1, 1, 1, 0.20)
        ctx.set_line_width(1.0)
        ctx.rectangle(ar.x + 0.5, ar.y + 0.5, ar.w - 1, ar.h - 1)
        ctx.stroke()
        url = self.url if self.url else "search or enter address"
        size = 14.0
        txt = self._fit_url(ctx, url, ar.w - 24, size)
        T.draw_text(ctx, ar.x + 12, ar.y + 30.5, txt, "semibold", size, WHITE,
                    0.92 if self.url else 0.52)
        # Right-side circular controls.
        for key, cx, glyph in (
            ("tabs", self.rect.right - 36, "tabs"),
            ("refresh", self.rect.right - 90, "refresh"),
            ("keyboard", self.rect.right - 144, "keyboard"),
        ):
            pressed = self._pressed_action == key or (key == "tabs" and self._tabs_open)
            self._circle_icon(ctx, cx, cy, 17, glyph, pressed=pressed,
                              alpha=1.0 if pressed else 0.94)

    # -- tabs gallery ------------------------------------------------------
    def _draw_tabs_panel(self, ctx, now: float) -> None:
        ease = ease_out_cubic(clamp(self._tabs_anim))
        if ease <= 0.001:
            return
        # Dim the webpage behind the app bar like Windows 8 IE.
        c = self._content
        fill_rect(ctx, c.x, c.y, c.w, c.h, (0.0, 0.0, 0.0), 0.46 * ease)
        panel = self._tabs_panel
        off = (1.0 - ease) * TABS_H
        ctx.save()
        ctx.translate(0, off)
        fill_rect(ctx, panel.x, panel.y, panel.w, panel.h, (0.105, 0.105, 0.105), 0.97 * ease)
        fill_rect(ctx, panel.x, panel.y, panel.w, 1, APPBAR_LINE, ease)
        T.draw_text(ctx, panel.x + 24, panel.y + 32, "tabs", "semibold", 20, WHITE, 0.96 * ease)
        self._circle_icon(ctx, panel.right - 82, panel.y + 31, 15, "plus",
                          pressed=self._pressed_action == "new_tab", alpha=0.92 * ease)
        self._circle_icon(ctx, panel.right - 36, panel.y + 31, 15, "ellipsis",
                          pressed=self._pressed_action == "tabs_more", alpha=0.92 * ease)
        for idx, card, close in self._tab_card_rects():
            tab = self._tabs[idx]
            active = idx == self._active_tab
            pressed = self._pressed_action == f"tab:{idx}"
            fill_rect(ctx, card.x, card.y, card.w, card.h, (0.20, 0.20, 0.20), 0.96 * ease)
            if active or pressed:
                ctx.set_source_rgba(self.accent[0], self.accent[1], self.accent[2], (1.0 if active else 0.55) * ease)
                ctx.set_line_width(3.0 if active else 2.0)
                ctx.rectangle(card.x + 1.5, card.y + 1.5, card.w - 3, card.h - 3)
                ctx.stroke()
            preview = Rect(card.x + 4, card.y + 4, card.w - 8, card.h - 42)
            fill_rect(ctx, preview.x, preview.y, preview.w, preview.h, (0.92, 0.92, 0.92), ease)
            if active and self._surface is not None and self._img_w > 0 and self._img_h > 0:
                # Show the top of the page screenshot, scaled uniformly like a
                # Windows 8 live tab thumbnail.
                scale = preview.w / self._img_w
                ctx.save()
                ctx.rectangle(preview.x, preview.y, preview.w, preview.h)
                ctx.clip()
                ctx.translate(preview.x, preview.y)
                ctx.scale(scale, scale)
                ctx.set_source_surface(self._surface, 0, 0)
                ctx.get_source().set_filter(cairo.FILTER_GOOD)
                ctx.paint()
                ctx.restore()
            elif active and self._state.status == "loading":
                fill_rect(ctx, preview.x, preview.y, preview.w, preview.h, self.accent, 0.9 * ease)
                draw_browser_logo(ctx, preview.x + preview.w / 2, preview.y + preview.h / 2,
                                  min(preview.w, preview.h) - 14)
            else:
                # Unopened sibling story: Metro-style text card.
                fill_rect(ctx, preview.x, preview.y, preview.w, preview.h, (0.97, 0.97, 0.97), ease)
                fill_rect(ctx, preview.x, preview.y, 5, preview.h, self.accent, 0.75 * ease)
                tt, tl = T.fit_wrap(ctx, tab["title"], "bold", 13.5, preview.w - 22, preview.h - 16,
                                    max_lines=4, min_size=8.5, line_height=1.16)
                yy = preview.y + 10
                for ln in tl[:4]:
                    T.draw_text(ctx, preview.x + 13, yy + tt * 0.84, ln, "bold", tt, DARK_TEXT, 0.9 * ease)
                    yy += tt * 1.16
                T.draw_text(ctx, preview.x + 13, preview.bottom - 10, _domain(tab["url"]) or "new tab",
                            "semibold", 9.0, GREY_TEXT, 0.75 * ease)
            # Title strip.
            label = _short_title(tab["title"], 24 if card.w > 150 else 18)
            lsize = T.fit_size(ctx, label, "semibold", 12.5, card.w - 40, 8.5)
            T.draw_text(ctx, card.x + 10, card.bottom - 13, label, "semibold", lsize, WHITE, 0.95 * ease)
            # Close X hit region.
            if pressed:
                pass
            ctx.set_source_rgba(1, 1, 1, 0.62 * ease)
            ctx.set_line_width(1.8)
            cxx, cyy = close.x + close.w / 2, close.y + close.h / 2
            ctx.move_to(cxx - 4.5, cyy - 4.5)
            ctx.line_to(cxx + 4.5, cyy + 4.5)
            ctx.move_to(cxx + 4.5, cyy - 4.5)
            ctx.line_to(cxx - 4.5, cyy + 4.5)
            ctx.stroke()
        ctx.restore()

    # -- keyboard ----------------------------------------------------------
    def _draw_keyboard(self, ctx, now: float) -> None:
        ease = ease_out_cubic(clamp(self._kbd_anim))
        if ease <= 0.001:
            return
        off = (1.0 - ease) * (KBD_H + EDIT_H)
        # Dim the page behind keyboard.
        c = self._content
        fill_rect(ctx, c.x, c.y, c.w, c.h, (0.0, 0.0, 0.0), 0.30 * ease)
        ctx.save()
        ctx.translate(0, off)
        # Edit strip above keys.
        er = self._edit_rect
        fill_rect(ctx, er.x, er.y, er.w, er.h, EDIT_BG, 0.98 * ease)
        fill_rect(ctx, er.x, er.y, er.w, 1, APPBAR_LINE, ease)
        max_w = er.w - 86
        tx = er.x + 18
        if self._edit_text:
            vis, vw = self._fit_edit_tail(ctx, self._edit_text, max_w)
            if self._edit_fresh:
                # Selected URL text highlight like a desktop address bar.
                fill_rect(ctx, tx - 4, er.y + 9, vw + 8, er.h - 18, self.accent, 0.65 * ease)
            T.draw_text(ctx, tx, er.y + 29.5, vis, "semibold", 15, WHITE, 0.95 * ease)
            if self._edit_fresh or (now % 1.0) < 0.62:
                fill_rect(ctx, tx + vw + 3, er.y + 11, 2, er.h - 22, WHITE, 0.9 * ease)
        else:
            T.draw_text(ctx, tx, er.y + 29.5, "search or enter address", "semibold", 15,
                        WHITE, 0.42 * ease)
        self._circle_icon(ctx, self._hide_kbd_rect.x + 22, er.y + EDIT_H / 2.0, 14, "close",
                          pressed=self._pressed_action == "hide_kbd", alpha=0.86 * ease)
        # Keyboard panel.
        kr = self._kbd_rect
        fill_rect(ctx, kr.x, kr.y, kr.w, kr.h, (0.13, 0.13, 0.13), 0.99 * ease)
        fill_rect(ctx, kr.x, kr.y, kr.w, 1, (0.30, 0.30, 0.30), ease)
        cw = self._edit_rect
        for kid, label, kind, rect in self._key_rects:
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
                base = (0.28, 0.48, 0.72) if kind == "go" else (0.42, 0.42, 0.42)
            fill_rect(ctx, rect.x, rect.y, rect.w, rect.h, base, alpha * ease)
            # Subtle Metro key bottom edge.
            if not pressed:
                fill_rect(ctx, rect.x, rect.bottom - 2, rect.w, 2, (0.0, 0.0, 0.0), 0.25 * ease)
            if kid == "shift":
                # Draw an up-arrow glyph + SHIFT label.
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
                T.draw_text(ctx, rect.x + rect.w * 0.48, rect.y + 28, "shift",
                            "semibold", 9.5, col, (1.0 if self._edit_shift else 0.86) * ease, tracking=0.8)
                if self._edit_shift:
                    fill_rect(ctx, rect.x, rect.bottom - 4, rect.w, 4, self.accent, 0.95 * ease)
            elif kid == "del":
                lsize = T.fit_size(ctx, label, "semibold", 12.5, rect.w - 12, 8)
                T.draw_text(ctx, rect.x + rect.w / 2, rect.y + 27.5, label, "semibold", lsize, col,
                            0.95 * ease, tracking=0.8, align="center")
            elif kid == "space":
                T.draw_text(ctx, rect.x + rect.w / 2, rect.y + 27.5, "space", "semibold", 10.0, col,
                            0.72 * ease, tracking=2.0, align="center")
            else:
                size = 17.5 if len(label) == 1 else 12.5
                T.draw_text(ctx, rect.x + rect.w / 2, rect.y + 29.0, label, "semibold", size, col,
                            0.98 * ease, align="center", tracking=0.9 if len(label) > 1 else 0.0)
        ctx.restore()

    def _draw_launch(self, ctx, elapsed: float) -> None:
        if elapsed >= LAUNCH_S:
            return
        r = self.rect
        cx, cy = r.x + r.w / 2.0, r.y + r.h / 2.0
        if elapsed < SPLASH_HOLD:
            # IE blue launch tile + white Metro "e" that settles in.
            p = clamp(elapsed / SPLASH_HOLD)
            e = ease_out_cubic(p)
            fill_rect(ctx, r.x, r.y, r.w, r.h, self.accent)
            ctx.save()
            ctx.translate(cx, cy)
            ctx.scale(1.16 - 0.20 * e, 1.16 - 0.20 * e)
            draw_browser_emblem(ctx, 0, 0, 190.0, ink=WHITE, orbit=(0.55, 0.86, 1.0),
                                ink_alpha=0.96, orbit_alpha=0.94)
            ctx.restore()
            return
        # Fade the tile + browser mark away while the page and app bar slide in.
        fade = clamp((elapsed - SPLASH_HOLD) / (LAUNCH_S - SPLASH_HOLD))
        f = ease_in_out_cubic(fade)
        alpha = 1.0 - f
        fill_rect(ctx, r.x, r.y, r.w, r.h, self.accent, alpha)
        ctx.save()
        ctx.translate(cx, cy)
        scale = 1.08 + 0.14 * f
        ctx.scale(scale, scale)
        draw_browser_emblem(ctx, 0, 0, 190.0, ink=WHITE, orbit=(0.55, 0.86, 1.0),
                            ink_alpha=0.96 * alpha, orbit_alpha=0.94 * alpha)
        ctx.restore()

    # -- frame -------------------------------------------------------------
    def frame(self, ctx: cairo.Context, state, now: float, dirty: set[str], **_kw) -> None:
        dt = 1 / 60.0 if self._last_now is None else max(0.0, min(0.1, now - self._last_now))
        self._last_now = now
        elapsed = self._clock(now)
        self._poll_loader(now)
        # Overlay animation progress.
        tabs_target = 1.0 if self._tabs_open else 0.0
        self._tabs_anim = self._tabs_anim + (tabs_target - self._tabs_anim) * min(1.0, dt * 12.0)
        if abs(tabs_target - self._tabs_anim) < 0.002:
            self._tabs_anim = tabs_target
        kbd_target = 1.0 if self._keyboard_open else 0.0
        self._kbd_anim = self._kbd_anim + (kbd_target - self._kbd_anim) * min(1.0, dt * 14.0)
        if abs(kbd_target - self._kbd_anim) < 0.002:
            self._kbd_anim = kbd_target
        if self._keyboard_open or self._kbd_anim > 0.001:
            self._compute_keys()
        else:
            self._key_rects = []
        # Scroll motion.
        if self._state.status == "ready":
            if not self._dragging and abs(self._velocity) > 4.0:
                self._target = clamp(self._target + self._velocity * dt, 0.0, self._max_scroll)
                self._velocity *= math.exp(-5.5 * dt)
                if abs(self._velocity) < 4.0:
                    self._velocity = 0.0
            tau = 0.012 if self._dragging else 0.045
            self._scroll = clamp(damp(self._scroll, self._target, dt, tau), 0.0, self._max_scroll)
        # Background + page with Metro launch entrance.
        draw_page_background(ctx, self.config, self.config.width, self.config.height)
        ctx.save()
        ctx.rectangle(self.rect.x, self.rect.y, self.rect.w, self.rect.h)
        ctx.clip()
        enter = ease_out_cubic(clamp((elapsed - ENTER_START) / ENTER_S))
        ctx.save()
        ox = (1.0 - enter) * 26.0
        oy = (1.0 - enter) * 14.0
        ctx.translate(ox, oy)
        self._draw_page(ctx, now, enter)
        ctx.restore()
        # Tabs dim/panel (behind app bar).
        if self._tabs_anim > 0.001 and self._kbd_anim <= 0.01:
            self._draw_tabs_panel(ctx, now)
        # App bar slides up on launch.
        bar_off = (1.0 - enter) * BAR_H
        if not self._keyboard_open or self._kbd_anim < 0.999:
            ctx.save()
            ctx.translate(0, bar_off)
            self._draw_appbar(ctx)
            ctx.restore()
        if self._keyboard_open or self._kbd_anim > 0.001:
            self._draw_keyboard(ctx, now)
        self._draw_launch(ctx, elapsed)
        ctx.restore()

    # -- loader poll -------------------------------------------------------
    def _poll_loader(self, now: float) -> None:
        if not self.url or self.loader is None:
            return
        try:
            snap = self.loader.latest(self.url)
        except Exception:
            return
        if snap is None or snap.url != self.url:
            return
        if snap.request_id and snap.request_id < self._request_id:
            return
        if snap is self._state and self._surface is not None and snap.status == "ready":
            return
        prev_status = self._state.status
        self._state = snap
        if snap.status == "ready" and snap.data and snap.width > 0 and snap.height > 0:
            self._install_image(snap)
            if prev_status != "ready":
                self._loaded_at = now
                self._page_changed_at = now
                self._scroll = self._target = 0.0
                self._velocity = 0.0

    def _install_image(self, snap: PageSnapshot) -> None:
        if self._surface is None or self._img_w != snap.width or self._img_h != snap.height or self._surface_bytes is None:
            self._surface_bytes = bytearray(snap.data)
            self._surface = cairo.ImageSurface.create_for_data(
                self._surface_bytes, cairo.FORMAT_RGB24, snap.width, snap.height, snap.width * 4)
        else:
            self._surface_bytes[:] = snap.data
            self._surface.mark_dirty()
        self._img_w, self._img_h = snap.width, snap.height
        self._max_scroll = max(0.0, float(self._img_h - self._content.h))
        self._target = clamp(self._target, 0.0, self._max_scroll)
        self._scroll = clamp(self._scroll, 0.0, self._max_scroll)

    # -- touch input -------------------------------------------------------
    def _keyboard_shifted(self) -> int:
        # During the 0.22s open animation keys are already in final positions,
        # but the panel slides up from below; hit-testing uses final layout.
        return 0

    def _target_at(self, x: float, y: float) -> str:
        if self._keyboard_open:
            if self._hide_kbd_rect.contains(x, y):
                return "hide_kbd"
            kid = self._find_key(x, y)
            if kid is not None:
                return f"key:{kid}"
            if self._kbd_rect.contains(x, y) or self._edit_rect.contains(x, y):
                return "other"
            if y < self._edit_rect.y:
                return "content" if self._state.status == "ready" else "other"
            return "other"
        # App bar controls are always reachable.
        if self._back_rect.contains(x, y):
            return "back"
        if self._forward_rect.contains(x, y):
            return "forward"
        if self._home_btn_rect.contains(x, y):
            return "home"
        if self._tabs_btn_rect.contains(x, y):
            return "tabs"
        if self._refresh_btn_rect.contains(x, y):
            return "refresh"
        if self._kbd_btn_rect.contains(x, y):
            return "keyboard"
        if self._address_hit_rect.contains(x, y):
            return "address"
        if self._tabs_open and self._tabs_anim > 0.35:
            if self._tabs_plus_rect().contains(x, y):
                return "new_tab"
            if self._tabs_more_rect().contains(x, y):
                return "tabs_more"
            for idx, card, close in self._tab_card_rects():
                if close.contains(x, y):
                    return f"tab_close:{idx}"
                if card.contains(x, y):
                    return f"tab:{idx}"
            if self._tabs_panel.contains(x, y):
                return "other"
            if self._content.contains(x, y):
                return "dismiss_tabs"
        if self._content.contains(x, y):
            return "content"
        return "other"

    def _allow_activation(self, now: float, x: float, y: float, kind: str) -> bool:
        last = self._last_activation
        if (last is not None and now - last[0] < 0.24 and last[3] == kind
                and abs(x - last[1]) < 42 and abs(y - last[2]) < 42):
            return False
        self._last_activation = (now, x, y, kind)
        return True

    def _allow_content_tap(self, now: float, x: float, y: float) -> bool:
        """Suppress a digitizer bounce/duplicate tap on the webpage content.

        The panel can report a second tap-like contact right after opening the
        field keyboard; without this debounce that bounce lands on the content
        and immediately dismisses the keyboard again.
        """
        last = self._last_content_tap
        if (last is not None and now - last[0] < 0.34
                and abs(x - last[1]) < 64 and abs(y - last[2]) < 64):
            return False
        self._last_content_tap = (now, x, y)
        return True

    def _allow_key(self, now: float, x: float, y: float, key: str) -> bool:
        last = self._last_key_activation
        if (last is not None and now - last[0] < 0.09 and last[3] == key
                and abs(x - last[1]) < 20 and abs(y - last[2]) < 20):
            return False
        self._last_key_activation = (now, x, y, key)
        return True

    def nav_back(self) -> str | None:
        """Public back action used when the browser is hosted as a device page."""
        return self._back_action()

    def _back_action(self) -> str | None:
        if self._keyboard_open:
            self._close_keyboard()
            return None
        if self._tabs_open:
            self._tabs_open = False
            return None
        if self._can_back():
            self._history_step(-1)
            return None
        return "back" if self.exit_on_back else None

    def _forward_action(self) -> None:
        if self._can_forward():
            self._history_step(1)

    def _home_action(self) -> None:
        # Home exits the browser view and returns to the WigiMod Start screen.
        self._tabs_open = False
        self._close_keyboard()
        self._pending_action = "home"

    def _start_press(self, x: float, y: float, now: float) -> None:
        target = self._target_at(x, y)
        self._press = {
            "start_x": x, "start_y": y, "last_x": x, "last_y": y, "last_t": now,
            "start_t": now, "target": target,
        }
        self._pressed_action = target
        if target.startswith("key:"):
            self._pressed_key = target[4:]
        if target == "content" and self._state.status == "ready":
            self._dragging = True
            self._drag_moved = False
            self._velocity = 0.0

    def _move_press(self, x: float, y: float, now: float) -> None:
        p = self._press
        if p is None:
            return
        dx_total = x - p["start_x"]
        dy_total = y - p["start_y"]
        target = p["target"]
        if target == "content" and self._dragging:
            if not self._drag_moved and (abs(dy_total) > 5 or abs(dx_total) > 5):
                self._drag_moved = True
            if self._drag_moved:
                dy = y - p["last_y"]
                dt = max(0.004, min(0.1, now - p["last_t"]))
                if abs(dy) > 0.0:
                    self._target = clamp(self._target - dy, 0.0, self._max_scroll)
                    inst = -dy / dt
                    self._velocity = max(-3500.0, min(3500.0, 0.55 * self._velocity + 0.45 * inst))
        if target.startswith("key:") and self._pressed_key is not None:
            # Visual feedback only: dragging off the key cancels its press.
            kx, ky = p["start_x"], p["start_y"]
            if math.hypot(x - p["start_x"], y - p["start_y"]) > 30:
                self._pressed_key = None
        p["last_x"], p["last_y"], p["last_t"] = x, y, now

    def _release(self, x: float, y: float, now: float) -> None:
        p, self._press = self._press, None
        self._pressed_action = None
        pressed_key, self._pressed_key = self._pressed_key, None
        if p is None:
            return
        lx, ly = float(p["last_x"]), float(p["last_y"])
        if -4.0 <= x <= self.config.width + 4 and -4.0 <= y <= self.config.height + 4 and (x > 0.01 or y > 0.01):
            lx, ly = float(x), float(y)
        sx, sy = float(p["start_x"]), float(p["start_y"])
        dx, dy = lx - sx, ly - sy
        dist = math.hypot(dx, dy)
        target = p["target"]
        if target.startswith("key:"):
            key = target[4:]
            if dist <= 30 and self._keyboard_open and self._allow_key(now, sx, sy, key):
                self._apply_key(key)
                # Grace period after a keyboard key: a held key's lift/bounce
                # must not immediately activate a button elsewhere (and a
                # long hold gets a slightly wider window).
                held = now - float(p.get("start_t", now))
                self._input_grace_until = max(self._input_grace_until,
                                              now + (0.26 if held >= 0.30 else 0.14))
            return
        # Cross-control grace: after a keyboard key (or another button) ignore
        # immediate bounce/double-touch on a different control.
        if target != "content" and now < self._input_grace_until:
            return
        stay = dist <= 38.0
        if target == "back":
            if stay and self._allow_activation(now, sx, sy, "back"):
                action = self._back_action()
                if action:
                    self._pending_action = action
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "forward":
            if stay and self._allow_activation(now, sx, sy, "forward"):
                self._forward_action()
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "home":
            if stay and self._allow_activation(now, sx, sy, "home"):
                self._home_action()
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "tabs":
            if stay and self._allow_activation(now, sx, sy, "tabs"):
                self._keyboard_open = False
                self._tabs_open = not self._tabs_open
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "refresh":
            if stay and self._allow_activation(now, sx, sy, "refresh"):
                self.retry()
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "keyboard":
            if stay and self._allow_activation(now, sx, sy, "keyboard"):
                if self._keyboard_open:
                    self._close_keyboard()
                else:
                    self._open_keyboard(fresh=True)
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "address":
            if stay and self._allow_activation(now, sx, sy, "address"):
                self._open_keyboard(fresh=True)
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "hide_kbd":
            if stay and self._allow_activation(now, sx, sy, "hide_kbd"):
                self._close_keyboard()
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "new_tab":
            if stay and self._allow_activation(now, sx, sy, "new_tab"):
                self._new_tab()
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "tabs_more":
            if stay and self._allow_activation(now, sx, sy, "tabs_more"):
                self._tabs_open = False
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "dismiss_tabs":
            if stay and self._allow_activation(now, sx, sy, "dismiss_tabs"):
                self._tabs_open = False
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target.startswith("tab_close:"):
            if stay and self._allow_activation(now, sx, sy, target):
                self._close_tab(int(target.split(":", 1)[1]))
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target.startswith("tab:"):
            if stay and self._allow_activation(now, sx, sy, target):
                self._select_tab(int(target.split(":", 1)[1]))
                self._input_grace_until = max(self._input_grace_until, now + 0.10)
            return
        if target == "content":
            if self._drag_moved:
                # A scroll/drag release must never be mistaken for a field tap.
                self._content_tap_suppress_until = max(self._content_tap_suppress_until, now + 0.22)
            self._dragging = False
            if dx > 70 and abs(dx) > abs(dy) * 1.5:
                if self._allow_activation(now, sx, sy, "swipe_back"):
                    action = self._back_action()
                    if action:
                        self._pending_action = action
                self._velocity = 0.0
            elif not self._drag_moved:
                self._velocity = 0.0
                if (self._state.status == "error" and self._retry_rect().contains(sx, sy)
                        and now >= self._input_grace_until):
                    self.retry()
                elif self._allow_content_tap(now, sx, sy):
                    if self._keyboard_open:
                        self._close_keyboard()
                    elif (now >= self._content_tap_suppress_until
                          and self._hit_text_field(sx, sy)):
                        # Only actual DOM text fields open the on-screen keyboard.
                        self._open_keyboard(fresh=True, initial="")
            elif now - p["last_t"] > 0.12:
                self._velocity = 0.0

    def on_sample(self, sample, now: float) -> None:
        if sample.kind == "down":
            if self._press is None:
                self._start_press(float(sample.x), float(sample.y), now)
            else:
                self._move_press(float(sample.x), float(sample.y), now)
        elif sample.kind == "up":
            self._release(float(sample.x), float(sample.y), now)

    def handle_tap(self, x: float, y: float, state) -> str | None:
        """Synthetic/scripted taps use the same targets as raw touch."""
        target = self._target_at(x, y)
        if target == "back":
            return self._back_action()
        if target == "forward":
            self._forward_action()
            return None
        if target == "home":
            self._tabs_open = False
            self._close_keyboard()
            return "home"
        if target == "tabs":
            self._keyboard_open = False
            self._tabs_open = not self._tabs_open
            return None
        if target == "refresh":
            self.retry()
            return None
        if target in ("keyboard", "address"):
            self._open_keyboard(fresh=True)
            return None
        if target == "hide_kbd":
            self._close_keyboard()
            return None
        if target == "new_tab":
            self._new_tab()
            return None
        if target == "tabs_more":
            self._tabs_open = False
            return None
        if target == "dismiss_tabs":
            self._tabs_open = False
            return None
        if target.startswith("key:"):
            if self._keyboard_open:
                self._apply_key(target[4:])
            return None
        if target.startswith("tab_close:"):
            self._close_tab(int(target.split(":", 1)[1]))
            return None
        if target.startswith("tab:"):
            self._select_tab(int(target.split(":", 1)[1]))
            return None
        if target == "content":
            if self._state.status == "error" and self._retry_rect().contains(x, y):
                self.retry()
            elif self._keyboard_open:
                self._close_keyboard()
            elif self._hit_text_field(x, y):
                self._open_keyboard(fresh=True, initial="")
            return None
        return None
