"""Windows network content provider (identical stdlib HTTP/cache logic)."""
from __future__ import annotations

from ..linux.content_provider import NetworkContentProvider, parse_feed, parse_metno

WindowsContentProvider = NetworkContentProvider

__all__ = ["WindowsContentProvider", "NetworkContentProvider", "parse_feed", "parse_metno"]
