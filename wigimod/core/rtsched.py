"""Small helper for optional SCHED_FIFO promotion of WigiMod worker threads.

Python's threading module creates threads with the default normal policy even
when the creating thread is real-time, so each long-lived helper calls
`promote_current_thread()` at entry.  With CAP_SYS_NICE (or root/chrt) the
render thread and the GIL-holding helpers all run FIFO, preventing an ordinary
heavily-loaded desktop from preempting a helper while it owns the GIL and
stalling the 60 fps loop.  If the capability/permission is absent the call is
silently ignored and everything runs normally.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("wigimod.rt")

_priority = 0


def set_realtime_priority(priority: int) -> None:
    global _priority
    _priority = max(0, min(99, int(priority)))


def get_realtime_priority() -> int:
    return _priority


def promote_current_thread() -> bool:
    if _priority <= 0:
        return False
    try:
        if not hasattr(os, "sched_setscheduler"):
            return False
        os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(_priority))
        return True
    except Exception as exc:
        # Log once per thread at debug level; the main thread already reports
        # the general unavailability warning.
        log.debug("thread RT promotion failed: %s", exc)
        return False


def demote_current_thread() -> None:
    try:
        if hasattr(os, "sched_setscheduler"):
            os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    except Exception:
        pass
