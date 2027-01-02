"""Cross-platform user config/cache locations for WigiMod.

Linux keeps the historical ~/.config/wigimod and ~/.cache/wigimod paths.  On
Windows the config lives in %APPDATA%\\WigiMod (matching the installer and
widget) and caches in %LOCALAPPDATA%\\WigiMod\\cache.  Environment overrides
(WIGIMOD_CONFIG_DIR / WIGIMOD_CACHE_DIR) make portable installs and tests easy.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys


def is_windows() -> bool:
    return os.name == "nt" or sys.platform.startswith("win")


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def package_root() -> Path:
    return Path(__file__).resolve().parents[2]


def assets_dir() -> Path:
    cand = package_root() / "assets"
    if cand.is_dir():
        return cand
    return Path("/usr/lib/wigimod/assets")


def config_dir() -> Path:
    env = os.environ.get("WIGIMOD_CONFIG_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if is_windows():
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "WigiMod"
        return Path.home() / "AppData" / "Roaming" / "WigiMod"
    return Path.home() / ".config" / "wigimod"


def cache_dir() -> Path:
    env = os.environ.get("WIGIMOD_CACHE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if is_windows():
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "WigiMod" / "cache"
        return Path.home() / "AppData" / "Local" / "WigiMod" / "cache"
    return Path.home() / ".cache" / "wigimod"


def themes_dir() -> Path:
    return config_dir() / "themes"


def screenshots_dir() -> Path:
    env = os.environ.get("WIGIMOD_SCREENSHOT_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if is_windows():
        base = os.environ.get("USERPROFILE")
        return (Path(base) if base else Path.home()) / "Pictures" / "WigiMod"
    pics = os.environ.get("XDG_PICTURES_DIR", "").strip()
    if not pics:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "user-dirs.dirs"
        try:
            for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line.startswith("XDG_PICTURES_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"')
                    if val.startswith("$HOME"):
                        val = str(Path.home()) + val[len("$HOME"):]
                    pics = val
                    break
        except Exception:
            pass
    if pics:
        return Path(pics).expanduser() / "WigiMod"
    return Path.home() / "Pictures" / "WigiMod"


def videos_dir() -> Path:
    env = os.environ.get("WIGIMOD_VIDEO_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if is_windows():
        base = os.environ.get("USERPROFILE")
        return (Path(base) if base else Path.home()) / "Videos" / "WigiMod"
    videos = os.environ.get("XDG_VIDEOS_DIR", "").strip()
    if not videos:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "user-dirs.dirs"
        try:
            for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if line.startswith("XDG_VIDEOS_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"')
                    if val.startswith("$HOME"):
                        val = str(Path.home()) + val[len("$HOME"):]
                    videos = val
                    break
        except Exception:
            pass
    if videos:
        return Path(videos).expanduser() / "WigiMod"
    return Path.home() / "Videos" / "WigiMod"


def screenshot_request_path() -> Path:
    return cache_dir() / "screenshot-request.json"


def screenshot_result_path() -> Path:
    return cache_dir() / "screenshot-result.json"


def recording_request_path() -> Path:
    return cache_dir() / "recording-request.json"


def recording_status_path() -> Path:
    return cache_dir() / "recording-status.json"


def default_config_path() -> Path:
    env = os.environ.get("WIGIMOD_CONFIG", "").strip()
    if env:
        return Path(env).expanduser()
    local = package_root() / "config" / "dashboard.json"
    if is_windows():
        user = config_dir() / "dashboard.json"
        if user.exists():
            return user
        # A development checkout or bundled engine folder carries the default.
        if local.exists():
            return local
        return user
    if local.exists():
        return local
    return config_dir() / "dashboard.json"


def ensure_default_config(path: Path | None = None) -> Path:
    """Return the config path, seeding it from the bundled default if needed."""
    p = Path(path).expanduser() if path is not None else default_config_path()
    if p.exists():
        return p
    for cand in (package_root() / "config" / "dashboard.json",
                 package_root() / "config" / "dashboard.default.json",
                 Path("/usr/lib/wigimod/config/dashboard.json")):
        if cand.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(cand.read_bytes())
            return p
    return p
