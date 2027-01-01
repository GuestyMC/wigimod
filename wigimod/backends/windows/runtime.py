"""Platform-neutral Windows service wiring shared by bridge and CLI."""
from __future__ import annotations

import logging

from ...core.paths import cache_dir
from ...platforms.content import ContentService
from ...platforms.media import MediaService
from ...platforms.sensors import SensorService
from .content_provider import WindowsContentProvider
from .media import WindowsMediaProvider
from .sensors import WindowsSensorProvider
from .webpage_loader import ChromiumPageLoader

log = logging.getLogger("wigimod.windows.runtime")


def build_content_service(config, *, enabled: bool = True) -> ContentService | None:
    if not enabled:
        return None
    try:
        provider = WindowsContentProvider(cache_dir() / "content.json")
        return ContentService(provider, config.content)
    except Exception as exc:
        log.warning("Windows content provider unavailable: %s", exc)
        return None


def build_browser_loader(*, enabled: bool = True):
    if not enabled:
        return None
    try:
        return ChromiumPageLoader(cache_dir=cache_dir() / "pages")
    except Exception as exc:
        log.warning("Windows webpage renderer unavailable: %s", exc)
        return None


def build_sensor_service(config, provider: WindowsSensorProvider) -> SensorService:
    return SensorService(provider, config.sensor_hz)


def build_media_service(config, provider: WindowsMediaProvider) -> MediaService:
    return MediaService(provider, config.media_hz)
