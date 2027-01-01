"""Cairo text helpers: bundled Selawik, wrapping, rolling digits.

Cairo's toy text API is used on purpose: it is fast, has no Pango/PyGObject
dependency and works on every Cairo platform (fontconfig on Linux, Win32 on
Windows), which keeps the renderer portable to the Windows backend.
"""
from __future__ import annotations

import ctypes
import math
import os
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

import cairo

from ..core.animation import damp
from .theme import fonts_dir

# Metro typography: bundled Selawik Light / regular (SemiLight) only.  No
# system Windows font files are needed, so the UI looks the same everywhere
# and uses the open-source Selawik family in assets/fonts (SIL OFL 1.1).
FAMILY_REGULAR = "Selawik"
FAMILY_SEMILIGHT = "Selawik"
FAMILY_SEMIBOLD = "Selawik"
FAMILY_LIGHT = "Selawik Light"

_fonts_loaded = False
_fontconfig: ctypes.CDLL | None = None
_win_fonts: list[str] = []


def _load_windows_fonts(extra_dir: str | os.PathLike[str] | None = None) -> None:
    """Register bundled Selawik faces privately for this process via GDI.

    Cairo's Win32 toy-font API resolves families through GDI, so
    AddFontResourceExW(FR_PRIVATE) makes the bundled fonts visible without
    installing them system-wide.
    """
    try:
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)  # type: ignore[attr-defined]
        gdi.AddFontResourceExW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
        gdi.AddFontResourceExW.restype = ctypes.c_int
        dirs = [fonts_dir()]
        if extra_dir:
            dirs.append(Path(extra_dir))
        for d in dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.ttf")):
                if gdi.AddFontResourceExW(str(f), 0x10, None):  # FR_PRIVATE
                    _win_fonts.append(str(f))
        # Tell GDI text clients that the font table changed (best effort).
        try:
            user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
            user32.SendMessageTimeoutW(0xFFFF, 0x001D, 0, 0, 0x0002, 1000, None)
        except Exception:
            pass
    except Exception:
        pass


def load_fonts(extra_dir: str | os.PathLike[str] | None = None) -> None:
    """Register bundled Selawik weights with the platform font system (idempotent)."""
    global _fonts_loaded, _fontconfig
    if _fonts_loaded:
        return
    _fonts_loaded = True
    if os.name == "nt":
        _load_windows_fonts(extra_dir)
        return
    if os.name != "posix":
        return
    try:
        fc = ctypes.CDLL("libfontconfig.so.1")
        fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        fc.FcConfigAppFontAddFile.restype = ctypes.c_int
        _fontconfig = fc
        dirs = [fonts_dir()]
        if extra_dir:
            dirs.append(Path(extra_dir))
        for d in dirs:
            if not d.is_dir():
                continue
            for f in sorted(d.glob("*.ttf")):
                fc.FcConfigAppFontAddFile(None, str(f).encode())
    except Exception:
        # Falling back to a system sans-serif is still perfectly usable.
        _fontconfig = None


