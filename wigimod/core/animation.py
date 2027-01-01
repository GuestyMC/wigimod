"""Easing, damping and small animation primitives shared by every tile."""
from __future__ import annotations

import math


def clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if value < lo else hi if value > hi else value


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def ease_out_cubic(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 3


def ease_in_cubic(t: float) -> float:
    t = clamp(t)
    return t * t * t


def ease_in_out_cubic(t: float) -> float:
    t = clamp(t)
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out_quint(t: float) -> float:
    t = clamp(t)
    return 1.0 - (1.0 - t) ** 5


def ease_out_back(t: float, overshoot: float = 1.15) -> float:
    t = clamp(t)
    c3 = overshoot + 1.0
    return 1.0 + c3 * (t - 1.0) ** 3 + overshoot * (t - 1.0) ** 2


def damp(current: float, target: float, dt: float, tau: float) -> float:
    """Frame-rate independent exponential approach toward target."""
    if tau <= 0:
        return target
    alpha = 1.0 - math.exp(-max(0.0, dt) / tau)
    return current + (target - current) * alpha


class Smoothed:
    """A scalar that chases a target at 60 fps without ever snapping."""

    __slots__ = ("value", "target", "tau", "available", "initialized")

    def __init__(self, value: float = 0.0, tau: float = 0.35) -> None:
        self.value = float(value)
        self.target = float(value)
        self.tau = float(tau)
        self.available = False
        self.initialized = False

    def set_target(self, value: float | None) -> None:
        if value is None:
            return
        self.target = float(value)
        self.available = True
        self.initialized = True

    def snap(self, value: float | None = None) -> None:
        if value is not None:
            self.target = float(value)
        self.value = self.target
        if self.initialized:
            self.available = True

    def tick(self, dt: float) -> float:
        self.value = damp(self.value, self.target, dt, self.tau)
        return self.value

    @property
    def settled(self) -> bool:
        return abs(self.target - self.value) < 1e-4


class TimedFlip:
    """Classic Metro slide/flip: old content leaves upward, new enters from below.

    `set(text, now)` starts a transition when the text differs.  During the
    transition `progress(now)` returns an eased 0..1 and the caller clips a
    moving window; afterwards the new text is simply static.
    """

    __slots__ = ("current", "previous", "start", "duration", "direction")

    def __init__(self, initial: str = "", duration: float = 0.42, direction: int = 1) -> None:
        self.current = initial
        self.previous = initial
        self.start = -1e9
        self.duration = duration
        self.direction = direction  # +1: old moves up, new arrives from below

    def set(self, text: str, now: float, *, animate: bool = True) -> bool:
        if text == self.current:
            return False
        self.previous = self.current
        self.current = text
        self.start = now if animate else -1e9
        return True

    def progress(self, now: float) -> float:
        if self.duration <= 0:
            return 1.0
        return clamp((now - self.start) / self.duration)

    def active(self, now: float) -> bool:
        return self.progress(now) < 1.0


class Pulse:
    """A tiny smoothed trigger value used for press/reveal accents."""

    __slots__ = ("value", "target", "tau")

    def __init__(self, tau: float = 0.12) -> None:
        self.value = 0.0
        self.target = 0.0
        self.tau = tau

    def trigger(self) -> None:
        self.value = 1.0

    def tick(self, dt: float) -> float:
        self.value = damp(self.value, self.target, dt, self.tau)
        return self.value
