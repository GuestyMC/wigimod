"""MPRIS provider that runs the D-Bus work in a separate process.

The render thread and other Python services share one GIL; GI's synchronous
D-Bus calls can hold it long enough to miss a 16.7 ms frame.  This provider
spawns `python -m wigimod.backends.linux.mpris_worker`, whose only job is to
poll MPRIS and exchange JSON lines with us.  `read()` is then a lock-protected
field access and controls are fire-and-forget writes to the worker's stdin.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

from ...core.rtsched import promote_current_thread
from ...platforms.media import MediaProvider, MediaState


class MprisSubprocessProvider(MediaProvider):
    def __init__(self, poll_s: float = 0.5) -> None:
        self.poll_s = max(0.2, min(5.0, float(poll_s)))
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._state = MediaState()
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._eof = False

    def describe(self) -> str:
        return "linux-mpris-subprocess"

    def _spawn(self) -> None:
        env = dict(os.environ)
        env.setdefault("PYTHONUNBUFFERED", "1")
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "wigimod.backends.linux.mpris_worker", f"{self.poll_s:.2f}"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1, env=env,
        )
        self._eof = False
        self._reader = threading.Thread(target=self._read_loop, args=(self._proc,), name="wigimod-mpris-reader", daemon=True)
        self._reader.start()

    def _read_loop(self, proc: subprocess.Popen) -> None:
        promote_current_thread()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                st = MediaState(
                    available=bool(d.get("available", False)),
                    player=str(d.get("player", "")),
                    title=str(d.get("title", "")),
                    artist=str(d.get("artist", "")),
                    album=str(d.get("album", "")),
                    playback_status=str(d.get("playback_status", "Stopped")),
                    position_s=float(d.get("position_s", 0.0) or 0.0),
                    length_s=float(d.get("length_s", 0.0) or 0.0),
                    art_url=str(d.get("art_url", "")),
                    updated_mono=float(d.get("updated_mono", time.monotonic()) or time.monotonic()),
                    can_control=bool(d.get("can_control", False)),
                    volume=(max(0.0, min(1.0, float(d["volume"])))
                            if d.get("volume") is not None else None),
                )
                with self._lock:
                    self._state = st
        except Exception:
            pass
        finally:
            with self._lock:
                self._eof = True

    def _ensure(self) -> None:
        if self._proc is None or self._proc.poll() is not None:
            self._close_proc()
            try:
                self._spawn()
            except Exception:
                self._proc = None

    def read(self, now: float) -> MediaState:
        self._ensure()
        with self._lock:
            st = self._state
        # If the worker has been silent for a while and exited, mark unavailable.
        if self._proc is not None and self._proc.poll() is not None:
            with self._lock:
                if not self._state.playing:
                    return self._state
        return st

    def control(self, action: str) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            return
        try:
            with self._write_lock:
                proc.stdin.write(json.dumps({"cmd": action}) + "\n")
                proc.stdin.flush()
        except Exception:
            pass

    def _close_proc(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=0.5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def close(self) -> None:
        proc = self._proc
        if proc is not None and proc.poll() is None and proc.stdin is not None:
            try:
                with self._write_lock:
                    proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    proc.stdin.flush()
            except Exception:
                pass
        self._close_proc()
