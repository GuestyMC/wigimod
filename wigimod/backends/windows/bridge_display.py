"""Display backend for the WigiDash Manager Windows widget bridge.

The engine renders the full 1024x600 canvas at 60 fps.  This backend crops the
active 1016x592 area and streams changed frames to the widget process over
stdout using the framed binary protocol documented in docs/WINDOWS_BACKEND.md:

    u32 payload_len (1016*592*4) | u32 width | u32 height | u32 seq | BGRA rows

A background sender thread keeps the render thread non-blocking: the newest
frame overwrites any unsent frame, just like the Linux USB row-band mailbox.
Identical consecutive snapshots are skipped unless the widget calls
RequestUpdate() / ExitSleep().
"""
from __future__ import annotations

from collections import deque
import logging
import struct
import sys
import threading
import time

import numpy as np

from ...platforms.display import DisplayBackend, DisplayStats, ScenePlan

log = logging.getLogger("wigimod.windows.bridge")


class BridgeDisplayBackend(DisplayBackend):
    def __init__(self, width: int = 1024, height: int = 600, inset: int = 4,
                 stream=None, max_fps: float = 60.0) -> None:
        self.canvas_w = int(width)
        self.canvas_h = int(height)
        self.inset = int(inset)
        self.out_w = self.canvas_w - 2 * self.inset
        self.out_h = self.canvas_h - 2 * self.inset
        self.out = stream if stream is not None else sys.stdout.buffer
        self.max_fps = max(1.0, float(max_fps))
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._pending: bytes | None = None
        self._pending_seq = 0
        self._sent_seq = 0
        self._paused = False
        self._force = False
        self._connected = False
        self._last_error: str | None = None
        self._last_sent: bytes | None = None
        self._last_slot = 0
        self._seq = 0
        self._controls: deque[tuple[str, int, int]] = deque()
        self._stats_lock = threading.Lock()
        self._frames_sent = 0
        self._bytes_total = 0
        self._frame_times: deque[float] = deque()
        self._byte_times: deque[tuple[float, int]] = deque()
        self._tx_fps = 0.0
        self._tx_mbps = 0.0
        self._last_emit = 0.0

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._connected = True
        self._thread = threading.Thread(target=self._writer, name="wigimod-bridge-frames", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._connected = False

    # -- display API -------------------------------------------------------
    def show_scene(self, scene_id: str, plan: ScenePlan, transition: int = 4) -> None:
        with self._cond:
            self._last_slot = int(getattr(plan, "slot", 0) or 0)
            self._force = True
            self._cond.notify_all()

    def _crop(self, snapshot: bytes, inset: int | None = None) -> bytes:
        inset = self.inset if inset is None else max(0, min(int(inset), min(self.canvas_w, self.canvas_h) // 2))
        arr = np.frombuffer(snapshot, dtype=np.uint8)
        if arr.size != self.canvas_w * self.canvas_h * 4:
            raise ValueError(f"snapshot has {arr.size} bytes, expected {self.canvas_w * self.canvas_h * 4}")
        view = arr.reshape(self.canvas_h, self.canvas_w, 4)
        crop = view[inset:inset + self.canvas_h - 2 * inset,
                    inset:inset + self.canvas_w - 2 * inset]
        # The widget bridge protocol is fixed at 1016x592; if a plan ever uses a
        # different inset, resize the crop origin to keep the same active area.
        if crop.shape[0] != self.out_h or crop.shape[1] != self.out_w:
            crop = view[self.inset:self.inset + self.out_h, self.inset:self.inset + self.out_w]
        return crop.tobytes()

    def submit(self, scene_id: str, plan: ScenePlan, snapshot: bytes,
               dirty_static: frozenset[str] = frozenset()) -> None:
        try:
            data = self._crop(snapshot, getattr(plan, "inset", self.inset))
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            log.warning("bridge frame crop failed: %s", exc)
            return
        with self._cond:
            self._pending = data
            self._pending_seq += 1
            self._last_slot = int(getattr(plan, "slot", self._last_slot) or 0)
            self._cond.notify_all()

    def poll_control(self) -> list[tuple[str, int, int]]:
        out: list[tuple[str, int, int]] = []
        with self._cond:
            while self._controls:
                out.append(self._controls.popleft())
        return out

    # -- bridge controls ---------------------------------------------------
    def push_control(self, kind: str, x: float = 0.0, y: float = 0.0) -> None:
        with self._cond:
            self._controls.append((str(kind), int(round(x)), int(round(y))))
            self._cond.notify_all()

    def request_frame(self) -> None:
        with self._cond:
            self._force = True
            self._cond.notify_all()

    def set_paused(self, paused: bool) -> None:
        with self._cond:
            was = self._paused
            self._paused = bool(paused)
            if was and not self._paused:
                self._force = True
            self._cond.notify_all()

    # -- sender thread -----------------------------------------------------
    def _write_frame(self, data: bytes) -> bool:
        self._seq += 1
        header = struct.pack("<IIII", len(data), self.out_w, self.out_h, self._seq)
        try:
            self.out.write(header)
            self.out.write(data)
            try:
                self.out.flush()
            except Exception:
                pass
            return True
        except (BrokenPipeError, OSError, ValueError) as exc:
            self._last_error = f"bridge pipe closed: {exc}"
            self._connected = False
            return False

    def _note_frame(self, nbytes: int) -> None:
        now = time.monotonic()
        with self._stats_lock:
            self._frames_sent += 1
            self._bytes_total += nbytes
            self._frame_times.append(now)
            self._byte_times.append((now, nbytes))
            cutoff = now - 1.0
            while self._frame_times and self._frame_times[0] < cutoff:
                self._frame_times.popleft()
            while self._byte_times and self._byte_times[0][0] < cutoff:
                self._byte_times.popleft()
            self._tx_fps = float(len(self._frame_times))
            self._tx_mbps = sum(b for _, b in self._byte_times) * 8.0 / 1_000_000.0

    def _writer(self) -> None:
        min_interval = 1.0 / self.max_fps
        while not self._stop.is_set():
            with self._cond:
                while not self._stop.is_set():
                    pending_ok = (self._pending is not None and
                                  (self._pending_seq != self._sent_seq or self._force))
                    if pending_ok and (not self._paused or self._force):
                        break
                    self._cond.wait(0.25)
                if self._stop.is_set():
                    break
                data = self._pending
                seq = self._pending_seq
                force = self._force
                if data is None:
                    continue
            if not force and self._last_sent is not None and data == self._last_sent:
                with self._cond:
                    if not self._force:
                        self._sent_seq = max(self._sent_seq, seq)
                continue
            now = time.monotonic()
            wait = (self._last_emit + min_interval) - now
            if wait > 0:
                time.sleep(wait)
            if self._stop.is_set():
                break
            if not self._write_frame(data):
                break
            self._last_sent = data
            self._last_emit = time.monotonic()
            with self._cond:
                self._sent_seq = max(self._sent_seq, seq)
                if not (self._pending_seq > seq):
                    self._force = False
            self._note_frame(len(data))

    def stats(self) -> DisplayStats:
        with self._stats_lock:
            return DisplayStats(
                connected=self._connected,
                tx_fps=self._tx_fps,
                tx_mbps=self._tx_mbps,
                bytes_total=self._bytes_total,
                frames_sent=self._frames_sent,
                last_error=self._last_error,
                page=self._last_slot,
            )
