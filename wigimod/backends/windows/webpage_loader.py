"""Windows Chromium/Edge webpage renderer for the on-device IE view.

The implementation is shared with the Linux backend (headless Chromium
screenshot -> PNG decode -> BGRx) and uses Windows browser discovery / process
flags from :mod:`wigimod.backends.linux.webpage_loader`.
"""
from __future__ import annotations

from ..linux.webpage_loader import ChromiumPageLoader, PAGE_H, PAGE_W, _find_browser

__all__ = ["ChromiumPageLoader", "PAGE_W", "PAGE_H", "_find_browser"]
