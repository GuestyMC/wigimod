"""Zune-inspired WigiMod control panel (GTK4, dark custom title bar, 60 fps).

The panel keeps every control-panel function: service start/stop/restart,
autostart, theme/accent, FPS chip, live tile flips, brightness, extra-monitor
FPS, weather location/coordinates/units/refresh, RSS feeds/refresh, config
folder, GNOME top-bar extension install, live log with level filters and live
service metrics/summary.  All visuals are drawn or styled in code; no images.
"""
from __future__ import annotations

from collections import deque
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
LINK_CAPACITY_MBPS = 15.0

from .ui.theme import WP_ACCENTS, hex_rgb
from .core.themes import Theme, ThemeError, ThemeManager


def _run(args: list[str], timeout: float = 8.0) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception:
        return ""


def _slug(value: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return s or fallback


def _service_info() -> dict:
    info = {"config": None, "log": None, "metrics": None, "workdir": None, "exec": ""}
    show = _run(["systemctl", "--user", "show", "wigimod.service",
                 "-p", "ExecStart", "-p", "WorkingDirectory", "--no-pager"])
    for line in show.splitlines():
        if line.startswith("ExecStart="):
            info["exec"] = line[len("ExecStart="):]
        elif line.startswith("WorkingDirectory="):
            info["workdir"] = line[len("WorkingDirectory="):]
    try:
        parts = shlex.split(info["exec"])
    except Exception:
        parts = []
    wd = Path(info["workdir"]) if info["workdir"] else ROOT
    for i, p in enumerate(parts):
        if p in ("-c", "--config") and i + 1 < len(parts):
            cand = Path(parts[i + 1]).expanduser()
            info["config"] = str(cand if cand.is_absolute() else (wd / cand))
        if p == "--log-file" and i + 1 < len(parts):
            cand = Path(parts[i + 1]).expanduser()
            info["log"] = str(cand if cand.is_absolute() else (wd / cand))
        if p == "--metrics" and i + 1 < len(parts):
            cand = Path(parts[i + 1]).expanduser()
            info["metrics"] = str(cand if cand.is_absolute() else (wd / cand))
    if info["config"] is None:
        user_cfg = Path.home() / ".config" / "wigimod" / "dashboard.json"
        shipped = Path("/usr/share/wigimod/dashboard.json")
        if not user_cfg.exists() and shipped.exists():
            user_cfg.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(shipped, user_cfg)
        info["config"] = str(user_cfg)
    if info["log"] is None:
        info["log"] = str(Path.home() / ".config" / "wigimod" / "wigimod.log")
    if info["metrics"] is None:
        info["metrics"] = str(wd / "artifacts" / "wigimod-service.json")
    cfgp = Path(info["config"])
    if not cfgp.exists():
        for cand in (ROOT / "config" / "dashboard.json",
                     ROOT / "config" / "dashboard.default.json",
                     Path("/usr/lib/wigimod/config/dashboard.json"),
                     Path("/usr/share/wigimod/dashboard.json")):
            if cand.exists():
                cfgp.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(cand, cfgp)
                break
    return info


def _is_active() -> bool:
    return _run(["systemctl", "--user", "is-active", "wigimod.service"]) == "active"


def _is_enabled() -> bool:
    return _run(["systemctl", "--user", "is-enabled", "wigimod.service"]) == "enabled"


def _tail_lines(path: Path, max_lines: int = 400, max_bytes: int = 196608) -> list[str]:
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            start = max(0, end - max_bytes)
            f.seek(start)
            data = f.read().decode("utf-8", "replace")
        lines = data.splitlines()
        if start > 0 and lines:
            lines = lines[1:]
        return lines[-max_lines:]
    except Exception:
        return []


def _css_hex_rgb(color: str) -> tuple[float, float, float]:
    r, g, b = hex_rgb(color)
    return (r, g, b)


# ---------------------------------------------------------------------------
# Cairo-drawn UI pieces
# ---------------------------------------------------------------------------

def _make_art(key: str, w: float, h: float):
    """Return a draw(ctx, w, h) callback for a home tile's vector artwork."""
    def _poly(ctx, pts, col):
        ctx.set_source_rgba(*col)
        ctx.move_to(*pts[0])
        for p in pts[1:]:
            ctx.line_to(*p)
        ctx.close_path()
        ctx.fill()

    def draw(ctx, w, h):
        import cairo
        ctx.save()
        ctx.rectangle(0, 0, w, h)
        ctx.clip()
        if key == "dashboard":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 1.0, 0.17, 0.58)
            g.add_color_stop_rgb(0.45, 0.94, 0.03, 0.46)
            g.add_color_stop_rgb(1.0, 0.48, 0.02, 0.27)
            ctx.set_source(g); ctx.paint()
            cx, cy = w * 0.59, h * 0.29
            R = w * 0.45
            ctx.set_source_rgb(0.35, 0.03, 0.22)
            ctx.arc(cx, cy, R, 0, math.tau); ctx.fill()
            for i in range(18):
                rr = R * (0.40 + 0.60 * i / 17.0)
                ctx.set_line_width(max(1.2, R * 0.006))
                ctx.set_source_rgba(0.20, 0.01, 0.14, 0.52 if i % 2 else 0.30)
                ctx.arc(cx, cy, rr, 0, math.tau); ctx.stroke()
            ctx.set_source_rgba(1.0, 0.22, 0.58, 0.95)
            ctx.arc(cx, cy, R * 0.31, 0, math.tau); ctx.fill()
            ctx.set_source_rgba(0.24, 0.02, 0.17, 0.96)
            ctx.arc(cx, cy, R * 0.055, 0, math.tau); ctx.fill()
            ctx.set_source_rgba(1.0, 0.60, 0.78, 0.20)
            ctx.set_line_width(R * 0.035)
            ctx.arc(cx, cy, R * 0.78, 3.35, 4.75); ctx.stroke()
        elif key == "monitor":
            g = cairo.LinearGradient(0, 0, w, h * 0.85)
            g.add_color_stop_rgb(0.0, 0.36, 0.28, 0.74)
            g.add_color_stop_rgb(0.45, 0.82, 0.38, 0.68)
            g.add_color_stop_rgb(1.0, 1.0, 0.68, 0.60)
            ctx.set_source(g); ctx.paint()
            ctx.set_source_rgb(1.0, 0.78, 0.42)
            ctx.arc(w * 0.77, h * 0.22, h * 0.26, 0, math.tau); ctx.fill()
            _poly(ctx, [(0, h * 0.72), (w * 0.16, h * 0.44), (w * 0.36, h * 0.62),
                        (w * 0.58, h * 0.38), (w * 0.82, h * 0.60), (w, h * 0.50),
                        (w, h), (0, h)], (0.55, 0.38, 0.78, 0.88))
            _poly(ctx, [(0, h * 0.84), (w * 0.22, h * 0.64), (w * 0.46, h * 0.78),
                        (w * 0.74, h * 0.58), (w, h * 0.74), (w, h), (0, h)],
                  (0.25, 0.17, 0.55, 0.96))
        elif key == "stats":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.96, 0.14, 0.48)
            g.add_color_stop_rgb(0.55, 0.78, 0.06, 0.36)
            g.add_color_stop_rgb(1.0, 0.50, 0.04, 0.31)
            ctx.set_source(g); ctx.paint()
            cx, cy = w * 0.58, h * 0.52
            for i in range(6, 0, -1):
                ctx.set_source_rgba(1.0, 0.72, 0.80, 0.16 + 0.04 * i)
                ctx.set_line_width(max(2.0, h * 0.012))
                ctx.arc(cx, cy, h * 0.10 * i, 0, math.tau); ctx.stroke()
            n = 27
            for i in range(n):
                x = w * 0.28 + i * (w * 0.48 / (n - 1))
                amp = 0.12 + 0.88 * abs(math.sin(i * 0.55 + 0.3))
                bh = h * 0.30 * amp
                ctx.set_source_rgba(1.0, 0.90, 0.93, 0.94)
                ctx.rectangle(x, cy - bh, max(3.0, w * 0.007), bh * 2)
                ctx.fill()
        elif key == "log":
            g = cairo.LinearGradient(0, 0, w * 0.4, h)
            g.add_color_stop_rgb(0.0, 0.05, 0.10, 0.45)
            g.add_color_stop_rgb(0.55, 0.07, 0.20, 0.64)
            g.add_color_stop_rgb(1.0, 0.12, 0.30, 0.78)
            ctx.set_source(g); ctx.paint()
            for strip in (0, 1):
                ctx.save()
                ctx.translate(w * (0.27 + strip * 0.62), -h * 0.08)
                ctx.rotate(0.24)
                bw, bh = w * 0.16, h * 1.18
                x0 = 0
                ctx.set_source_rgba(0.42, 0.62, 0.96, 0.78)
                for row in range(20):
                    yy = row * (bh / 20.0) + bh * 0.015
                    ctx.rectangle(x0, yy, bw * 0.20, bh / 42.0)
                    ctx.rectangle(x0 + bw * 0.80, yy, bw * 0.20, bh / 42.0)
                    ctx.fill()
                ctx.set_source_rgba(0.07, 0.13, 0.48, 0.94)
                ctx.rectangle(x0 + bw * 0.20, 0, bw * 0.60, bh); ctx.fill()
                ctx.set_source_rgba(0.30, 0.48, 0.86, 0.60)
                for row in range(20):
                    yy = row * (bh / 20.0) + bh * 0.025
                    ctx.rectangle(x0 + bw * 0.28, yy, bw * 0.44, bh * 0.022); ctx.fill()
                ctx.restore()
            tx, ty = w * 0.50, h * 0.34
            ctx.set_source_rgba(1, 1, 1, 0.95)
            ctx.move_to(tx + w * 0.11, ty + h * 0.09)
            ctx.line_to(tx + w * 0.30, ty + h * 0.18)
            ctx.line_to(tx + w * 0.11, ty + h * 0.27)
            ctx.close_path(); ctx.fill()
        elif key == "themes":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 1.0, 0.38, 0.10)
            g.add_color_stop_rgb(0.55, 0.92, 0.16, 0.16)
            g.add_color_stop_rgb(1.0, 0.58, 0.05, 0.16)
            ctx.set_source(g); ctx.paint()
            for i, (ang, col, ox, oy, cw_, chh) in enumerate((
                (0.30, (1.0, 0.82, 0.38, 0.94), 0.26, 0.50, 0.42, 0.58),
                (0.18, (1.0, 0.55, 0.10, 0.96), 0.61, 0.48, 0.42, 0.58),
            )):
                ctx.save(); ctx.translate(w * ox, h * oy); ctx.rotate(-ang)
                ctx.set_source_rgba(*col)
                ctx.rectangle(-w * cw_ / 2, -h * chh / 2, w * cw_, h * chh); ctx.fill()
                if i == 1:
                    ctx.set_source_rgba(0.16, 0.03, 0.08, 0.96)
                    ctx.arc(0, 0, min(w, h) * 0.22, 0, math.tau); ctx.fill()
                    ctx.set_source_rgba(1.0, 0.58, 0.12, 0.96)
                    ctx.arc(0, 0, min(w, h) * 0.075, 0, math.tau); ctx.fill()
                ctx.restore()
        elif key == "brightness":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.30, 0.16, 0.62)
            g.add_color_stop_rgb(0.50, 0.62, 0.34, 0.80)
            g.add_color_stop_rgb(1.0, 0.94, 0.52, 0.72)
            ctx.set_source(g); ctx.paint()
            for cx, cy, rr, col in (
                (0.08, 0.92, 0.42, (0.20, 0.18, 0.72, 0.82)),
                (0.40, 0.62, 0.34, (0.48, 0.34, 0.82, 0.74)),
                (0.74, 0.50, 0.36, (1.0, 0.52, 0.62, 0.82)),
                (0.96, 0.16, 0.34, (1.0, 0.66, 0.42, 0.90)),
                (0.48, -0.04, 0.30, (0.72, 0.44, 0.92, 0.72)),
            ):
                ctx.set_source_rgba(*col)
                ctx.arc(w * cx, h * cy, min(w, h) * rr, 0, math.tau); ctx.fill()
        elif key == "config":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 1.0, 0.20, 0.46)
            g.add_color_stop_rgb(0.48, 0.95, 0.10, 0.36)
            g.add_color_stop_rgb(1.0, 0.64, 0.04, 0.30)
            ctx.set_source(g); ctx.paint()
            # diagonal light beam from the top-left like the reference playlist art
            _poly(ctx, [(w * 0.0, h * 0.18), (w * 0.34, h * 0.0), (w * 0.64, h * 0.0),
                        (w * 0.26, h * 0.26)], (1.0, 0.70, 0.80, 0.20))
            heights = [0.40, 0.56, 0.44, 0.66, 0.52, 0.74, 0.48, 0.68, 0.58, 0.78, 0.56,
                       0.62, 0.48, 0.70, 0.52, 0.64, 0.46, 0.58]
            n = len(heights)
            bw = w * 0.030
            gap = (w * 0.88 - n * bw) / max(1, n - 1)
            x0 = w * 0.07
            for i, hh in enumerate(heights):
                x = x0 + i * (bw + gap)
                bh = h * hh
                ctx.set_source_rgba(1.0, 0.62, 0.74, 0.62)
                ctx.rectangle(x, h - bh, bw, bh); ctx.fill()
            ctx.set_source_rgba(1.0, 0.82, 0.88, 0.30)
            ctx.set_line_width(max(2.0, h * 0.008))
            ctx.move_to(w * 0.55, 0); ctx.line_to(w * 0.26, h * 0.78); ctx.stroke()
        elif key == "topbar":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.07, 0.56, 0.46)
            g.add_color_stop_rgb(0.55, 0.10, 0.68, 0.55)
            g.add_color_stop_rgb(1.0, 0.04, 0.40, 0.38)
            ctx.set_source(g); ctx.paint()
            for i in range(4):
                x = w * (0.42 + i * 0.15)
                ctx.set_source_rgba(0.64, 0.96, 0.84, 0.30 - i * 0.045)
                ctx.set_line_width(max(8.0, min(w, h) * 0.075))
                ctx.set_line_join(cairo.LINE_JOIN_MITER)
                ctx.move_to(x - w * 0.13, -h * 0.04)
                ctx.line_to(x + w * 0.10, h * 0.50)
                ctx.line_to(x - w * 0.13, h * 1.04)
                ctx.stroke()
        elif key == "screenshot":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.06, 0.22, 0.52)
            g.add_color_stop_rgb(0.55, 0.10, 0.38, 0.78)
            g.add_color_stop_rgb(1.0, 0.18, 0.58, 0.92)
            ctx.set_source(g); ctx.paint()
            # Viewfinder corners + camera body/lens, drawn in flat white.
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.92)
            ctx.set_line_width(max(2.0, min(w, h) * 0.018))
            ctx.set_line_cap(cairo.LINE_CAP_BUTT)
            m = min(w, h) * 0.15
            arm = min(w, h) * 0.16
            x0, y0, x1, y1 = m, m, w - m, h - m
            # Leave the bottom-left corner clear for the tile label.
            for cx_, cy_, sx_, sy_ in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x1, y1, -1, -1)):
                ctx.move_to(cx_ + sx_ * arm, cy_)
                ctx.line_to(cx_, cy_)
                ctx.line_to(cx_, cy_ + sy_ * arm)
                ctx.stroke()
            cx_, cy_ = w * 0.62, h * 0.47
            cw_, ch_ = min(w, h) * 0.25, min(w, h) * 0.17
            ctx.new_sub_path()
            r = min(w, h) * 0.035
            ctx.arc(cx_ + cw_ / 2 - r, cy_ - ch_ / 2 + r, r, -math.pi / 2, 0)
            ctx.arc(cx_ + cw_ / 2 - r, cy_ + ch_ / 2 - r, r, 0, math.pi / 2)
            ctx.arc(cx_ - cw_ / 2 + r, cy_ + ch_ / 2 - r, r, math.pi / 2, math.pi)
            ctx.arc(cx_ - cw_ / 2 + r, cy_ - ch_ / 2 + r, r, math.pi, 3 * math.pi / 2)
            ctx.close_path()
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.94); ctx.fill()
            ctx.set_source_rgba(0.10, 0.36, 0.76, 0.96)
            ctx.arc(cx_, cy_, min(cw_, ch_) * 0.31, 0, math.tau); ctx.fill()
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.96)
            ctx.arc(cx_, cy_, min(cw_, ch_) * 0.15, 0, math.tau); ctx.fill()
            # Shutter flash dot.
            ctx.set_source_rgba(1.0, 0.78, 0.28, 0.95)
            ctx.arc(cx_ + cw_ * 0.55, cy_ - ch_ * 0.62, min(w, h) * 0.025, 0, math.tau); ctx.fill()
        elif key == "record":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.16, 0.04, 0.16)
            g.add_color_stop_rgb(0.50, 0.52, 0.06, 0.18)
            g.add_color_stop_rgb(1.0, 0.96, 0.18, 0.22)
            ctx.set_source(g); ctx.paint()
            # Flat camcorder body + lens + recording dot.
            cx_, cy_ = w * 0.68, h * 0.47
            bw_, bh_ = min(w, h) * 0.34, min(w, h) * 0.24
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.94)
            ctx.rectangle(cx_ - bw_ * 0.55, cy_ - bh_ * 0.5, bw_, bh_ * 1.0)
            ctx.fill()
            _poly(ctx, [(cx_ + bw_ * 0.50, cy_ - bh_ * 0.08),
                        (cx_ + bw_ * 0.88, cy_ - bh_ * 0.34),
                        (cx_ + bw_ * 0.88, cy_ + bh_ * 0.34),
                        (cx_ + bw_ * 0.50, cy_ + bh_ * 0.08)], (1.0, 1.0, 1.0, 0.94))
            ctx.set_source_rgba(0.52, 0.06, 0.16, 0.96)
            ctx.arc(cx_ - bw_ * 0.05, cy_, bh_ * 0.27, 0, math.tau); ctx.fill()
            ctx.set_source_rgba(1.0, 0.30, 0.28, 0.98)
            ctx.arc(cx_ - bw_ * 0.05, cy_, bh_ * 0.15, 0, math.tau); ctx.fill()
            ctx.set_source_rgba(1.0, 0.80, 0.78, 0.75)
            ctx.set_line_width(max(2.0, h * 0.008))
            ctx.arc(cx_ - bw_ * 0.05, cy_, bh_ * 0.38, 3.55, 5.5); ctx.stroke()
        elif key == "videos":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.04, 0.14, 0.28)
            g.add_color_stop_rgb(0.55, 0.08, 0.30, 0.48)
            g.add_color_stop_rgb(1.0, 0.12, 0.48, 0.64)
            ctx.set_source(g); ctx.paint()
            # Clean centred film-strip + play glyph.  Keep the strip compact
            # and the sprocket holes inside the frame so the icon stays legible
            # at both wide and 1x1 tile sizes.
            cx_, cy_ = w * 0.50, h * 0.40
            fw = min(w * 0.30, h * 1.05)
            fh = fw * 0.62
            x0, y0 = cx_ - fw / 2.0, cy_ - fh / 2.0
            line = max(2.4, min(w, h) * 0.018)
            # Film body outline.
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.94)
            ctx.set_line_width(line)
            ctx.set_line_join(cairo.LINE_JOIN_MITER)
            ctx.rectangle(x0, y0, fw, fh)
            ctx.stroke()
            # Horizontal film divider rails.
            rail = fh * 0.18
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.35)
            ctx.set_line_width(max(1.3, line * 0.45))
            ctx.move_to(x0 + line, y0 + rail)
            ctx.line_to(x0 + fw - line, y0 + rail)
            ctx.move_to(x0 + line, y0 + fh - rail)
            ctx.line_to(x0 + fw - line, y0 + fh - rail)
            ctx.stroke()
            # Evenly spaced sprocket holes inside the top/bottom bands.
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.66)
            holes = 5
            hw = fw * 0.085
            hh = max(2.2, fh * 0.055)
            usable = fw - 2.0 * line - hw
            for i in range(holes):
                hx = x0 + line + (usable * (i + 0.5) / holes)
                ctx.rectangle(hx - hw / 2.0, y0 + (rail - hh) / 2.0, hw, hh)
                ctx.rectangle(hx - hw / 2.0, y0 + fh - rail + (rail - hh) / 2.0, hw, hh)
                ctx.fill()
            # Centred play triangle in the middle window.
            ph = fh * 0.38
            pw = ph * 0.90
            px_ = cx_ - pw * 0.40
            py_ = cy_ + fh * 0.005
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.96)
            ctx.move_to(px_ - pw * 0.15, py_ - ph / 2.0)
            ctx.line_to(px_ + pw * 0.85, py_)
            ctx.line_to(px_ - pw * 0.15, py_ + ph / 2.0)
            ctx.close_path(); ctx.fill()
        elif key == "login":
            g = cairo.LinearGradient(0, 0, w, h)
            g.add_color_stop_rgb(0.0, 0.18, 0.22, 0.62)
            g.add_color_stop_rgb(0.45, 0.46, 0.34, 0.78)
            g.add_color_stop_rgb(1.0, 0.88, 0.42, 0.68)
            ctx.set_source(g); ctx.paint()
            ctx.save()
            ctx.translate(w * 0.67, h * 0.58)
            ctx.rotate(-0.42)
            cols = ((0.86, 0.58, 0.72, 0.84), (0.42, 0.48, 0.86, 0.84), (0.94, 0.66, 0.42, 0.78), (0.62, 0.46, 0.86, 0.82))
            for gy in range(5):
                for gx in range(5):
                    col = cols[(gx + gy) % len(cols)]
                    ctx.set_source_rgba(*col)
                    ctx.rectangle((gx - 2.5) * w * 0.19, (gy - 2.5) * h * 0.19, w * 0.155, h * 0.155)
                    ctx.fill()
            ctx.restore()
        else:
            ctx.set_source_rgb(0.12, 0.12, 0.12); ctx.paint()
        # very subtle bottom shade for legibility (reference keeps colours bright)
        shade = cairo.LinearGradient(0, h * 0.72, 0, h)
        shade.add_color_stop_rgba(0.0, 0.0, 0.0, 0.0, 0.0)
        shade.add_color_stop_rgba(1.0, 0.0, 0.0, 0.0, 0.14)
        ctx.set_source(shade)
        ctx.rectangle(0, h * 0.72, w, h * 0.28); ctx.fill()
        ctx.restore()
    return draw