def _select(ctx: cairo.Context, weight: str, size: float, family: str | None = None) -> None:
    """Select a Selawik face by Metro role, not traditional CSS weight.

    Large display values and headings use Selawik Light; body, captions and
    small readouts use Selawik regular (the SemiLight role).  No bold face is
    ever selected so all-caps bold headers cannot creep back in.
    """
    if family:
        ctx.select_font_face(family, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    elif weight == "light" or (weight in ("bold", "semibold") and float(size) >= 30.0):
        ctx.select_font_face(FAMILY_LIGHT, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    else:
        ctx.select_font_face(FAMILY_REGULAR, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(float(size))


def text_width(ctx: cairo.Context, text: str, weight: str, size: float, tracking: float = 0.0) -> float:
    _select(ctx, weight, size)
    if not tracking:
        return float(ctx.text_extents(text).x_advance)
    width = 0.0
    for ch in text:
        width += float(ctx.text_extents(ch).x_advance) + tracking
    return max(0.0, width - tracking) if text else 0.0


def text_metrics(ctx: cairo.Context, weight: str, size: float) -> tuple[float, float, float]:
    """Return (ascent, descent, height) for the selected font at this size."""
    _select(ctx, weight, size)
    ext = ctx.font_extents()
    return float(ext[0]), float(ext[1]), float(ext[0] + ext[1])


def draw_text(
    ctx: cairo.Context,
    x: float,
    baseline: float,
    text: str,
    weight: str,
    size: float,
    color: tuple[float, float, float],
    alpha: float = 1.0,
    tracking: float = 0.0,
    align: str = "left",
    family: str | None = None,
) -> float:
    """Draw text on a baseline and return its advance width."""
    if not text:
        return 0.0
    _select(ctx, weight, size, family)
    width = float(ctx.text_extents(text).x_advance) if not tracking else text_width(ctx, text, weight, size, tracking)
    if align == "center":
        x -= width / 2.0
    elif align == "right":
        x -= width
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    if not tracking:
        ctx.move_to(x, baseline)
        ctx.show_text(text)
    else:
        cx = x
        for ch in text:
            ctx.move_to(cx, baseline)
            ctx.show_text(ch)
            cx += float(ctx.text_extents(ch).x_advance) + tracking
    return width


def fit_size(
    ctx: cairo.Context,
    text: str,
    weight: str,
    size: float,
    max_width: float,
    min_size: float = 8.0,
    tracking: float = 0.0,
) -> float:
    """Largest size <= `size` at which `text` fits `max_width`."""
    s = float(size)
    if text_width(ctx, text, weight, s, tracking) <= max_width:
        return s
    while s > min_size and text_width(ctx, text, weight, s, tracking) > max_width:
        s -= 0.5
    return max(min_size, s)


def fit_wrap(
    ctx: cairo.Context,
    text: str,
    weight: str,
    size: float,
    max_width: float,
    max_height: float,
    max_lines: int = 3,
    min_size: float = 8.0,
    line_height: float = 1.1,
    tracking: float = 0.0,
) -> tuple[float, list[str]]:
    """Largest font size at which wrapped text fits both width and height."""
    s = float(size)
    lines: list[str] = []
    clean = " ".join((text or "").split())
    src_trunc = clean.endswith("…")
    while True:
        lines = wrap_text(ctx, text, weight, s, max_width, max_lines, tracking)
        widths_ok = all(text_width(ctx, ln, weight, s, tracking) <= max_width + 0.5 for ln in lines)
        height_ok = len(lines) * s * line_height <= max_height + 0.1
        truncated = (not src_trunc) and any(ln.endswith("…") for ln in lines)
        # Shrink to keep whole words before accepting ellipsis; only allow
        # truncation once we reach the minimum size (or when max_lines was the
        # limiting factor and even the minimum size cannot show everything).
        if widths_ok and height_ok and (not truncated or s <= min_size):
            return s, lines
        if s <= min_size:
            return s, lines
        s = max(min_size, s - 0.5)


def fit_lines(
    ctx: cairo.Context,
    lines: Sequence[str],
    weight: str,
    size: float,
    max_width: float,
    min_size: float = 8.0,
    tracking: float = 0.0,
) -> float:
    s = float(size)
    while s > min_size and any(text_width(ctx, ln, weight, s, tracking) > max_width for ln in lines):
        s -= 0.5
    return max(min_size, s)


def wrap_text(
    ctx: cairo.Context,
    text: str,
    weight: str,
    size: float,
    max_width: float,
    max_lines: int = 3,
    tracking: float = 0.0,
) -> list[str]:
    """Greedy word wrap with ellipsis on the last line if it overflows."""
    text = " ".join((text or "").split())
    if not text:
        return []
    words = text.split(" ")
    lines: list[str] = []
    line = ""
    i = 0
    while i < len(words):
        w = words[i]
        trial = w if not line else f"{line} {w}"
        if text_width(ctx, trial, weight, size, tracking) <= max_width:
            line = trial
            i += 1
            continue
        if not line:
            # A single word longer than the box: keep it inside with an ellipsis.
            ell = "…"
            while w and text_width(ctx, w + ell, weight, size, tracking) > max_width:
                w = w[:-1]
            line = (w.rstrip() + ell) if w else ell
            i += 1
            continue
        lines.append(line)
        line = ""
        if len(lines) == max_lines:
            break
    if line and len(lines) < max_lines:
        lines.append(line)
    # Anything left over is rolled into the final line with an ellipsis.
    if i < len(words):
        used = sum(len(l.split(" ")) for l in lines) - (1 if lines else 0)
        remaining = " ".join(words[max(0, used):])
        tail = (lines[-1] + " " + remaining) if lines else remaining
        lines = lines[:-1] if lines else []
        ell = "…"
        while tail and text_width(ctx, tail + ell, weight, size, tracking) > max_width:
            tail = tail[:-1]
        lines.append((tail.rstrip() + ell) if tail else ell)
    return lines


# ---------------------------------------------------------------------------
# Rolling digits
# ---------------------------------------------------------------------------

def _digit_geom(ctx: cairo.Context, weight: str, size: float) -> tuple[float, float, float, float, float]:
    """Return (advance, period_advance, top_above_baseline, bottom_below_baseline, pad)."""
    _select(ctx, weight, size)
    adv = 0.0
    for d in "0123456789":
        adv = max(adv, float(ctx.text_extents(d).x_advance))
    ext = ctx.text_extents("0")
    top = -float(ext.y_bearing)  # positive pixels above the baseline
    bottom = max(0.0, float(ext.height) + float(ext.y_bearing))
    pad = max(2.0, size * 0.045)
    return adv, float(ctx.text_extents(".").x_advance), top, bottom, pad


def _digits_place(scaled: float, p: int) -> tuple[int, float]:
    """Digit at decimal place p and its 0..1 roll toward the next digit."""
    if p == 0:
        base = int(math.floor(scaled)) % 10
        return base, scaled - math.floor(scaled)
    denom = 10.0 ** p
    q = scaled / denom
    base = int(math.floor(q)) % 10
    c = q - math.floor(q)
    if c > 0.9:
        roll = (c - 0.9) / 0.1
        if roll > 1.0:
            roll = 1.0
        return base, roll
    return base, 0.0


def _highest_place(scaled: float, decimals: int, max_places: int) -> int:
    highest = 0
    for p in range(1, max_places):
        base, roll = _digits_place(scaled, p)
        if base != 0 or roll > 0.0:
            highest = p
    return max(highest, decimals)


def rolling_width(
    ctx: cairo.Context,
    value: float,
    weight: str,
    size: float,
    decimals: int = 0,
    max_places: int = 5,
) -> float:
    value = max(0.0, float(value))
    scaled = value * (10 ** decimals)
    highest = _highest_place(scaled, decimals, max_places)
    adv, period, _, _, _ = _digit_geom(ctx, weight, size)
    width = (highest + 1) * adv
    if decimals > 0:
        width += period + max(1.0, size * 0.035) * 2
    return width


def draw_rolling(
    ctx: cairo.Context,
    x: float,
    baseline: float,
    value: float,
    weight: str,
    size: float,
    color: tuple[float, float, float],
    decimals: int = 0,
    alpha: float = 1.0,
    align: str = "left",
    max_places: int = 5,
) -> float:
    """Draw a numeric readout as a mechanical rolling-digit counter.

    The least significant wheel rolls continuously with the animated value;
    higher wheels carry during the final tenth of their cycle.  This gives the
    classic live-tile slide without snapping on every sensor update.
    """
    value = max(0.0, float(value))
    scaled = value * (10 ** decimals)
    highest = _highest_place(scaled, decimals, max_places)
    adv, period, top, bottom, pad = _digit_geom(ctx, weight, size)
    dot_gap = max(1.0, size * 0.035)
    period_w = period + 2 * dot_gap
    width = (highest + 1) * adv + (period_w if decimals > 0 else 0.0)

    x0 = x - width / 2.0 if align == "center" else x - width if align == "right" else x
    # The wheel window is exactly one digit cell tall.  The glyphs live inside
    # it with `pad` pixels of air; the incoming glyph is clipped harmlessly
    # below the window when a wheel is at rest.
    win_h = top + bottom + 2 * pad
    win_top = baseline - top - pad
    ctx.save()
    ctx.set_source_rgba(color[0], color[1], color[2], alpha)
    cx = x0
    for p in range(highest, -1, -1):
        base, roll = _digits_place(scaled, p)
        ctx.save()
        ctx.rectangle(cx, win_top, adv + 0.6, win_h)
        ctx.clip()
        y_cur = baseline - roll * win_h
        _select(ctx, weight, size)
        ctx.move_to(cx + (adv - float(ctx.text_extents(str(base)).x_advance)) / 2.0, y_cur)
        ctx.show_text(str(base))
        if roll > 0.0:
            nxt = (base + 1) % 10
            y_nxt = baseline + (1.0 - roll) * win_h
            ctx.move_to(cx + (adv - float(ctx.text_extents(str(nxt)).x_advance)) / 2.0, y_nxt)
            ctx.show_text(str(nxt))
        ctx.restore()
        cx += adv
        if decimals > 0 and p == decimals:
            ctx.save()
            _select(ctx, weight, size)
            ctx.move_to(cx + dot_gap, baseline)
            ctx.show_text(".")
            ctx.restore()
            cx += period_w
    ctx.restore()
    return width


class RollingCounter:
    """Stateful mechanical counter whose wheels roll only when a digit changes.

    Unlike a stateless fractional wheel, this rests on clean whole glyphs: a
    wheel only slides between two adjacent digits while that digit is actually
    changing, then settles exactly.  Tiles own one counter per numeric readout.
    """

    __slots__ = ("decimals", "max_places", "tau", "wheels", "last_highest")

    def __init__(self, decimals: int = 0, max_places: int = 5, tau: float = 0.018) -> None:
        self.decimals = int(decimals)
        self.max_places = int(max_places)
        self.tau = float(tau)
        # wheel[p] = [current_pos, target_pos, target_digit]
        self.wheels: dict[int, list[float]] = {}
        self.last_highest = 0

    def reset(self) -> None:
        self.wheels.clear()

    def _sync_targets(self, value: float, snap: bool = False) -> float:
        scaled = max(0.0, float(value)) * (10 ** self.decimals)
        for p in range(self.max_places):
            digit = int(math.floor(scaled / (10 ** p))) % 10
            w = self.wheels.get(p)
            if w is None:
                self.wheels[p] = [float(digit), float(digit), digit]
            elif digit != w[2]:
                delta = digit - w[2]
                # Roll the short way around the wheel: 9->0 goes forward one
                # step, 1->0 goes back one step.
                if delta > 5:
                    delta -= 10
                elif delta < -5:
                    delta += 10
                if snap:
                    w[0] = w[1] = float(digit)
                else:
                    w[1] += delta
                w[2] = digit
        return scaled

    def _active_highest(self) -> int:
        highest = max(self.decimals, 0)
        for p in range(max(self.decimals, 0) + 1, self.max_places):
            w = self.wheels.get(p)
            if w is not None and (w[2] != 0 or abs(w[1] - w[0]) > 1e-5):
                highest = p
        return highest

    def width(self, ctx: cairo.Context, weight: str, size: float) -> float:
        highest = self._active_highest()
        adv, period, _, _, _ = _digit_geom(ctx, weight, size)
        if self.decimals > 0:
            gap = max(1.0, size * 0.035)
            return (highest + 1) * adv + period + 2 * gap
        return (highest + 1) * adv

    def set_target(self, value: float, *, snap: bool = False) -> None:
        """Retarget the wheels.  Tiles call this once per sensor reading, not
        every frame, so text rolls briefly on new data and then rests while the
        rings/bars/sparklines keep moving at 60 fps."""
        self._sync_targets(value, snap=snap)

    def advance(self, dt: float) -> None:
        dt = max(0.0, min(dt, 0.1))
        for w in self.wheels.values():
            if w[0] != w[1]:
                w[0] = damp(w[0], w[1], dt, self.tau)
                if abs(w[1] - w[0]) < 0.012:
                    w[0] = w[1]

    def draw(
        self,
        ctx: cairo.Context,
        x: float,
        baseline: float,
        weight: str,
        size: float,
        color: tuple[float, float, float],
        *,
        dt: float = 1 / 60.0,
        alpha: float = 1.0,
        align: str = "left",
        advance_state: bool = True,
    ) -> float:
        if advance_state:
            self.advance(dt)
        highest = self._active_highest()
        adv, period, top, bottom, pad = _digit_geom(ctx, weight, size)
        dot_gap = max(1.0, size * 0.035)
        period_w = period + 2 * dot_gap
        width = (highest + 1) * adv + (period_w if self.decimals > 0 else 0.0)
        x0 = x - width / 2.0 if align == "center" else x - width if align == "right" else x
        win_h = top + bottom + 2 * pad
        win_top = baseline - top - pad
        ctx.save()
        ctx.set_source_rgba(color[0], color[1], color[2], alpha)
        cx = x0
        for p in range(highest, -1, -1):
            w = self.wheels.get(p)
            pos = w[0] if w is not None else 0.0
            base_i = int(math.floor(pos + 1e-9)) % 10
            roll = pos - math.floor(pos + 1e-9)
            if roll < 1e-7:
                roll = 0.0
            ctx.save()
            ctx.rectangle(cx, win_top, adv + 0.6, win_h)
            ctx.clip()
            _select(ctx, weight, size)
            y_cur = baseline - roll * win_h
            ctx.move_to(cx + (adv - float(ctx.text_extents(str(base_i)).x_advance)) / 2.0, y_cur)
            ctx.show_text(str(base_i))
            if roll > 0.0:
                nxt = (base_i + 1) % 10
                y_nxt = baseline + (1.0 - roll) * win_h
                ctx.move_to(cx + (adv - float(ctx.text_extents(str(nxt)).x_advance)) / 2.0, y_nxt)
                ctx.show_text(str(nxt))
            ctx.restore()
            cx += adv
            if self.decimals > 0 and p == self.decimals:
                ctx.save()
                _select(ctx, weight, size)
                ctx.move_to(cx + dot_gap, baseline)
                ctx.show_text(".")
                ctx.restore()
                cx += period_w
        ctx.restore()
        return width


def draw_value_unit(
    ctx: cairo.Context,
    counter: RollingCounter,
    cx: float,
    baseline: float,
    size: float,
    unit: str,
    unit_size: float,
    available: bool,
    *,
    dt: float = 1 / 60.0,
    color=(1.0, 1.0, 1.0),
    alpha: float = 1.0,
    unit_alpha: float = 0.92,
    weight: str = "bold",
    gap: float = 3.0,
    align: str = "center",
    advance: bool = True,
) -> None:
    if not available:
        draw_text(ctx, cx, baseline, "—", "bold", size, color, alpha * 0.85,
                  align="left" if align == "left" else "center")
        return
    if advance:
        counter.advance(dt)
    num_w = counter.width(ctx, weight, size)
    unit_w = text_width(ctx, unit, "semibold", unit_size)
    total = num_w + gap + unit_w
    if align == "left":
        x0 = cx
    elif align == "right":
        x0 = cx - total
    else:
        x0 = cx - total / 2.0
    counter.draw(ctx, x0, baseline, weight, size, color, dt=dt, alpha=alpha, advance_state=False)
    draw_text(ctx, x0 + num_w + gap, baseline, unit, "semibold", unit_size, color, alpha * unit_alpha)


def format_clock_time(dt, hour12: bool = False, *, suffix: bool = True) -> str:
    """Format a datetime as 24-hour or 12-hour time (lowercase am/pm)."""
    if hour12:
        h = dt.hour % 12 or 12
        text = f"{h}:{dt.minute:02d}"
        if suffix:
            text += " am" if dt.hour < 12 else " pm"
        return text
    return f"{dt:%H:%M}"


def time_suffix(dt, hour12: bool = False) -> str:
    if not hour12:
        return ""
    return "am" if dt.hour < 12 else "pm"


def format_clock(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "--:--"
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def format_uptime(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_rate(mb_s: float | None) -> str:
    if mb_s is None:
        return "--"
    return f"{mb_s:.2f}"


def format_bytes_gb(gb: float | None) -> str:
    if gb is None:
        return "--"
    return f"{gb:.1f}"
