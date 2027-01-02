"""Headless Chromium webpage renderer used by the on-device IE detail view.

Each request runs ``chromium --headless=new --screenshot`` in a background
thread at the WigiDash page width and a tall viewport, then decodes the PNG to
raw BGRx pixels for Cairo.  Requests are cancellable/coalesced, results are
cached in memory, and nothing ever touches the render thread or the user's
visible desktop.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import threading
import time

from ...platforms.browser import PageLoader, PageSnapshot
from ...platforms.webpage_meta import extract_text_fields

PAGE_W = 1016
PAGE_H = 2400
MAX_MEMORY_PAGES = 3
_UA_CACHE: dict[str, str] = {}


def _browser_user_agent(browser: str) -> str:
    if browser in _UA_CACHE:
        return _UA_CACHE[browser]
    major = "120"
    try:
        proc = subprocess.run([browser, "--version"], capture_output=True, text=True, timeout=4)
        m = re.search(r"(\d+)\.\d+\.\d+\.\d+", (proc.stdout or proc.stderr or ""))
        if m:
            major = m.group(1)
    except Exception:
        pass
    if os.name == "nt":
        ua = (f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36")
    else:
        ua = (f"Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36")
    _UA_CACHE[browser] = ua
    return ua


def _find_browser() -> str | None:
    names = ["chromium-browser", "chromium", "google-chrome", "google-chrome-stable",
             "chrome", "chrome.exe", "msedge", "msedge.exe", "chromium.exe"]
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    if os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rels = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"Chromium\Application\chrome.exe",
        ]
        for root in roots:
            if not root:
                continue
            for rel in rels:
                cand = Path(root) / rel
                if cand.is_file():
                    return str(cand)
    return None


def _popen_kwargs() -> dict:
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags}
    return {"start_new_session": True}


def _kill_process_tree(proc: subprocess.Popen, *, force: bool) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name != "nt":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL if force else signal.SIGTERM)
            return
    except Exception:
        pass
    try:
        if force:
            proc.kill()
        else:
            proc.terminate()
    except Exception:
        pass


class ChromiumPageLoader(PageLoader):
    def __init__(self, width: int = PAGE_W, height: int = PAGE_H, timeout: float = 25.0,
                 cache_dir: str | Path | None = None) -> None:
        self.width = int(width)
        self.height = int(height)
        self.timeout = float(timeout)
        self.browser = _find_browser()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._states: dict[str, PageSnapshot] = {}
        self._req_id = 0
        self._pending: tuple[int, str, bool] | None = None
        self._proc: subprocess.Popen | None = None
        self._current_url = ""
        self._current_id = 0
        self._stop = False
        self._thread: threading.Thread | None = None
        self._mem_order: list[str] = []
        if cache_dir is None:
            from ...core.paths import cache_dir as _cache_root
            cache_dir = _cache_root() / "pages"
        self.cache_dir = Path(cache_dir).expanduser()
        # Persistent profile keeps Cloudflare/JS challenge clearance cookies
        # across page loads and service restarts.
        self._profile_dir = self.cache_dir.parent / "chromium-profile"

    # -- public API --------------------------------------------------------
    def request(self, url: str, *, force: bool = False) -> int:
        url = str(url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            with self._lock:
                self._req_id += 1
                rid = self._req_id
                self._states[url] = PageSnapshot(url, "error", rid, error="Unsupported address")
                return rid
        with self._lock:
            self._ensure_thread_locked()
            existing = self._states.get(url)
            if not force and existing is not None and existing.status == "ready":
                self._req_id += 1
                return existing.request_id
            self._req_id += 1
            rid = self._req_id
            self._states[url] = PageSnapshot(url, "loading", rid)
            # Coalesce rapid requests: only the newest queued URL is rendered.
            self._pending = (rid, url, bool(force))
            self._cond.notify_all()
            return rid

    def latest(self, url: str) -> PageSnapshot | None:
        with self._lock:
            return self._states.get(str(url or "").strip())

    def close(self) -> None:
        with self._lock:
            self._stop = True
            self._pending = None
            proc = self._proc
            self._cond.notify_all()
        if proc is not None and proc.poll() is None:
            _kill_process_tree(proc, force=False)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        # Keep the persistent Chromium profile (cookies/challenge clearance).

    # -- internals ---------------------------------------------------------
    def _ensure_thread_locked(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="wigimod-pages", daemon=True)
            self._thread.start()

    def _cache_key(self, url: str) -> str:
        return hashlib.sha1(url.encode("utf-8")).hexdigest()

    def _load_disk_cache(self, url: str) -> PageSnapshot | None:
        key = self._cache_key(url)
        meta_p = self.cache_dir / f"{key}.json"
        bin_p = self.cache_dir / f"{key}.bgrx"
        try:
            meta = json.loads(meta_p.read_text())
            if meta.get("url") != url or int(meta.get("w", 0)) != self.width:
                return None
            if time.time() - float(meta.get("ts", 0)) > 6 * 3600:
                return None
            # Pre-1.0.1 cache entries lack DOM text-field metadata and would make
            # webpage inputs unclickable; force a fresh render for them.
            if "fields" not in meta:
                return None
            data = bin_p.read_bytes()
            w, h = int(meta["w"]), int(meta["h"])
            if len(data) != w * h * 4:
                return None
            fields = []
            for item in meta.get("fields") or []:
                if isinstance(item, (list, tuple)) and len(item) == 4:
                    try:
                        fields.append(tuple(float(v) for v in item))
                    except Exception:
                        pass
            return PageSnapshot(url, "ready", 0, w, h, data, from_cache=True,
                                fields=tuple(fields))
        except Exception:
            return None

    def _store_disk_cache(self, url: str, w: int, h: int, data: bytes, fields=()) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            key = self._cache_key(url)
            tmp = self.cache_dir / f"{key}.bgrx.tmp"
            tmp.write_bytes(data)
            tmp.replace(self.cache_dir / f"{key}.bgrx")
            (self.cache_dir / f"{key}.json").write_text(json.dumps({
                "url": url, "w": w, "h": h, "ts": time.time(),
                "fields": [[round(float(v), 1) for v in f] for f in fields],
            }))
        except Exception:
            pass

    def _publish(self, snap: PageSnapshot) -> None:
        with self._lock:
            self._states[snap.url] = snap
            if snap.status == "ready":
                if snap.url in self._mem_order:
                    self._mem_order.remove(snap.url)
                self._mem_order.append(snap.url)
                while len(self._mem_order) > MAX_MEMORY_PAGES:
                    old = self._mem_order.pop(0)
                    if old != snap.url:
                        s = self._states.get(old)
                        if s is not None and s.status == "ready":
                            self._states[old] = PageSnapshot(old, "idle", s.request_id)

    def _is_cancelled(self, rid: int) -> bool:
        with self._lock:
            return (self._stop or self._current_id != rid or
                    (self._pending is not None and self._pending[0] != rid))

    def _render(self, url: str, rid: int) -> None:
        if not self.browser:
            self._publish(PageSnapshot(url, "error", rid, error="Chromium is not installed"))
            return
        # Fast path: disk cache.
        cached = self._load_disk_cache(url)
        if cached is not None:
            with self._lock:
                if self._stop or self._current_id != rid or (self._pending is not None and self._pending[0] != rid):
                    return
            self._publish(PageSnapshot(url, "ready", rid, cached.width, cached.height, cached.data, from_cache=True))
            return
        png = self._profile_dir / f"shot-{rid}.png"
        self._profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            if png.exists():
                png.unlink()
        except Exception:
            pass
        cmd = [
            self.browser, "--headless=new", "--no-sandbox", "--disable-gpu",
            "--hide-scrollbars", "--force-device-scale-factor=1",
            "--disable-extensions", "--no-first-run", "--disable-sync",
            "--disable-background-networking", "--metrics-recording-only",
            "--disable-blink-features=AutomationControlled",
            f"--user-agent={_browser_user_agent(self.browser)}",
            "--virtual-time-budget=6000",
            f"--user-data-dir={self._profile_dir}",
            f"--window-size={self.width},{self.height}",
            f"--screenshot={png}", url,
        ]
        err_text = ""
        try:
            with self._lock:
                if self._stop or self._current_id != rid:
                    return
                self._proc = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    **_popen_kwargs(),
                )
            deadline = time.monotonic() + self.timeout
            while True:
                rc = self._proc.poll()
                if rc is not None:
                    break
                if time.monotonic() > deadline:
                    err_text = "Page timed out"
                    self._terminate_proc()
                    break
                with self._lock:
                    superseded = self._pending is not None and self._pending[0] != rid
                    if self._stop or self._current_id != rid or superseded:
                        self._terminate_proc()
                        return
                time.sleep(0.04)
            if png.exists() and png.stat().st_size > 100:
                data, w, h = self._decode_png(png)
                fields = extract_text_fields(
                    self.browser, url, self.width, self.height,
                    timeout=min(12.0, self.timeout), profile_dir=self._profile_dir,
                    popen_kwargs=_popen_kwargs(), should_cancel=lambda: self._is_cancelled(rid),
                    user_agent=_browser_user_agent(self.browser),
                )
                if fields is None or self._is_cancelled(rid):
                    return
                self._store_disk_cache(url, w, h, data, fields)
                self._publish(PageSnapshot(url, "ready", rid, w, h, data,
                                           fields=tuple(fields)))
            else:
                self._publish(PageSnapshot(url, "error", rid, error=err_text or "Could not load the page"))
        except Exception as exc:
            self._publish(PageSnapshot(url, "error", rid, error=f"{type(exc).__name__}: {exc}"))
        finally:
            with self._lock:
                self._proc = None
            try:
                png.unlink()
            except Exception:
                pass

    def _terminate_proc(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        _kill_process_tree(proc, force=False)
        try:
            proc.wait(timeout=0.8)
        except Exception:
            _kill_process_tree(proc, force=True)

    def _decode_png(self, path: Path) -> tuple[bytes, int, int]:
        from PIL import Image
        import numpy as np
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            arr = np.asarray(rgb, dtype=np.uint8)
            h, w = arr.shape[:2]
            out = np.empty((h, w, 4), dtype=np.uint8)
            out[..., 0] = arr[..., 2]
            out[..., 1] = arr[..., 1]
            out[..., 2] = arr[..., 0]
            out[..., 3] = 255
            return out.tobytes(), int(w), int(h)

    def _run(self) -> None:
        while True:
            with self._lock:
                while not self._stop and self._pending is None:
                    self._cond.wait(0.5)
                if self._stop:
                    return
                rid, url, _force = self._pending
                self._pending = None
                self._current_id = rid
                self._current_url = url
            try:
                self._render(url, rid)
            except Exception as exc:
                self._publish(PageSnapshot(url, "error", rid, error=f"{type(exc).__name__}: {exc}"))
            with self._lock:
                if self._pending is not None and self._proc is not None:
                    self._terminate_proc()