class ZuneTile:
    """Gtk.Button whose artwork + lowercase label are custom Cairo-drawn."""

    def __init__(self, Gtk, key: str, label: str, on_click, subtitle_fn=None, width: int = 280,
                 height: int = 170, label_size: float | None = None):
        from .ui import text as T
        self.Gtk = Gtk
        self.key = key
        self.label = label
        self.subtitle_fn = subtitle_fn
        self.label_size = label_size
        self._draw_art = _make_art(key, 1, 1)
        self.button = Gtk.Button()
        self.button.add_css_class("tile")
        self.button.set_hexpand(True)
        self.button.set_vexpand(True)
        self.button.set_size_request(width, height)
        self.art = Gtk.DrawingArea()
        self.art.set_hexpand(True)
        self.art.set_vexpand(True)
        self.art.set_draw_func(self._on_draw)
        self.button.set_child(self.art)
        self.button.connect("clicked", lambda *_: on_click())
        self.T = T

    def set_subtitle(self, text: str | None):
        self._fixed_subtitle = text
        self.art.queue_draw()

    def _on_draw(self, area, ctx, w, h):
        T = self.T
        if w <= 2 or h <= 2:
            return
        self._draw_art(ctx, w, h)
        inset = 26.0
        target = self.label_size or max(30.0, min(44.0, min(w, h) * 0.145))
        text = self.label.lower()
        size = T.fit_size(ctx, text, "light", target, w - 2 * inset, 18.0, tracking=-1.0)
        _asc, descent, _height = T.text_metrics(ctx, "light", size)
        baseline = h - inset - descent * 0.82
        T.draw_text(ctx, inset, baseline, text, "light", size, (1.0, 1.0, 1.0), 0.98,
                    tracking=-1.0)
        sub = None
        if self.subtitle_fn is not None:
            try:
                sub = self.subtitle_fn()
            except Exception:
                sub = None
        if sub:
            T.draw_text(ctx, w - inset, inset + 12, str(sub).lower(), "semibold", 12.0,
                        (1.0, 1.0, 1.0), 0.72, align="right")


class Swatch:
    def __init__(self, Gtk, color: str, on_click, label: str | None = None, width: int = 44, height: int = 30):
        self.Gtk = Gtk
        self.color = color
        self.label = label
        self.button = Gtk.Button()
        self.button.add_css_class("swatch")
        self.button.set_size_request(width, height)
        self.button.set_tooltip_text(label or color)
        self.area = Gtk.DrawingArea()
        self.area.set_hexpand(True)
        self.area.set_vexpand(True)
        self.area.set_draw_func(self._draw)
        self.button.set_child(self.area)
        self.button.connect("clicked", lambda *_: on_click(color))
        self.selected = False

    def set_selected(self, value: bool):
        self.selected = bool(value)
        if self.selected:
            self.button.add_css_class("selected")
        else:
            self.button.remove_css_class("selected")

    def _draw(self, area, ctx, w, h):
        if w <= 2 or h <= 2:
            return
        r, g, b = hex_rgb(self.color)
        ctx.set_source_rgb(r, g, b)
        ctx.rectangle(0, 0, w, h)
        ctx.fill()
        if self.label:
            from .ui import text as T
            size = max(10.0, min(15.0, h * 0.34))
            T.draw_text(ctx, 10, h * 0.60, self.label.lower(), "semibold", size, (1.0, 1.0, 1.0), 0.9)


