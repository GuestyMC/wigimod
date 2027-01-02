"""Windows Playwright WebKit webpage renderer for the on-device IE view.

The persistent WebKit implementation is shared with the Linux backend; this
module supplies the Windows-facing re-exports.
"""
from __future__ import annotations

from ..linux.webpage_loader import WebKitPageLoader, PAGE_H, PAGE_W, find_webkit_browser

__all__ = ["WebKitPageLoader", "PAGE_W", "PAGE_H", "find_webkit_browser"]
