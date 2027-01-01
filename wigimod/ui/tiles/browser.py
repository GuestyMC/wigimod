"""On-device browser tile: opens the Windows 8.1 IE view at the configured home page."""
from __future__ import annotations

from .base import Tile


class BrowserTile(Tile):
    type_name = "browser"
    title = "BROWSER"
    flip_period = 17.3
    flip_offset = 8.1
    alt_hold = 4.0

    def target_url(self) -> str:
        """URL opened by this tile: optional per-tile url, else browser.home."""
        explicit = str(self.options.get("url") or "").strip()
        if explicit:
            return explicit
        return str(getattr(self.config, "browser_home", "") or "").strip()

    def tap(self, x: float, y: float) -> str | None:
        return "open_browser"
