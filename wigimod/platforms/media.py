"""Media ("now playing") abstraction and polling thread."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, replace
import queue
import threading
import time

from ..core.rtsched import promote_current_thread

VOLUME_STEP = 0.05


@dataclass(frozen=True)
class MediaState:
    available: bool = False
    player: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    playback_status: str = "Stopped"  # Playing | Paused | Stopped
    position_s: float = 0.0
    length_s: float = 0.0
    art_url: str = ""
    updated_mono: float = 0.0
    can_control: bool = False
    volume: float | None = None     # 0.0..1.0 when the player exposes volume

    @property
    def playing(self) -> bool:
        return self.available and self.playback_status == "Playing"


class MediaProvider(ABC):
    @abstractmethod
    def read(self, now: float) -> MediaState:
        raise NotImplementedError

    def control(self, action: str) -> None:
        """action: play_pause | next | previous | play | pause | volume_up | volume_down | mute"""
        pass

    def close(self) -> None:
        pass


class MediaService:
    def __init__(self, provider: MediaProvider, poll_hz: float = 1.0) -> None:
        self.provider = provider
        self.interval = 1.0 / max(0.25, float(poll_hz))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest: tuple[int, MediaState, str | None] = (0, MediaState(), None)
        self._commands: "queue.Queue[str]" = queue.Queue()
        self._wake = threading.Event()
        self._seq = 0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="wigimod-media", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        try:
            self.provider.close()
        except Exception:
            pass

    def control(self, action: str) -> None:
        if action in ("play_pause", "next", "previous", "play", "pause",
                      "volume_up", "volume_down", "mute"):
            self._commands.put(action)
            if action == "play_pause":
                # Optimistic feedback so the tap feels instant; the worker
                # confirms/corrects the state within a couple of frames.
                with self._lock:
                    seq, state, err = self._latest
                    if state.available:
                        status = "Paused" if state.playback_status == "Playing" else "Playing"
                        self._latest = (seq, replace(state, playback_status=status), err)
            self._wake.set()

    def latest(self) -> tuple[int, MediaState, str | None]:
        with self._lock:
            return self._latest

    def _run(self) -> None:
        promote_current_thread()
        next_t = time.monotonic()
        while not self._stop.is_set():
            # Drain control requests first so button taps feel immediate.
            handled = False
            while True:
                try:
                    action = self._commands.get_nowait()
                except queue.Empty:
                    break
                handled = True
                try:
                    self.provider.control(action)
                except Exception:
                    pass
            if handled:
                # Keep the optimistic state visible until the worker has had a
                # moment to apply the command, then poll its confirmation.
                next_t = time.monotonic() + min(self.interval, 0.10)
                delay = next_t - time.monotonic()
                if delay > 0:
                    self._wake.wait(delay)
                    self._wake.clear()
                continue
            err: str | None = None
            try:
                state = self.provider.read(time.monotonic())
            except Exception as exc:
                err = f"{type(exc).__name__}: {exc}"
                with self._lock:
                    state = self._latest[1]
            self._seq += 1
            with self._lock:
                self._latest = (self._seq, state, err)
            next_t += self.interval
            now = time.monotonic()
            if next_t < now - self.interval:
                next_t = now + self.interval
            delay = next_t - now
            if delay > 0:
                self._wake.wait(delay)
                self._wake.clear()
