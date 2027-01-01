"""WigiDash tap input: polls the panel's 8-byte touch/status report (IN 0x33).

It shares the display backend's WigiDashLink because libusb permits only one
owner for the vendor interface.  Separate short control reads interleave with
the display's row-band bulk writes without stalling the 60 fps render loop.
"""
from __future__ import annotations

import logging
import threading
import time

from ...core.rtsched import promote_current_thread
from ...platforms.input import InputSource, TouchSample

log = logging.getLogger("wigimod.touch")

FW_W, FW_H = 1016, 592


class WigiDashTouchInput(InputSource):
    def __init__(self, link, *, poll_ms: float = 8.0, offset_x: float = 4.0, offset_y: float = 4.0,
                 invert_x: bool = False, invert_y: bool = False) -> None:
        super().__init__()
        self.link = link
        self.poll_s = max(0.004, poll_ms / 1000.0)
        self.offset_x = float(offset_x)
        self.offset_y = float(offset_y)
        self.invert_x = invert_x
        self.invert_y = invert_y
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._connected = False
        self._last_error: str | None = None
        self._events_seen = 0
        self._was_connected = False

    @property
    def connected(self) -> bool:
        return self._connected

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wigimod-usb-touch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _map(self, raw_x: int, raw_y: int) -> tuple[float, float]:
        # Defensive clamp: edge/noisy digitizer samples must stay inside the
        # 1016x592 active framebuffer rather than mapping off-canvas.
        raw_x = max(0, min(FW_W - 1, int(raw_x)))
        raw_y = max(0, min(FW_H - 1, int(raw_y)))
        nx = raw_x / FW_W
        ny = raw_y / FW_H
        if self.invert_x:
            nx = 1.0 - nx
        if self.invert_y:
            ny = 1.0 - ny
        return (nx * FW_W + self.offset_x, ny * FW_H + self.offset_y)

    def _run(self) -> None:
        promote_current_thread()
        active = False
        pending_lift = False
        last_xy = (0.0, 0.0)
        next_poll = time.monotonic()
        while not self._stop.is_set():
            raw = self.link.touch_report(timeout=200)
            if raw is None:
                self._connected = False
                next_poll = time.monotonic() + 0.05
                self._stop.wait(0.05)
                continue
            if not self._was_connected:
                self._was_connected = True
                log.info("WigiDash touch polling started")
            self._connected = True
            state = raw[0] if len(raw) >= 8 else 0
            x = raw[2] | (raw[3] << 8)
            y = raw[4] | (raw[5] << 8)
            now = time.monotonic()
            if state == 1:
                lx, ly = self._map(x, y)
                last_xy = (lx, ly)
                # A contact that resumes after a single lift report is a
                # bounce, not a new touch: keep the same gesture alive and
                # emit only a move/contact sample (no up/down pair).
                pending_lift = False
                active = True
                self._offer(TouchSample("down", lx, ly, now))
                self._events_seen += 1
            elif state == 2:
                if active:
                    lx, ly = self._map(x, y)
                    last_xy = (lx, ly)
                    if pending_lift:
                        # Two consecutive lift reports (or lift + idle): confirm.
                        self._offer(TouchSample("up", lx, ly, now))
                        active = False
                        pending_lift = False
                        self._events_seen += 1
                    else:
                        # Hold the lift for one report to filter contact bounce.
                        pending_lift = True
                # repeated lift while inactive: ignore (no duplicate up)
            elif state == 0:
                if active:
                    # Idle after a pending lift (or a missed lift report) ends
                    # the contact cleanly at the last known position.
                    self._offer(TouchSample("up", last_xy[0], last_xy[1], now))
                    active = False
                    pending_lift = False
                    self._events_seen += 1
            next_poll += self.poll_s
            delay = next_poll - time.monotonic()
            if delay > 0:
                self._stop.wait(delay)
            else:
                next_poll = time.monotonic()
        self._connected = False
