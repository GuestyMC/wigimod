"""On-device Windows Phone-style customize mode and gallery.

Long-press (or the status-strip EDIT button) enters this session.  Tiles shrink
slightly; corner buttons unpin / resize / recolor; dragging rearranges tiles
with collision displacement; "+ add" opens the gallery with built-in tiles,
unpinned tiles and individual sensor tiles.  Everything is edited in the raw
JSON dict and written atomically back to the same config file on DONE.
"""
from __future__ import annotations

import copy
from dataclasses import replace
import json
import os
from pathlib import Path

import cairo

from ..core.geometry import DashboardConfig, TileSpec
from ..core.state import DashboardState
from . import text as T
from .faces import draw_tile_face
from .statusbar import draw_status_bar, status_action
from .theme import ACCENTS, WP_ACCENTS, background_color, ink_on_background, make_palette
from .tiles import create_tile
from .tiles.base import fill_rect
from .tiles.sensor import SENSORS, sensor_spec

SIZE_PRESETS = {
    "cpu": [(1, 1), (2, 2), (4, 2)],
    "gpu": [(1, 1), (2, 2), (4, 2)],
    "ram": [(1, 1), (2, 2), (4, 2)],
    "network": [(1, 1), (2, 2), (4, 2)],
    "sensor": [(1, 1), (2, 2), (4, 2)],
    "clock": [(1, 1), (2, 2), (4, 2), (1, 2)],
    "media": [(1, 1), (2, 2), (4, 2), (1, 2)],
    "weather": [(1, 1), (2, 2), (3, 2), (4, 2), (1, 2)],
    "rss": [(1, 1), (2, 2), (3, 2), (4, 2), (1, 2)],
    "browser": [(1, 1), (2, 2), (3, 2), (4, 2), (1, 2)],
}

BUILTIN_GALLERY = [
    ("cpu", "CPU", "Ring + load, temp, clock", 2, 2),
    ("gpu", "GPU", "Ring + load, temp, clock", 2, 2),
    ("ram", "RAM", "Bar gauge + memory use", 2, 2),
    ("network", "Network", "Up/down rates + sparklines", 2, 2),
    ("clock", "Clock & date", "Time, flip clock, seconds", 1, 2),
    ("media", "Now playing", "MPRIS track, equaliser", 1, 2),
    ("weather", "Weather", "MET Norway + hourly", 2, 2),
    ("rss", "News feed", "RSS / Atom headlines", 2, 2),
    ("browser", "Browser", "IE view + home page", 2, 2),
]

TYPE_TITLES = {"cpu": "CPU", "gpu": "GPU", "ram": "RAM", "network": "Network", "clock": "Clock & date",
               "media": "Now playing", "sensor": "Sensor", "weather": "Weather", "rss": "News feed",
               "browser": "Browser"}
OPTION_TYPES = {"weather", "rss", "clock"}


def _cells(col: int, row: int, cols: int, rows: int) -> set[tuple[int, int]]:
    return {(c, r) for c in range(col, col + cols) for r in range(row, row + rows)}


