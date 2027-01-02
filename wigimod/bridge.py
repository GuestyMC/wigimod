"""Windows widget bridge process (also usable for headless bridge tests).

Protocol (see docs/WINDOWS_BACKEND.md):

* stdin: newline-delimited UTF-8 JSON events from the WigiDash Manager widget
  (clicks, raw touch samples, sensor batches, media metadata, sleep/wake,
  fps visibility, media controls).
* stdout: framed binary frames for the widget:
      u32 payload_len | u32 width | u32 height | u32 seq | BGRA/BGRX rows
  The frame width/height default to the engine's active area (1016x592).
* stderr: logs and optional control lines prefixed ``WIGIMOD-CTL `` for the
  widget (e.g. media controls when not handled natively).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import signal
import sys
import threading
import time

from .core.engine import Engine
from .platforms.input import TouchSample
from .core.geometry import load_config
from .core.paths import cache_dir, default_config_path, ensure_default_config
from .core.state import DashboardState
from .backends.windows.bridge_display import BridgeDisplayBackend
from .backends.windows.bridge_input import BridgeInputSource
from .backends.windows.media import WindowsMediaProvider
from .backends.windows.runtime import (
    build_browser_loader,
    build_content_service,
    build_media_service,
    build_sensor_service,
)
from .backends.windows.sensors import WindowsSensorProvider

log = logging.getLogger("wigimod.bridge")


def emit_control(payload: dict) -> None:
    try:
        sys.stderr.write("WIGIMOD-CTL " + json.dumps(payload, separators=(",", ":")) + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _setup_logging(log_file: str | None, verbose: bool) -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    if log_file:
        p = Path(log_file)
        p.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.FileHandler(p, mode="w", encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    logging.getLogger("wigimod.wigidash").setLevel(logging.DEBUG if verbose else logging.INFO)


class _BridgeState:
    def __init__(self, display: BridgeDisplayBackend, input_source: BridgeInputSource,
                 sensor_provider: WindowsSensorProvider, media_provider: WindowsMediaProvider,
                 media_service, state: DashboardState, config, stop: threading.Event) -> None:
        self.display = display
        self.input = input_source
        self.sensors = sensor_provider
        self.media_provider = media_provider
        self.media_service = media_service
        self.state = state
        self.config = config
        self.stop = stop
        self.engine: Engine | None = None
        self._scroll_thread = False

    def scroll(self, direction: int, x: float, y: float) -> None:
        """Synthesize a short drag so browser/detail pages scroll from a swipe."""
        cy = self.config.height / 2.0
        cx = self.config.width / 2.0
        x = float(x) if 0 < x < self.config.width else cx
        y = float(y) if 0 < y < self.config.height else cy
        dy = 220.0 * (1 if direction > 0 else -1)
        y = max(80.0, min(self.config.height - 80.0, y))
        start_y = max(40.0, min(self.config.height - 100.0, y + dy / 2.0))
        end_y = max(40.0, min(self.config.height - 100.0, y - dy / 2.0))
        now = time.monotonic()
        self.input._offer(TouchSample("down", x, start_y, now))
        self.input._offer(TouchSample("down", x, end_y, now))
        self.input._offer(TouchSample("up", x, end_y, now + 0.02))

    def handle_message(self, msg: dict) -> None:
        typ = str(msg.get("type") or "")
        x = float(msg.get("x", 0.0) or 0.0)
        y = float(msg.get("y", 0.0) or 0.0)
        if typ in ("tap", "long_press", "swipe_left", "swipe_right"):
            self.display.push_control(typ, x, y)
        elif typ in ("touch_down", "touch_move", "touch_up"):
            self.input.feed_touch(typ, x, y)
        elif typ == "scroll_down":
            self.scroll(1, x, y)
        elif typ == "scroll_up":
            self.scroll(-1, x, y)
        elif typ in ("media_play_pause", "media_next", "media_previous", "media_play", "media_pause",
                     "media_volume_up", "media_volume_down", "media_volume_mute"):
            action = typ[len("media_"):] if typ.startswith("media_") else typ
            if action == "volume_mute":
                action = "mute"
            if self.media_service is not None:
                self.media_service.control(action)
        elif typ == "media":
            self.media_provider.update(msg)
        elif typ == "sensors":
            vals = msg.get("values") if isinstance(msg.get("values"), dict) else msg
            self.sensors.update(vals)
        elif typ == "sleep":
            self.display.set_paused(True)
        elif typ == "wake":
            self.display.set_paused(False)
            self.display.request_frame()
        elif typ == "request_frame":
            self.display.request_frame()
        elif typ == "fps":
            self.state.show_fps = bool(msg.get("visible", True))
        elif typ == "reload":
            # Main loop picks up config changes within ~0.35s; force an update check.
            if self.engine is not None:
                self.engine._last_config_check = 0.0
        elif typ == "quit":
            self.stop.set()
            if self.engine is not None:
                self.engine.request_stop()
        else:
            log.debug("bridge: ignoring unknown message type %r", typ)


def _reader_loop(stdin, bridge: _BridgeState, stop: threading.Event) -> None:
    try:
        for raw in iter(stdin.readline, b""):
            if not raw:
                break
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                log.warning("bridge: invalid JSON from widget: %s", line[:180])
                continue
            if not isinstance(msg, dict):
                continue
            try:
                bridge.handle_message(msg)
            except Exception:
                log.exception("bridge: handling %r failed", msg.get("type"))
    except Exception:
        pass
    finally:
        stop.set()
        if bridge.engine is not None:
            bridge.engine.request_stop()


def build_bridge_engine(args):
    cfg_path = ensure_default_config(Path(args.config).expanduser() if args.config else None)
    config = load_config(cfg_path)
    state = DashboardState(config)
    display = BridgeDisplayBackend(config.width, config.height, config.active_inset,
                                   stream=sys.stdout.buffer, max_fps=config.fps)
    input_source = BridgeInputSource()
    sensor_provider = WindowsSensorProvider(native_fallback=not args.no_native_sensors)
    sensors = build_sensor_service(config, sensor_provider)
    media_provider = WindowsMediaProvider(
        on_control=lambda action: emit_control({"type": "media_control", "action": action}),
        native=(False if args.no_native_media else None),
    )
    media = build_media_service(config, media_provider)
    content = build_content_service(config, enabled=not args.no_content)
    browser_loader = build_browser_loader(enabled=not args.no_browser)
    engine = Engine(
        config, state, display, input_source,
        sensor_service=sensors,
        media_service=media,
        content_service=content,
        browser_loader=browser_loader,
        realtime_priority=0,
        mirror_factory=None,
        metrics_path=(Path(args.metrics) if getattr(args, "metrics", None) else None),
    )
    # The widget should open on the Start tiles page rather than the
    # Linux-only Desktop mirror placeholder if it is leftmost in the layout.
    try:
        engine.page_idx = engine._start_page_index()
    except Exception:
        pass
    return engine, config, state, display, input_source, sensor_provider, media_provider, media


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wigimod-bridge", description="WigiMod Windows widget bridge")
    p.add_argument("--config", "-c", default=None)
    p.add_argument("--layout", default=None, help=argparse.SUPPRESS)
    p.add_argument("--width", type=int, default=None, help="widget viewport width (informational; matches active crop)")
    p.add_argument("--height", type=int, default=None, help="widget viewport height (informational; matches active crop)")
    p.add_argument("--mode", default="windows")
    p.add_argument("--log-file", default=None)
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--duration", type=float, default=None)
    p.add_argument("--metrics", default=None)
    p.add_argument("--no-content", action="store_true")
    p.add_argument("--no-browser", action="store_true")
    p.add_argument("--no-native-media", action="store_true")
    p.add_argument("--no-native-sensors", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.config is None and args.layout:
        args.config = args.layout
    _setup_logging(args.log_file, args.verbose)
    try:
        (engine, config, state, display, input_source,
         sensor_provider, media_provider, media_service) = build_bridge_engine(args)
    except Exception as exc:
        log.error("bridge failed to start: %s", exc)
        emit_control({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        return 2
    if args.width and args.height:
        expected_w = config.width - 2 * config.active_inset
        expected_h = config.height - 2 * config.active_inset
        if int(args.width) != expected_w or int(args.height) != expected_h:
            log.warning("bridge viewport %sx%s differs from active crop %dx%d; using config crop",
                        args.width, args.height, expected_w, expected_h)
    stop = threading.Event()
    bridge = _BridgeState(display, input_source, sensor_provider, media_provider,
                          media_service, state, config, stop)
    bridge.engine = engine

    def on_signal(signum, _frame):
        log.info("bridge signal %s received; stopping", signum)
        stop.set()
        engine.request_stop()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, on_signal)
            except Exception:
                pass

    reader = threading.Thread(target=_reader_loop, args=(sys.stdin.buffer, bridge, stop),
                              name="wigimod-bridge-stdin", daemon=True)
    reader.start()
    if not getattr(sys.stdin, "isatty", lambda: False)():
        # Interactive console use should not stop immediately; redirected stdin
        # (the widget bridge) drives lifetime from commands/EOF.
        pass
    emit_control({"type": "ready", "width": config.width - 2 * config.active_inset,
                  "height": config.height - 2 * config.active_inset, "config": str(config.source_path)})
    log.info("bridge ready: config=%s mode=%s", config.source_path, args.mode)
    summary = engine.run(duration=args.duration)
    stop.set()
    if args.metrics:
        mp = Path(args.metrics)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(json.dumps(summary, indent=2) + "\n")
    log.info("bridge stopped: frames=%s fps=%s", summary.get("frames"), summary.get("render_fps_mean"))
    return 0


if __name__ == "__main__":
    _rc = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    # The stdin reader thread is parked in a blocking read; os._exit after all
    # engine/services have joined avoids CPython finalization deadlocks on the
    # stdin BufferedReader lock (especially visible on 3.12+).
    os._exit(int(_rc or 0))
