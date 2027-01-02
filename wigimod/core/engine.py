"""WigiMod runtime: 60 Hz render scheduler, scene navigation, input dispatch.

The engine is platform-agnostic.  It knows nothing about USB, hwmon, MPRIS or
Win32: it only talks to the DisplayBackend, InputSource, SensorService and
MediaService abstractions.  Every animation is advanced here at a fixed 60 fps
step; sensor cadence never sets the visual cadence.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
import gc
import json
import logging
import math
import os
import shutil
import statistics
import subprocess
import threading
import time
from pathlib import Path

import cairo

from .animation import clamp, ease_out_cubic
from .geometry import DashboardConfig, PageSpec
from .paths import (recording_request_path, recording_status_path, screenshot_request_path,
                    screenshot_result_path, screenshots_dir, videos_dir)
from .rtsched import demote_current_thread, promote_current_thread, set_realtime_priority
from .state import DashboardState
from ..platforms.display import DisplayBackend, DisplayStats, ScenePlan
from ..platforms.input import GestureRecognizer, InputEvent, InputSource, TouchSample
from ..platforms.media import MediaService
from ..platforms.recording import FrameRecorder
from ..platforms.sensors import SensorService
from ..ui.browser import BrowserView, normalise_url
from ..ui.dashboard import DashboardView
from ..ui.details import create_detail
from ..ui.editor import EditorSession
from ..ui.mirror import MirrorView
from ..ui.text import load_fonts

log = logging.getLogger("wigimod.engine")

# Metro horizontal page swipe: the incoming page slides in over the outgoing
# page with a slight parallax, like Windows Phone / Windows 8 page navigation.
PAGE_SLIDE_S = 0.32
PAGE_PARALLAX = 0.30
TURNSTILE_S = 0.34


@dataclass
class _PageSlide:
    """Rendered swipe transition from a frozen snapshot of the old page."""

    direction: int
    old_buffer: bytearray
    old_surface: cairo.ImageSurface
    start: float | None = None
    duration: float = PAGE_SLIDE_S


@dataclass
class _Turnstile:
    """Rendered turnstile transition when a tile opens into a detail view."""

    old_buffer: bytearray
    old_surface: cairo.ImageSurface
    origin: tuple[float, float]
    start: float | None = None
    duration: float = TURNSTILE_S


class NullInput(InputSource):
    """Input source for headless runs and tests; samples can be queued manually."""


class FpsMeter:
    """Rolling one-second render-rate meter plus per-frame interval stats."""

    def __init__(self, window_s: float = 1.0, nominal: float = 60.0) -> None:
        self.window_s = window_s
        self.nominal = nominal
        self.times: deque[float] = deque()
        self.intervals_ms: list[float] = []
        self._last: float | None = None

    def record(self, now: float) -> float:
        if self._last is not None:
            self.intervals_ms.append((now - self._last) * 1000.0)
        self._last = now
        self.times.append(now)
        cutoff = now - self.window_s
        while self.times and self.times[0] < cutoff and len(self.times) > 2:
            self.times.popleft()
        return self.fps

    @property
    def fps(self) -> float:
        if len(self.times) < 2:
            return self.nominal
        span = self.times[-1] - self.times[0]
        if span <= 1e-9:
            return self.nominal
        raw = (len(self.times) - 1) / span
        return max(0.0, min(raw, 240.0))

    @property
    def fps_samples(self) -> list[float]:
        """Per recorded interval instantaneous rate (for diagnostics)."""
        out = []
        for i in range(1, len(self.intervals_ms)):
            dt = self.intervals_ms[i] / 1000.0
            if dt > 0:
                out.append(1.0 / dt)
        return out


def wait_until(deadline: float) -> None:
    """Hybrid sleep/spin for sub-millisecond frame pacing without busy-burning."""
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0.0:
            return
        if rem > 0.0012:
            time.sleep(rem - 0.0008)
        else:
            # spin only the final ~0.8 ms
            pass


@dataclass
class EngineMetrics:
    frames: int = 0
    dropped_ticks: int = 0
    fps_samples: list[float] = field(default_factory=list)
    tx_samples: list[float] = field(default_factory=list)
    mbps_samples: list[float] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)


class Engine:
    def __init__(
        self,
        config: DashboardConfig,
        state: DashboardState,
        display: DisplayBackend,
        input_source: InputSource | None = None,
        sensor_service: SensorService | None = None,
        media_service: MediaService | None = None,
        content_service=None,
        browser_loader=None,
        *,
        recorder: FrameRecorder | None = None,
        record_start_delay: float = 1.5,
        record_seconds: float = 0.0,
        exit_after_record: bool = False,
        script: list[tuple[float, InputEvent]] | None = None,
        realtime_priority: int = 0,
        mirror_factory=None,
        metrics_path: str | Path | None = None,
    ) -> None:
        load_fonts()
        self.config = config
        self.state = state
        self.display = display
        self.input = input_source or NullInput()
        self.sensors = sensor_service
        self.media = media_service
        self.content = content_service
        self.browser_loader = browser_loader
        self.metrics_path = Path(metrics_path) if metrics_path else None
        self._last_live_metrics = 0.0
        self._last_config_check = 0.0
        self._config_sig: tuple[int, int] | None = None
        if config.source_path is not None:
            try:
                st = Path(config.source_path).stat()
                self._config_sig = (st.st_mtime_ns, st.st_size)
            except Exception:
                self._config_sig = None
        self.recorder = recorder
        self.record_start_delay = float(record_start_delay)
        self.record_seconds = float(record_seconds)
        self.exit_after_record = bool(exit_after_record)
        self._script: list[tuple[float, InputEvent]] = sorted(script or [], key=lambda x: x[0])
        self._script_idx = 0
        self.realtime_priority = int(realtime_priority)
        self._rt_applied = False
        self.period = 1.0 / float(config.fps)
        self.recognizer = GestureRecognizer(
            tap_max_s=float(config.input.get("tap_max_ms", 900)) / 1000.0,
            tap_slop_px=float(config.input.get("tap_slop_px", 34)),
            swipe_min_px=float(config.input.get("swipe_min_px", 70)),
            lift_grace_s=float(config.input.get("lift_grace_ms", 90)) / 1000.0,
        )
        self.width, self.height = config.width, config.height
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, self.width, self.height)
        self.ctx = cairo.Context(self.surface)
        self.ctx.set_antialias(cairo.ANTIALIAS_GRAY)
        self.ctx.set_font_options(cairo.FontOptions())
        self.pages: list[PageSpec] = list(config.pages)
        self.mirror_factory = mirror_factory
        self.raw_config: dict | None = None
        if config.source_path is not None and Path(config.source_path).exists():
            try:
                self.raw_config = json.loads(Path(config.source_path).read_text())
            except Exception:
                self.raw_config = None
        self.editor: EditorSession | None = None
        self._ed_down = False
        self._ed_pending_up: TouchSample | None = None
        self._ed_lift_at = 0.0
        self._ed_grace = 0.16
        self._ed_suppress_until = 0.0
        self._now = 0.0
        self._mirror_touch = False
        self._mirror_kbd_touch = False
        self._mirror_kbd_swallow = False
        self._mirror_last_move = 0.0
        self._mirror_last_norm = (0.5, 0.5)
        self._mirror_lift_at: float | None = None
        self._mirror_lift_norm = (0.5, 0.5)
        self._mirror_lift_grace = 0.065
        self._last_tap_time = -1e9
        self._last_tap_pos = (-999.0, -999.0)
        self._tap_suppress_until = 0.0
        self.mirror_sources: dict[int, object] = {}
        self.dash_views: dict[int, object] = self._build_views(config, state)
        # Boot on the Start/home tile page rather than the leftmost Desktop
        # mirror page, matching the Windows bridge and the START chip.
        self.page_idx = self._start_page_index()
        self._browser_return_idx = self.page_idx
        self.detail = None
        self._detail_stack: list = []
        self._detail_token = 0
        self._stop = threading.Event()
        self._current_view = self.dash_views[self.page_idx]
        self._current_scene_id = self._dash_scene_id(self.page_idx)
        self._current_plan = self._dash_plan(self.page_idx, transition=4)
        self._page_slide: _PageSlide | None = None
        self._turnstile: _Turnstile | None = None
        self.last_snapshot: bytes | None = None
        self.metrics = EngineMetrics()
        self.record_result: dict | None = None
        self._sensor_error_logged: str | None = None
        self._media_error_logged: str | None = None
        self._content_error_logged: str | None = None
        self._fps_meter = FpsMeter(1.0, float(config.fps))
        self._last_screenshot_check = -1e9
        self._last_screenshot_req = ""
        # Control-panel live screen recording (independent of the CLI --record window).
        self._rec_lock = threading.Lock()
        self._live_recorder: FrameRecorder | None = None
        self._live_rec_path: Path | None = None
        self._live_rec_state = "idle"
        self._live_rec_error = ""
        self._live_rec_frames = 0
        self._live_rec_dropped = 0
        self._live_rec_elapsed = 0.0
        self._live_rec_id = ""
        self._live_rec_max_s = 0.0
        self._live_rec_started_mono = 0.0
        self._live_rec_started_wall = 0.0
        self._live_rec_last_status = -1e9
        self._live_rec_last_request = ""
        self._live_rec_initialized = False
        self._live_rec_final_thread: threading.Thread | None = None
        self._last_recording_check = -1e9
        self._record_begin = 0.0
        self._record_end = 0.0
        self._record_started = False
        self._record_finished = False
        self._run_started = 0.0
        self._run_ended = 0.0
        self._first_frame_mono: float | None = None
        self._last_frame_mono: float | None = None
        self._last_second = -1
        self._scene_events: list[str] = []
        self._active_scene_tx: list[float] = []

    def _build_views(self, config: DashboardConfig, state: DashboardState) -> dict[int, object]:
        views: dict[int, object] = {}
        for i, p in enumerate(config.pages):
            if p.kind == "mirror":
                mw = config.width - 2 * config.active_inset
                mh = config.height - 2 * config.active_inset
                opts = p.options or {}
                fps = int(opts.get("fps", 24) or 24)
                src = None
                if self.mirror_factory is not None and str(opts.get("source", "portal")).lower() != "none":
                    try:
                        src = self.mirror_factory(mw, mh, fps)
                    except Exception as exc:
                        log.warning("mirror source unavailable: %s", exc)
                views[i] = MirrorView(p, config, state, src)
                if src is not None:
                    self.mirror_sources[i] = src
            elif p.kind == "browser":
                views[i] = self._make_browser_page_view(i, config, state)
            else:
                views[i] = DashboardView(p, config, state)
        return views

    def _make_browser_page_view(self, idx: int, config: DashboardConfig, state: DashboardState) -> BrowserView:
        url = str(getattr(config, "browser_home", "") or "").strip()
        if url:
            url = normalise_url(url)
        return BrowserView(url, config, state, 100000 + idx, self.browser_loader, exit_on_back=False)

    def _toggle_mirror(self, idx: int, active: bool) -> None:
        src = self.mirror_sources.get(idx)
        if src is None:
            return
        try:
            if active:
                src.start()
            else:
                src.close()
        except Exception as exc:
            log.warning("mirror source %s failed: %s", "start" if active else "stop", exc)

    # -- scene identifiers -------------------------------------------------
    def _dash_scene_id(self, idx: int) -> str:
        return f"dash:{self.pages[idx].id}"

    def _dash_slot(self, idx: int) -> int:
        # Hardware pages 0 and 2 are dashboard pages; page 1 hosts detail/browser views.
        if self.pages[idx].kind == "browser":
            return 1
        return 0 if idx == 0 else 2

    def _dash_plan(self, idx: int, transition: int = 4) -> ScenePlan:
        view = self.dash_views[idx]
        return ScenePlan(key=f"dash:{self.pages[idx].id}", slot=self._dash_slot(idx), regions=view.regions,
                         inset=self.config.active_inset, transition=transition)

    def _current_page_view(self) -> DashboardView:
        return self.dash_views[self.page_idx]

    # -- navigation --------------------------------------------------------
    def _log_scene(self, what: str, **extra) -> None:
        rec = {"t": round(time.monotonic() - self._run_started, 3), "event": what, **extra}
        self._scene_events.append(f"{what}:{extra}" if extra else what)
        log.info("scene %s %s", what, extra if extra else "")

    def _page_slide_direction(self, prev_idx: int, idx: int, transition: int) -> int:
        """+1 = new page enters from the right; -1 = enters from the left."""
        n = len(self.pages)
        forward = self.config.transitions.get("page", 0)
        reverse = self.config.transitions.get("page_reverse", 1)
        if prev_idx == n - 1 and idx == 0 and transition == forward:
            return 1
        if prev_idx == 0 and idx == n - 1 and transition == reverse:
            return -1
        return 1 if idx > prev_idx else -1

    def _cancel_page_slide(self) -> None:
        self._page_slide = None

    def _show_dashboard(self, idx: int, transition: int) -> None:
        idx %= len(self.pages)
        self._release_mirror_touch()
        prev_view = self.dash_views.get(self.page_idx)
        if prev_view is not None and hasattr(prev_view, "clear_press"):
            prev_view.clear_press()
        prev_idx = self.page_idx
        # Animate swipes/page-dots between dashboard pages with a rendered
        # horizontal slide.  Jumps (transition=4) and non-dashboard scenes do
        # not animate, and back-to-back navigation simply snaps.
        animate = (
            idx != prev_idx
            and transition in (0, 1)
            and self._page_slide is None
            and self.last_snapshot is not None
            and self.detail is None
            and self.editor is None
            and self._current_view is self.dash_views.get(prev_idx)
        )
        if self.pages[prev_idx].kind == "mirror" and prev_idx != idx:
            prev_view = self.dash_views.get(prev_idx)
            if hasattr(prev_view, "clear_cursor"):
                prev_view.clear_cursor()
            if hasattr(prev_view, "close_keyboard"):
                prev_view.close_keyboard()
            self._mirror_kbd_touch = False
            self._mirror_kbd_swallow = False
            self._toggle_mirror(prev_idx, False)
        if self.pages[idx].kind == "browser" and prev_idx != idx and self.pages[prev_idx].kind != "browser":
            self._browser_return_idx = prev_idx
        self.editor = None
        self.detail = None
        self._detail_stack.clear()
        self._turnstile = None
        self.page_idx = idx
        self._current_view = self.dash_views[idx]
        self._current_scene_id = self._dash_scene_id(idx)
        if animate:
            assert self.last_snapshot is not None
            buf = bytearray(self.last_snapshot)
            old_surface = cairo.ImageSurface.create_for_data(
                buf, cairo.FORMAT_RGB24, self.width, self.height, self.width * 4)
            self._page_slide = _PageSlide(
                direction=self._page_slide_direction(prev_idx, idx, transition),
                old_buffer=buf,
                old_surface=old_surface,
            )
            display_transition = 4
        else:
            if idx != prev_idx:
                self._page_slide = None
            display_transition = transition
        self._current_plan = self._dash_plan(idx, transition=display_transition)
        self.display.show_scene(self._current_scene_id, self._current_plan, display_transition)
        if self.pages[idx].kind == "mirror":
            self._toggle_mirror(idx, True)
        self._log_scene("dashboard", page=self.pages[idx].id, transition=transition)
        if animate:
            log.info("page slide to %s direction=%+d (%.2fs)",
                     self.pages[idx].id, self._page_slide.direction if self._page_slide else 0, PAGE_SLIDE_S)

    # -- customize mode / gallery -----------------------------------------
    def _enter_edit(self) -> None:
        if self.editor is not None or self.detail is not None or self.raw_config is None:
            return
        self._cancel_page_slide()
        if self.pages[self.page_idx].kind != "tiles":
            return
        try:
            self.editor = EditorSession(self.raw_config, self.page_idx, self.config, self.state, self._commit_edit)
        except Exception as exc:
            log.warning("cannot enter customize mode: %s", exc)
            self.editor = None
            return
        self._ed_down = False
        self._ed_pending_up = None
        self._ed_suppress_until = self._now + 0.25
        self.recognizer.reset()
        self._current_view = self.editor
        self._log_scene("customize", page=self.pages[self.page_idx].id)

    def _commit_edit(self, raw: dict, page_idx: int) -> None:
        if self.config.source_path is None:
            self.editor = None
            return
        try:
            from .geometry import load_config
            new_cfg = load_config(self.config.source_path)
        except Exception as exc:
            log.error("saved layout is invalid: %s", exc)
            self.editor = None
            return
        old_sources = list(self.mirror_sources.values())
        for src in old_sources:
            try:
                src.close()
            except Exception:
                pass
        self.mirror_sources.clear()
        self.config = new_cfg
        self.raw_config = raw
        self.state.config = new_cfg
        self.pages = list(new_cfg.pages)
        self.dash_views = self._build_views(new_cfg, self.state)
        self.editor = None
        # Swallow the rest of the DONE touch + digitizer bounce before any new
        # contact can reach the recognizer (which would tap EDIT again).
        self._ed_pending_up = None
        self._ed_suppress_until = self._now + 0.35
        self.recognizer.reset()
        if self.config.source_path is not None:
            try:
                st = Path(self.config.source_path).stat()
                self._config_sig = (st.st_mtime_ns, st.st_size)
            except Exception:
                pass
        self._show_dashboard(min(page_idx, len(self.pages) - 1), transition=4)
        self._log_scene("layout_saved", page=self.pages[self.page_idx].id)

    def _start_page_index(self) -> int:
        """Prefer the page named 'start'; otherwise the first tile page.

        The Desktop mirror page can be the leftmost page (index 0), so the
        floating START chip must jump to the tile page rather than assume page 0.
        """
        for i, p in enumerate(self.pages):
            if p.id == "start" and p.kind != "mirror":
                return i
        for i, p in enumerate(self.pages):
            if p.kind != "mirror":
                return i
        return 0

    def _browser_page_view(self) -> BrowserView | None:
        if not (0 <= self.page_idx < len(self.pages)):
            return None
        if self.pages[self.page_idx].kind != "browser":
            return None
        view = self.dash_views.get(self.page_idx)
        return view if isinstance(view, BrowserView) else None

    def _leave_browser_page(self) -> None:
        view = self._browser_page_view()
        if view is None:
            return
        target = self._browser_return_idx
        if target == self.page_idx or not (0 <= target < len(self.pages)):
            target = self._start_page_index()
        if target == self.page_idx:
            target = (self.page_idx - 1) % len(self.pages)
        self._show_dashboard(target, self.config.transitions.get("page_reverse", 1))

    def _handle_status_action(self, action: str | None) -> None:
        if action is None:
            return
        if action == "edit":
            self._enter_edit()
        elif action == "go_start":
            self._show_dashboard(self._start_page_index(), self.config.transitions.get("page_reverse", 1))
        elif action == "warp_pointer":
            src = self.mirror_sources.get(self.page_idx)
            view = self.dash_views.get(self.page_idx)
            if view is not None and hasattr(view, "clear_cursor"):
                view.clear_cursor()
            if src is not None and hasattr(src, "warp_pointer"):
                try:
                    src.warp_pointer(0.5, 0.5)
                    log.info("host pointer moved to extra monitor")
                except Exception:
                    pass
        elif action == "page_next":
            self._show_dashboard(self.page_idx + 1, self.config.transitions.get("page", 0))
        elif action.startswith("go_page:"):
            try:
                target = int(action.split(":", 1)[1])
            except ValueError:
                return
            if 0 <= target < len(self.pages) and target != self.page_idx:
                trans = (self.config.transitions.get("page", 0) if target > self.page_idx
                         else self.config.transitions.get("page_reverse", 1))
                self._show_dashboard(target, trans)
        elif action == "toggle_fps":
            self._toggle_fps()
        elif action == "mirror_retry":
            src = self.mirror_sources.get(self.page_idx)
            if src is not None:
                if hasattr(src, "restart"):
                    src.restart()
                else:
                    self._toggle_mirror(self.page_idx, True)

    def _start_turnstile(self, origin: tuple[float, float]) -> bool:
        if (self.last_snapshot is None or self.page_slide_active()
                or self._turnstile is not None or self.editor is not None):
            return False
        buf = bytearray(self.last_snapshot)
        surf = cairo.ImageSurface.create_for_data(buf, cairo.FORMAT_RGB24, self.width, self.height,
                                                  self.width * 4)
        self._turnstile = _Turnstile(old_buffer=buf, old_surface=surf, origin=origin)
        return True

    def page_slide_active(self) -> bool:
        return self._page_slide is not None

    def _open_detail(self, tile_id: str) -> None:
        self._cancel_page_slide()
        pv = self.dash_views.get(self.page_idx)
        if pv is not None and hasattr(pv, "clear_press"):
            pv.clear_press()
        view = self._current_page_view()
        tile = view.by_id.get(tile_id)
        if tile is None:
            return
        r = tile.rect
        animate = self._start_turnstile((r.x + r.w / 2.0, r.y + r.h / 2.0))
        self._detail_stack.clear()
        self._detail_token += 1
        detail = create_detail(tile, self.config, self.state, self._detail_token)
        self.detail = detail
        transition = self.config.transitions.get("open", 2)
        display_transition = 4 if animate else transition
        self._current_view = detail
        self._current_scene_id = detail.key
        self._current_plan = detail.plan(display_transition)
        self.display.show_scene(detail.key, self._current_plan, display_transition)
        self._log_scene("detail", tile=tile_id, type=tile.type_name, transition=transition)

    def _open_browser(self, url: str, tabs: list[dict] | None = None) -> None:
        self._cancel_page_slide()
        url = str(url or "").strip()
        if url:
            url = normalise_url(url)
            if not url.lower().startswith(("http://", "https://")):
                return
        animate = self._start_turnstile((self.width / 2.0, self.height / 2.0))
        if self.detail is not None:
            self._detail_stack.append(self.detail)
        self._detail_token += 1
        view = BrowserView(url, self.config, self.state, self._detail_token, self.browser_loader,
                           tabs=tabs, exit_on_back=True)
        self.detail = view
        transition = self.config.transitions.get("open", 2)
        display_transition = 4 if animate else transition
        self._current_view = view
        self._current_scene_id = view.key
        self._current_plan = view.plan(display_transition)
        self.display.show_scene(view.key, self._current_plan, display_transition)
        self._log_scene("browser", url=url, transition=transition)

    def _close_detail(self) -> None:
        if self.detail is None:
            return
        self._turnstile = None
        tile_id = getattr(self.detail, "tile_id", "browser")
        transition = self.config.transitions.get("back", 3)
        if self._detail_stack:
            prev = self._detail_stack.pop()
            self.detail = prev
            self._current_view = prev
            self._current_scene_id = prev.key
            self._current_plan = prev.plan(transition)
            self.display.show_scene(prev.key, self._current_plan, transition)
            self._log_scene("back", tile=tile_id, transition=transition)
            return
        self._show_dashboard(self.page_idx, transition)
        self._log_scene("back", tile=tile_id, transition=transition)

    def _toggle_fps(self) -> None:
        self.state.show_fps = not self.state.show_fps
        log.info("FPS overlay %s", "on" if self.state.show_fps else "off")
        self._log_scene("fps_overlay", visible=self.state.show_fps)

    def _dispatch_media_action(self, action: str) -> None:
        cmd = action[len("media_"):] if action.startswith("media_") else action
        if cmd == "volume_mute":
            cmd = "mute"
        if cmd not in ("play_pause", "next", "previous", "play", "pause",
                       "volume_up", "volume_down", "mute"):
            return
        if self.media is not None:
            self.media.control(cmd)
            log.info("media control %s", cmd)
        else:
            log.warning("media control %s ignored: no media service", cmd)

    def _open_url_async(self, url: str) -> None:
        if not url.lower().startswith(("http://", "https://")):
            return
        def _run() -> None:
            try:
                if os.name == "nt":
                    os.startfile(url)  # type: ignore[attr-defined]
                    return
                opener = shutil.which("xdg-open")
                if opener:
                    subprocess.Popen([opener, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
                else:
                    import webbrowser
                    webbrowser.open(url)
            except Exception as exc:
                log.warning("could not open %s: %s", url, exc)
        threading.Thread(target=_run, name="wigimod-open-url", daemon=True).start()
        log.info("opening story in browser: %s", url)

    def _dispatch_detail_action(self, action: str | None) -> None:
        if action == "back":
            self._close_detail()
        elif action == "home":
            self._go_browser_home()
        elif action == "toggle_fps":
            self._toggle_fps()
        elif action == "refresh_content":
            if self.content is not None and hasattr(self.content, "refresh"):
                self.content.refresh()
                log.info("content refresh requested")
            else:
                log.warning("content refresh ignored: no content service")
        elif action and action.startswith("browse_url "):
            url = action[len("browse_url "):].strip()
            tabs = None
            if self.detail is not None and hasattr(self.detail, "browser_tabs"):
                try:
                    tabs = self.detail.browser_tabs(url, self.state)
                except Exception:
                    tabs = None
            self._open_browser(url, tabs=tabs)
        elif action and action.startswith("open_url "):
            self._open_url_async(action[len("open_url "):].strip())
        elif action and action.startswith("media_"):
            self._dispatch_media_action(action)

    def _go_browser_home(self) -> None:
        """Browser Home button returns to the WigiMod Start/home page."""
        self._cancel_page_slide()
        self._show_dashboard(self._start_page_index(), self.config.transitions.get("page_reverse", 1))
        self._log_scene("browser_home", page="start")

    def _handle_event(self, ev: InputEvent, now: float) -> None:
        self._now = now
        if ev.kind == "long_press":
            if self.detail is not None:
                action = self.detail.handle_tap(ev.x, ev.y, self.state)
                log.info("detail long_press %s at %.0f,%.0f action=%s",
                         getattr(self.detail, "tile_type", "?"), ev.x, ev.y, action)
                self._dispatch_detail_action(action)
            elif self.editor is None and self.pages[self.page_idx].kind == "tiles":
                self._enter_edit()
            return
        if ev.kind == "tap":
            if now < self._tap_suppress_until:
                log.debug("tap suppressed after raw detail action at %.0f,%.0f", ev.x, ev.y)
                return
            if (now - self._last_tap_time < 0.28 and
                    abs(ev.x - self._last_tap_pos[0]) < 54 and abs(ev.y - self._last_tap_pos[1]) < 54):
                log.debug("duplicate tap ignored at %.0f,%.0f", ev.x, ev.y)
                return
            self._last_tap_time = now
            self._last_tap_pos = (ev.x, ev.y)
            if self.detail is not None:
                action = self.detail.handle_tap(ev.x, ev.y, self.state)
                log.info("detail tap %s at %.0f,%.0f action=%s",
                         getattr(self.detail, "tile_type", "?"), ev.x, ev.y, action)
                self._dispatch_detail_action(action)
                return
            if self.editor is not None:
                try:
                    self.editor.handle_tap(ev.x, ev.y, self.state)
                except Exception:
                    log.exception("editor tap failed")
                return
            browser_page = self._browser_page_view()
            if browser_page is not None:
                action = browser_page.handle_tap(ev.x, ev.y, self.state)
                log.info("page tap browser at %.0f,%.0f action=%s", ev.x, ev.y, action)
                if action == "back":
                    self._leave_browser_page()
                elif action == "home":
                    self._go_browser_home()
                return
            view = self.dash_views[self.page_idx]
            status = view.status_hit(ev.x, ev.y, len(self.pages))
            if status is not None:
                self._handle_status_action(status)
                return
            if self.pages[self.page_idx].kind == "mirror":
                action = view.handle_tap(ev.x, ev.y, self.state)
                if action:
                    self._handle_status_action(action)
                return
            tile = view.hit(ev.x, ev.y)
            if tile is not None:
                action = tile.tap(ev.x, ev.y)
                if action == "detail":
                    self._open_detail(tile.spec.id)
                elif action == "open_browser":
                    target = tile.target_url() if hasattr(tile, "target_url") else self.config.browser_home
                    self._open_browser(target)
                elif action == "toggle_fps":
                    self._toggle_fps()
                elif action and action.startswith("media_"):
                    self._dispatch_media_action(action)
        elif ev.kind == "swipe_right":
            if self.detail is not None:
                self._close_detail()
            elif self._browser_page_view() is not None:
                browser_page = self._browser_page_view()
                action = browser_page.nav_back() if browser_page is not None else "back"
                if action == "back":
                    self._leave_browser_page()
            elif self.editor is None and len(self.pages) > 1:
                self._show_dashboard(self.page_idx - 1, self.config.transitions.get("page_reverse", 1))
        elif ev.kind == "swipe_left":
            if self.detail is None and self.editor is None and len(self.pages) > 1:
                self._show_dashboard(self.page_idx + 1, self.config.transitions.get("page", 0))

    # -- services ----------------------------------------------------------
    def _poll_services(self, now: float) -> None:
        if self.sensors is not None:
            upd = self.sensors.latest()
            self.state.apply_sensor_update(upd, now)
            if upd.error and upd.error != self._sensor_error_logged:
                self._sensor_error_logged = upd.error
                log.warning("sensor read failed (keeping last values): %s", upd.error)
            elif not upd.error and self._sensor_error_logged is not None:
                self._sensor_error_logged = None
                log.info("sensor reads recovered")
        if self.media is not None:
            seq, mstate, merr = self.media.latest()
            self.state.apply_media_update(seq, mstate, merr, now)
            if merr and merr != self._media_error_logged:
                self._media_error_logged = merr
                log.warning("media poll failed: %s", merr)
            elif not merr:
                self._media_error_logged = None
        if self.content is not None:
            upd = self.content.latest()
            self.state.apply_content_update(upd, now)
            cerr = upd.error
            if cerr and cerr != self._content_error_logged:
                self._content_error_logged = cerr
                log.warning("content refresh failed (keeping cached data): %s", cerr)
            elif not cerr and self._content_error_logged is not None:
                self._content_error_logged = None
                log.info("content refresh recovered")

    def _mirror_view_and_src(self):
        src = self.mirror_sources.get(self.page_idx) if 0 <= self.page_idx < len(self.pages) else None
        view = self.dash_views.get(self.page_idx) if 0 <= self.page_idx < len(self.pages) else None
        return view, src

    def _send_mirror_up(self, now: float) -> None:
        view, src = self._mirror_view_and_src()
        self._mirror_touch = False
        self._mirror_lift_at = None
        if view is not None and hasattr(view, "set_cursor"):
            view.set_cursor(*self._mirror_last_norm, active=False)
        if src is not None:
            try:
                if hasattr(src, "touch_up"):
                    src.touch_up()
                elif hasattr(src, "pointer_button"):
                    src.pointer_button(False)
            except Exception:
                pass

    def _release_mirror_touch(self) -> None:
        self._mirror_lift_at = None
        if not self._mirror_touch:
            return
        self._send_mirror_up(self._now)

    def _handle_mirror_keyboard_sample(self, sample: TouchSample, now: float) -> bool:
        """Route raw Desktop touches to the on-screen keyboard overlay when open."""
        if self.detail is not None or self.editor is not None:
            return False
        if not (0 <= self.page_idx < len(self.pages)) or self.pages[self.page_idx].kind != "mirror":
            return False
        view = self.dash_views.get(self.page_idx)
        if view is None or not hasattr(view, "keyboard_open"):
            return False
        if self._mirror_kbd_swallow:
            if sample.kind == "up":
                self._mirror_kbd_swallow = False
            return True
        if self._mirror_kbd_touch:
            try:
                view.on_keyboard_sample(sample, now)
            except Exception:
                log.exception("desktop keyboard touch failed")
            if sample.kind == "up":
                self._mirror_kbd_touch = False
            return True
        if not view.keyboard_open:
            return False
        if sample.kind == "down":
            if view.keyboard_area_contains(sample.x, sample.y):
                self._mirror_kbd_touch = True
                try:
                    view.on_keyboard_sample(sample, now)
                except Exception:
                    log.exception("desktop keyboard touch failed")
                return True
            # Tapping outside the keyboard dismisses it; swallow that contact
            # so it does not click the mirrored desktop behind it.
            if self._mirror_touch:
                self._release_mirror_touch()
            view.close_keyboard()
            self._mirror_kbd_swallow = True
            return True
        return True

    def _intercept_mirror_sample(self, sample: TouchSample) -> bool:
        if self.detail is not None or self.editor is not None:
            return False
        if self.pages[self.page_idx].kind != "mirror":
            return False
        view = self.dash_views[self.page_idx]
        rect = getattr(view, "rect", None)
        if rect is None:
            return False
        # The floating START chip always takes priority, even if a previous
        # mirror touch never received its lift event (digitizer bounce).
        if sample.kind == "down" and hasattr(view, "in_exit_chip") and view.in_exit_chip(sample.x, sample.y):
            if self._mirror_touch:
                self._release_mirror_touch()
            self.recognizer.reset()
            return False
        if self._mirror_touch:
            return True
        # The Desktop page is full-bleed 1016x592 with no WigiMod status strip,
        # so touches anywhere inside the panel (including the GNOME top bar at
        # the very top edge and the outer edges) go to the virtual monitor.
        if sample.kind != "down":
            return False
        src = getattr(view, "source", None)
        if src is None or not getattr(src, "ready", False):
            return False
        return rect.contains(sample.x, sample.y)

    def _handle_mirror_sample(self, sample: TouchSample, now: float) -> None:
        view = self.dash_views[self.page_idx]
        src = getattr(view, "source", None)
        rect = getattr(view, "rect", None)
        if sample.kind == "up":
            if not self._mirror_touch:
                return
            # Hold the lift briefly: the WigiDash digitizer emits premature
            # lifts during drags and taps.  If contact resumes at the same spot
            # inside the grace window it is merged into the same touch (no
            # up/down pair -> no repeated synthetic clicks).
            if self._mirror_lift_at is None:
                self._mirror_lift_at = now
                self._mirror_lift_norm = self._mirror_last_norm
            return
        if src is None or rect is None or not hasattr(src, "touch_down"):
            self._mirror_touch = False
            return
        nx = max(0.0, min(1.0, (sample.x - rect.x) / max(1, rect.w)))
        ny = max(0.0, min(1.0, (sample.y - rect.y) / max(1, rect.h)))
        if not self._mirror_touch:
            self._mirror_touch = True
            self._mirror_lift_at = None
            self._mirror_last_norm = (nx, ny)
            if hasattr(view, "set_cursor"):
                view.set_cursor(nx, ny, active=True)
            try:
                src.touch_down(nx, ny)
            except Exception:
                pass
            self._mirror_last_move = now
            return
        if self._mirror_lift_at is not None:
            lx, ly = self._mirror_lift_norm
            if abs(nx - lx) <= 0.045 and abs(ny - ly) <= 0.045:
                # Bounce/continuity: same contact continues, just update position.
                self._mirror_lift_at = None
                self._mirror_last_norm = (nx, ny)
                if hasattr(view, "set_cursor"):
                    view.set_cursor(nx, ny, active=True)
                try:
                    src.touch_move(nx, ny)
                except Exception:
                    pass
                self._mirror_last_move = now
                return
            # A genuinely new contact somewhere else: finish the old one first.
            self._send_mirror_up(now)
            self._mirror_touch = True
            self._mirror_last_norm = (nx, ny)
            if hasattr(view, "set_cursor"):
                view.set_cursor(nx, ny, active=True)
            try:
                src.touch_down(nx, ny)
            except Exception:
                pass
            self._mirror_last_move = now
            return
        self._mirror_last_norm = (nx, ny)
        if hasattr(view, "set_cursor"):
            view.set_cursor(nx, ny, active=True)
        if now - self._mirror_last_move >= 0.012:
            try:
                src.touch_move(nx, ny)
            except Exception:
                pass
            self._mirror_last_move = now

    def _drain_input(self, now: float) -> None:
        self._now = now
        samples = self.input.drain()
        for sample in samples:
            # Metro press tilt on dashboard tiles (visual only; gesture
            # recognizer still receives the sample so taps/swipes/long-press
            # behavior is unchanged).
            if self.detail is None and self.editor is None and self.page_idx < len(self.pages):
                if self.pages[self.page_idx].kind == "tiles":
                    dash = self.dash_views.get(self.page_idx)
                    if dash is not None and hasattr(dash, "set_press"):
                        if sample.kind == "down":
                            if getattr(dash, "_press_tile", None) is None:
                                t = dash.hit(sample.x, sample.y)
                                if t is not None:
                                    dash.set_press(t.spec.id, sample.x, sample.y)
                                else:
                                    dash.clear_press()
                            else:
                                dash.set_press(getattr(dash, "_press_tile", None), sample.x, sample.y)
                        elif sample.kind == "up":
                            dash.clear_press()
            if now < self._ed_suppress_until:
                # Debounce window right after entering customize mode or saving:
                # swallow digitizer bounces before they can tap EDIT/DONE again.
                if sample.kind == "up":
                    self._ed_down = False
                    self._ed_pending_up = None
                continue
            if self.detail is not None and getattr(self.detail, "raw_touch", False) and not self._ed_down:
                try:
                    self.detail.on_sample(sample, now)
                except Exception:
                    log.exception("detail raw touch failed")
                continue
            if self.editor is not None or self._ed_down or self._ed_pending_up is not None:
                if sample.kind == "down":
                    self._ed_pending_up = None
                    if not self._ed_down:
                        self._ed_down = True
                        if self.editor is not None:
                            self.editor.on_sample(sample, now)
                    elif self.editor is not None:
                        self.editor.on_move(sample.x, sample.y)
                elif sample.kind == "up":
                    if self._ed_down and self._ed_pending_up is None:
                        self._ed_pending_up = sample
                        self._ed_lift_at = now
            elif self._browser_page_view() is not None:
                try:
                    self._browser_page_view().on_sample(sample, now)
                except Exception:
                    log.exception("browser page touch failed")
            elif self._handle_mirror_keyboard_sample(sample, now):
                pass
            elif self._intercept_mirror_sample(sample):
                self._handle_mirror_sample(sample, now)
            else:
                for ev in self.recognizer.feed(sample, now):
                    self._handle_event(ev, now)
        if (self._mirror_touch and self._mirror_lift_at is not None
                and now - self._mirror_lift_at >= self._mirror_lift_grace):
            self._send_mirror_up(now)
        # Deliver the editor lift only after a quiet grace window: a bounce
        # down within the window cancels the lift and continues the touch.
        if self._ed_pending_up is not None and now - self._ed_lift_at >= self._ed_grace:
            pending = self._ed_pending_up
            self._ed_pending_up = None
            self._ed_down = False
            if self.editor is not None:
                self.editor.on_sample(pending, now)
        if self.detail is not None and hasattr(self.detail, "take_action"):
            try:
                act = self.detail.take_action()
            except Exception:
                act = None
            if act:
                self._tap_suppress_until = max(self._tap_suppress_until, now + 0.22)
                self._dispatch_detail_action(act)
        browser_page = self._browser_page_view()
        if browser_page is not None and hasattr(browser_page, "take_action"):
            try:
                act = browser_page.take_action()
            except Exception:
                act = None
            if act in ("back", "home"):
                self._tap_suppress_until = max(self._tap_suppress_until, now + 0.22)
                if act == "home":
                    self._go_browser_home()
                else:
                    self._leave_browser_page()
        if (self.editor is None and not self._mirror_touch and not self._ed_down
                and self._ed_pending_up is None and now >= self._ed_suppress_until):
            for ev in self.recognizer.tick(now):
                self._handle_event(ev, now)

    # -- main loop ---------------------------------------------------------
    def request_stop(self) -> None:
        self._stop.set()

    def _check_config_reload(self, now: float) -> None:
        """Apply theme / 12-hour changes written to dashboard.json without restart."""
        if now - self._last_config_check < 0.35:
            return
        self._last_config_check = now
        path = self.config.source_path
        if path is None:
            return
        try:
            st = Path(path).stat()
            sig = (st.st_mtime_ns, st.st_size)
        except Exception:
            return
        if self._config_sig is None:
            self._config_sig = sig
            return
        if sig == self._config_sig:
            return
        self._config_sig = sig
        if self.editor is not None:
            return
        try:
            from .geometry import load_config
            new_cfg = load_config(path)
        except Exception as exc:
            log.warning("live config reload skipped: %s", exc)
            return
        old = self.config
        same_layout = (new_cfg.grid == old.grid and
                       [(p.id, p.kind, p.tiles) for p in new_cfg.pages] ==
                       [(p.id, p.kind, p.tiles) for p in old.pages])
        if same_layout:
            cfg = new_cfg
        else:
            # Live apply only presentation settings; structural changes need restart.
            cfg = replace(
                old,
                background=new_cfg.background,
                accent=new_cfg.accent,
                tile_color_mode=new_cfg.tile_color_mode,
                hour12=new_cfg.hour12,
                theme_preset=new_cfg.theme_preset,
                theme_tile_colors=dict(new_cfg.theme_tile_colors),
                tile_opacity=new_cfg.tile_opacity,
                browser_home=new_cfg.browser_home,
                header_size=new_cfg.header_size,
                font_weight=new_cfg.font_weight,
                wallpaper=new_cfg.wallpaper,
                glyphs=dict(new_cfg.glyphs),
            )
        self.config = cfg
        self.state.config = cfg
        old_sources = dict(self.mirror_sources)
        views: dict[int, object] = {}
        self.mirror_sources = {}
        for i, p in enumerate(cfg.pages):
            if p.kind == "mirror":
                src = old_sources.get(i)
                views[i] = MirrorView(p, cfg, self.state, src)
                if src is not None:
                    self.mirror_sources[i] = src
            elif p.kind == "browser":
                views[i] = self._make_browser_page_view(i, cfg, self.state)
            else:
                views[i] = DashboardView(p, cfg, self.state)
        self.dash_views = views
        self.pages = list(cfg.pages)
        self.page_idx = min(self.page_idx, len(self.pages) - 1)
        if self.detail is None and self.editor is None:
            self._current_view = views[self.page_idx]
            self._current_plan = self._dash_plan(self.page_idx, transition=4)
        log.info("theme applied live: preset=%s accent=%s mats=%s", cfg.theme_preset or "-", cfg.accent,
                 cfg.tile_color_mode)

    def _draw_page_slide(self, now: float, dirty: set[str], slide: _PageSlide, t: float) -> None:
        p = ease_out_cubic(clamp(t))
        ctx = self.ctx
        w = self.width
        if slide.direction > 0:
            old_dx = -p * w * PAGE_PARALLAX
            new_dx = (1.0 - p) * w
        else:
            old_dx = p * w * PAGE_PARALLAX
            new_dx = -(1.0 - p) * w
        ctx.save()
        ctx.translate(old_dx, 0)
        ctx.set_source_surface(slide.old_surface, 0, 0)
        ctx.paint()
        ctx.restore()
        # Subtle dim on the outgoing page for Metro depth (new page stays full ink).
        if p > 0.0:
            ctx.save()
            ctx.set_source_rgba(0.0, 0.0, 0.0, 0.14 * p)
            ctx.paint()
            ctx.restore()
        ctx.save()
        ctx.translate(new_dx, 0)
        self._current_view.frame(ctx, self.state, now, dirty, page_idx=self.page_idx,
                                 page_count=len(self.pages))
        ctx.restore()

    def _draw_turnstile(self, now: float, dirty: set[str], ts: _Turnstile, t: float) -> None:
        e = ease_out_cubic(clamp(t))
        ctx = self.ctx
        w, h = self.width, self.height
        # Outgoing page stays behind, slightly receding and dimming.
        back_scale = 1.0 - 0.035 * e
        ctx.save()
        ctx.translate(w / 2.0, h / 2.0)
        ctx.scale(back_scale, back_scale)
        ctx.translate(-w / 2.0, -h / 2.0)
        ctx.set_source_surface(ts.old_surface, 0, 0)
        ctx.paint()
        ctx.restore()
        if e > 0.0:
            ctx.save()
            ctx.set_source_rgba(0.0, 0.0, 0.0, 0.22 * e)
            ctx.paint()
            ctx.restore()
        # Incoming page swings in like a Metro turnstile around a vertical axis.
        sx = 0.04 + 0.96 * e
        sy = 0.86 + 0.14 * e
        angle = -(1.0 - e) * 0.045
        cx, cy = ts.origin[0], ts.origin[1]
        ctx.save()
        ctx.translate(w / 2.0, h / 2.0)
        ctx.rotate(angle)
        ctx.scale(sx, sy)
        ctx.translate(-w / 2.0, -h / 2.0)
        self._current_view.frame(ctx, self.state, now, dirty,
                                 page_idx=self.page_idx, page_count=len(self.pages))
        ctx.restore()
        # Slight bright seam at the leading edge while the page is nearly edge-on.
        if e < 0.75:
            ctx.save()
            ctx.set_source_rgba(1.0, 1.0, 1.0, 0.22 * (1.0 - e / 0.75))
            ctx.rectangle(0, 0, w, h)
            ctx.fill()
            ctx.restore()

    def _render_frame(self, now: float, dirty: set[str]) -> None:
        ts = self._turnstile
        if ts is not None:
            if (self.detail is None or self.editor is not None
                    or self._current_view is not self.detail):
                self._turnstile = None
                ts = None
        if ts is not None:
            if ts.start is None:
                ts.start = now
            elapsed = max(0.0, now - ts.start)
            if elapsed >= ts.duration:
                self._turnstile = None
            else:
                self._draw_turnstile(now, dirty, ts, elapsed / ts.duration)
                return
        slide = self._page_slide
        if slide is not None:
            if (self.detail is not None or self.editor is not None
                    or self._current_view is not self.dash_views.get(self.page_idx)):
                self._page_slide = None
                slide = None
        if slide is not None:
            if slide.start is None:
                slide.start = now
            elapsed = max(0.0, now - slide.start)
            if elapsed >= slide.duration:
                self._page_slide = None
            else:
                self._draw_page_slide(now, dirty, slide, elapsed / slide.duration)
                return
        self._current_view.frame(self.ctx, self.state, now, dirty,
                                 page_idx=self.page_idx, page_count=len(self.pages))

    def run(self, duration: float | None = None, stop_event: threading.Event | None = None) -> dict:
        start = time.monotonic()
        self._run_started = start
        # Real-time hygiene: collect once, freeze long-lived state, then pause the
        # cyclic GC.  A generation-2 pause would stall both the 60 fps loop and
        # the USB sender for tens of milliseconds.  The hot path allocates no
        # reference cycles that need collecting.
        gc.collect()
        gc.freeze()
        gc.disable()
        # Workers promote themselves at thread entry (see core/rtsched.py):
        # Python threads do not inherit SCHED_FIFO from their creator.
        set_realtime_priority(self.realtime_priority)
        if self.realtime_priority > 0:
            self._rt_applied = promote_current_thread()
            if self._rt_applied:
                log.info("render + helper threads scheduled SCHED_FIFO priority %d", self.realtime_priority)
            else:
                log.warning("real-time scheduling unavailable (need CAP_SYS_NICE or --rt under chrt); continuing normally")
        if self.sensors is not None:
            self.sensors.start()
        if self.media is not None:
            self.media.start()
        if self.content is not None:
            self.content.start()
        self.input.start()
        self.display.start()
        self._show_dashboard(self.page_idx, transition=4)
        if self.recorder is not None and self.record_seconds > 0:
            self.recorder.start()
            self._record_begin = start + max(0.0, self.record_start_delay)
            self._record_end = self._record_begin + self.record_seconds
        else:
            self._record_end = math.inf

        period = self.period
        next_deadline = start
        last_tick: float | None = None
        frames = 0
        skipped_total = 0
        last_log = start
        rec_finished = False
        try:
            while not self._stop.is_set() and not (stop_event is not None and stop_event.is_set()):
                now = time.monotonic()
                if duration is not None and now - start >= duration:
                    break
                if self.record_seconds > 0 and self._record_finished and self.exit_after_record:
                    break

                self._poll_services(now)
                self._drain_input(now)
                while self._script_idx < len(self._script) and now - start >= self._script[self._script_idx][0]:
                    _, scripted = self._script[self._script_idx]
                    self._script_idx += 1
                    log.info("scripted %s at %.2fs", scripted.kind, now - start)
                    self._handle_event(scripted, now)
                for kind, x, y in self.display.poll_control():
                    if kind == "request_frame":
                        continue
                    if kind in ("tap", "long_press", "swipe_left", "swipe_right"):
                        self._handle_event(InputEvent(kind, x, y, x, y), now)

                dt = period if last_tick is None else max(0.0, min(0.1, now - last_tick))
                last_tick = now
                self.state.tick(now, dt)

                # Stats visible in the FPS overlay are updated before drawing.
                fps = self._fps_meter.record(now)
                self.state.fps_render = fps
                dstats = self.display.stats()
                self.state.fps_tx = dstats.tx_fps
                self.state.tx_mbps = dstats.tx_mbps

                self._check_config_reload(now)
                dirty: set[str] = set()
                self._render_frame(now, dirty)
                self.surface.flush()
                snapshot = bytes(self.surface.get_data())
                self.last_snapshot = snapshot
                self.display.submit(self._current_scene_id, self._current_plan, snapshot, frozenset(dirty))
                self._poll_screenshot_request(now)
                self._poll_recording_request(now)
                self._feed_live_recording(snapshot)

                if self.recorder is not None and self.record_seconds > 0 and not self._record_finished:
                    if now >= self._record_begin and now < self._record_end:
                        self.recorder.feed(snapshot)
                        self._record_started = True
                    elif now >= self._record_end:
                        # Non-blocking: the encoder thread flushes while the 60 fps loop keeps going.
                        self.recorder.request_finish()
                        self._record_finished = True
                        log.info("recording window closed; encoder is finishing in the background")

                frames += 1
                if self._first_frame_mono is None:
                    self._first_frame_mono = now
                self._last_frame_mono = now

                # One-second telemetry sample (for the proof metrics).
                sec = int(now - start)
                self.metrics.frames = frames
                if now - self._last_live_metrics >= 1.0:
                    self._last_live_metrics = now
                    self._write_live_metrics(now, fps, dstats)
                if sec != self._last_second:
                    self._last_second = sec
                    if sec > 0:
                        self.metrics.fps_samples.append(fps)
                        if dstats.tx_fps > 0:
                            self.metrics.tx_samples.append(dstats.tx_fps)
                        if dstats.tx_mbps > 0:
                            self.metrics.mbps_samples.append(dstats.tx_mbps)
                        self.metrics.log.append({
                            "t": sec, "render_fps": round(fps, 2), "tx_fps": round(dstats.tx_fps, 2),
                            "tx_mbps": round(dstats.tx_mbps, 2), "tx_bytes": dstats.bytes_total,
                            "scene": self._current_scene_id,
                        })
                if now - last_log >= 5.0:
                    last_log = now
                    log.info("60fps loop: render=%.2f fps tx=%.1f fps/%0.2f MB/s page=%d bytes=%d scene=%s",
                             fps, dstats.tx_fps, dstats.tx_mbps, dstats.page, dstats.bytes_total, self._current_scene_id)

                next_deadline += period
                after = time.monotonic()
                if after - next_deadline > period:
                    skipped = int((after - next_deadline) // period)
                    skipped_total += skipped
                    self.metrics.dropped_ticks += skipped
                    next_deadline += skipped * period
                wait_until(next_deadline)
        finally:
            self._run_ended = time.monotonic()
            self.metrics.frames = frames
            self._finish_live_recording_for_shutdown()
            if self.recorder is not None and self.recorder.started:
                if not self._record_finished:
                    self.recorder.request_finish()
                    self._record_finished = True
                self.record_result = self.recorder.wait()
                log.info("recording finalized: %s", self.record_result)
            self._release_mirror_touch()
            self.input.stop()
            for src in list(self.mirror_sources.values()):
                try:
                    src.close()
                except Exception:
                    pass
            for svc in (self.sensors, self.media, self.content):
                if svc is not None:
                    try:
                        svc.stop()
                    except Exception:
                        pass
            if self.browser_loader is not None:
                try:
                    self.browser_loader.close()
                except Exception:
                    pass
            try:
                self.display.stop()
            except Exception:
                pass
            if self._rt_applied:
                demote_current_thread()
                self._rt_applied = False
            set_realtime_priority(0)
            gc.unfreeze()
            gc.enable()
            log.info("engine stopped: frames=%d duration=%.2fs", frames, self._run_ended - start)
        return self.metrics_summary()

    def _write_live_metrics(self, now: float, fps: float, dstats) -> None:
        path = self.metrics_path
        if path is None:
            return
        intervals = self._fps_meter.intervals_ms[-600:]
        p95 = None
        if intervals:
            vals = sorted(intervals)
            idx = min(len(vals) - 1, max(0, int(round((len(vals) - 1) * 0.95))))
            p95 = round(vals[idx], 3)
        payload = {
            "live": True,
            "written_unix": round(time.time(), 3),
            "duration_s": round(max(0.0, now - self._run_started), 3),
            "frames": int(self.metrics.frames),
            "render_fps": round(fps, 2),
            "render_fps_mean": round(statistics.fmean(self.metrics.fps_samples), 2) if self.metrics.fps_samples else round(fps, 2),
            "frame_ms_p95": p95,
            "dropped_ticks": int(self.metrics.dropped_ticks),
            "display": {
                "connected": bool(dstats.connected),
                "tx_fps": round(dstats.tx_fps, 2),
                "tx_mbps": round(dstats.tx_mbps, 3),
                "tx_bytes_total": int(dstats.bytes_total),
                "push_hz_cap": int(self.config.device_push_hz),
                "last_error": dstats.last_error,
            },
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload))
            os.replace(tmp, path)
        except Exception:
            pass

    def metrics_summary(self) -> dict:
        m = self.metrics
        duration = max(1e-6, self._run_ended - self._run_started)
        intervals = self._fps_meter.intervals_ms
        if intervals:
            render_fps_mean = 1000.0 / statistics.fmean(intervals)
        else:
            render_fps_mean = m.frames / duration
        def pct(vals: list[float], p: float) -> float | None:
            if not vals:
                return None
            s = sorted(vals)
            idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * p))))
            return round(s[idx], 3)
        dstats = self.display.stats()
        fps_samples = m.fps_samples
        tx_samples = m.tx_samples
        record_frames = None
        if self.record_result:
            record_frames = self.record_result.get("frames")
            rec_seconds = self.record_seconds if self.record_seconds > 0 else None
        else:
            rec_seconds = None
        return {
            "duration_s": round(duration, 3),
            "frames": m.frames,
            "render_fps_mean": round(render_fps_mean, 3),
            "render_fps_1s_min": round(min(fps_samples), 2) if fps_samples else None,
            "render_fps_1s_mean": round(statistics.fmean(fps_samples), 2) if fps_samples else None,
            "render_fps_1s_max": round(max(fps_samples), 2) if fps_samples else None,
            "frame_ms_p50": pct(intervals, 0.50),
            "frame_ms_p95": pct(intervals, 0.95),
            "frame_ms_p99": pct(intervals, 0.99),
            "frame_ms_max": round(max(intervals), 3) if intervals else None,
            "dropped_ticks": m.dropped_ticks,
            "fps_target": self.config.fps,
            "fps_overlay_visible": bool(self.state.show_fps),
            "display": {
                "connected": dstats.connected,
                "firmware": dstats.extra.get("firmware", ""),
                "tx_fps_mean": round(statistics.fmean(tx_samples), 2) if tx_samples else 0.0,
                "tx_fps_1s_min": round(min(tx_samples), 2) if tx_samples else 0.0,
                "tx_fps_1s_max": round(max(tx_samples), 2) if tx_samples else 0.0,
                "tx_mbps_mean": round(statistics.fmean(m.mbps_samples), 3) if m.mbps_samples else 0.0,
                "tx_bytes_total": dstats.bytes_total,
                "tx_frames": dstats.frames_sent,
                "tx_skipped_snapshots": dstats.skipped_snapshots,
                "push_hz_cap": dstats.extra.get("push_hz_cap", 0),
                "pushes": dstats.extra.get("pushes", 0),
                "reconnects": dstats.reconnects,
                "write_retries": dstats.extra.get("write_retries", 0),
                "write_failures": dstats.extra.get("write_failures", 0),
                "last_error": dstats.last_error,
            },
            "recording": self.record_result,
            "record_window": self._record_window_summary(),
            "scene_events": list(self._scene_events),
            "telemetry": m.log,
        }

    def _record_window_summary(self) -> dict | None:
        """Telemetry restricted to the seconds covered by the proof recording."""
        if self.record_result is None or self.record_seconds <= 0:
            return None
        lo = int(math.ceil(self.record_start_delay))
        hi = int(math.floor(self.record_start_delay + self.record_seconds))
        entries = [e for e in self.metrics.log if lo <= e["t"] < hi]
        if not entries:
            return None
        def stats(key: str) -> dict:
            vals = [float(e[key]) for e in entries]
            return {"mean": round(statistics.fmean(vals), 3), "min": round(min(vals), 3), "max": round(max(vals), 3)}
        rec = self.record_result or {}
        return {
            "window_s": [self.record_start_delay, self.record_start_delay + self.record_seconds],
            "sample_count": len(entries),
            "render_fps": stats("render_fps"),
            "tx_fps": stats("tx_fps"),
            "tx_mbps": stats("tx_mbps"),
            "recorded_frames": rec.get("frames"),
            "recorded_dropped": rec.get("dropped"),
            "recorded_seconds": round(rec.get("frames", 0) / float(self.config.fps), 3),
            "video_fps": self.config.fps,
        }

    # -- control-panel live screen recording -------------------------------
    def _recording_payload(self) -> dict:
        return {
            "state": self._live_rec_state,
            "path": str(self._live_rec_path) if self._live_rec_path else "",
            "frames": int(self._live_rec_frames),
            "dropped": int(self._live_rec_dropped),
            "error": self._live_rec_error,
            "elapsed_s": round(float(self._live_rec_elapsed), 3),
            "max_seconds": round(float(self._live_rec_max_s), 3),
            "id": self._live_rec_id,
            "updated_unix": time.time(),
        }

    def _write_recording_status(self) -> None:
        with self._rec_lock:
            payload = self._recording_payload()
            path = recording_status_path()
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(payload), encoding="utf-8")
                os.replace(tmp, path)
            except Exception:
                pass

    def _read_recording_status(self) -> dict:
        try:
            return json.loads(recording_status_path().read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _feed_live_recording(self, snapshot: bytes) -> None:
        rec = self._live_recorder
        if rec is not None:
            rec.feed(snapshot)

    def _stop_live_recording(self, now: float, request_id: str = "") -> None:
        rec = self._live_recorder
        self._live_recorder = None
        if rec is None:
            return
        with self._rec_lock:
            self._live_rec_elapsed = max(0.0, now - self._live_rec_started_mono)
            self._live_rec_frames = int(rec.frames_written)
            self._live_rec_dropped = int(rec.frames_dropped)
            self._live_rec_state = "finalizing"
            if request_id:
                self._live_rec_id = request_id
            rid = self._live_rec_id
        rec.request_finish()
        self._write_recording_status()

        def finalize() -> None:
            result = rec.wait()
            err = str(result.get("error") or "")
            with self._rec_lock:
                self._live_rec_state = "error" if err else "saved"
                self._live_rec_error = err
                self._live_rec_frames = int(result.get("frames") or rec.frames_written)
                self._live_rec_dropped = int(result.get("dropped") or rec.frames_dropped)
                frames = self._live_rec_frames
                if frames > 0:
                    self._live_rec_elapsed = float(frames) / max(1.0, float(self.config.fps))
                self._live_rec_id = rid
            self._write_recording_status()
            log.info("screen recording finalized: %s", result)
            if err:
                log.warning("screen recording failed: %s", err)

        thread = threading.Thread(target=finalize, name="wigimod-live-rec-finalize", daemon=True)
        self._live_rec_final_thread = thread
        thread.start()

    def _finish_live_recording_for_shutdown(self) -> None:
        rec = self._live_recorder
        self._live_recorder = None
        if rec is not None:
            with self._rec_lock:
                self._live_rec_elapsed = max(0.0, self._run_ended - self._live_rec_started_mono) if self._live_rec_started_mono else self._live_rec_elapsed
                self._live_rec_frames = int(rec.frames_written)
                self._live_rec_dropped = int(rec.frames_dropped)
                self._live_rec_state = "finalizing"
            rec.request_finish()
            self._write_recording_status()
            result = rec.wait()
            err = str(result.get("error") or "")
            with self._rec_lock:
                self._live_rec_state = "error" if err else "saved"
                self._live_rec_error = err
                self._live_rec_frames = int(result.get("frames") or rec.frames_written)
                self._live_rec_dropped = int(result.get("dropped") or rec.frames_dropped)
                if self._live_rec_frames > 0:
                    self._live_rec_elapsed = float(self._live_rec_frames) / max(1.0, float(self.config.fps))
            self._write_recording_status()
            log.info("screen recording finalized on shutdown: %s", result)
        thread = self._live_rec_final_thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=8.0)

    def _handle_recording_request(self, req: dict, now: float) -> None:
        rid = str(req.get("id") or f"{int(time.time() * 1000)}")
        action = str(req.get("action") or "").strip().lower()
        if action == "start":
            if self._live_recorder is not None:
                # Ignore duplicate starts while recording; keep recording state intact.
                with self._rec_lock:
                    self._live_rec_error = "already recording"
                self._write_recording_status()
                return
            if self._live_rec_state == "finalizing":
                with self._rec_lock:
                    self._live_rec_id = rid
                self._write_recording_status()
                return
            try:
                out_dir = videos_dir()
                out_dir.mkdir(parents=True, exist_ok=True)
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                path = out_dir / f"wigidash-{stamp}.mp4"
                n = 2
                while path.exists():
                    path = out_dir / f"wigidash-{stamp}-{n}.mp4"
                    n += 1
                rec = FrameRecorder(path, width=self.width, height=self.height,
                                    fps=int(self.config.fps), crf=18, preset="veryfast")
                rec.start()
            except Exception as exc:
                with self._rec_lock:
                    self._live_rec_state = "error"
                    self._live_rec_error = f"{type(exc).__name__}: {exc}"
                    self._live_rec_path = None
                    self._live_rec_id = rid
                    self._live_rec_elapsed = 0.0
                    self._live_rec_frames = 0
                    self._live_rec_dropped = 0
                self._write_recording_status()
                log.warning("screen recording could not start: %s", exc)
                return
            self._live_recorder = rec
            with self._rec_lock:
                self._live_rec_state = "recording"
                self._live_rec_path = path
                self._live_rec_error = ""
                self._live_rec_frames = 0
                self._live_rec_dropped = 0
                self._live_rec_elapsed = 0.0
                self._live_rec_id = rid
                try:
                    max_s = float(req.get("max_seconds") or 0.0)
                except (TypeError, ValueError):
                    max_s = 0.0
                self._live_rec_max_s = max(0.0, max_s)
                self._live_rec_started_mono = now
                self._live_rec_started_wall = time.time()
            self._live_rec_last_status = now
            self._write_recording_status()
            log.info("screen recording started: %s", path)
        elif action == "stop":
            if self._live_recorder is not None:
                self._stop_live_recording(now, rid)
            else:
                with self._rec_lock:
                    if self._live_rec_state in ("saved", "error", "idle"):
                        self._live_rec_id = rid
                self._write_recording_status()

    def _poll_recording_request(self, now: float) -> None:
        if now - self._last_recording_check < 0.12:
            return
        self._last_recording_check = now
        if not self._live_rec_initialized:
            self._live_rec_initialized = True
            existing = self._read_recording_status()
            if not existing:
                self._write_recording_status()
            elif existing.get("state") in ("recording", "finalizing"):
                # A previous service process died mid-recording; reset stale state.
                with self._rec_lock:
                    self._live_rec_state = "idle"
                    self._live_rec_error = ""
                    self._live_rec_path = None
                    self._live_rec_elapsed = 0.0
                    self._live_rec_frames = 0
                    self._live_rec_dropped = 0
                self._write_recording_status()
        if self._live_recorder is not None and self._live_rec_max_s > 0:
            if now - self._live_rec_started_mono >= self._live_rec_max_s:
                self._stop_live_recording(now, self._live_rec_id or "auto")
        req_path = recording_request_path()
        if req_path.exists():
            try:
                req = json.loads(req_path.read_text(encoding="utf-8"))
                if not isinstance(req, dict):
                    req = {}
            except Exception as exc:
                log.warning("recording request unreadable: %s", exc)
                req = {}
            try:
                req_path.unlink()
            except OSError:
                pass
            rid = str(req.get("id") or "")
            if req and rid and rid != self._live_rec_last_request:
                self._live_rec_last_request = rid
                self._handle_recording_request(req, now)
        if self._live_recorder is not None and self._live_rec_state == "recording":
            if now - self._live_rec_last_status >= 0.4:
                self._live_rec_last_status = now
                rec = self._live_recorder
                with self._rec_lock:
                    self._live_rec_elapsed = max(0.0, now - self._live_rec_started_mono)
                    self._live_rec_frames = int(rec.frames_written)
                    self._live_rec_dropped = int(rec.frames_dropped)
                self._write_recording_status()

    def _poll_screenshot_request(self, now: float) -> None:
        """Handle a control-panel screenshot request by saving the current frame."""
        if now - self._last_screenshot_check < 0.15:
            return
        self._last_screenshot_check = now
        req_path = screenshot_request_path()
        if not req_path.exists() or self.last_snapshot is None:
            return
        try:
            req = json.loads(req_path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.warning("screenshot request unreadable: %s", exc)
            try:
                req_path.unlink()
            except OSError:
                pass
            return
        rid = str(req.get("id") or "")
        if not rid or rid == self._last_screenshot_req:
            return
        self._last_screenshot_req = rid
        res_path = screenshot_result_path()
        out_dir = screenshots_dir()
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            path = out_dir / f"wigidash-{stamp}.png"
            n = 2
            while path.exists():
                path = out_dir / f"wigidash-{stamp}-{n}.png"
                n += 1
            self.save_png(path)
            result = {"id": rid, "ok": True, "path": str(path), "ts": time.time()}
            log.info("screenshot saved: %s", path)
        except Exception as exc:
            result = {"id": rid, "ok": False, "error": f"{type(exc).__name__}: {exc}", "ts": time.time()}
            log.warning("screenshot failed: %s", exc)
        try:
            res_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = res_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(result), encoding="utf-8")
            os.replace(tmp, res_path)
        except Exception as exc:
            log.warning("screenshot result write failed: %s", exc)
        try:
            req_path.unlink()
        except OSError:
            pass

    def save_png(self, path: str | Path) -> None:
        """Save the last rendered frame as PNG (for previews/tests)."""
        if self.last_snapshot is None:
            raise RuntimeError("no frame has been rendered yet")
        from PIL import Image
        img = Image.frombuffer("RGB", (self.width, self.height), self.last_snapshot, "raw", "BGRX", 0, 1)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        img.save(path)