class EditorSession:
    def __init__(self, raw: dict, page_idx: int, config: DashboardConfig, state: DashboardState, on_save) -> None:
        self.raw = raw
        self.raw_page = raw["pages"][page_idx]
        self.page_idx = page_idx
        self.config = config
        self.grid = config.grid
        self.state = state
        self.on_save = on_save
        self.raw_page.setdefault("tiles", [])
        self.raw_page.setdefault("unpinned", [])
        self.tiles: list[dict] = copy.deepcopy(list(self.raw_page.get("tiles", [])))
        self.unpinned: list[dict] = copy.deepcopy(list(self.raw_page.get("unpinned", [])))
        self.background = str((raw.get("theme") or {}).get("background", config.background))
        self.background_hex = self.background
        self.theme_accent = str((raw.get("theme") or {}).get("accent", getattr(config, "accent", "#0050EF"))).upper()
        mode = str((raw.get("theme") or {}).get("tiles", getattr(config, "tile_color_mode", "accent"))).lower()
        self.tile_color_mode = "colorful" if mode in ("colorful", "multicolor") else "accent"
        self.font_weight = str((raw.get("theme") or {}).get("font_weight", getattr(config, "font_weight", "light"))).lower()
        clock_cfg = raw.get("clock") if isinstance(raw.get("clock"), dict) else {}
        self.hour12 = bool(clock_cfg.get("hour12", getattr(config, "hour12", False)))
        self.bg = background_color(self.background)
        self.ink = ink_on_background(self.background)
        self._cache: dict[str, object] = {}
        self._cache_key: dict[str, tuple] = {}
        self.modal: str | None = None
        self.palette_tile: str | None = None
        self.options_tile: str | None = None
        self.gallery_page = 0
        self.toast = ""
        self.toast_until = 0.0
        self._last_theme_toggle = -1e9
        # pointer state
        self.press: dict | None = None
        self.drag_id: str | None = None
        self.drag_ctx: dict | None = None
        self.rebuild()

    # -- layout helpers ----------------------------------------------------
    def rebuild(self) -> None:
        self._cache.clear()
        self._cache_key.clear()

    def _active_config(self):
        return replace(self.config, accent=self.theme_accent, tile_color_mode=self.tile_color_mode,
                       background=self.background_hex, hour12=self.hour12, font_weight=self.font_weight)

    def _tile_obj(self, raw_tile: dict):
        key = json.dumps(raw_tile, sort_keys=True) + f"|{self.theme_accent}|{self.tile_color_mode}"
        tid = raw_tile["id"]
        if self._cache_key.get(tid) != key:
            spec = TileSpec(id=tid, type=raw_tile["type"], col=int(raw_tile["col"]), row=int(raw_tile["row"]),
                            cols=int(raw_tile["cols"]), rows=int(raw_tile["rows"]), options=dict(raw_tile.get("options") or {}))
            self._cache[tid] = create_tile(spec, self.grid, self._active_config())
            self._cache_key[tid] = key
        return self._cache[tid]

    def _tile(self, tid: str) -> dict | None:
        return next((t for t in self.tiles if t["id"] == tid), None)

    def _rect(self, t: dict):
        return self.grid.cell_rect(int(t["col"]), int(t["row"]), int(t["cols"]), int(t["rows"]))

    @staticmethod
    def _overlap(a: dict, b: dict) -> bool:
        return not (a["col"] + a["cols"] <= b["col"] or b["col"] + b["cols"] <= a["col"] or
                    a["row"] + a["rows"] <= b["row"] or b["row"] + b["rows"] <= a["row"])

    def _occ(self, tiles: list[dict]) -> set[tuple[int, int]]:
        out: set[tuple[int, int]] = set()
        for t in tiles:
            out |= _cells(t["col"], t["row"], t["cols"], t["rows"])
        return out

    def _valid_anchor(self, col: int, row: int, cols: int, rows: int) -> bool:
        return col >= 0 and row >= 0 and col + cols <= self.grid.cols and row + rows <= self.grid.rows

    def _free(self, occ: set, col: int, row: int, cols: int, rows: int) -> bool:
        return self._valid_anchor(col, row, cols, rows) and not (_cells(col, row, cols, rows) & occ)

    def _candidates(self, cols: int, rows: int, prefer: tuple[int, int]):
        px, py = prefer
        out = []
        for r in range(self.grid.rows - rows + 1):
            for c in range(self.grid.cols - cols + 1):
                dist = abs(c - px) + abs(r - py)
                # prefer staying close, and within the same row when possible
                out.append((dist, 0 if r == py else 1, c, r))
        out.sort()
        return [(c, r) for _, _, c, r in out]

    def _find_free(self, occ: set, cols: int, rows: int, prefer=(0, 0)):
        for c, r in self._candidates(cols, rows, prefer):
            if self._free(occ, c, r, cols, rows):
                return c, r
        return None

    def _toast(self, msg: str) -> None:
        self.toast = msg
        import time
        self.toast_until = time.monotonic() + 2.2

    # -- modifications -----------------------------------------------------
    def move_tile(self, tid: str, col: int, row: int) -> bool:
        t = self._tile(tid)
        if t is None:
            return False
        cols, rows = int(t["cols"]), int(t["rows"])
        col = max(0, min(self.grid.cols - cols, col))
        row = max(0, min(self.grid.rows - rows, row))
        if col == t["col"] and row == t["row"]:
            return True
        target = {"col": col, "row": row, "cols": cols, "rows": rows}
        others = [x for x in self.tiles if x["id"] != tid]
        conflicts = [x for x in others if self._overlap(target, x)]
        rest = [x for x in others if x not in conflicts]
        occ = self._occ(rest)
        if not self._free(occ, col, row, cols, rows):
            return False
        # Reserve the destination for the dragged tile before relocating conflicts.
        occ |= _cells(col, row, cols, rows)
        new_pos: dict[str, tuple[int, int]] = {}
        # Place displaced tiles into the nearest free spots (creating swaps).
        conflicts.sort(key=lambda x: -(int(x["cols"]) * int(x["rows"])))
        for cfl in conflicts:
            cw, ch = int(cfl["cols"]), int(cfl["rows"])
            pos = self._find_free(occ, cw, ch, prefer=(int(cfl["col"]), int(cfl["row"])))
            if pos is None:
                return False
            occ |= _cells(pos[0], pos[1], cw, ch)
            new_pos[cfl["id"]] = pos
        t["col"], t["row"] = col, row
        for cfl in conflicts:
            cfl["col"], cfl["row"] = new_pos[cfl["id"]]
        self.rebuild()
        return True

    def resize_tile(self, tid: str) -> bool:
        t = self._tile(tid)
        if t is None:
            return False
        presets = SIZE_PRESETS.get(t["type"], [(1, 1), (2, 2), (4, 2)])
        cur = (int(t["cols"]), int(t["rows"]))
        start = presets.index(cur) if cur in presets else -1
        others = [x for x in self.tiles if x["id"] != tid]
        occ = self._occ(others)
        for k in range(1, len(presets) + 1):
            cols, rows = presets[(start + k) % len(presets)]
            pos = self._find_free(occ, cols, rows, prefer=(int(t["col"]), int(t["row"])))
            if pos is not None:
                t["cols"], t["rows"] = cols, rows
                t["col"], t["row"] = pos
                self.rebuild()
                return True
        self._toast("No room for another size — unpin or move a tile")
        return False

    def unpin_tile(self, tid: str) -> None:
        t = self._tile(tid)
        if t is None:
            return
        self.tiles = [x for x in self.tiles if x["id"] != tid]
        self.unpinned.append(t)
        self.rebuild()

    def set_accent(self, tid: str, accent: str | None) -> None:
        t = self._tile(tid)
        if t is None:
            return
        opts = t.setdefault("options", {})
        if accent:
            opts["accent"] = accent
        else:
            opts.pop("accent", None)
        self.rebuild()

    def _unique_id(self, base: str) -> str:
        used = {x["id"] for x in self.tiles} | {x["id"] for x in self.unpinned}
        i = 1
        while f"{base}-{i}" in used:
            i += 1
        return f"{base}-{i}"

    def add_template(self, kind: str, sensor_key: str | None = None) -> bool:
        if kind == "sensor":
            spec = sensor_spec(sensor_key)
            cols, rows = 1, 1
            options = {"sensor": spec.key}
            tid = self._unique_id(f"sensor-{spec.key}")
            t = {"id": tid, "type": "sensor", "col": 0, "row": 0, "cols": cols, "rows": rows, "options": options}
        else:
            cols, rows = next(((c, r) for k, _, _, c, r in BUILTIN_GALLERY if k == kind), (2, 2))
            tid = self._unique_id(kind)
            options = {}
            content = self.config.content or {}
            if kind == "weather":
                locs = content.get("locations") or []
                if locs:
                    options["location"] = locs[0].get("id", "")
            elif kind == "rss":
                sources = content.get("sources") or []
                if sources:
                    options["source"] = sources[0].get("id", "")
            t = {"id": tid, "type": kind, "col": 0, "row": 0, "cols": cols, "rows": rows}
            if options:
                t["options"] = options
        occ = self._occ(self.tiles)
        pos = self._find_free(occ, cols, rows, prefer=(0, 0))
        if pos is None:
            self._toast("No free space on this page — unpin or shrink a tile first")
            return False
        t["col"], t["row"] = pos
        self.tiles.append(t)
        self.rebuild()
        return True

    def restore_unpinned(self, idx: int) -> bool:
        if idx < 0 or idx >= len(self.unpinned):
            return False
        t = copy.deepcopy(self.unpinned[idx])
        cols, rows = int(t["cols"]), int(t["rows"])
        occ = self._occ(self.tiles)
        prefer = (int(t.get("col", 0)), int(t.get("row", 0)))
        pos = self._find_free(occ, cols, rows, prefer=prefer)
        if pos is None:
            self._toast("No free space to pin that tile back")
            return False
        t["col"], t["row"] = pos
        self.unpinned.pop(idx)
        self.tiles.append(t)
        self.rebuild()
        return True

    def toggle_background(self) -> None:
        cur = str(self.background or "").strip().lower()
        if cur in ("white", "#ffffff", "#f4f4f4"):
            self.background = "black"
            self.background_hex = "black"
        else:
            # black, #000000 or a dark custom colour all toggle to white.
            self.background = "white"
            self.background_hex = "white"
        self.bg = background_color(self.background_hex)
        self.ink = ink_on_background(self.background_hex)

    def set_theme_background(self, background: str) -> None:
        self.background = background
        self.background_hex = background
        self.bg = background_color(background)
        self.ink = ink_on_background(background)

    def set_theme_accent(self, accent: str) -> None:
        self.theme_accent = accent.upper()
        self.rebuild()

    def set_tile_color_mode(self, mode: str) -> None:
        self.tile_color_mode = "colorful" if mode in ("colorful", "multicolor") else "accent"
        self.rebuild()

    def set_clock_hour12(self, hour12: bool) -> None:
        self.hour12 = bool(hour12)

    def save(self) -> None:
        self.raw_page["tiles"] = copy.deepcopy(self.tiles)
        self.raw_page["unpinned"] = copy.deepcopy(self.unpinned)
        theme = self.raw.setdefault("theme", {})
        theme["background"] = self.background
        theme["accent"] = self.theme_accent
        theme["tiles"] = self.tile_color_mode
        if "tile_colors" in theme and self.tile_color_mode == "accent":
            # keep custom per-tile colours available for a later colorful switch
            pass
        clock = self.raw.setdefault("clock", {})
        clock["hour12"] = bool(self.hour12)
        path = self.config.source_path
        if path is None:
            self._toast("No config path to save to")
            return
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.raw, indent=2) + "\n")
        try:
            from ..core.geometry import load_config
            load_config(tmp)
        except Exception as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            self._toast(f"Layout not saved: {exc}")
            return
        os.replace(tmp, path)
        self.on_save(self.raw, self.page_idx)

    # -- drawing -----------------------------------------------------------
    def _support_action(self, x: float, y: float) -> bool:
        return y <= self.config.status_height

    def frame(self, ctx: cairo.Context, state: DashboardState, now: float, dirty: set[str], *, page_idx: int = 0, page_count: int = 1) -> None:
        fill_rect(ctx, 0, 0, self.config.width, self.config.height, background_color(self.background_hex))
        draw = None
        for t in self.tiles:
            if t["id"] == self.drag_id:
                draw = t
                continue
            self._draw_tile(ctx, t, state, now, 0.0, 0.0, 0.90, controls=True)
        if draw is not None and self.drag_ctx is not None:
            self._draw_tile(ctx, draw, state, now, self.drag_ctx["dx"], self.drag_ctx["dy"], 0.94, controls=False, lifted=True)
        self._draw_edit_status(ctx, state, now, page_count)
        if self.modal == "palette":
            self._draw_palette(ctx)
        elif self.modal == "theme":
            self._draw_theme(ctx)
        elif self.modal == "gallery":
            self._draw_gallery(ctx)
        elif self.modal == "options":
            self._draw_options(ctx)
        if self.toast and now < self.toast_until:
            tw = T.text_width(ctx, self.toast, "semibold", 14) + 36
            fill_rect(ctx, (self.config.width - tw) / 2, self.config.height - 44, tw, 32, (0.0, 0.0, 0.0), 0.86)
            T.draw_text(ctx, self.config.width / 2, self.config.height - 22, self.toast, "semibold", 14, (1.0, 1.0, 1.0), 1.0, align="center")

    def _draw_tile(self, ctx: cairo.Context, t: dict, state, now: float, dx: float, dy: float, scale: float, *, controls: bool, lifted: bool = False) -> None:
        r = self._rect(t)
        tile = self._tile_obj(t)
        cx, cy = r.x + r.w / 2.0 + dx, r.y + r.h / 2.0 + dy
        ctx.save()
        if lifted:
            fill_rect(ctx, r.x + dx + 4, r.y + dy + 4, r.w - 8, r.h - 8, (0, 0, 0), 0.35 if self.background == "white" else 0.5)
        ctx.translate(cx, cy)
        ctx.scale(scale, scale)
        ctx.translate(-(r.x + r.w / 2.0), -(r.y + r.h / 2.0))
        ctx.translate(dx, dy)
        draw_tile_face(ctx, tile, state, now, alt=False)
        ctx.restore()
        if controls:
            # Compact 24 px badges tucked into the tile corners; tiles are drawn
            # at 90% in edit mode so the badges sit in the margin instead of
            # covering headlines.
            for kind, bx, by in self._button_rects(t):
                fill_rect(ctx, bx, by, 24, 24, (0.0, 0.0, 0.0), 0.84)
                cx2, cy2 = bx + 12, by + 12
                if kind == "unpin":
                    ctx.set_source_rgba(1, 1, 1, 0.96); ctx.set_line_width(2.4); ctx.set_line_cap(cairo.LINE_CAP_BUTT)
                    ctx.move_to(cx2 - 5, cy2 - 5); ctx.line_to(cx2 + 5, cy2 + 5); ctx.stroke()
                    ctx.move_to(cx2 + 5, cy2 - 5); ctx.line_to(cx2 - 5, cy2 + 5); ctx.stroke()
                elif kind == "resize":
                    ctx.set_source_rgba(1, 1, 1, 0.96); ctx.set_line_width(2.2); ctx.set_line_cap(cairo.LINE_CAP_BUTT)
                    ctx.move_to(cx2 - 5, cy2 + 5); ctx.line_to(cx2 + 5, cy2 - 5); ctx.stroke()
                    ctx.move_to(cx2 + 1, cy2 - 5); ctx.line_to(cx2 + 5, cy2 - 5); ctx.line_to(cx2 + 5, cy2 - 1); ctx.stroke()
                    ctx.move_to(cx2 - 1, cy2 + 5); ctx.line_to(cx2 - 5, cy2 + 5); ctx.line_to(cx2 - 5, cy2 + 1); ctx.stroke()
                elif kind == "color":
                    accent = tile.palette.accent
                    ctx.set_source_rgba(1, 1, 1, 0.92); ctx.arc(cx2, cy2, 7.5, 0, 6.2832); ctx.fill()
                    ctx.set_source_rgb(*accent); ctx.arc(cx2, cy2, 5.2, 0, 6.2832); ctx.fill()
                elif kind == "options":
                    ctx.set_source_rgba(1, 1, 1, 0.96); ctx.set_line_width(1.8); ctx.set_line_cap(cairo.LINE_CAP_BUTT)
                    for dy in (-4.5, 0, 4.5):
                        ctx.move_to(cx2 - 6, cy2 + dy); ctx.line_to(cx2 + 6, cy2 + dy); ctx.stroke()
                    for dx, dy in ((-3, -4.5), (3, 0), (-1.5, 4.5)):
                        ctx.set_source_rgb(0, 0, 0); ctx.arc(cx2 + dx, cy2 + dy, 2.8, 0, 6.2832); ctx.fill()
                        ctx.set_source_rgba(1, 1, 1, 0.98); ctx.set_line_width(1.2); ctx.arc(cx2 + dx, cy2 + dy, 2.4, 0, 6.2832); ctx.stroke()

    def _button_rects(self, t: dict):
        r = self._rect(t)
        buttons = [
            ("unpin", r.right - 27, r.y + 3),
            ("resize", r.right - 27, r.bottom - 27),
            ("color", r.x + 3, r.bottom - 27),
        ]
        if t.get("type") in OPTION_TYPES:
            buttons.append(("options", r.x + 3, r.y + 3))
        return buttons

    def _header_layout(self):
        """Positions for the editor strip controls, aligned to the Metro margins."""
        w, sh = self.config.width, self.config.status_height
        margin = self.grid.margin_x
        right = w - margin
        time_reserve = 46
        add_w, theme_w, gap = 88, 96, 8
        add_x = right - time_reserve - add_w
        theme_x = add_x - gap - theme_w
        return {
            "margin": margin, "center_y": sh * 0.5, "baseline": sh * 0.5 + 4.5,
            "done_x": margin, "time_x": right,
            "theme_rect": (theme_x, 4, theme_w, sh - 8),
            "add_rect": (add_x, 4, add_w, sh - 8),
        }

    def _draw_edit_status(self, ctx: cairo.Context, state, now: float, page_count: int) -> None:
        w, sh = self.config.width, self.config.status_height
        fill_rect(ctx, 0, 0, w, sh, self.bg)
        ink = self.ink
        lay = self._header_layout()
        cy = lay["center_y"]
        baseline = lay["baseline"]
        margin = lay["margin"]
        # DONE
        ctx.set_source_rgba(ink[0], ink[1], ink[2], 0.95); ctx.set_line_width(3.0); ctx.set_line_cap(cairo.LINE_CAP_BUTT)
        ctx.move_to(margin, cy); ctx.line_to(margin + 6, cy + 6); ctx.line_to(margin + 17, cy - 6); ctx.stroke()
        T.draw_text(ctx, margin + 26, baseline, "done", "semibold", 12.5, ink, 0.95, tracking=1.5)
        # page dots
        if page_count > 1:
            cx, step = w / 2.0, 16.0
            x0 = cx - (page_count - 1) * step / 2.0
            for i in range(page_count):
                ctx.set_source_rgba(ink[0], ink[1], ink[2], 0.95 if i == self.page_idx else 0.32)
                ctx.arc(x0 + i * step, cy, 3.4, 0, 6.2832); ctx.fill()
        # theme + add buttons + time
        dt = __import__("datetime").datetime.now()
        T.draw_text(ctx, lay["time_x"], baseline, T.format_clock_time(dt, self.hour12), "semibold", 13.5, ink, 0.96, align="right")
        tx, ty, tw, th = lay["theme_rect"]
        ax, ay, aw, ah = lay["add_rect"]
        for label, x0, bw in (("theme", tx, tw), ("+ add", ax, aw)):
            fill_rect(ctx, x0, ty, bw, th, ink, 0.94)
            T.draw_text(ctx, x0 + bw / 2, baseline, label, "bold", 12, self.bg, 1.0, tracking=1.1, align="center")
        hint = "drag to move · corner icons to edit"
        hint_x = margin + 84
        if page_count > 1:
            dots_left = w / 2.0 - (page_count - 1) * 8.0 - 14.0
        else:
            dots_left = tx - 14.0
        avail = dots_left - hint_x
        if avail > 120:
            hs = T.fit_size(ctx, hint, "semibold", 10.0, avail, 7.0, tracking=1.0)
            T.draw_text(ctx, hint_x, baseline, hint, "semibold", hs, ink, 0.56, tracking=1.0)

    def _theme_panel(self):
        w, h = self.config.width, self.config.height
        pw, ph = 780, 520
        return (w - pw) / 2.0, (h - ph) / 2.0, pw, ph

    def _theme_accent_rects(self):
        px, py, pw, ph = self._theme_panel()
        cols, gap = 10, 8
        sw = (pw - 56 - gap * (cols - 1)) / cols
        sh = 38
        out = {}
        for i, (name, hx) in enumerate(WP_ACCENTS):
            c, r = i % cols, i // cols
            out[hx.upper()] = (px + 28 + c * (sw + gap), py + 354 + r * (sh + gap), sw, sh)
        return out

    def _draw_theme(self, ctx: cairo.Context) -> None:
        w, h = self.config.width, self.config.height
        fill_rect(ctx, 0, 0, w, h, (0, 0, 0), 0.68)
        px, py, pw, ph = self._theme_panel()
        fill_rect(ctx, px, py, pw, ph, (0.07, 0.07, 0.07), 1.0)
        ink = (1.0, 1.0, 1.0)
        T.draw_text(ctx, px + 28, py + 46, "theme", "light", 36, ink, 1.0, tracking=-0.5)
        # close X
        fill_rect(ctx, px + pw - 46, py + 14, 32, 32, ink, 0.12)
        ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(3)
        ctx.move_to(px + pw - 38, py + 22); ctx.line_to(px + pw - 22, py + 38); ctx.stroke()
        ctx.move_to(px + pw - 22, py + 22); ctx.line_to(px + pw - 38, py + 38); ctx.stroke()
        # background
        T.draw_text(ctx, px + 28, py + 88, "background", "semibold", 16, ink, 0.78)
        for i, (name, col) in enumerate((("black", "#000000"), ("white", "#F4F4F4"))):
            bx, by, bw, bh = px + 28 + i * 164, py + 98, 152, 44
            fill_rect(ctx, bx, by, bw, bh, make_palette("bg", col).accent)
            T.draw_text(ctx, bx + 12, by + 28, name, "semibold", 15, make_palette("bg", col).ink, 0.94)
            selected = (name == "black" and self.background_hex in ("black", "#000000")) or \
                       (name == "white" and self.background_hex in ("white", "#FFFFFF"))
            if selected:
                ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(3.0)
                ctx.rectangle(bx + 2, by + 2, bw - 4, bh - 4); ctx.stroke()
        # tile colour mode
        T.draw_text(ctx, px + 28, py + 176, "tiles", "semibold", 16, ink, 0.78)
        for i, (label, mode) in enumerate((("one accent", "accent"), ("colorful", "colorful"))):
            bx, by, bw, bh = px + 28 + i * 178, py + 186, 166, 42
            fill_rect(ctx, bx, by, bw, bh, ink, 0.18 if self.tile_color_mode == mode else 0.07)
            T.draw_text(ctx, bx + 16, by + 27, label, "semibold", 16, ink, 0.96 if self.tile_color_mode == mode else 0.64)
            if self.tile_color_mode == mode:
                ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(2.4)
                ctx.rectangle(bx + 1.5, by + 1.5, bw - 3, bh - 3); ctx.stroke()
        # clock format
        T.draw_text(ctx, px + 28, py + 260, "clock", "semibold", 16, ink, 0.78)
        for i, (label, h12) in enumerate((("24-hour", False), ("12-hour", True))):
            bx, by, bw, bh = px + 28 + i * 178, py + 270, 166, 42
            fill_rect(ctx, bx, by, bw, bh, ink, 0.18 if self.hour12 == h12 else 0.07)
            T.draw_text(ctx, bx + 16, by + 27, label, "semibold", 16, ink, 0.96 if self.hour12 == h12 else 0.64)
            if self.hour12 == h12:
                ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(2.4)
                ctx.rectangle(bx + 1.5, by + 1.5, bw - 3, bh - 3); ctx.stroke()
        # accent swatches
        T.draw_text(ctx, px + 28, py + 338, "accent", "semibold", 16, ink, 0.78)
        T.draw_text(ctx, px + pw - 28, py + 338, self.theme_accent, "semibold", 13, ink, 0.58, align="right")
        for hx, (x, y, sw, sh) in self._theme_accent_rects().items():
            fill_rect(ctx, x, y, sw, sh, make_palette("sw", hx).accent)
            if hx == self.theme_accent:
                ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(3.0)
                ctx.rectangle(x + 2, y + 2, sw - 4, sh - 4); ctx.stroke()
                ctx.set_source_rgb(0, 0, 0); ctx.set_line_width(1.4)
                ctx.rectangle(x + 4.5, y + 4.5, sw - 9, sh - 9); ctx.stroke()
        T.draw_text(ctx, px + 28, py + ph - 18, "tap a swatch to apply  ·  tap outside to close", "semibold", 12, ink, 0.56)

    def _draw_palette(self, ctx: cairo.Context) -> None:
        w, h = self.config.width, self.config.height
        fill_rect(ctx, 0, 0, w, h, (0, 0, 0), 0.68)
        pw, ph = 780, 468
        px, py = (w - pw) / 2, (h - ph) / 2
        fill_rect(ctx, px, py, pw, ph, (0.07, 0.07, 0.07), 1.0)
        T.draw_text(ctx, px + 28, py + 46, "accent color", "light", 34, (1, 1, 1), 1.0, tracking=-0.5)
        t = self._tile(self.palette_tile or "")
        title = TYPE_TITLES.get(t["type"], "TILE") if t else "TILE"
        T.draw_text(ctx, px + pw - 64, py + 46, title.lower(), "semibold", 14, (1, 1, 1), 0.72, align="right")
        # close X
        fill_rect(ctx, px + pw - 46, py + 14, 32, 32, (1, 1, 1), 0.12)
        ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(3); ctx.move_to(px + pw - 38, py + 22); ctx.line_to(px + pw - 22, py + 38); ctx.stroke(); ctx.move_to(px + pw - 22, py + 22); ctx.line_to(px + pw - 38, py + 38); ctx.stroke()
        cols, gap = 5, 12
        sw = (pw - 56 - gap * (cols - 1)) / cols
        sh = 62
        for i, (name, hx) in enumerate(WP_ACCENTS):
            c, r = i % cols, i // cols
            x = px + 28 + c * (sw + gap)
            y = py + 68 + r * (sh + gap)
            fill_rect(ctx, x, y, sw, sh, make_palette("x", hx).accent)
            T.draw_text(ctx, x + 10, y + sh - 10, name.lower(), "semibold", 10.5, make_palette("x", hx).ink, 0.90)
            selected = bool(t and (t.get("options") or {}).get("accent", "").upper() == hx.upper())
            if selected:
                ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(3.0); ctx.rectangle(x + 2, y + 2, sw - 4, sh - 4); ctx.stroke()
                ctx.set_source_rgb(0, 0, 0); ctx.set_line_width(1.5); ctx.rectangle(x + 4.5, y + 4.5, sw - 9, sh - 9); ctx.stroke()
        T.draw_text(ctx, px + 28, py + ph - 20, "windows phone accent palette  ·  tap a swatch to apply", "semibold", 11, (1, 1, 1), 0.6, tracking=1.3)

    def _option_items(self, t: dict) -> list[dict]:
        opts = t.get("options") or {}
        items: list[dict] = []
        if t.get("type") == "weather":
            locs = (self.config.content or {}).get("locations") or []
            for loc in locs:
                items.append({"title": str(loc.get("name") or loc.get("id", "")).upper(),
                              "sub": f"LOCATION · {float(loc.get('lat', 0)):.2f}, {float(loc.get('lon', 0)):.2f}",
                              "key": "location", "value": loc.get("id", ""),
                              "selected": opts.get("location", "") == loc.get("id", "") and "location" in opts
                              or (not opts.get("location") and locs and loc is locs[0])})
            if opts.get("units") is None and locs:
                cur_loc = next((l for l in locs if l.get("id") == opts.get("location")), locs[0] if locs else None)
                if cur_loc and locs and opts.get("location") is None and not any(i["selected"] for i in items):
                    items[0]["selected"] = True
            cur_units = str(opts.get("units") or self._default_units(t) or "metric").lower()
            items.append({"title": "METRIC · °C / KM/H", "sub": "UNITS", "key": "units", "value": "metric",
                          "selected": cur_units == "metric"})
            items.append({"title": "IMPERIAL · °F / MPH", "sub": "UNITS", "key": "units", "value": "imperial",
                          "selected": cur_units == "imperial"})
        elif t.get("type") == "rss":
            sources = (self.config.content or {}).get("sources") or []
            for src in sources:
                items.append({"title": str(src.get("name") or src.get("id", "")).upper(),
                              "sub": str(src.get("url", ""))[:40], "key": "source", "value": src.get("id", ""),
                              "selected": opts.get("source") == src.get("id") or (not opts.get("source") and sources and src is sources[0])})
        elif t.get("type") == "clock":
            hour12 = bool(opts.get("hour12"))
            items = [
                {"title": "24-HOUR CLOCK", "sub": "13:00 – 23:59", "key": "hour12", "value": False, "selected": not hour12},
                {"title": "12-HOUR CLOCK", "sub": "1:00 – 12:59", "key": "hour12", "value": True, "selected": hour12},
            ]
        return items

    def _default_units(self, t: dict) -> str:
        locs = (self.config.content or {}).get("locations") or []
        opts = t.get("options") or {}
        loc = next((l for l in locs if l.get("id") == opts.get("location")), locs[0] if locs else None)
        return str(loc.get("units") or "metric") if loc else "metric"

    def _options_panel(self):
        w, h = self.config.width, self.config.height
        pw = 780
        items = self._option_items(self._tile(self.options_tile or "") or {})
        rows = max(1, (len(items) + 1) // 2)
        ph = 112 + rows * 82 + 20
        ph = min(h - 40, max(220, ph))
        return (w - pw) / 2, (h - ph) / 2, pw, ph, items

    def _draw_options(self, ctx: cairo.Context) -> None:
        w, h = self.config.width, self.config.height
        fill_rect(ctx, 0, 0, w, h, (0, 0, 0), 0.68)
        px, py, pw, ph, items = self._options_panel()
        fill_rect(ctx, px, py, pw, ph, (0.07, 0.07, 0.07), 1.0)
        t = self._tile(self.options_tile or "")
        title = TYPE_TITLES.get(t["type"], "TILE") if t else "TILE"
        T.draw_text(ctx, px + 28, py + 46, "tile options", "light", 34, (1, 1, 1), 1.0, tracking=-0.5)
        T.draw_text(ctx, px + pw - 64, py + 46, title.lower(), "semibold", 14, (1, 1, 1), 0.72, align="right")
        fill_rect(ctx, px + pw - 46, py + 14, 32, 32, (1, 1, 1), 0.12)
        ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(3)
        ctx.move_to(px + pw - 38, py + 22); ctx.line_to(px + pw - 22, py + 38); ctx.stroke()
        ctx.move_to(px + pw - 22, py + 22); ctx.line_to(px + pw - 38, py + 38); ctx.stroke()
        if not items:
            T.draw_text(ctx, px + 28, py + 108, "no options available for this tile", "semibold", 14, (1, 1, 1), 0.7, tracking=1.2)
            return
        cw, chh, gap = 356, 72, 12
        for i, it in enumerate(items):
            c, r = i % 2, i // 2
            x = px + 28 + c * (cw + gap)
            y = py + 72 + r * (chh + 12)
            selected = bool(it.get("selected"))
            fill_rect(ctx, x, y, cw, chh, (1, 1, 1), 0.14 if selected else 0.07)
            pal = make_palette("opt", ACCENTS.get(t["type"] if t else "sensor", "#0050EF"))
            fill_rect(ctx, x, y, 6, chh, pal.accent, 1.0)
            T.draw_text(ctx, x + 22, y + 31, str(it["title"]).lower(), "semibold", 16, (1, 1, 1), 0.96)
            sub = T.fit_size(ctx, it["sub"], "semibold", 11, cw - 44, 8, tracking=0.6)
            T.draw_text(ctx, x + 22, y + 53, str(it["sub"]).lower(), "semibold", sub, (1, 1, 1), 0.64)
            if selected:
                ctx.set_source_rgb(1, 1, 1); ctx.set_line_width(2.0)
                ctx.rectangle(x + 2.5, y + 2.5, cw - 5, chh - 5); ctx.stroke()
                T.draw_text(ctx, x + cw - 18, y + 31, "✓", "bold", 16, (1, 1, 1), 0.95, align="right")
        T.draw_text(ctx, px + 28, py + ph - 18, "tap an option to apply  ·  tap outside to close", "semibold", 11, (1, 1, 1), 0.6, tracking=1.3)

    def _gallery_items(self) -> list[dict]:
        items: list[dict] = []
        for i, t in enumerate(self.unpinned):
            spec = sensor_spec((t.get("options") or {}).get("sensor")) if t["type"] == "sensor" else None
            title = spec.label if spec else TYPE_TITLES.get(t["type"], t["type"].upper())
            accent = (t.get("options") or {}).get("accent") or (ACCENTS.get(spec.group if spec else t["type"], "#0050BF"))
            items.append({"kind": "unpinned", "idx": i, "title": title, "sub": "unpinned · tap to pin", "accent": accent})
        for kind, title, sub, c, r in BUILTIN_GALLERY:
            items.append({"kind": "template", "tile": kind, "title": title, "sub": sub, "accent": ACCENTS.get(kind, "#0050BF")})
        for spec in SENSORS:
            items.append({"kind": "template", "tile": "sensor", "sensor": spec.key, "title": spec.label,
                          "sub": f"tile · {spec.unit or 'value'}", "accent": ACCENTS.get(spec.group, "#0050BF")})
        return items

    def _gallery_layout(self):
        g = self.grid
        x0, y0 = g.margin_x, g.margin_y + 42
        gap = 8
        cw = (self.config.width - 2 * x0 - 3 * gap) / 4.0
        ch = 82
        return x0, y0, cw, ch, gap, 16

    def _draw_gallery(self, ctx: cairo.Context) -> None:
        w, h = self.config.width, self.config.height
        fill_rect(ctx, 0, 0, w, h, self.bg)
        from dataclasses import replace as _replace
        draw_status_bar(ctx, _replace(self.config, background=self.background), self.state,
                        __import__("time").monotonic(), self.page_idx, 1, back_label="back")
        ink = self.ink
        g = self.grid
        items = self._gallery_items()
        x0, y0, cw, ch, gap, per_page = self._gallery_layout()
        T.draw_text(ctx, x0, g.margin_y + 32, "add a tile", "light", 38, ink, 0.98, tracking=-1.0)
        pages = max(1, (len(items) + per_page - 1) // per_page)
        self.gallery_page = max(0, min(pages - 1, self.gallery_page))
        page_items = items[self.gallery_page * per_page:(self.gallery_page + 1) * per_page]
        for i, it in enumerate(page_items):
            c, r = i % 4, i // 4
            x = x0 + c * (cw + gap)
            y = y0 + r * (ch + gap)
            fill_rect(ctx, x, y, cw, ch, (1, 1, 1) if self.background == "black" else (0, 0, 0), 0.09)
            pal = make_palette("sw", it["accent"])
            fill_rect(ctx, x + 10, y + 12, 58, ch - 24, pal.accent)
            T.draw_text(ctx, x + 39, y + ch / 2 + 7, it["title"][:2].lower(), "light", 26, pal.ink, 1.0, align="center")
            tsize = T.fit_size(ctx, it["title"], "bold", 17, cw - 94, 11, tracking=0.3)
            T.draw_text(ctx, x + 82, y + 36, str(it["title"]).lower(), "semibold", tsize, ink, 0.96)
            ssize = T.fit_size(ctx, it["sub"], "semibold", 11.5, cw - 94, 8, tracking=0.5)
            T.draw_text(ctx, x + 82, y + 60, str(it["sub"]).lower(), "semibold", ssize, ink, 0.68)
            if it["kind"] == "unpinned":
                fill_rect(ctx, x + cw - 10, y + 10, 3, ch - 20, pal.accent)
        # pagination + close hint
        if pages > 1:
            T.draw_text(ctx, x0, y0 + 4 * (ch + gap) + 16, f"‹ prev     {self.gallery_page + 1} / {pages}     next ›", "bold", 15, ink, 0.86, tracking=1.2)
        T.draw_text(ctx, x0 + cw * 2, y0 + 4 * (ch + gap) + 16, "tap a card to add  ·  tap outside to close", "semibold", 11.5, ink, 0.60, tracking=1.1)

    # -- input -------------------------------------------------------------
    def on_sample(self, sample, now: float) -> None:
        if sample.kind == "down":
            self._down(sample.x, sample.y, now)
        elif sample.kind == "up":
            self._up(sample.x, sample.y, now)

    def handle_tap(self, x: float, y: float, state) -> None:
        """Discrete click/tap path (used by the Windows Manager widget bridge).

        WigiDash Manager's ClickEvent delivers taps rather than raw drag
        samples, so button/modal/control taps go through the same hit-testing
        as a zero-length down/up pair.  Drag-to-move remains available on
        raw-touch backends (Linux panel / bridge touch_* messages).
        """
        import time as _time
        now = _time.monotonic()
        self._down(x, y, now)
        if not self.modal:
            self._up(x, y, now)

    def _down(self, x: float, y: float, now: float) -> None:
        self.press = None
        if self.modal:
            self._modal_down(x, y, now)
            return
        if self._support_action(x, y):
            w = self.config.width
            lay = self._header_layout()
            tx, ty, tw, th = lay["theme_rect"]
            ax, ay, aw, ah = lay["add_rect"]
            if x <= lay["margin"] + 106:
                self.save()
            elif ax - 6 <= x <= ax + aw + 6:
                self.modal = "gallery"; self.gallery_page = 0
            elif tx - 6 <= x <= tx + tw + 6:
                if now - self._last_theme_toggle > 0.3:
                    self._last_theme_toggle = now
                    self.modal = "theme"
            elif abs(x - w / 2.0) <= 40:
                self._toast("Finish editing this page before switching pages")
            return
        # controls first (top-most tiles first)
        for t in reversed(self.tiles):
            for kind, bx, by in self._button_rects(t):
                if bx - 7 <= x <= bx + 31 and by - 7 <= y <= by + 31:
                    if kind == "unpin":
                        self.unpin_tile(t["id"])
                    elif kind == "resize":
                        self.resize_tile(t["id"])
                    elif kind == "color":
                        self.palette_tile = t["id"]; self.modal = "palette"
                    elif kind == "options":
                        self.options_tile = t["id"]; self.modal = "options"
                    return
        # tile body -> start drag candidate
        for t in reversed(self.tiles):
            r = self._rect(t)
            if r.contains(x, y):
                self.press = {"id": t["id"], "x": x, "y": y, "rx": r.x, "ry": r.y, "dragging": False}
                return

    def _up(self, x: float, y: float, now: float) -> None:
        if self.modal:
            return
        p, self.press = self.press, None
        if not p:
            return
        if p["dragging"]:
            t = self._tile(p["id"])
            if t is not None:
                dx, dy = x - p["x"], y - p["y"]
                step_x, step_y = self.grid.unit_w + self.grid.gutter, self.grid.unit_h + self.grid.gutter
                col = round((p["rx"] + dx - self.grid.margin_x) / step_x)
                row = round((p["ry"] + dy - self.grid.margin_y) / step_y)
                if not self.move_tile(p["id"], int(col), int(row)):
                    self._toast("No room there")
        self.drag_id = None
        self.drag_ctx = None

    def on_move(self, x: float, y: float) -> None:
        p = self.press
        if not p or self.modal:
            return
        dx, dy = x - p["x"], y - p["y"]
        if not p["dragging"] and (abs(dx) > 9 or abs(dy) > 9):
            p["dragging"] = True
            self.drag_id = p["id"]
        if p["dragging"]:
            self.drag_ctx = {"dx": dx, "dy": dy}

    def _modal_down(self, x: float, y: float, now: float) -> None:
        w, h = self.config.width, self.config.height
        if self.modal == "options":
            px, py, pw, ph, items = self._options_panel()
            if x < px or x > px + pw or y < py or y > py + ph:
                self.modal = None
                return
            if px + pw - 50 <= x <= px + pw - 10 and py + 10 <= y <= py + 50:
                self.modal = None
                return
            cw, chh, gap = 356, 72, 12
            for i, it in enumerate(items):
                c, r = i % 2, i // 2
                cx, cy = px + 28 + c * (cw + gap), py + 72 + r * (chh + 12)
                if cx <= x <= cx + cw and cy <= y <= cy + chh:
                    t = self._tile(self.options_tile or "")
                    if t is not None:
                        opts = t.setdefault("options", {})
                        key, val = it["key"], it["value"]
                        if key == "hour12":
                            if val:
                                opts["hour12"] = True
                            else:
                                opts.pop("hour12", None)
                        elif val:
                            opts[key] = val
                        else:
                            opts.pop(key, None)
                        self.rebuild()
                    self.modal = None
                    return
            return
        if self.modal == "theme":
            px, py, pw, ph = self._theme_panel()
            if x < px or x > px + pw or y < py or y > py + ph:
                self.modal = None
                return
            if px + pw - 50 <= x <= px + pw - 10 and py + 10 <= y <= py + 50:
                self.modal = None
                return
            # background swatches
            for i, name in enumerate(("black", "white")):
                bx, by = px + 28 + i * 164, py + 98
                if bx <= x <= bx + 152 and by <= y <= by + 44:
                    self.set_theme_background(name)
                    self.modal = None
                    return
            # tiles mode
            for i, mode in enumerate(("accent", "colorful")):
                bx, by = px + 28 + i * 178, py + 186
                if bx <= x <= bx + 166 and by <= y <= by + 42:
                    self.set_tile_color_mode(mode)
                    self.modal = None
                    return
            # clock format
            for i, h12 in enumerate((False, True)):
                bx, by = px + 28 + i * 178, py + 270
                if bx <= x <= bx + 166 and by <= y <= by + 42:
                    self.set_clock_hour12(h12)
                    self.modal = None
                    return
            # accent swatches
            for hx, (sx, sy, sw, sh) in self._theme_accent_rects().items():
                if sx <= x <= sx + sw and sy <= y <= sy + sh:
                    self.set_theme_accent(hx)
                    self.modal = None
                    return
            return
        if self.modal == "palette":
            pw, ph = 780, 468
            px, py = (w - pw) / 2, (h - ph) / 2
            if x < px or x > px + pw or y < py or y > py + ph:
                self.modal = None
                return
            if px + pw - 50 <= x <= px + pw - 10 and py + 10 <= y <= py + 50:
                self.modal = None
                return
            cols, gap, sw, sh = 5, 12, (pw - 56 - 48) / 5, 62
            for i, (name, hx) in enumerate(WP_ACCENTS):
                c, r = i % cols, i // cols
                sx = px + 28 + c * (sw + gap)
                sy = py + 68 + r * (sh + gap)
                if sx <= x <= sx + sw and sy <= y <= sy + sh:
                    if self.palette_tile:
                        self.set_accent(self.palette_tile, hx)
                    self.modal = None
                    return
            return
        if self.modal == "gallery":
            g = self.grid
            if y <= self.config.status_height:
                # status strip closes gallery
                self.modal = None
                return
            x0, y0, cw, ch, gap, per_page = self._gallery_layout()
            items = self._gallery_items()
            pages = max(1, (len(items) + per_page - 1) // per_page)
            page_items = items[self.gallery_page * per_page:(self.gallery_page + 1) * per_page]
            for i, it in enumerate(page_items):
                c, r = i % 4, i // 4
                cx, cy = x0 + c * (cw + gap), y0 + r * (ch + gap)
                if cx <= x <= cx + cw and cy <= y <= cy + ch:
                    if it["kind"] == "unpinned":
                        if self.restore_unpinned(it["idx"]):
                            self.modal = None
                    else:
                        if self.add_template(it["tile"], it.get("sensor")):
                            self.modal = None
                    return
            py = y0 + 4 * (ch + gap)
            if pages > 1 and py - 24 <= y <= py + 32:
                if x < w / 2 - 60:
                    self.gallery_page = max(0, self.gallery_page - 1)
                elif x > w / 2 + 60:
                    self.gallery_page = min(pages - 1, self.gallery_page + 1)
                return
            # tap outside grid closes gallery
            if y > y0 + 4 * (ch + gap) + 34:
                self.modal = None
