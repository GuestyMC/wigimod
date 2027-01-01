"""Interactive desktop mirror worker (portal Video+RemoteDesktop via PipeWire).

Talks to xdg-desktop-portal:
  * RemoteDesktop.CreateSession / SelectDevices (TOUCHSCREEN + POINTER fallback)
  * ScreenCast.SelectSources (VIRTUAL extra monitor; cursor metadata for the native helper, embedded fallback for GStreamer) on the same session
  * RemoteDesktop.Start (one system permission prompt; restore token saved)
  * ScreenCast.OpenPipeWireRemote -> gst-launch-1.0 pipewiresrc -> raw BGRx frames on stdout

Stdin accepts newline-delimited JSON commands from MirrorSource:
  {"cmd":"touch_down","x":0.0..1.0,"y":0.0..1.0}
  {"cmd":"touch_move","x":0.0..1.0,"y":0.0..1.0}
  {"cmd":"touch_up"}
  {"cmd":"pointer_move","x":0.0..1.0,"y":0.0..1.0}   (warp host pointer on demand)
  {"cmd":"quit"}

Runs in its own plain-Python process (not the CAP_SYS_NICE python-rt binary) so
the portal can open /proc/<pid>/root and show the consent dialog.
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import shutil
import threading
import select
import signal
import subprocess
import sys
import time

TOKEN_PATH = Path.home() / ".config" / "wigimod" / "screencast.json"
PORTAL_DEST = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
IFACE_REMOTE = "org.freedesktop.portal.RemoteDesktop"
IFACE_SCREEN = "org.freedesktop.portal.ScreenCast"
BTN_LEFT = 272  # Linux evdev BTN_LEFT (0x110)
PROFILE = "virtual-touch-v1"


def find_capture_helper() -> Path | None:
    """Locate the native PipeWire capture helper (cursor metadata aware)."""
    env = os.environ.get("WIGIMOD_MIRROR_CAPTURE", "").strip()
    candidates: list[Path] = []
    if env:
        candidates.append(Path(env).expanduser())
    here = Path(__file__).resolve()
    candidates.append(here.parents[3] / "build" / "wigimod-mirror-capture")
    candidates.append(Path("/usr/libexec/wigimod/wigimod-mirror-capture"))
    found = shutil.which("wigimod-mirror-capture")
    if found:
        candidates.append(Path(found))
    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        except OSError:
            pass
    return None


def log(msg: str) -> None:
    sys.stderr.write(f"[mirror] {msg}\n")
    sys.stderr.flush()


def _unwrap(value):
    if hasattr(value, "unpack"):
        try:
            value = value.unpack()
        except Exception:
            return value
    if isinstance(value, dict):
        return {str(k): _unwrap(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_unwrap(v) for v in value]
    return value


def _signature(iface: str, method: str) -> str:
    if iface == IFACE_REMOTE:
        return {
            "CreateSession": "(a{sv})",
            "SelectDevices": "(oa{sv})",
            "Start": "(osa{sv})",
        }.get(method, "()")
    return {
        "SelectSources": "(oa{sv})",
        "Start": "(osa{sv})",
        "OpenPipeWireRemote": "(oa{sv})",
    }.get(method, "()")


def _x11_open():
    """Open the Xwayland display via ctypes; return (lib, display, screen)."""
    name = os.environ.get("DISPLAY", "")
    if not name:
        return None, None, 0
    try:
        lib = ctypes.CDLL("libX11.so.6")
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XDefaultScreen.restype = ctypes.c_int
        lib.XDefaultScreen.argtypes = [ctypes.c_void_p]
        lib.XDisplayWidth.restype = ctypes.c_int
        lib.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XRootWindow.restype = ctypes.c_ulong
        lib.XRootWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XCreateSimpleWindow.restype = ctypes.c_ulong
        lib.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong, ctypes.c_ulong]
        lib.XMapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
        d = lib.XOpenDisplay(name.encode())
        if not d:
            return None, None, 0
        return lib, d, lib.XDefaultScreen(d)
    except Exception:
        return None, None, 0


def _x11_root_width() -> int:
    lib, d, scr = _x11_open()
    if not d:
        return 0
    try:
        return int(lib.XDisplayWidth(d, scr))
    finally:
        lib.XCloseDisplay(d)


def _x11_seed_damage(base_width: int, out_w: int, out_h: int, ready_event=None) -> None:
    """Map a 1x1 window on the new virtual monitor once it appears.

    Mutter only emits a full PipeWire frame when the new virtual monitor has
    damage; its initial enable-time redraw often races the pipewiresrc consumer
    and is lost.  A 1x1 black pixel window in the corner reliably triggers the
    first full repaint (then disappears).
    """
    if base_width <= 0:
        return
    lib, d, scr = _x11_open()
    if not d:
        return
    win = None
    try:
        root = lib.XRootWindow(d, scr)
        deadline = time.monotonic() + 1.8
        width = int(lib.XDisplayWidth(d, scr))
        while time.monotonic() < deadline and width == base_width:
            time.sleep(0.05)
            width = int(lib.XDisplayWidth(d, scr))
        time.sleep(0.15)
        width = int(lib.XDisplayWidth(d, scr))
        if width <= base_width:
            width = base_width + out_w
        x = max(base_width, width - out_w) + 32
        y = min(32, max(0, out_h - 2))
        win = lib.XCreateSimpleWindow(d, root, x, y, 1, 1, 0, 0, 0)
        lib.XMapWindow(d, win)
        lib.XSync(d, 0)
        log(f"seeded virtual-monitor repaint at {x},{y}")
        if ready_event is not None:
            ready_event.set()
        time.sleep(0.9)
    except Exception:
        pass
    finally:
        try:
            if win is not None:
                lib.XDestroyWindow(d, win)
                lib.XSync(d, 0)
        except Exception:
            pass
        try:
            lib.XCloseDisplay(d)
        except Exception:
            pass


def run(argv: list[str]) -> int:
    # Drop any inherited SCHED_FIFO/privileges immediately.
    try:
        os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    except Exception:
        pass

    import gi
    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib

    out_w = int(argv[0]) if argv else 1016
    out_h = int(argv[1]) if len(argv) > 1 else 568
    fps = max(1, min(30, int(argv[2]))) if len(argv) > 2 else 24
    capture_helper = find_capture_helper()
    capture_mode = "native" if capture_helper is not None else "gstreamer"
    log(f"capture backend: {capture_mode}"
        + (f" ({capture_helper})" if capture_helper is not None else ""))

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    sender = bus.get_unique_name().lstrip(":").replace(".", "_")
    counter = 0

    def request(iface: str, method: str, params, timeout_s: float = 180.0):
        nonlocal counter
        counter += 1
        token = f"wigimod_{os.getpid()}_{counter}"
        req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        loop = GLib.MainLoop()
        box: dict = {}

        def on_response(conn, sender_name, object_path, interface_name, signal_name, parameters):
            if object_path != req_path:
                return
            code, results = parameters.unpack()
            box["code"], box["results"] = code, _unwrap(results)
            loop.quit()

        sub = bus.signal_subscribe(PORTAL_DEST, "org.freedesktop.portal.Request", "Response", req_path, None,
                                   Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
        deadline = time.monotonic() + timeout_s

        def on_timeout():
            if "code" not in box:
                box["timeout"] = True
                loop.quit()
            return False

        GLib.timeout_add_seconds(int(min(timeout_s, 300)), on_timeout)
        args = list(params)
        opts = dict(args[-1])
        opts["handle_token"] = GLib.Variant("s", token)
        args[-1] = opts
        try:
            ret = bus.call_sync(PORTAL_DEST, PORTAL_PATH, iface, method,
                                GLib.Variant(_signature(iface, method), tuple(args)), None,
                                Gio.DBusCallFlags.NONE, 30000, None)
            actual = ret.unpack()[0] if ret is not None else req_path
            if actual and actual != req_path and "code" not in box:
                bus.signal_unsubscribe(sub)
                req_path = actual
                sub = bus.signal_subscribe(PORTAL_DEST, "org.freedesktop.portal.Request", "Response", req_path, None,
                                           Gio.DBusSignalFlags.NO_MATCH_RULE, on_response)
        except Exception as exc:
            log(f"{method} call failed: {exc}")
            bus.signal_unsubscribe(sub)
            return None, {}
        if "code" not in box:
            ctx = GLib.MainContext.default()
            while "code" not in box and time.monotonic() < deadline:
                while ctx.pending():
                    ctx.iteration(False)
                time.sleep(0.01)
        bus.signal_unsubscribe(sub)
        if box.get("timeout"):
            log(f"{method} timed out waiting for portal response")
            return None, {}
        log(f"{method} response code={box.get('code')}")
        return box.get("code"), box.get("results", {})

    def close_session(sess: str) -> None:
        try:
            bus.call_sync(PORTAL_DEST, sess, "org.freedesktop.portal.Session", "Close",
                          None, GLib.VariantType.new("()"), Gio.DBusCallFlags.NONE, 500, None)
        except Exception:
            pass

    restore = None
    try:
        saved = json.loads(TOKEN_PATH.read_text())
        if saved.get("profile") == PROFILE:
            restore = saved.get("restore_token")
    except Exception:
        restore = None

    def open_session(attempt: int, use_restore: bool):
        session_token = f"wigimod_{os.getpid()}_{attempt}"
        code, res = request(IFACE_REMOTE, "CreateSession",
                            [{"session_handle_token": GLib.Variant("s", session_token)}])
        if code != 0:
            return 3, None, None
        sess = str(res.get("session_handle") or
                   f"/org/freedesktop/portal/desktop/session/{sender}/{session_token}")
        dev_opts = {
            "types": GLib.Variant("u", 4 | 2),   # TOUCHSCREEN + POINTER fallback
            "persist_mode": GLib.Variant("u", 2),
        }
        if use_restore and restore:
            dev_opts["restore_token"] = GLib.Variant("s", restore)
        code, res = request(IFACE_REMOTE, "SelectDevices", [sess, dev_opts])
        if code != 0:
            log("SelectDevices failed or was dismissed")
            close_session(sess)
            return 4, None, None
        # Portal cursor modes are a bitmask: 1 hidden, 2 embedded, 4 metadata.
        # The native helper consumes SPA_META_Cursor from metadata buffers and
        # draws the host cursor locally (Mutter 50's embedded cursor stops
        # sending frames on pointer motion).  The gst-launch fallback still
        # asks for embedded cursor.  Allow an env override for diagnostics.
        default_mode = 4 if capture_helper is not None else 2
        cursor_mode = int(os.environ.get("WIGIMOD_MIRROR_CURSOR_MODE", str(default_mode)) or str(default_mode))
        src_opts = {
            "types": GLib.Variant("u", 4),          # VIRTUAL extra monitor
            "multiple": GLib.Variant("b", False),
            "cursor_mode": GLib.Variant("u", cursor_mode),
        }
        code, res = request(IFACE_SCREEN, "SelectSources", [sess, src_opts])
        if code != 0:
            log("SelectSources failed or was dismissed")
            close_session(sess)
            return 4, None, None
        code, res = request(IFACE_REMOTE, "Start", [sess, "", {}], timeout_s=240.0)
        if code != 0:
            log("Start failed or was dismissed")
            close_session(sess)
            return 5, None, None
        if not res.get("streams"):
            log("Start returned no streams")
            close_session(sess)
            return 6, None, None
        return 0, sess, res

    attempts = [True, False] if restore else [False]
    session = None
    res = None
    err = 6
    for i, use_restore in enumerate(attempts):
        err, session, res = open_session(i + 1, use_restore)
        if session is not None and res is not None:
            break
        if use_restore:
            log("restore token failed for virtual/touch session; retrying with a fresh prompt")
    if session is None or res is None:
        log(f"could not start portal session (error {err})")
        return err

    token = res.get("restore_token")
    if token:
        try:
            TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_PATH.write_text(json.dumps({"restore_token": str(token), "profile": PROFILE}))
            os.chmod(TOKEN_PATH, 0o600)
        except Exception:
            pass
    devices = int(res.get("devices") or 0)
    streams = res.get("streams") or []
    log(f"devices={devices} streams={streams!r}")
    node_id = int(streams[0][0])
    props = streams[0][1] if len(streams[0]) > 1 and isinstance(streams[0][1], dict) else {}
    # Virtual streams intentionally have no size in the Start() response;
    # the GStreamer caps below pin the virtual monitor to out_w x out_h.
    stream_w, stream_h = out_w, out_h
    log(f"virtual monitor node {node_id} {stream_w}x{stream_h} @ {fps} fps devices={devices}")

    # 5. Open the PipeWire remote for the screen-cast part of the session.
    try:
        reply, fd_list = bus.call_with_unix_fd_list_sync(
            PORTAL_DEST, PORTAL_PATH, IFACE_SCREEN, "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (session, {})), GLib.VariantType.new("(h)"),
            Gio.DBusCallFlags.NONE, 10000, None, None,
        )
        idx = reply.unpack()[0]
        fd = fd_list.get(idx)
        os.set_inheritable(fd, True)
    except Exception as exc:
        log(f"OpenPipeWireRemote failed: {exc}")
        return 7

    # Pinning format/size (without a framerate cap, which Mutter's EnumFormat
    # does not accept via pipewiresrc) makes Mutter create the virtual monitor
    # at exactly out_w x out_h BGRx.  Mutter's screencast is damage-driven:
    # content damage and embedded-cursor-only frames arrive as they happen;
    # videorate/keepalive resends added 0.3-0.6 s latency and are deliberately
    # not used.
    keepalive_ms = int(os.environ.get("WIGIMOD_MIRROR_KEEPALIVE", "0") or 0)
    max_buffers = int(os.environ.get("WIGIMOD_MIRROR_MAXBUFFERS", "0") or 0)
    src_props = [f"fd={fd}", f"path={node_id}", "always-copy=true", "do-timestamp=true"]
    if keepalive_ms > 0:
        src_props.append(f"keepalive-time={keepalive_ms}")
    if max_buffers > 0:
        src_props.append(f"max-buffers={max_buffers}")
    gst = [
        "gst-launch-1.0", "-q",
        "pipewiresrc", *src_props,
        "!", f"video/x-raw,format=BGRx,width={out_w},height={out_h}",
        "!", "fdsink", "fd=1", "sync=false",
    ]
    base_x11_width = _x11_root_width()
    if capture_helper is not None:
        cmd = [str(capture_helper), str(fd), str(node_id), str(out_w), str(out_h), str(fps)]
        proc = subprocess.Popen(cmd, stdout=sys.stdout.buffer, stderr=subprocess.PIPE, pass_fds=(fd,))
        try:
            os.close(fd)
        except OSError:
            pass

        def _forward_capture_stderr(p: subprocess.Popen) -> None:
            err = p.stderr
            if err is None:
                return
            try:
                for raw in iter(err.readline, b""):
                    if not raw:
                        break
                    os.write(2, raw if raw.endswith(b"\n") else raw + b"\n")
            except Exception:
                pass

        threading.Thread(target=_forward_capture_stderr, args=(proc,),
                         name="wigimod-mirror-capture-log", daemon=True).start()
    else:
        proc = subprocess.Popen(gst, stdout=sys.stdout.buffer, stderr=None, pass_fds=(fd,))
        try:
            os.close(fd)
        except OSError:
            pass
    seed_ready = threading.Event()
    if base_x11_width > 0:
        threading.Thread(target=_x11_seed_damage, args=(base_x11_width, out_w, out_h, seed_ready),
                         name="wigimod-mirror-seed", daemon=True).start()
    else:
        seed_ready.set()

    stop = {"flag": False, "touch": False, "button": False}
    slot = 0

    def on_signal(_sig=None, _frame=None):
        stop["flag"] = True
        try:
            proc.terminate()
        except Exception:
            pass

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    debug = bool(os.environ.get("WIGIMOD_MIRROR_DEBUG"))

    def notify(method: str, signature: str, args) -> None:
        t0 = time.monotonic()
        try:
            bus.call_sync(PORTAL_DEST, PORTAL_PATH, IFACE_REMOTE, method,
                          GLib.Variant(signature, args), GLib.VariantType.new("()"),
                          Gio.DBusCallFlags.NONE, 300, None)
        except Exception as exc:
            log(f"{method} failed: {exc}")
        if debug:
            log(f"{method} took {(time.monotonic() - t0) * 1000:.1f} ms")

    def norm_to_stream(nx: float, ny: float) -> tuple[float, float]:
        nx = max(0.0, min(1.0, float(nx)))
        ny = max(0.0, min(1.0, float(ny)))
        return max(0.0, min(float(stream_w - 1), nx * stream_w)), max(0.0, min(float(stream_h - 1), ny * stream_h))

    def touch_down(nx: float, ny: float) -> None:
        sx, sy = norm_to_stream(nx, ny)
        stop["touch"] = True
        # Touchscreen events map reliably through the virtual stream (including
        # the GNOME top bar) and do not hijack the host's hardware pointer.
        # Fall back to absolute pointer + left button only if touch was denied.
        if devices & 4:
            notify("NotifyTouchDown", "(oa{sv}uudd)", (session, {}, node_id, slot, float(sx), float(sy)))
        elif devices & 2:
            notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)", (session, {}, node_id, float(sx), float(sy)))
            notify("NotifyPointerButton", "(oa{sv}iu)", (session, {}, BTN_LEFT, 1))
            stop["button"] = True

    def touch_move(nx: float, ny: float) -> None:
        if not stop["touch"]:
            return
        sx, sy = norm_to_stream(nx, ny)
        if devices & 4:
            notify("NotifyTouchMotion", "(oa{sv}uudd)", (session, {}, node_id, slot, float(sx), float(sy)))
        elif devices & 2:
            notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)", (session, {}, node_id, float(sx), float(sy)))

    def touch_up() -> None:
        if not stop["touch"]:
            return
        stop["touch"] = False
        if devices & 4:
            notify("NotifyTouchUp", "(oa{sv}u)", (session, {}, slot))
        elif devices & 2 and stop["button"]:
            notify("NotifyPointerButton", "(oa{sv}iu)", (session, {}, BTN_LEFT, 0))
            stop["button"] = False

    def handle_line(line: bytes) -> None:
        try:
            msg = json.loads(line.decode("utf-8", "ignore"))
        except Exception:
            return
        cmd = msg.get("cmd")
        if debug:
            log(f"cmd {cmd} at {time.monotonic():.3f}")
        if cmd == "touch_down":
            touch_down(msg.get("x", 0.0), msg.get("y", 0.0))
        elif cmd == "touch_move":
            touch_move(msg.get("x", 0.0), msg.get("y", 0.0))
        elif cmd == "touch_up":
            touch_up()
        elif cmd == "pointer_move" and (devices & 2):
            sx, sy = norm_to_stream(msg.get("x", 0.0), msg.get("y", 0.0))
            notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)", (session, {}, node_id, float(sx), float(sy)))
        elif cmd == "quit":
            stop["flag"] = True

    stdin_fd = sys.stdin.fileno()
    try:
        os.set_blocking(stdin_fd, False)
    except Exception:
        pass
    buf = b""
    try:
        while not stop["flag"] and proc.poll() is None:
            try:
                ready, _, _ = select.select([stdin_fd], [], [], 0.05)
            except (InterruptedError, OSError):
                ready = []
            if not ready:
                continue
            try:
                chunk = os.read(stdin_fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    handle_line(line)
        try:
            touch_up()
        except Exception:
            pass
    finally:
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        # Best-effort close of the portal session.
        close_session(session)
    return 0


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1:]))