class MarkArt:
    def __init__(self, Gtk, size: int = 38):
        self.Gtk = Gtk
        self.area = Gtk.DrawingArea()
        self.area.set_content_width(size)
        self.area.set_content_height(size)
        self.area.set_draw_func(self._draw)

    def _draw(self, area, ctx, w, h):
        # Normal flat app mark: Cobalt rounded tile with a crisp white W,
        # matching assets/logo.svg and the desktop icon.
        import cairo
        ctx.save()
        ctx.rectangle(0, 0, w, h); ctx.clip()
        s = min(w, h) / 256.0
        ox = (w - 256.0 * s) / 2.0
        oy = (h - 256.0 * s) / 2.0
        ctx.translate(ox, oy)
        ctx.scale(s, s)
        ctx.new_sub_path()
        ctx.arc(248 - 56, 64, 56, -math.pi / 2, 0)
        ctx.arc(248 - 56, 248 - 56, 56, 0, math.pi / 2)
        ctx.arc(64, 248 - 56, 56, math.pi / 2, math.pi)
        ctx.arc(64, 64, 56, math.pi, 3 * math.pi / 2)
        ctx.close_path()
        ctx.set_source_rgb(0.0, 80 / 255.0, 239 / 255.0)
        ctx.fill()
        ctx.set_line_width(24.5)
        ctx.set_line_cap(cairo.LINE_CAP_ROUND)
        ctx.set_line_join(cairo.LINE_JOIN_ROUND)
        ctx.set_source_rgb(1.0, 1.0, 1.0)
        pts = ((58.9, 71.7), (96.0, 184.3), (128.0, 120.3), (160.0, 184.3), (197.1, 71.7))
        ctx.move_to(*pts[0])
        for pt in pts[1:]:
            ctx.line_to(*pt)
        ctx.stroke()
        ctx.restore()
        return False


class RestartIcon:
    def __init__(self, Gtk):
        self.Gtk = Gtk
        self.button = Gtk.Button()
        self.button.add_css_class("iconbutton")
        self.button.set_tooltip_text("restart service")
        self.area = Gtk.DrawingArea()
        self.area.set_content_width(22)
        self.area.set_content_height(22)
        self.area.set_draw_func(self._draw)
        self.button.set_child(self.area)
        self.angle = 0.0

    def _draw(self, area, ctx, w, h):
        from .ui import icons
        ctx.save()
        ctx.translate(w / 2, h / 2)
        ctx.rotate(self.angle)
        icons.refresh(ctx, 0, 0, 20, (1.0, 1.0, 1.0), 0.9, width=1.8)
        ctx.restore()

    def spin_once(self):
        self.angle += 0.55
        self.area.queue_draw()


class Meter:
    def __init__(self, Gtk):
        self.Gtk = Gtk
        self.area = Gtk.DrawingArea()
        self.area.set_content_height(10)
        self.area.set_hexpand(True)
        self.area.set_draw_func(self._draw)
        self.fraction = 0.0
        self.label = "waiting for live usb telemetry"

    def set_value(self, mbps: float | None):
        self.fraction = 0.0 if mbps is None else max(0.0, min(1.0, mbps / LINK_CAPACITY_MBPS))
        self.area.queue_draw()

    def _draw(self, area, ctx, w, h):
        import cairo
        cy = h / 2.0
        r = min(3.0, h / 2.0 - 0.5)
        # track
        ctx.set_source_rgba(1, 1, 1, 0.14)
        self._pill(ctx, 0, cy - r, w, r * 2, r); ctx.fill()
        if self.fraction > 0.001:
            fw = max(6.0, w * self.fraction)
            g = cairo.LinearGradient(0, 0, w, 0)
            g.add_color_stop_rgb(0.0, 1.0, 0.62, 0.06)
            g.add_color_stop_rgb(0.55, 1.0, 0.26, 0.32)
            g.add_color_stop_rgb(1.0, 0.86, 0.04, 0.56)
            ctx.set_source(g)
            self._pill(ctx, 0, cy - r, fw, r * 2, r); ctx.fill()

    @staticmethod
    def _pill(ctx, x, y, w, h, r):
        ctx.new_sub_path()
        ctx.arc(x + w - r, y + r, r, -math.pi / 2, math.pi / 2)
        ctx.arc(x + r, y + r, r, math.pi / 2, 3 * math.pi / 2)
        ctx.close_path()


class ThemePreview:
    """Mini dashboard preview for a theme card (Cairo vector tiles)."""

    def __init__(self, Gtk, theme: Theme, width: int = 360, height: int = 150):
        from .ui import text as T
        self.Gtk = Gtk
        self.theme = theme
        self.T = T
        self.area = Gtk.DrawingArea()
        self.area.set_content_height(height)
        self.area.set_hexpand(True)
        self.area.set_draw_func(self._draw)

    def _draw(self, area, ctx, w, h):
        T = self.T
        th = self.theme
        import math
        from .ui.theme import ink_on_background
        r, g, b = hex_rgb(th.background_color)
        ctx.set_source_rgb(r, g, b)
        ctx.rectangle(0, 0, w, h); ctx.fill()
        ink = ink_on_background(th.background_color)
        # mini pivot header
        sizes = max(16.0, min(30.0, h * 0.15))
        from .ui.theme import theme_font_weight
        preview_weight = theme_font_weight(th)
        T.draw_text(ctx, 12, sizes + 4, "start", preview_weight, sizes, ink, 0.96)
        T.draw_text(ctx, 12 + T.text_width(ctx, "start", "light", sizes) + 10, sizes + 4,
                    "world", "light", sizes, ink, 0.35)
        top = sizes + 12
        avail_h = h - top - 8
        pad = 5
        cols = 4
        gap = 5
        tw = (w - 24 - gap * (cols - 1)) / cols
        th_ = (avail_h - gap) / 2
        colors = []
        if th.tile_colors:
            for k in ("cpu", "gpu", "ram", "clock", "media", "network", "weather", "rss"):
                colors.append(th.tile_colors.get(k, th.accent))
        else:
            colors = [th.accent] * 8
        labels = ["cpu", "gpu", "memory", "clock", "network", "media", "weather", "news"]
        for i in range(8):
            c, rw = i % cols, i // cols
            x = 12 + c * (tw + gap)
            y = top + rw * (th_ + gap)
            cr, cg, cb = hex_rgb(colors[i % len(colors)])
            ctx.set_source_rgba(cr, cg, cb, th.tile_opacity)
            ctx.rectangle(x, y, tw, th_); ctx.fill()
            ts = max(7.0, min(11.0, th_ * 0.20))
            T.draw_text(ctx, x + 6, y + th_ - 5, labels[i], "semibold", ts, ink, 0.90)


# ---------------------------------------------------------------------------
# Control panel
# ---------------------------------------------------------------------------

