"""Direct USB WigiDash backend on Windows (pyusb / WinUSB fallback).

When WigiDash Manager is not running and the WigiDash WinUSB driver is bound,
the portable Linux display/touch classes work unchanged through pyusb.  The
primary Windows integration is the WigiDash Manager widget bridge, which owns
no USB and cannot conflict with the official Manager.
"""
from __future__ import annotations

from ..linux.wigidash_display import WigiDashDisplayBackend, WigiDashLink, WigiDashUsb
from ..linux.wigidash_touch import WigiDashTouchInput

__all__ = ["WigiDashDisplayBackend", "WigiDashLink", "WigiDashUsb", "WigiDashTouchInput"]
