"""Webpage rendering abstraction for the on-device Metro Internet Explorer view."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class PageSnapshot:
    url: str
    status: str = "loading"        # loading | ready | error
    request_id: int = 0
    width: int = 0
    height: int = 0
    data: bytes = b""              # raw BGRx pixels (width*height*4), top-down
    error: str = ""
    from_cache: bool = False
    fields: tuple[tuple[float, float, float, float], ...] = ()  # clickable text fields (x,y,w,h) in page pixels


class PageLoader(ABC):
    @abstractmethod
    def request(self, url: str, *, force: bool = False) -> int:
        """Start (or reuse) a render of ``url``; returns a request id."""
        raise NotImplementedError

    @abstractmethod
    def latest(self, url: str) -> PageSnapshot | None:
        raise NotImplementedError

    def close(self) -> None:
        pass
