"""Command line entry point for WigiMod."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import logging
from pathlib import Path
import signal
import sys
import threading
import time

from .core.engine import Engine, NullInput
from .core.geometry import load_config
from .core.paths import cache_dir, ensure_default_config, is_windows
from .core.state import DashboardState
from .platforms.content import ContentService
from .platforms.media import MediaService
from .platforms.recording import FrameRecorder
from .platforms.sensors import SensorService
from .platforms.virtual import VirtualDisplay

log = logging.getLogger("wigimod")


def _default_config_path() -> Path:
    return ensure_default_config()


def _setup_logging(log_file: str | None, verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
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
    root.setLevel(level)
    logging.getLogger("wigimod.wigidash").setLevel(logging.INFO)


def _build_engine(args, config, *, headless: bool, enable_mirror: bool = True):
    if args.no_fps:
        config = replace(config, show_fps=False)
    state = DashboardState(config)

    # Sensor & media services (dedicated threads; never touched by the UI thread).
    if is_windows():
        from .backends.windows.content_provider import WindowsContentProvider
        from .backends.windows.media import WindowsMediaProvider
        from .backends.windows.sensors import WindowsSensorProvider
        from .backends.windows.webpage_loader import WebKitPageLoader

        sensor_provider = WindowsSensorProvider()
        media_provider = WindowsMediaProvider()
        sensors = SensorService(sensor_provider, config.sensor_hz)
        media = MediaService(media_provider, config.media_hz)
        content = None
        try:
            content = ContentService(WindowsContentProvider(cache_dir() / "content.json"), config.content)
        except Exception as exc:
            log.warning("content provider unavailable: %s", exc)
        browser_loader = None
        try:
            browser_loader = WebKitPageLoader(cache_dir=cache_dir() / "pages")
        except Exception as exc:
            log.warning("webpage renderer unavailable: %s", exc)
    else:
        try:
            from .backends.linux.hwmon_sensors import LinuxSensorProvider
            sensor_provider = LinuxSensorProvider(config.network_interfaces)
        except Exception as exc:  # keep running even on an unusual host
            log.warning("Linux sensor provider unavailable: %s", exc)
            sensor_provider = None
        sensors = SensorService(sensor_provider, config.sensor_hz) if sensor_provider is not None else None

        try:
            from .backends.linux.mpris_subprocess import MprisSubprocessProvider
            # MPRIS/D-Bus polling lives in its own process so GUI/GLib calls can
            # never hold the render loop's GIL past a frame deadline.
            media = MediaService(MprisSubprocessProvider(0.5), config.media_hz)
        except Exception as exc:
            log.warning("MPRIS media provider unavailable: %s", exc)
            media = None

        content = None
        try:
            from .backends.linux.content_provider import LinuxContentProvider
            content = ContentService(LinuxContentProvider(), config.content)
        except Exception as exc:
            log.warning("content provider unavailable: %s", exc)

        browser_loader = None
        try:
            from .backends.linux.webpage_loader import WebKitPageLoader
            browser_loader = WebKitPageLoader()
        except Exception as exc:
            log.warning("webpage renderer unavailable: %s", exc)

    if headless:
        display = VirtualDisplay()
        input_source = NullInput()
    else:
        if is_windows():
            from .backends.windows.usb import WigiDashDisplayBackend, WigiDashTouchInput
        else:
            from .backends.linux.wigidash_display import WigiDashDisplayBackend
            from .backends.linux.wigidash_touch import WigiDashTouchInput
        brightness = args.brightness if getattr(args, "brightness", None) is not None else config.brightness
        display = WigiDashDisplayBackend(brightness=brightness, push_hz=config.device_push_hz)
        ip = config.input
        input_source = WigiDashTouchInput(
            display.link,
            poll_ms=float(ip.get("poll_ms", 8)),
            offset_x=float(ip.get("offset_x", config.active_inset)),
            offset_y=float(ip.get("offset_y", config.active_inset)),
            invert_x=bool(ip.get("invert_x", False)),
            invert_y=bool(ip.get("invert_y", False)),
        )

    script = None
    if getattr(args, "demo", False):
        from .platforms.input import InputEvent
        # A scripted tour used for the proof video.  It feeds the exact same
        # event path as real touches, exercising taps, details, back swipes and
        # hardware page wipes while the real touch backend keeps polling.
        base = float(getattr(args, "record_start", 2.0) or 2.0) if getattr(args, "record", None) else 2.0
        back = lambda: InputEvent("swipe_right", 390, 300, 470, 300)
        script = [
            (base + 1.5, InputEvent("tap", 206, 151, 206, 151)),   # CPU detail
            (base + 3.6, back()),
            (base + 4.8, InputEvent("tap", 614, 151, 614, 151)),   # GPU detail
            (base + 6.8, back()),
            (base + 8.0, InputEvent("tap", 206, 449, 206, 449)),   # RAM detail
            (base + 9.9, back()),
            (base + 11.1, InputEvent("tap", 614, 449, 614, 449)),  # Network detail
            (base + 13.0, back()),
            (base + 14.2, InputEvent("tap", 920, 449, 920, 449)),  # Media detail
            (base + 16.2, back()),
            (base + 17.4, InputEvent("tap", 880, 180, 880, 180)),  # Clock detail
            (base + 19.6, back()),
        ]
    recorder = None
    if getattr(args, "record", None):
        seconds = float(getattr(args, "record_seconds", 10.0) or 10.0)
        recorder = FrameRecorder(args.record, width=config.width, height=config.height, fps=config.fps,
                                 crf=int(getattr(args, "record_crf", 17) or 17), preset=getattr(args, "record_preset", "veryfast") or "veryfast")
    mirror_factory = None
    if enable_mirror and not is_windows():
        try:
            from .backends.linux.mirror_source import MirrorSource
            mirror_factory = MirrorSource
        except Exception as exc:  # mirror page then shows its placeholder
            log.warning("Linux mirror source unavailable: %s", exc)
    engine = Engine(
        config, state, display, input_source, sensors, media, content, browser_loader,
        recorder=recorder,
        record_start_delay=float(getattr(args, "record_start", 1.5) or 0.0),
        record_seconds=float(getattr(args, "record_seconds", 0.0) or 0.0),
        exit_after_record=bool(getattr(args, "exit_after_record", False)),
        script=script,
        realtime_priority=50 if getattr(args, "rt", False) else 0,
        mirror_factory=mirror_factory,
        metrics_path=(Path(args.metrics) if getattr(args, "metrics", None) else None),
    )
    return engine


def cmd_run(args) -> int:
    config_path = Path(args.config).expanduser() if args.config else _default_config_path()
    _setup_logging(args.log_file, args.verbose)
    config = load_config(config_path)
    headless = bool(args.no_device)
    engine = _build_engine(args, config, headless=headless)

    stop_event = threading.Event()

    def handler(signum, frame):
        log.info("signal %s received; stopping", signum)
        stop_event.set()
        engine.request_stop()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)

    log.info("WigiMod starting: config=%s device=%s mode=%s", config_path, "off" if headless else "wigidash-usb", "headless" if headless else "live")
    summary = engine.run(duration=args.duration, stop_event=stop_event)
    metrics_path = Path(args.metrics) if args.metrics else None
    if metrics_path is not None:
        metrics_path.parent.mkdir(parents=True, exist_ok=True)
        metrics_path.write_text(json.dumps(summary, indent=2) + "\n")
        log.info("metrics written to %s", metrics_path)
    disp = summary["display"]
    log.info("summary: render=%.2f fps (1s min=%s max=%s), p95=%s ms, dropped=%d; tx=%s fps/%s MB/s; connected=%s; recording=%s",
             summary["render_fps_mean"], summary["render_fps_1s_min"], summary["render_fps_1s_max"],
             summary["frame_ms_p95"], summary["dropped_ticks"], disp.get("tx_fps_mean"), disp.get("tx_mbps_mean"),
             disp.get("connected"), summary.get("recording"))
    if not headless and not disp.get("connected"):
        log.error("WigiDash display was never connected: %s", disp.get("last_error"))
        return 3
    return 0


def cmd_preview(args) -> int:
    config_path = Path(args.config).expanduser() if args.config else _default_config_path()
    _setup_logging(args.log_file, args.verbose)
    config = load_config(config_path)
    engine = _build_engine(args, config, headless=True, enable_mirror=False)
    # Previews never open the portal/mirror session; default to the Start page
    # (Desktop is the leftmost live page) unless --page is given.
    wanted = str(getattr(args, "page", None) or "start")
    idx = None
    if wanted.isdigit():
        idx = int(wanted)
    else:
        for i, p in enumerate(config.pages):
            if p.id == wanted:
                idx = i
                break
    if idx is not None and 0 <= idx < len(config.pages):
        engine.page_idx = idx
    log.info("Rendering headless preview for %.2fs ...", args.seconds)
    summary = engine.run(duration=float(args.seconds))
    engine.save_png(args.out)
    log.info("preview saved to %s (render=%.2f fps, p95=%s ms)", args.out, summary["render_fps_mean"], summary["frame_ms_p95"])
    if args.metrics:
        Path(args.metrics).write_text(json.dumps(summary, indent=2) + "\n")
    return 0


def _doctor_windows(args, cfg, cfg_path: Path) -> int:
    import shutil
    ok = True
    print("WigiMod doctor (Windows)")
    print("========================")
    print(f"[ OK ] config: {cfg_path}  pages={len(cfg.pages)} tiles={sum(len(p.tiles) for p in cfg.pages)} grid={cfg.grid.cols}x{cfg.grid.rows}")
    try:
        import cairo
        print(f"[ OK ] pycairo {cairo.version} / cairo {cairo.cairo_version_string()}")
    except Exception as exc:
        print(f"[FAIL] pycairo: {exc}")
        ok = False
    try:
        import numpy
        print(f"[ OK ] numpy {numpy.__version__}")
    except Exception as exc:
        print(f"[FAIL] numpy: {exc}")
        ok = False
    from .ui.text import load_fonts
    load_fonts()
    print("[ OK ] fonts: bundled Selawik requested for this process")
    try:
        from .backends.windows.webpage_loader import find_webkit_browser
        br = find_webkit_browser()
        print(f"[{' OK ' if br else 'WARN'}] browser: {br or 'Playwright WebKit not found (on-device IE errors until installed)'}")
    except Exception as exc:
        print(f"[WARN] browser: {exc}")
    try:
        from .backends.windows.sensors import WindowsSensorProvider
        prov = WindowsSensorProvider()
        prov.read(0.5)
        time.sleep(0.25)
        r = prov.read(0.5)
        print(f"[ OK ] sensors: {prov.describe()} cpu={r.cpu_name!r} load={r.cpu_load_pct} ram={r.ram_percent}")
    except Exception as exc:
        print(f"[WARN] sensors: {exc}")
    try:
        from .backends.windows.media import WindowsMediaProvider
        mp = WindowsMediaProvider()
        m = mp.read(time.monotonic())
        print(f"[{' OK ' if m.available else 'WARN'}] media ({mp.describe()}): {m.title or 'no active track'}")
    except Exception as exc:
        print(f"[WARN] media: {exc}")
    print("[INFO] primary path: install the widget DLL and run WigiDash Manager;")
    print("       bridge command: python -m wigimod.bridge --config <dashboard.json>")
    return 0 if ok else 1


def cmd_doctor(args) -> int:
    ok = True
    print("WigiMod doctor")
    print("==============")
    cfg_path = Path(args.config).expanduser() if args.config else _default_config_path()
    try:
        cfg = load_config(cfg_path)
        print(f"[ OK ] config: {cfg_path}  pages={len(cfg.pages)} tiles={sum(len(p.tiles) for p in cfg.pages)} grid={cfg.grid.cols}x{cfg.grid.rows} units={cfg.grid.unit_w}x{cfg.grid.unit_h} gutter={cfg.grid.gutter}")
    except Exception as exc:
        print(f"[FAIL] config: {exc}")
        return 1
    if is_windows():
        return _doctor_windows(args, cfg, cfg_path)
    # udev rule / device node
    rule = Path("/etc/udev/rules.d/70-wigidash.rules")
    print(f"[{' OK ' if rule.exists() else 'WARN'}] udev rule: {rule}")
    import glob, os
    nodes = glob.glob("/dev/bus/usb/*/*")
    dev_node = None
    try:
        import usb.core
        dev = usb.core.find(idVendor=0x28DA, idProduct=0xEF01)
        if dev is None:
            print("[FAIL] WigiDash USB device 28da:ef01 not found")
            ok = False
        else:
            dev_node = f"/dev/bus/usb/{dev.bus:03d}/{dev.address:03d}"
            print(f"[ OK ] WigiDash found: bus {dev.bus} address {dev.address} ({dev_node})")
            try:
                dev.set_configuration()
                fw = dev.ctrl_transfer(0xA1, 0x04, 0, 0, 64, timeout=1000).tobytes().split(b"\x00")[0].decode("ascii", "replace")
                mode = dev.ctrl_transfer(0xA1, 0x00, 0, 0, 3, timeout=1000).tobytes()
                print(f"[{' OK ' if mode[:2] == b'WD' else 'WARN'}] firmware: {fw}  mode={mode!r}")
            except Exception as exc:
                print(f"[FAIL] cannot open/query WigiDash: {exc}")
                ok = False
    except Exception as exc:
        print(f"[FAIL] libusb/pyusb: {exc}")
        ok = False
    # system libs
    try:
        import cairo
        print(f"[ OK ] pycairo {cairo.version} / cairo {cairo.cairo_version_string()}")
    except Exception as exc:
        print(f"[FAIL] pycairo: {exc}")
        ok = False
    try:
        import numpy
        print(f"[ OK ] numpy {numpy.__version__}")
    except Exception as exc:
        print(f"[FAIL] numpy: {exc}")
        ok = False
    from .ui.text import load_fonts, text_metrics, FAMILY_REGULAR
    load_fonts()
    print(f"[ OK ] fonts: bundled Selawik loaded from assets/fonts")
    import shutil
    ff = shutil.which("ffmpeg")
    print(f"[{' OK ' if ff else 'WARN'}] ffmpeg: {ff or 'not found (only needed for proof recording)'}")
    try:
        from .backends.linux.webpage_loader import find_webkit_browser
        br = find_webkit_browser()
        print(f"[{' OK ' if br else 'WARN'}] browser: {br or 'Playwright WebKit not found (on-device IE errors until installed)'}")
    except Exception as exc:
        print(f"[WARN] browser: {exc}")
    # sensors
    try:
        from .backends.linux.hwmon_sensors import LinuxSensorProvider
        prov = LinuxSensorProvider(cfg.network_interfaces)
        prov.read(0.5)
        time.sleep(0.25)
        r = prov.read(0.5)
        print(f"[ OK ] sensors: {prov.describe()}")
        print(f"       cpu={r.cpu_name!r} temp={r.cpu_temp_c} load={r.cpu_load_pct} clock={r.cpu_clock_mhz}MHz")
        print(f"       gpu={r.gpu_name!r} temp={r.gpu_temp_c} load={r.gpu_load_pct} clock={r.gpu_clock_mhz}MHz vram={r.gpu_mem_used_mb}/{r.gpu_mem_total_mb}MB")
        print(f"       ram={r.ram_used_gb:.1f}/{r.ram_total_gb:.1f}GB ({r.ram_percent:.1f}%)  net={r.net_interface} {r.net_rx_bps} B/s down / {r.net_tx_bps} B/s up")
        if r.errors:
            print(f"[WARN] sensor notes: {r.errors}")
    except Exception as exc:
        print(f"[FAIL] sensors: {exc}")
        ok = False
    # media
    try:
        from .backends.linux.mpris_media import MprisMediaProvider
        prov = MprisMediaProvider()
        m = prov.read(0)
        if m.available:
            print(f"[ OK ] media: {m.player} — {m.title!r} by {m.artist!r} ({m.playback_status})")
        else:
            print("[WARN] media: no active MPRIS track (tile shows its idle state)")
    except Exception as exc:
        print(f"[WARN] media: {exc}")
    return 0 if ok else 1


def cmd_themes(args) -> int:
    from .core.themes import ThemeError, ThemeManager
    mgr = ThemeManager()
    action = getattr(args, "theme_action", None) or "list"
    targs = list(getattr(args, "theme_args", None) or [])
    cfg = Path(args.config).expanduser() if getattr(args, "config", None) else _default_config_path()
    try:
        if action == "list":
            for t in mgr.list_themes():
                print(f"{t.id}\t{t.name}\t{t.version}\t{'built-in' if t.builtin else 'community'}")
            return 0
        if action == "apply":
            if not targs:
                print("themes apply requires a theme id", file=sys.stderr)
                return 2
            mgr.apply_theme(targs[0], cfg)
            print(f"applied {targs[0]} to {cfg}")
            return 0
        if action == "validate":
            if not targs:
                print("themes validate requires a folder or .zip path", file=sys.stderr)
                return 2
            from .core.themes import validate_theme
            t = validate_theme(targs[0])
            print(f"valid: {t.name} by {t.author} v{t.version}")
            return 0
        if action == "import":
            if not targs:
                print("themes import requires a folder or .zip path", file=sys.stderr)
                return 2
            t = mgr.import_theme(targs[0])
            print(f"imported {t.name} as {t.id} (apply with: themes apply {t.id})")
            return 0
        if action == "export":
            if not targs:
                print("themes export requires a theme id", file=sys.stderr)
                return 2
            out = mgr.export_theme(targs[0], getattr(args, "output", None) or f"{targs[0]}.zip")
            print(str(out))
            return 0
        if action == "duplicate":
            if not targs:
                print("themes duplicate requires a theme id", file=sys.stderr)
                return 2
            t = mgr.duplicate_theme(targs[0], getattr(args, "name", None))
            print(f"duplicated as {t.id}")
            return 0
        if action == "delete":
            if not targs:
                print("themes delete requires a theme id", file=sys.stderr)
                return 2
            mgr.delete_theme(targs[0])
            print(f"deleted {targs[0]}")
            return 0
        print(f"unknown themes action: {action}", file=sys.stderr)
        return 2
    except ThemeError as exc:
        print(f"theme error: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="wigimod", description="WigiMod — a Metro live-tile dashboard for the G.SKILL WigiDash")
    sub = p.add_subparsers(dest="command")

    def add_common(sp):
        sp.add_argument("--config", "-c", help="layout/module JSON (default: config/dashboard.json)")
        sp.add_argument("--log-file", default=None, help="write logs to this file too")
        sp.add_argument("--verbose", action="store_true")

    run = sub.add_parser("run", help="run the dashboard on the WigiDash (default command)")
    add_common(run)
    run.add_argument("--no-device", action="store_true", help="render without opening the USB panel")
    run.add_argument("--no-fps", action="store_true", help="start with the FPS chip hidden")
    run.add_argument("--brightness", type=int, default=None, help="override panel brightness 0-100")
    run.add_argument("--duration", type=float, default=None, help="stop after N seconds (default: run until stopped)")
    run.add_argument("--record", metavar="MP4", help="record the rendered frames to an H.264 MP4 at 60 fps")
    run.add_argument("--record-seconds", type=float, default=10.0, help="recording length (default 10)")
    run.add_argument("--record-start", type=float, default=1.5, help="warm-up seconds before recording starts")
    run.add_argument("--record-crf", type=int, default=17)
    run.add_argument("--record-preset", default="veryfast")
    run.add_argument("--exit-after-record", action="store_true", help="stop once the recording is complete")
    run.add_argument("--demo", action="store_true", help="play the scripted tour (CPU/GPU/RAM/network/media/clock details + back swipes) through the normal tap event path")
    run.add_argument("--rt", action="store_true", help="schedule the render thread SCHED_FIFO priority 50 (needs CAP_SYS_NICE; see scripts/setup_rt.sh)")
    run.add_argument("--metrics", metavar="JSON", default=None, help="write run metrics/summary JSON")
    run.set_defaults(func=cmd_run)

    prev = sub.add_parser("preview", help="render a PNG preview without touching the device")
    add_common(prev)
    prev.add_argument("--out", "-o", default="artifacts/preview.png")
    prev.add_argument("--seconds", type=float, default=2.5)
    prev.add_argument("--page", default="start", help="page id or index to render (default: start; world = weather/RSS)")
    prev.add_argument("--no-fps", action="store_true")
    prev.add_argument("--metrics", default=None)
    prev.add_argument("--no-device", action="store_true", help=argparse.SUPPRESS)
    prev.set_defaults(func=cmd_preview)

    doc = sub.add_parser("doctor", help="check device, permissions, sensors, media and dependencies")
    doc.add_argument("--config", "-c", default=None)
    doc.set_defaults(func=cmd_doctor)

    th = sub.add_parser("themes", help="list/validate/import/apply/export/duplicate/delete data-only themes")
    th.add_argument("theme_action", nargs="?", default="list",
                    choices=["list", "apply", "validate", "import", "export", "duplicate", "delete"])
    th.add_argument("theme_args", nargs="*")
    th.add_argument("--config", "-c", default=None)
    th.add_argument("--output", "-o", default=None)
    th.add_argument("--name", default=None)
    th.set_defaults(func=cmd_themes)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("run", "preview", "doctor", "themes", "-h", "--help"):
        argv = ["run", *argv]
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