class ControlPanel:
    def __init__(self, app) -> None:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gtk, GLib, Gdk
        from .ui import text as T
        load_fonts_file = getattr(T, "load_fonts", None)
        if load_fonts_file:
            load_fonts_file()

        self.Gtk = Gtk
        self.GLib = GLib
        self.Gdk = Gdk
        self.app = app
        self.info = _service_info()
        self.cfg: dict = {}
        self._ready = False
        self._logs_tick = 0.0
        self._stats_tick = 0.0
        self._status_tick = 0.0
        self._rec_tick = 0.0
        self._rec_status: dict = {}
        self._pivot_size = 0
        self._metrics: dict | None = None
        self._metrics_live = False
        self._loading = True
        self._autostart = False
        self._page = "home"
        self._pivot_buttons: dict[str, object] = {}
        self._accent_swatches: dict[str, Swatch] = {}
        self._bg_swatches: dict[str, Swatch] = {}
        self._pending_accent = "#0050EF"
        self._pending_bg = "black"
        self._pending_mode = "accent"
        self._log_filter = "all"
        self._log_filter_buttons: dict[str, object] = {}
        self.theme_manager = ThemeManager()
        self._theme_cards_box = None
        self._theme_cards: list = []
        self._theme_msg = None

        self._load_config_values()

        self.win = Gtk.ApplicationWindow(application=app)
        self.win.set_title("wigimod")
        self.win.set_default_size(1694, 1132)
        self.win.set_size_request(960, 660)
        self.win.set_decorated(True)
        self._install_css()
        self._build_titlebar()
        self._build_shell()
        self._load_ui_from_config()
        self._ready = True
        self._loading = False
        self._sync_widgets()
        self._refresh_log()
        self._update_stats()
        self._update_meter()
        self._sync_dirty()
        self._refresh_theme_cards()
        self.win.connect("close-request", self._on_close)
        GLib.timeout_add(700, self._tick)
        GLib.timeout_add(260, self._responsive_tick)

    # -- CSS ---------------------------------------------------------------
    def _install_css(self):
        Gtk = self.Gtk
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            window { background: #080808; color: #f4f4f4; }
            headerbar { background: #0a0a0a; border: none; box-shadow: none; min-height: 38px; padding: 0 6px; }
            headerbar windowcontrols { margin: 0; padding: 0; }
            headerbar windowcontrols button { color: #e8e8e8; min-height: 24px; min-width: 24px; padding: 2px 6px; }
            headerbar windowcontrols button:hover { background: #1b1b1b; }
            label { font-family: "Selawik"; }
            label.wordmark { font-family: "Selawik Light"; font-size: 39px; color: #ffffff; letter-spacing: -0.8px; }
            label.status { font-family: "Selawik"; font-size: 16px; color: #e8e8e8; }
            label.section { font-family: "Selawik Light"; font-size: 25px; color: #f4f4f4; margin-top: 4px; }
            label.sublabel { font-size: 14px; color: #8a8a8a; }
            label.fieldlabel { font-size: 15px; color: #c8c8c8; }
            label.value { font-family: "Selawik Light"; font-size: 21px; color: #ffffff; }
            label.hint { font-size: 13px; color: #8a8a8a; }
            label.msg { font-size: 13px; color: #ff9c3a; }
            label.statvalue { font-family: "Selawik Light"; font-size: 54px; color: #ffffff; }
            label.statlabel { font-size: 15px; color: #9a9a9a; }
            label.statnote { font-size: 12px; color: #6d6d6d; }
            button.pivot { background: none; border: none; box-shadow: none; padding: 0 4px 0 0; margin: 0; min-height: 0; color: #6b6b6b; font-family: "Selawik Light"; font-weight: 300; transition: color 160ms ease; }
            button.pivot:hover { color: #b8b8b8; }
            button.pivot.active { color: #ffffff; }
            .edge { margin-left: 48px; margin-right: 48px; }
            button.tile { background: none; border: none; box-shadow: none; padding: 0; margin: 0; border-radius: 0; transition: transform 140ms ease; }
            button.tile:hover { transform: scale(1.018); }
            button.tile:active { transform: scale(0.965); }
            button.tile:focus-visible { outline: 2px solid #ff9a1f; outline-offset: 2px; }
            button.flattext { background: none; border: none; box-shadow: none; padding: 4px 12px; color: #f0f0f0; font-family: "Selawik Light"; font-size: 22px; }
            button.flattext:hover { color: #ffffff; }
            button.flattext.primary { color: #ffffff; }
            button.iconbutton { background: none; border: none; box-shadow: none; padding: 6px; min-height: 0; min-width: 0; color: #f4f4f4; border-radius: 20px; }
            button.iconbutton:hover { background: #1b1b1b; }
            button.swatch { background: none; border: 2px solid #2c2c2c; box-shadow: none; padding: 0; border-radius: 2px; min-height: 0; min-width: 0; }
            button.swatch:hover { border-color: #8a8a8a; }
            button.swatch.selected { border-color: #ffffff; }
            button.seg { background: #111111; border: 1px solid #2c2c2c; box-shadow: none; color: #8f8f8f; padding: 7px 15px; border-radius: 2px; font-size: 14px; }
            button.seg:hover { color: #ffffff; border-color: #666666; }
            button.seg.selected { color: #ffffff; background: #1b1b1b; border-color: #ffffff; }
            button.action { background: #161616; border: 1px solid #343434; box-shadow: none; color: #f4f4f4; padding: 10px 18px; border-radius: 2px; font-family: "Selawik Light"; font-size: 18px; }
            button.action:hover { border-color: #9a9a9a; background: #1e1e1e; }
            button.action:focus-visible { outline: 2px solid #ff9a1f; outline-offset: 2px; }
            button.save { background-image: linear-gradient(90deg, #ff8a00, #e6007e); border: none; box-shadow: none; color: #ffffff; padding: 10px 24px; border-radius: 2px; font-family: "Selawik Light"; font-size: 19px; }
            button.save:hover { background-image: linear-gradient(90deg, #ffa229, #ff1a93); }
            entry { background: #121212; border: 1px solid #2c2c2c; border-radius: 2px; color: #f4f4f4; padding: 7px 10px; min-height: 22px; font-size: 14px; }
            entry:focus { border-color: #ff9a1f; }
            spinbutton { background: #121212; border: 1px solid #2c2c2c; border-radius: 2px; color: #f4f4f4; }
            spinbutton text { background: #121212; color: #f4f4f4; }
            scale { min-height: 28px; }
            scale trough { background: #222222; border-radius: 3px; min-height: 6px; }
            scale highlight { background-image: linear-gradient(90deg, #ff8a00, #e6007e); border-radius: 3px; min-height: 6px; }
            scale slider { min-width: 16px; min-height: 16px; background: #ffffff; border-radius: 8px; }
            switch { background: #222222; border-radius: 12px; color: #888888; }
            switch:checked { background: #ff8a00; }
            switch slider { background: #ffffff; border-radius: 9px; min-width: 18px; min-height: 18px; }
            scrolledwindow { border: none; background: transparent; }
            scrolledwindow.inbox { background: #101010; border: 1px solid #2a2a2a; border-radius: 2px; }
            textview { background: transparent; color: #d6d6d6; }
            textview.log { font-family: monospace; font-size: 12px; background: transparent; color: #cfcfcf; }
            textview.feeds { font-family: "Selawik"; font-size: 14px; }
            .savebar { background: #0d0d0d; border-top: 1px solid #202020; padding: 8px 28px; }
            .footer { background: #080808; }
            .statcard { background: #101010; border: 1px solid #1f1f1f; border-radius: 2px; padding: 18px 20px; }
            .statcard.active { border-color: #ff8a00; }
            .helpbox { background: #101010; border-left: 3px solid #ff8a00; padding: 16px 20px; }
            .sectionrule { background: #1f1f1f; min-height: 1px; }
        """)
        Gtk.StyleContext.add_provider_for_display(
            self.win.get_display(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._pivot_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            self.win.get_display(), self._pivot_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._edge_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            self.win.get_display(), self._edge_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._set_edge(48)
        self._set_pivot_size(92)

    def _set_pivot_size(self, size: int):
        size = int(max(32, min(104, size)))
        if size == self._pivot_size:
            return
        self._pivot_size = size
        self._pivot_css.load_from_data(
            f"button.pivot {{ font-size: {size}px; }}".encode())

    def _set_edge(self, px: int):
        px = int(max(20, min(72, px)))
        if getattr(self, "_edge_px", None) == px:
            return
        self._edge_px = px
        self._edge_css.load_from_data(
            f".edge {{ margin-left: {px}px; margin-right: {px}px; }}".encode())

    def _responsive_tick(self):
        try:
            w = self.win.get_width()
            if w > 0:
                edge = int(round(w * 0.0283))
                spacing = max(18, min(32, int(round(w * 0.0165))))
                self.pivot_bar.set_spacing(spacing)
                # Seven pivot tabs must fit one line: measured Selawik Light
                # advance total for home/dashboard/browser/monitor/themes/stats/log
                # is ~19.8 px per px of font size.
                avail = max(300, w - 2 * edge - 6 * spacing)
                self._set_pivot_size(int(min(92, max(30, avail / 20.0))))
                self._set_edge(edge)
        except Exception:
            pass
        return True

    # -- config load/read --------------------------------------------------
    def _load_config_values(self) -> None:
        try:
            self.cfg = json.loads(Path(self.info["config"]).read_text())
        except Exception:
            self.cfg = {}

    def _content(self) -> dict:
        c = self.cfg.get("content")
        return c if isinstance(c, dict) else {}

    def _first_location(self) -> dict:
        c = self._content()
        weather = c.get("weather") if isinstance(c.get("weather"), dict) else {}
        locs = weather.get("locations") or []
        if locs and isinstance(locs[0], dict):
            return locs[0]
        return {"id": "home", "name": "New York", "lat": 40.7185, "lon": -74.0025, "units": "metric"}

    def _feeds(self) -> list[dict]:
        c = self._content()
        feeds = c.get("feeds")
        srcs = feeds.get("sources") if isinstance(feeds, dict) else (feeds if isinstance(feeds, list) else [])
        return [s for s in (srcs or []) if isinstance(s, dict) and s.get("url")]

    def _refresh_minutes(self, key: str, default: float) -> float:
        c = self._content()
        refs = c.get("refresh") if isinstance(c.get("refresh"), dict) else {}
        try:
            return float(refs.get(key, default))
        except (TypeError, ValueError):
            return default

    def _mirror_fps(self) -> int:
        for p in self.cfg.get("pages", []):
            if p.get("kind") == "mirror":
                return int((p.get("mirror") or {}).get("fps", 30))
        return 30

    # -- title bar ---------------------------------------------------------
    def _build_titlebar(self):
        Gtk = self.Gtk
        hb = Gtk.HeaderBar()
        hb.add_css_class("wigimod-titlebar")
        hb.set_show_title_buttons(True)
        hb.set_decoration_layout(":minimize,maximize,close")
        _spacer = Gtk.Box()
        _spacer.set_hexpand(True)
        hb.set_title_widget(_spacer)
        self.win.set_titlebar(hb)

    def _build_brand_row(self):
        Gtk = self.Gtk
        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        brand.add_css_class("edge")
        brand.set_valign(Gtk.Align.CENTER)
        mark = MarkArt(Gtk, 42)
        word = Gtk.Label(label="wigimod")
        word.add_css_class("wordmark")
        wm = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        wm.set_valign(Gtk.Align.CENTER)
        wm.append(mark.area)
        wm.append(word)
        brand.append(wm)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        brand.append(spacer)
        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=11)
        right.set_valign(Gtk.Align.CENTER)
        self.status_dot = Gtk.DrawingArea()
        self.status_dot.set_content_width(11)
        self.status_dot.set_content_height(11)
        self.status_dot.set_draw_func(self._draw_status_dot)
        self.status_label = Gtk.Label(label="service stopped")
        self.status_label.add_css_class("status")
        self._restart_icon = RestartIcon(Gtk)
        self._restart_icon.button.connect("clicked", lambda *_: self._restart_service())
        right.append(self.status_dot)
        right.append(self.status_label)
        right.append(self._restart_icon.button)
        brand.append(right)
        return brand

    def _draw_status_dot(self, area, ctx, w, h):
        active = bool(getattr(self, "_service_active", False))
        if active:
            ctx.set_source_rgb(0.35, 0.86, 0.45)
        else:
            ctx.set_source_rgb(0.85, 0.28, 0.32)
        ctx.arc(w / 2, h / 2, 3.8, 0, math.tau); ctx.fill()

    # -- shell / pivot / stack --------------------------------------------
    def _make_page_scroller(self, box):
        Gtk = self.Gtk
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_hexpand(True)
        sc.set_vexpand(True)
        sc.set_child(box)
        return sc

    def _build_shell(self):
        Gtk = self.Gtk
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_hexpand(True); outer.set_vexpand(True)
        self.win.set_child(outer)

        brand = self._build_brand_row()
        brand.set_margin_top(8)
        outer.append(brand)

        # Pivot header row
        self.pivot_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=28)
        self.pivot_bar.add_css_class("edge")
        self.pivot_bar.set_margin_top(12)
        self.pivot_bar.set_margin_bottom(14)
        outer.append(self.pivot_bar)
        for order, key in enumerate(("home", "dashboard", "browser", "monitor", "themes", "stats", "log")):
            b = Gtk.Button(label=key)
            b.add_css_class("pivot")
            b.set_can_focus(True)
            b.connect("clicked", lambda _b, k=key: self.show_page(k))
            self.pivot_bar.append(b)
            self._pivot_buttons[key] = b

        # Stack
        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True); self.stack.set_vexpand(True)
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(260)
        self.stack.set_vhomogeneous(False)
        self.stack.set_hhomogeneous(True)
        outer.append(self.stack)

        self._build_home_page()
        self._build_dashboard_page()
        self._build_browser_page()
        self._build_monitor_page()
        self._build_themes_page()
        self._build_stats_page()
        self._build_log_page()

        # Save bar (hidden until something changed)
        self.savebar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.savebar.add_css_class("savebar")
        self.savebar.set_halign(Gtk.Align.FILL)
        filler = Gtk.Box(); filler.set_hexpand(True)
        self.savebar.append(filler)
        self.btn_save = Gtk.Button(label="save & restart")
        self.btn_save.add_css_class("save")
        self.btn_save.connect("clicked", self._save)
        self.savebar.append(self.btn_save)
        outer.append(self.savebar)

        # Footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.add_css_class("footer")
        footer.add_css_class("edge")
        footer.set_valign(Gtk.Align.END)
        footer.set_margin_top(8)
        footer.set_margin_bottom(24)
        self.meter = Meter(Gtk)
        meter_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        meter_wrap.set_size_request(150, 10)
        meter_wrap.set_valign(Gtk.Align.CENTER)
        self.meter.area.set_hexpand(False)
        self.meter.area.set_size_request(150, 10)
        meter_wrap.append(self.meter.area)
        footer.append(meter_wrap)
        self.meter_label = Gtk.Label(label="waiting for live usb telemetry")
        self.meter_label.add_css_class("hint")
        self.meter_label.set_xalign(0)
        footer.append(self.meter_label)
        spacer2 = Gtk.Box()
        spacer2.set_hexpand(True)
        footer.append(spacer2)
        self.msg = Gtk.Label(label="")
        self.msg.add_css_class("msg")
        footer.append(self.msg)
        self.btn_start = Gtk.Button(label="start")
        self.btn_start.add_css_class("flattext")
        self.btn_start.connect("clicked", lambda *_: self._service("start"))
        self.btn_stop = Gtk.Button(label="stop")
        self.btn_stop.add_css_class("flattext")
        self.btn_stop.connect("clicked", lambda *_: self._service("stop"))
        footer.append(self.btn_start)
        footer.append(self.btn_stop)
        outer.append(footer)

        self._update_pivot_styles()
        self.stack.set_visible_child_name("home")

        # Keyboard navigation
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", self._on_key_pressed)
        self.win.add_controller(key)

    def _on_key_pressed(self, controller, keyval, keycode, state):
        Gdk = self.Gdk
        Gtk = self.Gtk
        focus = self.win.get_focus()
        editing = isinstance(focus, (Gtk.Text, Gtk.TextView))
        pages = ["home", "dashboard", "browser", "monitor", "themes", "stats", "log"]
        idx = pages.index(self._page) if self._page in pages else 0
        mod = state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)
        if not editing:
            if keyval == Gdk.KEY_Left or (mod and keyval == Gdk.KEY_Page_Up):
                self.show_page(pages[max(0, idx - 1)])
                return True
            if keyval == Gdk.KEY_Right or (mod and keyval == Gdk.KEY_Page_Down):
                self.show_page(pages[min(len(pages) - 1, idx + 1)])
                return True
            digits = {Gdk.KEY_1: 0, Gdk.KEY_2: 1, Gdk.KEY_3: 2, Gdk.KEY_4: 3, Gdk.KEY_5: 4,
                      Gdk.KEY_6: 5, Gdk.KEY_7: 6}
            if not mod and keyval in digits:
                self.show_page(pages[digits[keyval]])
                return True
        return False

    def _update_pivot_styles(self):
        for key, b in self._pivot_buttons.items():
            if key == self._page:
                b.add_css_class("active")
            else:
                b.remove_css_class("active")

    def show_page(self, name: str):
        if name not in self._pivot_buttons:
            return
        pages = ["home", "dashboard", "browser", "monitor", "themes", "stats", "log"]
        old = pages.index(self._page) if self._page in pages else 0
        new = pages.index(name)
        if new > old:
            self.stack.set_transition_type(self.Gtk.StackTransitionType.SLIDE_LEFT)
        elif new < old:
            self.stack.set_transition_type(self.Gtk.StackTransitionType.SLIDE_RIGHT)
        self._page = name
        self._update_pivot_styles()
        self.stack.set_visible_child_name(name)
        if name == "log":
            self._refresh_log()
        elif name == "stats":
            self._update_stats()
        elif name == "themes":
            self._refresh_theme_cards()
        elif name == "browser":
            self._refresh_browser_status()

    # -- home page ---------------------------------------------------------
    def _build_home_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.add_css_class("edge")
        box.set_margin_top(6); box.set_margin_bottom(10)
        box.set_hexpand(True); box.set_vexpand(True)
        grid = Gtk.Grid()
        grid.set_row_homogeneous(True)
        grid.set_column_homogeneous(True)
        grid.set_row_spacing(12)
        grid.set_column_spacing(12)
        grid.set_hexpand(True); grid.set_vexpand(True)
        box.append(grid)
        self.stack.add_named(box, "home")

        def add(key, label, col, row, cols_, rows_, cb, sub=None, lsize=None):
            t = ZuneTile(Gtk, key, label, cb, sub, label_size=lsize)
            t.button.set_size_request(100, 80)
            grid.attach(t.button, col, row, cols_, rows_)
            return t

        self.home_tiles = {}
        self.home_tiles["dashboard"] = add("dashboard", "dashboard", 0, 0, 2, 2,
                                           lambda: self.show_page("dashboard"), lsize=64)
        self.home_tiles["monitor"] = add("monitor", "extra monitor", 2, 0, 2, 1,
                                         lambda: self.show_page("monitor"), lsize=42)
        self.home_tiles["stats"] = add("stats", "stats", 2, 1, 2, 1,
                                       lambda: self.show_page("stats"), lsize=42)
        self.home_tiles["screenshot"] = add("screenshot", "screenshot", 4, 0, 2, 1,
                                            self._take_screenshot, lsize=42)
        self.home_tiles["log"] = add("log", "log", 4, 1, 2, 1,
                                     lambda: self.show_page("log"), lsize=42)
        self.home_tiles["themes"] = add("themes", "themes", 0, 2, 1, 1,
                                        lambda: self.show_page("themes"), lsize=36)
        self.home_tiles["brightness"] = add("brightness", "brightness", 1, 2, 1, 1,
                                            lambda: self.show_page("dashboard"), lsize=36)
        self.home_tiles["config"] = add("config", "config folder", 2, 2, 1, 1, self._open_folder, lsize=36)
        self.home_tiles["topbar"] = add("topbar", "top bar", 3, 2, 1, 1, self._install_topbar, lsize=36)
        self.home_tiles["login"] = add("login", "start at login", 4, 2, 2, 1,
                                       self._toggle_autostart_from_tile,
                                       lambda: "on" if self._autostart else "off", lsize=36)
        self.autostart_tile = self.home_tiles["login"]
        self.home_tiles["record"] = add("record", "screen record", 0, 3, 4, 1,
                                        self._toggle_recording, self._recording_subtitle, lsize=42)
        self.home_tiles["record"].button.set_tooltip_text(
            "start or stop recording the rendered WigiDash screen to an MP4 (up to 5 minutes)")
        self.home_tiles["videos"] = add("videos", "videos", 4, 3, 2, 1,
                                        self._open_videos, lsize=42)
        self.home_tiles["videos"].button.set_tooltip_text("open the WigiMod screen recordings folder")
        self._val_bright = lambda: int(self.sl_bright.get_value()) if hasattr(self, "sl_bright") else 80

    # -- dashboard page ----------------------------------------------------
    def _section(self, parent, title: str):
        Gtk = self.Gtk
        lbl = Gtk.Label(label=title.lower(), xalign=0)
        lbl.add_css_class("section")
        lbl.set_margin_top(12)
        parent.append(lbl)
        rule = Gtk.Box()
        rule.add_css_class("sectionrule")
        rule.set_margin_bottom(6)
        parent.append(rule)

    def _row(self, parent, label: str, spacing: int = 12):
        Gtk = self.Gtk
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
        ll = Gtk.Label(label=label.lower(), xalign=0)
        ll.add_css_class("fieldlabel")
        ll.set_size_request(150, -1)
        row.append(ll)
        parent.append(row)
        return row

    def _build_dashboard_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("edge")
        box.set_margin_top(8); box.set_margin_bottom(24)
        box.set_hexpand(True)
        sc = self._make_page_scroller(box)
        self.stack.add_named(sc, "dashboard")

        # --- theme ---
        self._section(box, "theme")
        row = self._row(box, "background")
        for name, color in (("black", "#000000"), ("white", "#f4f4f4")):
            sw = Swatch(Gtk, color, self._pick_bg, label=name, width=92, height=34)
            self._bg_swatches[name] = sw
            row.append(sw.button)
        row = self._row(box, "accent")
        swgrid = Gtk.Grid()
        swgrid.set_row_spacing(8); swgrid.set_column_spacing(8)
        row.append(swgrid)
        for i, (name, hx) in enumerate(WP_ACCENTS):
            sw = Swatch(Gtk, hx, self._pick_accent, label=None, width=42, height=28)
            sw.button.set_tooltip_text(name.lower())
            self._accent_swatches[hx.upper()] = sw
            swgrid.attach(sw.button, i % 10, i // 10, 1, 1)
        row = self._row(box, "tiles")
        self.btn_mode_accent = Gtk.Button(label="one accent")
        self.btn_mode_accent.add_css_class("seg")
        self.btn_mode_accent.connect("clicked", lambda *_: self._pick_mode("accent"))
        self.btn_mode_multi = Gtk.Button(label="colorful")
        self.btn_mode_multi.add_css_class("seg")
        self.btn_mode_multi.connect("clicked", lambda *_: self._pick_mode("colorful"))
        row.append(self.btn_mode_accent); row.append(self.btn_mode_multi)

        self.sw_fps = Gtk.Switch()
        self.sw_fps.connect("notify::active", lambda *_: self._mark_dirty())
        row = self._row(box, "show fps chip")
        row.append(self.sw_fps)
        self.sw_flip = Gtk.Switch()
        self.sw_flip.connect("notify::active", lambda *_: self._mark_dirty())
        row = self._row(box, "live tile flips")
        row.append(self.sw_flip)
        self.sw_hour12 = Gtk.Switch()
        self.sw_hour12.connect("notify::active", lambda *_: self._mark_dirty())
        row = self._row(box, "12-hour clock")
        row.append(self.sw_hour12)
        row = self._row(box, "brightness")
        self.sl_bright = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 100, 5)
        self.sl_bright.set_draw_value(False)
        self.sl_bright.set_hexpand(True)
        self.lbl_bright = Gtk.Label(label="80%")
        self.lbl_bright.add_css_class("value")
        self.lbl_bright.set_size_request(64, -1)
        self.lbl_bright.set_xalign(1)
        self.sl_bright.connect("value-changed", self._on_bright_changed)
        row.append(self.sl_bright); row.append(self.lbl_bright)

        # --- weather ---
        self._section(box, "weather")
        loc = self._first_location()
        row = self._row(box, "place")
        self.ent_w_name = Gtk.Entry()
        self.ent_w_name.set_hexpand(True)
        self.ent_w_name.connect("changed", lambda *_: self._mark_dirty())
        row.append(self.ent_w_name)
        row = self._row(box, "latitude")
        self.ent_w_lat = Gtk.Entry()
        self.ent_w_lat.set_size_request(110, -1)
        self.ent_w_lat.connect("changed", lambda *_: self._mark_dirty())
        row.append(self.ent_w_lat)
        row.append(Gtk.Label(label="longitude"))
        self.ent_w_lon = Gtk.Entry()
        self.ent_w_lon.set_size_request(110, -1)
        self.ent_w_lon.connect("changed", lambda *_: self._mark_dirty())
        row.append(self.ent_w_lon)
        row = self._row(box, "units")
        self.btn_units_metric = Gtk.Button(label="metric")
        self.btn_units_metric.add_css_class("seg")
        self.btn_units_metric.connect("clicked", lambda *_: self._pick_units("metric"))
        self.btn_units_imperial = Gtk.Button(label="imperial")
        self.btn_units_imperial.add_css_class("seg")
        self.btn_units_imperial.connect("clicked", lambda *_: self._pick_units("imperial"))
        row.append(self.btn_units_metric); row.append(self.btn_units_imperial)
        row = self._row(box, "refresh")
        self.sp_wrefresh = Gtk.SpinButton.new_with_range(5, 180, 5)
        self.sp_wrefresh.connect("value-changed", lambda *_: self._mark_dirty())
        row.append(self.sp_wrefresh)
        hint = Gtk.Label(label="minutes"); hint.add_css_class("sublabel"); row.append(hint)
        hint2 = Gtk.Label(label="met norway · cache expiry respected"); hint2.add_css_class("hint")
        row.append(hint2)

        # --- news feeds ---
        self._section(box, "news feeds")
        hint = Gtk.Label(label="one feed per line: name | https://example.com/feed.xml", xalign=0)
        hint.add_css_class("hint")
        box.append(hint)
        fsw = Gtk.ScrolledWindow()
        fsw.add_css_class("inbox")
        fsw.set_min_content_height(108)
        fsw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.feed_view = Gtk.TextView()
        self.feed_view.add_css_class("feeds")
        self.feed_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.feed_view.set_top_margin(8); self.feed_view.set_bottom_margin(8)
        self.feed_view.set_left_margin(10); self.feed_view.set_right_margin(10)
        self.feed_buffer = self.feed_view.get_buffer()
        self.feed_buffer.connect("changed", lambda *_: self._mark_dirty())
        fsw.set_child(self.feed_view)
        box.append(fsw)
        row = self._row(box, "refresh")
        self.sp_frefresh = Gtk.SpinButton.new_with_range(5, 180, 5)
        self.sp_frefresh.connect("value-changed", lambda *_: self._mark_dirty())
        row.append(self.sp_frefresh)
        hint = Gtk.Label(label="minutes"); hint.add_css_class("sublabel"); row.append(hint)
        hint2 = Gtk.Label(label="tiles rotate through headlines; tap a story to read"); hint2.add_css_class("hint")
        row.append(hint2)

    # -- browser page ------------------------------------------------------
    def _browser_cache_path(self):
        try:
            from .core.paths import cache_dir
            return cache_dir() / "pages"
        except Exception:
            return Path.home() / ".cache" / "wigimod" / "pages"

    def _refresh_browser_status(self):
        if not hasattr(self, "lbl_browser_engine"):
            return
        engine = ""
        try:
            from .backends.linux.webpage_loader import find_webkit_browser
            engine = find_webkit_browser() or ""
        except Exception:
            engine = ""
        self.lbl_browser_engine.set_text(("persistent renderer: " + engine) if engine else
                                         "persistent renderer: playwright webkit not found")
        p = self._browser_cache_path()
        files = []
        try:
            if p.is_dir():
                files = [f for f in p.iterdir() if f.is_file()]
        except Exception:
            files = []
        total = 0
        try:
            total = sum(f.stat().st_size for f in files)
        except Exception:
            pass
        self.lbl_browser_cache.set_text(f"{len(files)} cached files · {total / (1024 * 1024):.1f} MB · 6-hour disk cache")

    def _set_browser_home(self, value: str):
        self.ent_home.set_text(value)
        self._mark_dirty()

    def _open_browser_cache(self):
        try:
            p = self._browser_cache_path()
            p.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["xdg-open", str(p)])
        except Exception as exc:
            self.msg.set_text(f"could not open cache folder: {exc}")

    def _clear_browser_cache(self):
        p = self._browser_cache_path()
        removed = 0
        try:
            if p.is_dir():
                for f in list(p.iterdir()):
                    try:
                        if f.is_file():
                            f.unlink()
                            removed += 1
                        elif f.is_dir():
                            shutil.rmtree(f, ignore_errors=True)
                    except Exception:
                        pass
        except Exception:
            pass
        self.msg.set_text(f"cleared {removed} cached browser page file(s)")
        self._refresh_browser_status()

    def _build_browser_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("edge")
        box.set_margin_top(8); box.set_margin_bottom(24)
        box.set_hexpand(True)
        sc = self._make_page_scroller(box)
        self.stack.add_named(sc, "browser")

        self._section(box, "browser")
        hint = Gtk.Label(label="browser page/tab, browser tile and rss stories open the on-device windows 8.1 internet explorer view", xalign=0)
        hint.add_css_class("hint")
        box.append(hint)
        row = self._row(box, "startup page")
        self.ent_home = Gtk.Entry()
        self.ent_home.set_placeholder_text("https://duckduckgo.com/")
        self.ent_home.set_hexpand(True)
        self.ent_home.set_tooltip_text("page loaded when the browser page or tile opens; leave empty for a blank new-tab page; the in-browser home button returns to the wigimod start screen")
        self.ent_home.connect("changed", lambda *_: self._mark_dirty())
        row.append(self.ent_home)
        row = self._row(box, "quick set")
        b_ddg = Gtk.Button(label="duckduckgo")
        b_ddg.add_css_class("seg")
        b_ddg.connect("clicked", lambda *_: self._set_browser_home("https://duckduckgo.com/"))
        row.append(b_ddg)
        b_blank = Gtk.Button(label="blank new tab")
        b_blank.add_css_class("seg")
        b_blank.connect("clicked", lambda *_: self._set_browser_home(""))
        row.append(b_blank)
        hint = Gtk.Label(label="startup page opens blank with the keyboard when empty; typing non-URLs searches duckduckgo; browser home goes to the wigimod start screen", xalign=0)
        hint.add_css_class("hint")
        box.append(hint)

        row = self._row(box, "renderer")
        self.lbl_browser_engine = Gtk.Label(label="headless renderer: checking…", xalign=0)
        self.lbl_browser_engine.add_css_class("hint")
        self.lbl_browser_engine.set_hexpand(True)
        from gi.repository import Pango
        self.lbl_browser_engine.set_ellipsize(Pango.EllipsizeMode.END)
        row.append(self.lbl_browser_engine)
        b_refresh = Gtk.Button(label="rescan")
        b_refresh.add_css_class("seg")
        b_refresh.connect("clicked", lambda *_: self._refresh_browser_status())
        row.append(b_refresh)

        self._section(box, "tabs and navigation")
        helpbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        helpbox.add_css_class("helpbox")
        for line in (
            "browser page/tab: appears in the device pivot as browser; history and tabs are kept while switching pages",
            "browser tile: opens the startup page above (or a blank new-tab keyboard page when empty)",
            "back / forward: real per-tab browser history; buttons are disabled at the ends of history",
            "home: exits the browser and returns to the wigimod start screen",
            "keyboard: tap the address bar or webpage text field for the on-screen qwerty + 123 keyboard, then GO",
            "rss stories: tapping a story opens it with up to six sibling stories as tabs",
            "reading: drag to scroll with inertia or swipe up/down; swipe right goes back",
            "renderer: persistent headless playwright webkit context; screenshots are cached in the page cache for six hours",
        ):
            l = Gtk.Label(label=line, xalign=0)
            l.set_wrap(True)
            l.set_justify(Gtk.Justification.LEFT)
            l.add_css_class("fieldlabel")
            helpbox.append(l)
        box.append(helpbox)

        self._section(box, "page cache")
        row = self._row(box, "cached pages")
        self.lbl_browser_cache = Gtk.Label(label="0 cached files · 0.0 MB · 6-hour disk cache", xalign=0)
        self.lbl_browser_cache.add_css_class("hint")
        self.lbl_browser_cache.set_hexpand(True)
        row.append(self.lbl_browser_cache)
        b_open = Gtk.Button(label="open folder")
        b_open.add_css_class("seg")
        b_open.connect("clicked", lambda *_: self._open_browser_cache())
        row.append(b_open)
        b_clear = Gtk.Button(label="clear cache")
        b_clear.add_css_class("seg")
        b_clear.connect("clicked", lambda *_: self._clear_browser_cache())
        row.append(b_clear)
        hint = Gtk.Label(label="clearing the cache only removes rendered page screenshots; it does not touch dashboard.json", xalign=0)
        hint.add_css_class("hint")
        box.append(hint)
        self._refresh_browser_status()

    # -- monitor page ------------------------------------------------------
    def _build_monitor_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class("edge")
        box.set_margin_top(8); box.set_margin_bottom(24)
        box.set_hexpand(True)
        sc = self._make_page_scroller(box)
        self.stack.add_named(sc, "monitor")

        self._section(box, "extra monitor")
        row = self._row(box, "target fps")
        self.sl_mirror = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 5, 30, 1)
        self.sl_mirror.set_draw_value(False)
        self.sl_mirror.set_hexpand(True)
        self.lbl_mirror = Gtk.Label(label="30 fps")
        self.lbl_mirror.add_css_class("value")
        self.lbl_mirror.set_size_request(84, -1)
        self.lbl_mirror.set_xalign(1)
        self.sl_mirror.connect("value-changed", self._on_mirror_changed)
        row.append(self.sl_mirror); row.append(self.lbl_mirror)
        hint = Gtk.Label(label="30 = smooth; the usb transport still sends only changed row bands", xalign=0)
        hint.add_css_class("hint"); box.append(hint)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        row.set_margin_top(8)
        self.btn_topbar = Gtk.Button(label="install top bar")
        self.btn_topbar.add_css_class("action")
        self.btn_topbar.connect("clicked", lambda *_: self._install_topbar())
        row.append(self.btn_topbar)
        self.lbl_topbar = Gtk.Label(label="gnome top bar on the extra monitor", xalign=0)
        self.lbl_topbar.add_css_class("hint")
        row.append(self.lbl_topbar)
        box.append(row)

        self._section(box, "on-device gestures")
        helpbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        helpbox.add_css_class("helpbox")
        lines = (
            "long-press a tile or tap edit to move, resize, recolor, unpin or add tiles",
            "press a tile: it tilts toward your finger; release to open its page",
            "swipe left / right: move between desktop, start and world pages",
            "tap the big lowercase pivot titles to jump between pages",
            "tap the Browser tile to launch the on-device IE view; news rows open stories too",
            "drag to scroll webpages; swipe right goes back",
            "tap the address bar in the browser for the on-screen keyboard",
            "browser back / forward / home step through per-tab history; configure it in the browser tab",
            "desktop text fields: tap a text box in the mirrored desktop to open the on-screen keyboard; keys are injected into the focused host app",
        )
        for line in lines:
            l = Gtk.Label(label=line, xalign=0)
            l.set_wrap(True)
            l.set_justify(Gtk.Justification.LEFT)
            l.add_css_class("fieldlabel")
            helpbox.append(l)
        box.append(helpbox)

    # -- themes page -------------------------------------------------------
    def _build_themes_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("edge")
        box.set_margin_top(10); box.set_margin_bottom(24)
        box.set_hexpand(True)
        sc = self._make_page_scroller(box)
        self.stack.add_named(sc, "themes")
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        hint = Gtk.Label(label="data-only themes  ·  theme.json + png/jpg/svg  ·  applied live, no restart",
                         xalign=0)
        hint.add_css_class("hint")
        hint.set_hexpand(True)
        bar.append(hint)
        self.btn_theme_zip = Gtk.Button(label="import zip")
        self.btn_theme_zip.add_css_class("action")
        self.btn_theme_zip.connect("clicked", lambda *_: self._import_theme_dialog(zip_=True))
        bar.append(self.btn_theme_zip)
        self.btn_theme_folder = Gtk.Button(label="import folder")
        self.btn_theme_folder.add_css_class("action")
        self.btn_theme_folder.connect("clicked", lambda *_: self._import_theme_dialog(zip_=False))
        bar.append(self.btn_theme_folder)
        box.append(bar)
        self._theme_msg = Gtk.Label(label="", xalign=0)
        self._theme_msg.add_css_class("hint")
        box.append(self._theme_msg)
        self._theme_cards_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self._theme_cards_box)

    def _refresh_theme_cards(self):
        if self._theme_cards_box is None:
            return
        Gtk = self.Gtk
        while True:
            child = self._theme_cards_box.get_first_child()
            if child is None:
                break
            self._theme_cards_box.remove(child)
        self._theme_cards = []
        try:
            themes = self.theme_manager.list_themes()
        except Exception as exc:
            if self._theme_msg is not None:
                self._theme_msg.set_text(f"could not list themes: {exc}")
            themes = []
        active_preset = str((self.cfg.get("theme") or {}).get("preset", "") or "")
        errs = self.theme_manager.validation_errors()
        if errs and self._theme_msg is not None and not self._theme_msg.get_text():
            self._theme_msg.set_text("theme warnings: " + "; ".join(errs[:2]))
        if not themes:
            lbl = Gtk.Label(label="no themes found — import a theme .zip or folder", xalign=0)
            lbl.add_css_class("hint")
            self._theme_cards_box.append(lbl)
            return
        for theme in themes:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            card.add_css_class("statcard")
            if active_preset == theme.id:
                card.add_css_class("active")
            pv = ThemePreview(Gtk, theme)
            card.append(pv.area)
            name_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            nm = Gtk.Label(label=theme.name.lower(), xalign=0)
            nm.add_css_class("section")
            nm.set_hexpand(True)
            name_row.append(nm)
            tag = "built-in" if theme.builtin else "community"
            tl = Gtk.Label(label=f"{theme.author.lower()}  ·  v{theme.version}  ·  {tag}")
            tl.add_css_class("hint")
            name_row.append(tl)
            card.append(name_row)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            applied = active_preset == theme.id
            b_apply = Gtk.Button(label="applied" if applied else "apply live")
            b_apply.add_css_class("seg")
            if applied:
                b_apply.add_css_class("selected")
            b_apply.connect("clicked", lambda _b, tid=theme.id: self._apply_theme_live(tid))
            row.append(b_apply)
            b_export = Gtk.Button(label="export")
            b_export.add_css_class("seg")
            b_export.connect("clicked", lambda _b, tid=theme.id: self._export_theme_dialog(tid))
            row.append(b_export)
            b_dup = Gtk.Button(label="duplicate")
            b_dup.add_css_class("seg")
            b_dup.connect("clicked", lambda _b, tid=theme.id: self._duplicate_theme(tid))
            row.append(b_dup)
            if not theme.builtin:
                b_del = Gtk.Button(label="delete")
                b_del.add_css_class("seg")
                b_del.connect("clicked", lambda _b, tid=theme.id: self._delete_theme(tid))
                row.append(b_del)
            card.append(row)
            self._theme_cards_box.append(card)
            self._theme_cards.append((theme, card, b_apply))

    def _theme_error(self, exc: Exception, title: str = "theme error"):
        msg = f"{title}: {exc}"
        if self._theme_msg is not None:
            self._theme_msg.set_text(msg)
        try:
            dlg = self.Gtk.AlertDialog()
            dlg.set_message(title)
            dlg.set_detail(str(exc))
            dlg.show(self.win)
        except Exception:
            pass

    def _apply_theme_live(self, theme_id: str):
        try:
            cfg = self.theme_manager.apply_theme(theme_id, self.info["config"])
        except Exception as exc:
            self._theme_error(exc, "could not apply theme")
            return
        self.cfg = cfg
        self._loading = True
        try:
            self._load_ui_from_config()
        finally:
            self._loading = False
        self._sync_dirty()
        if self._theme_msg is not None:
            self._theme_msg.set_text(f"applied {theme_id} live · service keeps running")
        self.msg.set_text("theme applied live")
        self._refresh_theme_cards()

    def _import_theme_dialog(self, zip_: bool = True):
        Gtk = self.Gtk
        try:
            dlg = Gtk.FileDialog()
            dlg.set_title("import theme .zip" if zip_ else "import theme folder")
            if zip_:
                def done(d, res):
                    try:
                        f = d.open_finish(res)
                    except Exception:
                        return
                    if f is None or f.get_path() is None:
                        return
                    self._import_theme_path(f.get_path())
                dlg.open(self.win, None, done)
            else:
                def done(d, res):
                    try:
                        f = d.select_folder_finish(res)
                    except Exception:
                        return
                    if f is None or f.get_path() is None:
                        return
                    self._import_theme_path(f.get_path())
                dlg.select_folder(self.win, None, done)
        except Exception as exc:
            self._theme_error(exc, "import failed")

    def _import_theme_path(self, path: str):
        try:
            theme = self.theme_manager.import_theme(path)
        except Exception as exc:
            self._theme_error(exc, "import failed")
            return
        if self._theme_msg is not None:
            self._theme_msg.set_text(f"imported {theme.name.lower()} · press apply live")
        self._refresh_theme_cards()

    def _export_theme_dialog(self, theme_id: str):
        Gtk = self.Gtk
        try:
            dlg = Gtk.FileDialog()
            dlg.set_title("export theme .zip")
            dlg.set_initial_name(f"{theme_id}.zip")
            def done(d, res):
                try:
                    f = d.save_finish(res)
                except Exception:
                    return
                if f is None or f.get_path() is None:
                    return
                try:
                    out = self.theme_manager.export_theme(theme_id, f.get_path())
                except Exception as exc:
                    self._theme_error(exc, "export failed")
                    return
                if self._theme_msg is not None:
                    self._theme_msg.set_text(f"exported to {out}")
            dlg.save(self.win, None, done)
        except Exception as exc:
            self._theme_error(exc, "export failed")

    def _duplicate_theme(self, theme_id: str):
        try:
            theme = self.theme_manager.duplicate_theme(theme_id)
        except Exception as exc:
            self._theme_error(exc, "duplicate failed")
            return
        if self._theme_msg is not None:
            self._theme_msg.set_text(f"duplicated as {theme.name.lower()}")
        self._refresh_theme_cards()

    def _delete_theme(self, theme_id: str):
        try:
            self.theme_manager.delete_theme(theme_id)
        except Exception as exc:
            self._theme_error(exc, "delete failed")
            return
        if self._theme_msg is not None:
            self._theme_msg.set_text(f"deleted {theme_id}")
        self._refresh_theme_cards()

    # -- stats page --------------------------------------------------------
    def _build_stats_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.add_css_class("edge")
        box.set_margin_top(10); box.set_margin_bottom(24)
        box.set_hexpand(True)
        sc = self._make_page_scroller(box)
        self.stack.add_named(sc, "stats")
        self._stats_status = Gtk.Label(label="waiting for live service metrics", xalign=0)
        self._stats_status.add_css_class("hint")
        box.append(self._stats_status)
        grid = Gtk.Grid()
        grid.set_row_spacing(12); grid.set_column_spacing(12)
        grid.set_column_homogeneous(True)
        grid.set_hexpand(True)
        box.append(grid)
        self._stat_labels: dict[str, object] = {}
        cards = (
            ("render_fps", "render fps", "60 fps loop"),
            ("frame_p95", "p95 frame time", "render loop"),
            ("dropped", "dropped frames", "missed ticks"),
            ("tx_fps", "tx fps", "usb pushes capped at 30 hz"),
            ("tx_mbps", "usb throughput", "mb/s vs 15 mb/s link"),
            ("link", "wi-fi/direct link", "wigidash usb state"),
        )
        for i, (key, label, note) in enumerate(cards):
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.add_css_class("statcard")
            val = Gtk.Label(label="—", xalign=0)
            val.add_css_class("statvalue")
            lab = Gtk.Label(label=label, xalign=0)
            lab.add_css_class("statlabel")
            nt = Gtk.Label(label=note, xalign=0)
            nt.add_css_class("statnote")
            card.append(val); card.append(lab); card.append(nt)
            grid.attach(card, i % 3, i // 3, 1, 1)
            self._stat_labels[key] = val

    # -- log page ----------------------------------------------------------
    def _build_log_page(self):
        Gtk = self.Gtk
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class("edge")
        box.set_margin_top(10); box.set_margin_bottom(18)
        box.set_hexpand(True); box.set_vexpand(True)
        self.stack.add_named(box, "log")
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label="level")
        lbl.add_css_class("fieldlabel")
        row.append(lbl)
        for key, label in (("all", "all"), ("info", "info"), ("warning", "warnings"), ("error", "errors")):
            b = Gtk.Button(label=label)
            b.add_css_class("seg")
            b.connect("clicked", lambda _b, k=key: self._set_log_filter(k))
            row.append(b)
            self._log_filter_buttons[key] = b
        filler = Gtk.Box(); filler.set_hexpand(True); row.append(filler)
        self.log_count_label = Gtk.Label(label="live log")
        self.log_count_label.add_css_class("hint")
        row.append(self.log_count_label)
        box.append(row)
        sw = Gtk.ScrolledWindow()
        sw.add_css_class("inbox")
        sw.set_hexpand(True); sw.set_vexpand(True)
        sw.set_min_content_height(300)
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.logview = Gtk.TextView()
        self.logview.add_css_class("log")
        self.logview.set_editable(False)
        self.logview.set_cursor_visible(False)
        self.logview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.logview.set_top_margin(8); self.logview.set_bottom_margin(8)
        self.logview.set_left_margin(10); self.logview.set_right_margin(10)
        self._log_buffer = self.logview.get_buffer()
        self._log_buffer.create_tag("warning", foreground="#ffb020")
        self._log_buffer.create_tag("error", foreground="#ff5d73")
        self._log_buffer.create_tag("info", foreground="#c8c8c8")
        self._log_buffer.create_tag("debug", foreground="#777777")
        sw.set_child(self.logview)
        box.append(sw)

    # -- loading widgets from config --------------------------------------
    def _load_ui_from_config(self):
        cfg = self.cfg
        theme = cfg.get("theme") if isinstance(cfg.get("theme"), dict) else {}
        bg = str(theme.get("background", "black")).lower()
        accent = str(theme.get("accent", "#0050EF")).upper()
        mode = str(theme.get("tiles", "accent")).lower()
        if mode == "multicolor":
            mode = "colorful"
        if bg not in ("white", "black") and not (bg.startswith("#") and len(bg) == 7):
            bg = "black"
        self._pending_bg = bg if bg in ("black", "white") else bg.upper()
        self._pending_accent = accent if accent in self._accent_swatches else "#0050EF"
        self._pending_mode = mode if mode in ("accent", "colorful") else "accent"
        for name, sw in self._bg_swatches.items():
            sw.set_selected((name == "white" and self._pending_bg == "white") or
                            (name == "black" and self._pending_bg == "black"))
        for hx, sw in self._accent_swatches.items():
            sw.set_selected(hx == self._pending_accent)
        self._pick_mode_classes()
        render = cfg.get("render") if isinstance(cfg.get("render"), dict) else {}
        self.sw_fps.set_active(bool(render.get("show_fps", True)))
        self.sw_flip.set_active(bool(render.get("live_flip", True)))
        clock_cfg = cfg.get("clock") if isinstance(cfg.get("clock"), dict) else {}
        self.sw_hour12.set_active(bool(clock_cfg.get("hour12", False)))
        browser_cfg = cfg.get("browser") if isinstance(cfg.get("browser"), dict) else {}
        self.ent_home.set_text(str(browser_cfg.get("home", browser_cfg.get("homepage", "https://duckduckgo.com/")) or ""))
        display = cfg.get("display") if isinstance(cfg.get("display"), dict) else {}
        self.sl_bright.set_value(float(display.get("brightness", 80)))
        self.lbl_bright.set_text(f"{int(self.sl_bright.get_value())}%")
        self.sl_mirror.set_value(float(self._mirror_fps()))
        self.lbl_mirror.set_text(f"{int(self.sl_mirror.get_value())} fps")
        loc = self._first_location()
        self.ent_w_name.set_text(str(loc.get("name", "")))
        self.ent_w_lat.set_text(f"{float(loc.get('lat', 0.0)):.4f}" if loc else "40.7185")
        self.ent_w_lon.set_text(f"{float(loc.get('lon', 0.0)):.4f}" if loc else "-74.0025")
        self._pending_units = "imperial" if str(loc.get("units", "metric")).lower() == "imperial" else "metric"
        self._units_classes()
        self.sp_wrefresh.set_value(float(self._refresh_minutes("weather_minutes", 20)))
        self.sp_frefresh.set_value(float(self._refresh_minutes("feeds_minutes", 10)))
        self.feed_buffer.set_text("\n".join(
            f"{s.get('name', '')} | {s.get('url', '')}" for s in self._feeds()))
        self._refresh_browser_status()
        self._baseline = self._form_state()
        self._autostart = _is_enabled()
        for key, b in self._log_filter_buttons.items():
            if key == "all":
                b.add_css_class("selected")
            else:
                b.remove_css_class("selected")

    # -- dirty/save helpers ------------------------------------------------
    def _form_state(self) -> dict:
        buf = self.feed_buffer
        feed_text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        return {
            "bg": self._pending_bg,
            "accent": self._pending_accent,
            "mode": self._pending_mode,
            "show_fps": bool(self.sw_fps.get_active()),
            "live_flip": bool(self.sw_flip.get_active()),
            "hour12": bool(self.sw_hour12.get_active()),
            "browser_home": self.ent_home.get_text().strip(),
            "brightness": int(round(self.sl_bright.get_value())),
            "mirror_fps": int(round(self.sl_mirror.get_value())),
            "w_name": self.ent_w_name.get_text().strip(),
            "w_lat": self.ent_w_lat.get_text().strip(),
            "w_lon": self.ent_w_lon.get_text().strip(),
            "w_units": self._pending_units,
            "w_refresh": int(round(self.sp_wrefresh.get_value())),
            "f_refresh": int(round(self.sp_frefresh.get_value())),
            "feeds": feed_text,
        }

    def _mark_dirty(self, *_args):
        if not self._ready or self._loading:
            return
        self._sync_dirty()

    def _sync_dirty(self):
        if not hasattr(self, "_baseline"):
            return
        dirty = self._form_state() != self._baseline
        self.savebar.set_visible(dirty)
        return dirty

    def _pick_bg(self, color: str):
        self._pending_bg = "white" if color.lower() == "#f4f4f4" else "black"
        for name, sw in self._bg_swatches.items():
            sw.set_selected((name == "white" and self._pending_bg == "white") or
                            (name == "black" and self._pending_bg == "black"))
        self._mark_dirty()

    def _pick_accent(self, color: str):
        hx = color.upper()
        if hx not in self._accent_swatches:
            return
        self._pending_accent = hx
        for key, sw in self._accent_swatches.items():
            sw.set_selected(key == hx)
        self._mark_dirty()

    def _pick_mode(self, mode: str):
        self._pending_mode = mode
        self._pick_mode_classes()
        self._mark_dirty()

    def _pick_mode_classes(self):
        for btn, name in ((self.btn_mode_accent, "accent"), (self.btn_mode_multi, "colorful")):
            if self._pending_mode == name:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

    def _pick_units(self, unit: str):
        self._pending_units = unit
        self._units_classes()
        self._mark_dirty()

    def _units_classes(self):
        for btn, name in ((self.btn_units_metric, "metric"), (self.btn_units_imperial, "imperial")):
            if self._pending_units == name:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

    def _on_bright_changed(self, scale):
        self.lbl_bright.set_text(f"{int(round(scale.get_value()))}%")
        self._mark_dirty()

    def _on_mirror_changed(self, scale):
        self.lbl_mirror.set_text(f"{int(round(scale.get_value()))} fps")
        self._mark_dirty()

    # -- service + status --------------------------------------------------
    def _sync_widgets(self) -> None:
        active = _is_active()
        self._service_active = active
        self.status_label.set_text("service running" if active else "service stopped")
        if hasattr(self, "status_dot"):
            self.status_dot.queue_draw()
        if active:
            self.btn_start.remove_css_class("primary")
            self.btn_stop.add_css_class("primary")
        else:
            self.btn_stop.remove_css_class("primary")
            self.btn_start.add_css_class("primary")
        self._autostart = _is_enabled()
        if hasattr(self, "autostart_tile"):
            self.autostart_tile.art.queue_draw()

    def _tick(self):
        now = time.monotonic()
        if now - self._status_tick >= 2.0:
            self._status_tick = now
            self._sync_widgets()
        if now - self._stats_tick >= 0.8:
            self._stats_tick = now
            self._update_stats()
            self._update_meter()
        if now - self._rec_tick >= 0.8:
            self._rec_tick = now
            self._refresh_recording_status()
        if now - self._logs_tick >= 0.9:
            self._logs_tick = now
            if self._page == "log" or True:
                self._refresh_log()
        return True

    def _service(self, action: str) -> None:
        _run(["systemctl", "--user", "daemon-reload"], timeout=10)
        _run(["systemctl", "--user", action, "wigimod.service"], timeout=15)
        self._sync_widgets()
        self._refresh_log()
        if action == "restart":
            self.msg.set_text("restarting with saved settings")
            self._restart_icon.spin_once()

    def _restart_service(self):
        self._service("restart")

    def _toggle_autostart_from_tile(self):
        self._set_autostart(not self._autostart)

    def _set_autostart(self, enabled: bool):
        action = "enable" if enabled else "disable"
        _run(["systemctl", "--user", action, "wigimod.service"], timeout=10)
        self._sync_widgets()

    def _toggle_autostart(self, chk) -> None:
        if hasattr(chk, "get_active"):
            enabled = bool(chk.get_active())
        else:
            enabled = bool(chk)
        self._set_autostart(enabled)

    # -- log ---------------------------------------------------------------
    def _set_log_filter(self, key: str):
        self._log_filter = key
        for k, b in self._log_filter_buttons.items():
            if k == key:
                b.add_css_class("selected")
            else:
                b.remove_css_class("selected")
        self._refresh_log()

    @staticmethod
    def _log_level(line: str) -> str:
        if re.search(r"\b(ERROR|CRITICAL|FATAL)\b", line):
            return "error"
        if re.search(r"\b(WARNING|WARN)\b", line):
            return "warning"
        if re.search(r"\bDEBUG\b", line):
            return "debug"
        if re.search(r"\bINFO\b", line):
            return "info"
        return "plain"

    def _refresh_log(self) -> None:
        if not hasattr(self, "_log_buffer"):
            return
        log = Path(self.info["log"])
        lines = _tail_lines(log, 360)
        if not lines:
            lines = ["(log not available yet)"]
        filt = self._log_filter
        selected = []
        for line in lines:
            lvl = self._log_level(line)
            if filt == "all":
                selected.append((line, lvl))
            elif filt == "warning" and lvl == "warning":
                selected.append((line, lvl))
            elif filt == "error" and lvl == "error":
                selected.append((line, lvl))
            elif filt == "info" and lvl in ("info", "debug", "plain"):
                selected.append((line, lvl))
        # Skip rewriting identical buffer to avoid flicker/CPU.
        text = "\n".join(line for line, _ in selected)
        if getattr(self, "_last_log_text", None) == text:
            return
        self._last_log_text = text
        vadj = self.logview.get_vadjustment()
        at_bottom = True
        if vadj is not None:
            at_bottom = vadj.get_value() >= max(0.0, vadj.get_upper() - vadj.get_page_size() - 4.0)
        buf = self._log_buffer
        buf.set_text("")
        for line, lvl in selected:
            tag = lvl if lvl in ("warning", "error", "info", "debug") else None
            if tag:
                buf.insert_with_tags(buf.get_end_iter(), line + "\n", buf.get_tag_table().lookup(tag))
            else:
                buf.insert(buf.get_end_iter(), line + "\n")
        self.log_count_label.set_text(f"{len(selected)} lines · {filt}")
        if at_bottom:
            self.logview.scroll_to_iter(buf.get_end_iter(), 0.0, False, 0, 0)

    # -- metrics / stats / meter ------------------------------------------
    def _read_metrics(self) -> tuple[dict | None, bool]:
        path = Path(self.info.get("metrics") or "")
        try:
            data = json.loads(path.read_text())
        except Exception:
            return None, False
        if not isinstance(data, dict):
            return None, False
        written = float(data.get("written_unix") or 0.0)
        live = bool(data.get("live")) and (time.time() - written <= 6.0)
        return data, live

    def _update_meter(self):
        if not hasattr(self, "meter"):
            return
        data = self._metrics
        if not self._metrics_live or not data:
            self.meter.set_value(None)
            self.meter_label.set_text("waiting for live usb telemetry")
            return
        disp = data.get("display") if isinstance(data.get("display"), dict) else {}
        mbps = float(disp.get("tx_mbps") or 0.0)
        fps = float(disp.get("tx_fps") or 0.0)
        self.meter.set_value(mbps)
        pct = min(100.0, 100.0 * mbps / LINK_CAPACITY_MBPS)
        self.meter_label.set_text(f"{mbps:.2f} mb/s of 15 mb/s link  ·  {fps:.0f} pushes/s  ·  {pct:.0f}%")

    def _update_stats(self):
        data, live = self._read_metrics()
        self._metrics = data
        self._metrics_live = live
        if not hasattr(self, "_stat_labels"):
            return
        if not live or not data:
            for key in self._stat_labels:
                self._stat_labels[key].set_text("—")
            if data and not live:
                msg = "live telemetry is stale — start or restart the wigimod service"
            elif _is_active():
                msg = "waiting for live service metrics…"
            else:
                msg = "service stopped — no live metrics"
            self._stats_status.set_text(msg)
            return
        disp = data.get("display") if isinstance(data.get("display"), dict) else {}
        self._stat_labels["render_fps"].set_text(f"{float(data.get('render_fps') or 0.0):.2f}")
        p95 = data.get("frame_ms_p95")
        self._stat_labels["frame_p95"].set_text("—" if p95 is None else f"{float(p95):.2f} ms")
        self._stat_labels["dropped"].set_text(str(int(data.get("dropped_ticks") or 0)))
        self._stat_labels["tx_fps"].set_text(f"{float(disp.get('tx_fps') or 0.0):.1f}")
        self._stat_labels["tx_mbps"].set_text(f"{float(disp.get('tx_mbps') or 0.0):.2f}")
        connected = bool(disp.get("connected"))
        self._stat_labels["link"].set_text("connected" if connected else "disconnected")
        self._stats_status.set_text(
            f"live service telemetry  ·  {int(float(data.get('frames') or 0))} frames  ·  "
            f"{float(data.get('duration_s') or 0.0):.0f} s uptime")

    # -- feeds parsing -----------------------------------------------------
    def _parse_feeds_text(self, text: str, old_sources: list[dict]) -> list[dict]:
        old_by_url = {str(s.get("url", "")): s.get("id") for s in old_sources}
        out: list[dict] = []
        used: set[str] = set()
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "|" in line:
                name, url = [p.strip() for p in line.split("|", 1)]
            else:
                name, url = "", line
            if not url.lower().startswith(("http://", "https://")):
                raise ValueError(f"feed URL must start with http:// or https://: {url or line}")
            if not name:
                host = re.sub(r"^www\.", "", url.split("//", 1)[-1].split("/", 1)[0])
                name = host.split(".")[0].title() or "Feed"
            sid = old_by_url.get(url) or _slug(name, f"feed-{len(out) + 1}")
            base = sid
            n = 2
            while sid in used:
                sid = f"{base}-{n}"
                n += 1
            used.add(sid)
            out.append({"id": sid, "name": name, "url": url})
        return out

    # -- save --------------------------------------------------------------
    def _save(self, *_args) -> None:
        path = Path(self.info["config"])
        try:
            cfg = json.loads(path.read_text())
        except Exception:
            cfg = self.cfg
        try:
            lat = float(self.ent_w_lat.get_text().strip())
            lon = float(self.ent_w_lon.get_text().strip())
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError("latitude must be -90..90 and longitude -180..180")
            buf = self.feed_buffer
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
            old_sources = []
            if isinstance(cfg.get("content"), dict):
                f = cfg["content"].get("feeds")
                if isinstance(f, dict):
                    old_sources = f.get("sources") or []
                elif isinstance(f, list):
                    old_sources = f
            feeds = self._parse_feeds_text(text, old_sources)
        except ValueError as exc:
            self.msg.set_text(f"not saved: {exc}")
            return
        cfg.setdefault("theme", {})["background"] = self._pending_bg
        cfg["theme"]["accent"] = self._pending_accent
        cfg["theme"]["tiles"] = self._pending_mode
        cfg.pop("clock", None)
        cfg.setdefault("clock", {})["hour12"] = bool(self.sw_hour12.get_active())
        browser_cfg = cfg.setdefault("browser", {})
        browser_cfg["home"] = self.ent_home.get_text().strip()
        render = cfg.setdefault("render", {})
        render["show_fps"] = bool(self.sw_fps.get_active())
        render["live_flip"] = bool(self.sw_flip.get_active())
        cfg.setdefault("display", {})["brightness"] = int(round(self.sl_bright.get_value()))
        fps = int(round(self.sl_mirror.get_value()))
        for p in cfg.get("pages", []):
            if p.get("kind") == "mirror":
                p.setdefault("mirror", {})["fps"] = fps
        content = cfg.setdefault("content", {})
        content.setdefault("refresh", {})["weather_minutes"] = int(round(self.sp_wrefresh.get_value()))
        content["refresh"]["feeds_minutes"] = int(round(self.sp_frefresh.get_value()))
        weather = content.setdefault("weather", {})
        old_locs = weather.get("locations") if isinstance(weather.get("locations"), list) else []
        first = dict(old_locs[0]) if old_locs and isinstance(old_locs[0], dict) else {"id": "home"}
        first.update({
            "id": first.get("id") or _slug(self.ent_w_name.get_text(), "home"),
            "name": self.ent_w_name.get_text().strip() or "Home",
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "units": self._pending_units,
        })
        weather["locations"] = [first] + [l for l in old_locs[1:] if isinstance(l, dict)]
        content["feeds"] = {"sources": feeds}
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(cfg, indent=2) + "\n")
        try:
            from wigimod.core.geometry import load_config
            load_config(tmp)
        except Exception as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            self.msg.set_text(f"not saved: {exc}")
            return
        os.replace(tmp, path)
        self.cfg = cfg
        self._baseline = self._form_state()
        self._sync_dirty()
        self.msg.set_text("saved · restarting service")
        self._service("restart")
        if hasattr(self, "sl_bright"):
            self.home_tiles["brightness"].art.queue_draw()

    # -- screen recording --------------------------------------------------
    @staticmethod
    def _read_recording_status_file() -> dict:
        from .core.paths import recording_status_path
        try:
            data = json.loads(recording_status_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _refresh_recording_status(self, force: bool = False) -> None:
        status = self._read_recording_status_file()
        changed = status != self._rec_status
        self._rec_status = status
        if force or changed or status.get("state") == "recording":
            tile = getattr(self, "home_tiles", {}).get("record")
            if tile is not None:
                tile.art.queue_draw()

    def _recording_subtitle(self) -> str:
        status = self._rec_status or {}
        state = str(status.get("state") or "idle")
        if state == "recording":
            elapsed = float(status.get("elapsed_s") or 0.0)
            updated = float(status.get("updated_unix") or 0.0)
            if updated:
                elapsed += max(0.0, time.time() - updated)
            m, sec = divmod(max(0, int(elapsed)), 60)
            return f"rec {m}:{sec:02d}"
        if state == "finalizing":
            return "saving…"
        if state == "error":
            return "error"
        if state == "saved":
            return "saved"
        return "idle"

    def _write_recording_request(self, action: str, max_seconds: int = 300) -> str:
        from .core.paths import recording_request_path
        rid = f"{int(time.time() * 1000)}-{os.getpid()}"
        req_path = recording_request_path()
        payload = {"id": rid, "action": action, "requested": time.time(),
                   "max_seconds": int(max_seconds)}
        req_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = req_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, req_path)
        return rid

    def _toggle_recording(self) -> None:
        from .core.paths import videos_dir
        self._refresh_recording_status(force=True)
        if not _is_active():
            self.msg.set_text("service is stopped — start it to record the screen")
            return
        state = str((self._rec_status or {}).get("state") or "idle")
        try:
            if state == "recording":
                rid = self._write_recording_request("stop")
                self.msg.set_text("stopping screen recording…")
                self._wait_recording(rid, "stop")
            elif state == "finalizing":
                self.msg.set_text("saving screen recording…")
                self._wait_recording(str((self._rec_status or {}).get("id") or ""), "finalizing")
            else:
                rid = self._write_recording_request("start", max_seconds=300)
                self.msg.set_text("starting screen recording…")
                self._wait_recording(rid, "start")
        except Exception as exc:
            self.msg.set_text(f"screen recording failed: {exc}")

    @staticmethod
    def _short_path(path: Path) -> str:
        try:
            return "~/" + str(path.relative_to(Path.home()))
        except Exception:
            return str(path)

    def _wait_recording(self, rid: str, action: str) -> None:
        deadline = time.monotonic() + (40.0 if action == "stop" else 6.0)

        def poll() -> bool:
            status = self._read_recording_status_file()
            if status:
                self._rec_status = status
                tile = getattr(self, "home_tiles", {}).get("record")
                if tile is not None:
                    tile.art.queue_draw()
            state = str(status.get("state") or "")
            sid = str(status.get("id") or "")
            matches = (not rid) or sid == rid
            if action in ("start", "finalizing") and state == "recording" and matches:
                path = Path(str(status.get("path") or ""))
                where = self._short_path(path) if str(path) else "videos folder"
                self.msg.set_text(f"recording · {where}")
                return False
            if action in ("stop", "finalizing") and state in ("saved", "error") and matches:
                if state == "saved":
                    path = Path(str(status.get("path") or ""))
                    self.msg.set_text(f"screen recording saved · {self._short_path(path)}")
                else:
                    self.msg.set_text(f"screen recording failed · {status.get('error') or 'unknown error'}")
                self._refresh_recording_status(force=True)
                return False
            if action == "start" and state == "error" and matches:
                self.msg.set_text(f"screen recording failed · {status.get('error') or 'unknown error'}")
                self._refresh_recording_status(force=True)
                return False
            if time.monotonic() >= deadline:
                self.msg.set_text("screen recording request timed out — is the service running?")
                return False
            return True

        self.GLib.timeout_add(180, poll)

    def _open_videos(self) -> None:
        try:
            from .core.paths import videos_dir
            p = videos_dir()
            p.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            self.msg.set_text(f"could not open videos folder: {exc}")

    # -- misc actions ------------------------------------------------------
    def _take_screenshot(self) -> None:
        from .core.paths import screenshot_request_path, screenshot_result_path
        if not _is_active():
            self.msg.set_text("service is stopped — start it to take a screenshot")
            return
        req_path = screenshot_request_path()
        res_path = screenshot_result_path()
        rid = f"{int(time.time() * 1000)}-{os.getpid()}"
        try:
            req_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = req_path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"id": rid, "requested": time.time()}), encoding="utf-8")
            os.replace(tmp, req_path)
        except Exception as exc:
            self.msg.set_text(f"screenshot failed: {exc}")
            return
        self.msg.set_text("capturing wigidash screenshot…")
        deadline = time.monotonic() + 4.0

        def poll() -> bool:
            if res_path.exists():
                try:
                    res = json.loads(res_path.read_text(encoding="utf-8"))
                except Exception:
                    res = {}
                if res.get("id") == rid:
                    if res.get("ok"):
                        path = Path(str(res.get("path") or ""))
                        try:
                            shown = "~/" + str(path.relative_to(Path.home()))
                        except Exception:
                            shown = str(path)
                        self.msg.set_text(f"screenshot saved · {shown}")
                    else:
                        self.msg.set_text(f"screenshot failed · {res.get('error') or 'unknown error'}")
                    return False
            if time.monotonic() >= deadline:
                self.msg.set_text("screenshot timed out — is the service running?")
                return False
            return True

        self.GLib.timeout_add(120, poll)

    def _open_folder(self) -> None:
        try:
            subprocess.Popen(["xdg-open", str(Path(self.info["config"]).parent)])
        except Exception:
            pass

    def _install_topbar(self) -> None:
        src = ROOT / "contrib" / "gnome-extension" / "topbar-all-monitors@fa8i.github.io"
        if not src.is_dir():
            src = Path("/usr/share/wigimod/gnome-extension/topbar-all-monitors@fa8i.github.io")
        dest = Path.home() / ".local/share/gnome-shell/extensions/topbar-all-monitors@fa8i.github.io"
        if src.is_dir():
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(src, dest)
        _run(["gsettings", "set", "org.gnome.shell", "disable-user-extensions", "false"])
        enabled = _run(["gsettings", "get", "org.gnome.shell", "enabled-extensions"])
        uuid = "topbar-all-monitors@fa8i.github.io"
        if uuid not in enabled:
            cur = [x.strip().strip("'\"") for x in enabled.strip("[]\n ").split(",") if x.strip()]
            cur.append(uuid)
            val = "[" + ", ".join(f"'{x}'" for x in cur) + "]"
            _run(["gsettings", "set", "org.gnome.shell", "enabled-extensions", val])
        dlg = self.Gtk.AlertDialog()
        dlg.set_message("top bar extension installed")
        dlg.set_detail("sign out and back in (or reboot) to load the gnome top bar on the extra monitor. "
                       "it will then appear on the wigidash desktop page automatically.")
        dlg.show(self.win)

    def _on_close(self, *_args):
        return False

    def present(self) -> None:
        self.win.present()


def main(argv: list[str] | None = None) -> int:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gtk, GLib
    from .ui.text import load_fonts
    load_fonts()
    app = Gtk.Application(application_id="io.github.wigimod.ControlPanel")
    panel_holder: dict[str, ControlPanel] = {}

    def on_activate(_app):
        panel = ControlPanel(_app)
        panel_holder["panel"] = panel
        panel.present()
        start_page = os.environ.get("WIGIMOD_GUI_PAGE")
        if start_page:
            GLib.timeout_add(260, lambda: (panel.show_page(start_page), False)[1])
            if os.environ.get("WIGIMOD_GUI_FORCE_DIRTY"):
                GLib.timeout_add(420, lambda: (panel._pick_accent("#FA6800"), False)[1])

    app.connect("activate", on_activate)
    return int(app.run(argv if argv is not None else sys.argv[:1]))


if __name__ == "__main__":
    raise SystemExit(main())
