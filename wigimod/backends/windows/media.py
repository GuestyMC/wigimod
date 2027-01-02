"""Windows now-playing provider.

Two data paths are supported:

* The WigiDash Manager widget bridge may send ``{"type":"media", ...}`` JSON
  messages (useful for custom widgets/media integrations).
* When running natively on Windows the provider queries GSMTC with the bundled
  PowerShell helper (works with Spotify, browsers, Groove/Media Player, etc.);
  transport buttons call the same helper.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from ...platforms.media import MediaProvider, MediaState

log = logging.getLogger("wigimod.windows.media")

_ACTIONS = {"play_pause", "next", "previous", "play", "pause", "volume_up", "volume_down", "mute"}
_STATUS_MAP = {
    "playing": "Playing", "play": "Playing",
    "paused": "Paused", "pause": "Paused",
    "stopped": "Stopped", "closed": "Stopped", "idle": "Stopped",
}


def _norm_status(raw) -> str:
    s = str(raw or "Stopped").strip().lower()
    for key, val in _STATUS_MAP.items():
        if key in s:
            return val
    return "Stopped"


def _media_from_dict(data: dict, now: float) -> MediaState:
    available = bool(data.get("available", True))
    if not available:
        return MediaState(available=False, updated_mono=now)
    try:
        pos = float(data.get("position_s", data.get("position", 0.0)) or 0.0)
    except (TypeError, ValueError):
        pos = 0.0
    try:
        length = float(data.get("length_s", data.get("length", 0.0)) or 0.0)
    except (TypeError, ValueError):
        length = 0.0
    volume = None
    if data.get("volume") is not None:
        try:
            volume = max(0.0, min(1.0, float(data.get("volume"))))
        except (TypeError, ValueError):
            volume = None
    return MediaState(
        available=True,
        player=str(data.get("player") or data.get("app") or ""),
        title=str(data.get("title") or ""),
        artist=str(data.get("artist") or ""),
        album=str(data.get("album") or ""),
        playback_status=_norm_status(data.get("playback_status", data.get("status", "Stopped"))),
        position_s=max(0.0, pos),
        length_s=max(0.0, length),
        art_url=str(data.get("art_url") or ""),
        updated_mono=now,
        can_control=bool(data.get("can_control", True)),
        volume=volume,
    )


class WindowsMediaProvider(MediaProvider):
    def __init__(self, *, on_control=None, native: bool | None = None,
                 cache_s: float = 0.45, timeout: float = 4.0) -> None:
        self._lock = threading.Lock()
        self._bridge_state: MediaState | None = None
        self._bridge_at = 0.0
        self._native_state: MediaState | None = None
        self._native_at = 0.0
        self._native_tried_at = 0.0
        self._on_control = on_control
        self.cache_s = max(0.05, float(cache_s))
        self.timeout = max(0.5, float(timeout))
        if native is None:
            native = os.name == "nt"
        self._script = Path(__file__).with_name("gsmtc.ps1")
        self._powershell: str | None = None
        if native and self._script.is_file():
            for name in ("powershell.exe", "powershell", "pwsh", "pwsh.exe"):
                p = shutil.which(name)
                if p:
                    self._powershell = p
                    break
        self._native_enabled = bool(native and self._powershell)

    def describe(self) -> str:
        return "windows-gsmtc" if self._native_enabled else "windows-bridge"

    # -- bridge updates ----------------------------------------------------
    def update(self, data: dict | None) -> None:
        if not isinstance(data, dict):
            return
        now = time.monotonic()
        try:
            st = _media_from_dict(data, now)
        except Exception:
            return
        with self._lock:
            self._bridge_state = st
            self._bridge_at = now

    # -- GSMTC helper ------------------------------------------------------
    def _run_ps(self, action: str) -> dict | None:
        if not self._native_enabled:
            return None
        cmd = [self._powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
               "-File", str(self._script), "-Action", action]
        kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL,
                  "text": True, "encoding": "utf-8", "errors": "replace", "timeout": self.timeout}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            res = subprocess.run(cmd, **kwargs)
            text = (res.stdout or "").strip()
            for line in reversed(text.splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    return json.loads(line)
        except Exception as exc:
            log.debug("GSMTC helper failed (%s): %s", action, exc)
        return None

    def _refresh_native(self, now: float) -> MediaState | None:
        if not self._native_enabled:
            return None
        if self._native_state is not None and now - self._native_at < self.cache_s:
            return self._native_state
        if now - self._native_tried_at < 0.25:
            return self._native_state
        self._native_tried_at = now
        data = self._run_ps("status")
        if data is None:
            return self._native_state
        st = _media_from_dict(data, time.monotonic())
        with self._lock:
            self._native_state = st
            self._native_at = time.monotonic()
        return st

    # -- MediaProvider -----------------------------------------------------
    def read(self, now: float) -> MediaState:
        native = self._refresh_native(now)
        if native is not None:
            return MediaState(**{**native.__dict__, "updated_mono": now})
        with self._lock:
            bridge = self._bridge_state
            bridge_at = self._bridge_at
        if bridge is not None and now - bridge_at < 10.0:
            return MediaState(**{**bridge.__dict__, "updated_mono": now})
        # Retain the last known track briefly rather than flickering idle during
        # a slow helper call; after 10 s without data show the idle state.
        if native is not None:
            return MediaState(**{**native.__dict__, "updated_mono": now})
        return MediaState(available=False, updated_mono=now)

    def control(self, action: str) -> None:
        if action not in _ACTIONS:
            return
        if self._native_enabled:
            # The optimistic UI state is already visible; helper call happens on
            # the media worker thread, never on the render loop.
            data = self._run_ps(action)
            if data and data.get("ok"):
                return
        if self._on_control is not None:
            try:
                self._on_control(action)
            except Exception:
                pass

    def close(self) -> None:
        pass
