"""Display abstraction.

The engine renders one complete 1024x600 RGB24 frame per tick.  A backend is
free to push whole frames (Windows widget, recorder, virtual display) or to
consume the scene's region plan (the Linux WigiDash backend writes only the
dirty row bands of animated regions to the panel, which is what makes a real
60 Hz panel update possible over USB 2.0).

A ScenePlan is the only rendering-side knowledge a region-capable backend
needs: a list of named rectangles (logical canvas coordinates), whether each
region animates continuously, and which hardware page slot the scene uses.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..core.geometry import Rect


@dataclass(frozen=True)
class Region:
    id: str
    rect: Rect
    dynamic: bool = True


@dataclass(frozen=True)
class ScenePlan:
    key: str
    slot: int
    regions: tuple[Region, ...]
    inset: int = 4
    transition: int = 4

    def region(self, region_id: str) -> Region | None:
        for r in self.regions:
            if r.id == region_id:
                return r
        return None

    def region_ids(self) -> tuple[str, ...]:
        return tuple(r.id for r in self.regions)


@dataclass
class DisplayStats:
    connected: bool = False
    tx_fps: float = 0.0
    tx_mbps: float = 0.0
    bands_per_second: float = 0.0
    bytes_total: int = 0
    frames_sent: int = 0
    skipped_snapshots: int = 0
    reconnects: int = 0
    last_error: str | None = None
    page: int = 0
    extra: dict = field(default_factory=dict)


class DisplayBackend(ABC):
    """Where rendered frames and scene plans go."""

    def start(self) -> None:  # pragma: no cover - trivial default
        pass

    def stop(self) -> None:
        pass

    def show_scene(self, scene_id: str, plan: ScenePlan, transition: int = 4) -> None:
        pass

    def submit(self, scene_id: str, plan: ScenePlan, snapshot: bytes, dirty_static: frozenset[str] = frozenset()) -> None:
        raise NotImplementedError

    def stats(self) -> DisplayStats:
        return DisplayStats()

    # Optional hook used by interactive backends (e.g. the Windows widget's
    # ClickEvent -> engine bridge).  Core backends ignore it.
    def poll_control(self) -> list[tuple[str, int, int]]:
        return []
