"""Parent-process side of the interactive desktop mirror.

Runs mirror_worker in a plain Python process and keeps the latest raw BGRx
frame.  Pointer commands are sent as newline JSON over the child's stdin.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading

from ...core.rtsched import promote_current_thread

log = logging.getLogger("wigimod.mirror")


def _worker_python() -> str:
    """Return a plain Python executable (never the CAP_SYS_NICE python-rt).

    The xdg-desktop-portal validates the caller through /proc/<pid>/root; a
    file-capability executable is non-dumpable, so its /proc entry is denied
    even for the same user.  The venv's normal `python` symlink is clean.
    """
    exe = Path(sys.executable)
    for name in ("python", "python3"):
        cand = exe.with_name(name)
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return sys.executable


class MirrorSource:
    def __init__(self, width: int = 1016, height: int = 568, fps: int = 10) -> None:
        self.width, self.height = int(width), int(height)
        self.fps = max(1, min(30, int(fps)))
        self.frame_bytes = self.width * self.height * 4
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._frame: bytes | None = None
        self._seq = 0
        self._alive = False
        self._last_error = ""
        self._cursor: tuple[bool, float, float] = (False, 0.0, 0.0)
        self._text_events = 0

    def start(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._stop_proc()
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        with self._lock:
            self._cursor = (False, 0.0, 0.0)
            self._text_events = 0
        try:
            self._proc = subprocess.Popen(
                [_worker_python(), "-m", "wigimod.backends.linux.mirror_worker",
                 str(self.width), str(self.height), str(self.fps)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env,
            )
        except Exception as exc:
            self._last_error = str(exc)
            self._proc = None
            self._alive = False
            return
        self._alive = True
        proc = self._proc
        threading.Thread(target=self._reader, args=(proc,), name="wigimod-mirror-reader", daemon=True).start()
        threading.Thread(target=self._stderr_reader, args=(proc,), name="wigimod-mirror-stderr", daemon=True).start()

    def _reader(self, proc: subprocess.Popen) -> None:
        promote_current_thread()
        try:
            out = proc.stdout
            assert out is not None
            while True:
                data = out.read(self.frame_bytes)
                if not data or len(data) < self.frame_bytes:
                    break
                with self._lock:
                    self._frame = data
                    self._seq += 1
        except Exception as exc:
            self._last_error = str(exc)
        finally:
            with self._lock:
                self._alive = False
            try:
                proc.wait(timeout=0.5)
            except Exception:
                pass

    def _stderr_reader(self, proc: subprocess.Popen) -> None:
        err = proc.stderr
        if err is None:
            return
        try:
            for raw in iter(err.readline, b""):
                if not raw:
                    break
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if line.startswith("WIGIMOD-CURSOR "):
                    parts = line.split()
                    if len(parts) >= 4:
                        try:
                            visible = bool(int(parts[1]))
                            x = float(parts[2])
                            y = float(parts[3])
                        except ValueError:
                            continue
                        if visible and not (0.0 <= x < self.width and 0.0 <= y < self.height):
                            visible = False
                        with self._lock:
                            self._cursor = (visible, x, y)
                    continue
                if line.startswith("WIGIMOD-TEXTFIELD "):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1] == "1":
                        with self._lock:
                            self._text_events = min(3, self._text_events + 1)
                    continue
                if line:
                    log.info("%s", line)
        except Exception:
            pass
        finally:
            try:
                err.close()
            except Exception:
                pass

    def latest(self) -> tuple[int, bytes | None]:
        with self._lock:
            return self._seq, self._frame

    def cursor(self) -> tuple[bool, float, float]:
        """Latest host cursor state from the virtual monitor's PipeWire metadata."""
        with self._lock:
            return self._cursor

    @property
    def alive(self) -> bool:
        with self._lock:
            return self._alive

    @property
    def ready(self) -> bool:
        """True once at least one captured frame is available."""
        with self._lock:
            return self._alive and self._seq > 0

    # -- pointer input ------------------------------------------------------
    def _send(self, payload: dict) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            return
        try:
            data = (json.dumps(payload) + "\n").encode("utf-8")
            with self._write_lock:
                proc.stdin.write(data)
                proc.stdin.flush()
        except Exception:
            pass

    def touch_down(self, nx: float, ny: float) -> None:
        self._send({"cmd": "touch_down", "x": round(float(nx), 5), "y": round(float(ny), 5)})

    def touch_move(self, nx: float, ny: float) -> None:
        self._send({"cmd": "touch_move", "x": round(float(nx), 5), "y": round(float(ny), 5)})

    def touch_up(self) -> None:
        self._send({"cmd": "touch_up"})

    def warp_pointer(self, nx: float = 0.5, ny: float = 0.5) -> None:
        """Move the host's normal pointer onto the virtual monitor (on demand)."""
        self._send({"cmd": "pointer_move", "x": round(float(nx), 5), "y": round(float(ny), 5)})

    def key_char(self, ch: str) -> None:
        if ch:
            self._send({"cmd": "key", "char": str(ch)[0]})

    def key_special(self, name: str) -> None:
        if name:
            self._send({"cmd": "key", "key": str(name)})

    def take_textfield_event(self) -> bool:
        with self._lock:
            if self._text_events <= 0:
                return False
            self._text_events = max(0, self._text_events - 1)
            return True

    def _stop_proc(self) -> None:
        p, self._proc = self._proc, None
        if p is None:
            return
        try:
            if p.stdin is not None:
                p.stdin.write(b'{"cmd":"quit"}\n')
                p.stdin.flush()
                p.stdin.close()
        except Exception:
            pass
        try:
            p.terminate()
            p.wait(timeout=1.2)
        except Exception:
            try:
                p.kill()
                p.wait(timeout=0.5)
            except Exception:
                pass
        with self._lock:
            self._alive = False
            self._cursor = (False, 0.0, 0.0)
            self._text_events = 0

    @property
    def _has_live_proc(self) -> bool:
        p = self._proc
        return p is not None and p.poll() is None

    def restart(self) -> None:
        # Avoid stacking duplicate portal dialogs if a prompt is already open.
        if self._has_live_proc:
            return
        self._stop_proc()
        self.start()

    def close(self) -> None:
        with self._write_lock:
            p = self._proc
        if p is not None and p.poll() is None and p.stdin is not None:
            try:
                p.stdin.write(b'{"cmd":"quit"}\n')
                p.stdin.flush()
            except Exception:
                pass
        self._stop_proc()
