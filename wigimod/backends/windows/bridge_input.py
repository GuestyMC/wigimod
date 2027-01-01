"""Raw touch sample input source for the Windows widget bridge."""
from __future__ import annotations

import time

from ...platforms.input import InputSource, TouchSample


class BridgeInputSource(InputSource):
    """Queues raw touch samples received over the bridge control pipe."""

    def feed_touch(self, kind: str, x: float, y: float, t: float | None = None) -> None:
        if kind in ("touch_down", "down"):
            nk = "down"
        elif kind in ("touch_move", "move"):
            nk = "down"  # contact/move sample
        elif kind in ("touch_up", "up"):
            nk = "up"
        else:
            return
        self._offer(TouchSample(nk, float(x), float(y), time.monotonic() if t is None else float(t)))
