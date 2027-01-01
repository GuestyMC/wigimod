"""Touch input abstraction and the platform-independent gesture recognizer."""
from __future__ import annotations

from abc import ABC
from dataclasses import dataclass
import queue
import time


@dataclass(frozen=True)
class TouchSample:
    kind: str  # "down" (contact or move) or "up"
    x: float
    y: float
    t: float


@dataclass(frozen=True)
class InputEvent:
    kind: str  # "tap" | "swipe_left" | "swipe_right"
    x: float = 0.0
    y: float = 0.0
    x0: float = 0.0
    y0: float = 0.0


class InputSource(ABC):
    """Yields logical-canvas touch samples.  A thread may fill an internal queue."""

    def __init__(self) -> None:
        self._queue: "queue.Queue[TouchSample]" = queue.Queue(maxsize=256)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def drain(self) -> list[TouchSample]:
        out: list[TouchSample] = []
        while True:
            try:
                out.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return out

    def _offer(self, sample: TouchSample) -> None:
        try:
            self._queue.put_nowait(sample)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(sample)
            except Exception:
                pass


class GestureRecognizer:
    """Turns noisy panel contacts into taps and horizontal swipes.

    The WigiDash digitiser can emit a premature lift in the middle of a drag
    and occasional contact bounce.  A lift is therefore not final until no new
    contact arrives inside a short grace window; a tap must stay close to where
    it landed, and a horizontal swipe fires once as soon as it is unambiguous.
    """

    def __init__(
        self,
        *,
        tap_max_s: float = 0.9,
        tap_slop_px: float = 34.0,
        swipe_min_px: float = 70.0,
        lift_grace_s: float = 0.09,
        long_press_s: float = 0.55,
    ) -> None:
        self.tap_max_s = tap_max_s
        self.long_press_s = long_press_s
        self.tap_slop_px = tap_slop_px
        self.swipe_min_px = swipe_min_px
        self.lift_grace_s = lift_grace_s
        self._start: tuple[float, float, float] | None = None  # x, y, t
        self._last: tuple[float, float] = (0.0, 0.0)
        self._last_t = 0.0
        self._stray = 0.0
        self._swiped = False
        self._lift_at: float | None = None
        self._down = False
        self._long_fired = False

    @property
    def touching(self) -> bool:
        return self._down

    def reset(self) -> None:
        self._start = None
        self._lift_at = None
        self._swiped = False
        self._down = False
        self._long_fired = False

    def _check_long(self, now: float) -> InputEvent | None:
        if (self._down and self._start is not None and not self._swiped and not self._long_fired
                and now - self._start[2] >= self.long_press_s and self._stray <= self.tap_slop_px):
            self._long_fired = True
            return InputEvent("long_press", self._last[0], self._last[1], self._start[0], self._start[1])
        return None

    def feed(self, sample: TouchSample, now: float | None = None) -> list[InputEvent]:
        now = time.monotonic() if now is None else now
        events = self.tick(now)
        if sample.kind == "up":
            self._down = False
            if self._start is not None and self._lift_at is None:
                self._lift_at = now
                self._last_t = now
            return events
        # contact / move
        self._down = True
        self._lift_at = None
        self._last = (sample.x, sample.y)
        self._last_t = now
        if self._start is None:
            self._start = (sample.x, sample.y, now)
            self._stray = 0.0
            self._swiped = False
            self._long_fired = False
            return events
        x0, y0, _ = self._start
        dx, dy = sample.x - x0, sample.y - y0
        self._stray = max(self._stray, abs(dx), abs(dy))
        if not self._swiped and abs(dx) >= self.swipe_min_px and abs(dx) > 1.5 * abs(dy):
            self._swiped = True
            events.append(InputEvent("swipe_right" if dx > 0 else "swipe_left", sample.x, sample.y, x0, y0))
        lp = self._check_long(now)
        if lp is not None:
            events.append(lp)
        return events

    def tick(self, now: float) -> list[InputEvent]:
        if self._start is None:
            return []
        if self._down:
            lp = self._check_long(now)
            return [lp] if lp is not None else []
        if self._lift_at is None or now - self._lift_at < self.lift_grace_s:
            return []
        x0, y0, t0 = self._start
        held = self._lift_at - t0
        is_tap = (not self._swiped) and (not self._long_fired) and self._stray <= self.tap_slop_px and held <= self.tap_max_s
        self._start = None
        self._lift_at = None
        self._swiped = False
        self._long_fired = False
        return [InputEvent("tap", x0, y0, x0, y0)] if is_tap else []
