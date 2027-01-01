"""Offline/virtual display backend: keeps the latest frame, no hardware."""
from __future__ import annotations

import threading

from .display import DisplayBackend, DisplayStats, ScenePlan


class VirtualDisplay(DisplayBackend):
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._scene_id: str | None = None
        self._plan: ScenePlan | None = None
        self._latest: bytes | None = None
        self._shown: bytes | None = None
        self._updates = 0

    def show_scene(self, scene_id: str, plan: ScenePlan, transition: int = 4) -> None:
        with self._lock:
            self._scene_id = scene_id
            self._plan = plan

    def submit(self, scene_id: str, plan: ScenePlan, snapshot: bytes, dirty_static: frozenset[str] = frozenset()) -> None:
        with self._lock:
            if scene_id == self._scene_id:
                self._latest = snapshot
                self._shown = snapshot
                self._updates += 1

    def latest(self) -> bytes | None:
        with self._lock:
            return self._shown

    def stats(self) -> DisplayStats:
        with self._lock:
            return DisplayStats(connected=True, tx_fps=0.0, extra={"updates": self._updates})
