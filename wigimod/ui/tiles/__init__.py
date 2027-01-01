"""Tile module registry: every tile is a self-contained module registered here."""
from __future__ import annotations

from typing import Type

from .base import Tile
from .browser import BrowserTile
from .clock import ClockTile
from .cpu import CpuTile
from .gpu import GpuTile
from .media import MediaTile
from .network import NetworkTile
from .ram import RamTile
from .rss import RssTile
from .sensor import SensorTile
from .weather import WeatherTile

REGISTRY: dict[str, Type[Tile]] = {
    CpuTile.type_name: CpuTile,
    GpuTile.type_name: GpuTile,
    BrowserTile.type_name: BrowserTile,
    ClockTile.type_name: ClockTile,
    RamTile.type_name: RamTile,
    NetworkTile.type_name: NetworkTile,
    MediaTile.type_name: MediaTile,
    SensorTile.type_name: SensorTile,
    WeatherTile.type_name: WeatherTile,
    RssTile.type_name: RssTile,
}


def create_tile(spec, grid, config) -> Tile:
    cls = REGISTRY.get(spec.type)
    if cls is None:
        raise KeyError(f"unknown tile type {spec.type!r}; known: {', '.join(sorted(REGISTRY))}")
    return cls(spec, grid, config)
