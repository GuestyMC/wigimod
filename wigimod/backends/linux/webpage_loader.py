"""Persistent headless Playwright WebKit renderer for the on-device IE view.

A dedicated worker thread owns one Playwright instance, one persistent WebKit
browser context (profile under ``<cache>/webkit-profile``) and one reusable
page.  Requests navigate that persistent page at the WigiDash page width and a
tall viewport, query DOM text-field hit boxes, and decode viewport PNG
screenshots to raw BGRx pixels for Cairo.  Requests are cancellable/coalesced,
cookie/cache state survives service restarts, and nothing touches the render
thread or the user's visible desktop.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import threading
import time

from ...platforms.browser import PageLoader, PageSnapshot

PAGE_W = 1016
PAGE_H = 2400
MAX_MEMORY_PAGES = 3
_CACHE_ENGINE = "webkit"

_FIELDS_JS = r"""
(() => {
  const out = [];
  const els = document.querySelectorAll('input,textarea,select,[contenteditable="true"],[contenteditable=""]');
  const usableTypes = new Set(['text','search','email','url','tel','password','number','date','datetime-local','month','week','time']);
  for (const e of els) {
    const tag = (e.tagName || '').toLowerCase();
    const type = String(e.getAttribute('type') || (e.type || '')).toLowerCase();
    let usable = false;
    if (tag === 'textarea' || tag === 'select') usable = true;
    else if (e.isContentEditable) usable = true;
    else if (tag === 'input') usable = usableTypes.has(type || 'text');
    if (!usable) continue;
    const s = getComputedStyle(e);
    if (!s || s.display === 'none' || s.visibility === 'hidden' || Number(s.opacity) === 0) continue;
    if (e.disabled || e.readOnly) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 16 || r.height < 14) continue;
    if (r.bottom <= 0 || r.right <= 0 || r.top >= innerHeight || r.left >= innerWidth) continue;
    out.push([r.left, r.top, r.width, r.height]);
    if (out.length >= 64) break;
  }
  return out;
})()
"""


def _package_root() -> Path:
    # .../<root>/wigimod/backends/linux/webpage_loader.py
    return Path(__file__).resolve().parents[3]


def _configure_playwright_environment() -> Path | None:
    """Point Playwright at bundled browsers and skip Ubuntu host validation."""
    os.environ.setdefault("PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS", "1")
    bundled = _package_root() / "playwright-browsers"
    if (not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and bundled.is_dir()
            and any(bundled.glob("webkit-*"))):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(bundled)
        return bundled
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") == str(bundled):
        return bundled
    return None


def _webkit_revision() -> str | None:
    try:
        spec = importlib.util.find_spec("playwright")
        if spec is None or not spec.origin:
            return None
        browsers_json = Path(spec.origin).parent / "driver" / "package" / "browsers.json"
        data = json.loads(browsers_json.read_text(encoding="utf-8"))
        for item in data.get("browsers", []):
            if item.get("name") == "webkit" and item.get("revision"):
                return str(item["revision"])
    except Exception:
        pass
    return None


def _playwright_browsers_dir() -> Path:
    _configure_playwright_environment()
    env = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env and env != "0":
        return Path(env).expanduser()
    bundled = _package_root() / "playwright-browsers"
    if bundled.is_dir() and any(bundled.glob("webkit-*")):
        return bundled
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            base = str(Path.home() / "AppData" / "Local")
        return Path(base) / "ms-playwright"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    return Path.home() / ".cache" / "ms-playwright"


def find_webkit_browser() -> str | None:
    """Return the Playwright WebKit launcher path when an install is available."""
    revision = _webkit_revision()
    if not revision:
        return None
    install = _playwright_browsers_dir() / f"webkit-{revision}"
    names = ["Playwright.exe"] if os.name == "nt" else ["pw_run.sh"]
    for name in names:
        candidate = install / name
        if candidate.is_file():
            return str(candidate)
    return None


def _normalise_fields(raw: object, width: int, height: int) -> tuple[tuple[float, float, float, float], ...]:
    fields: list[tuple[float, float, float, float]] = []
    if isinstance(raw, list):
        for item in raw:
            try:
                x, y, w, h = (float(item[0]), float(item[1]), float(item[2]), float(item[3]))
            except Exception:
                continue
            if w < 16 or h < 14:
                continue
            if x >= width or y >= height or x + w <= 0 or y + h <= 0:
                continue
            fields.append((round(x, 1), round(y, 1), round(w, 1), round(h, 1)))
            if len(fields) >= 64:
                break
    return tuple(fields)


class WebKitPageLoader(PageLoader):
    def __init__(self, width: int = PAGE_W, height: int = PAGE_H, timeout: float = 25.0,
                 cache_dir: str | Path | None = None) -> None:
        self.width = int(width)
        self.height = int(height)
        self.timeout = float(timeout)
        self.browser = find_webkit_browser()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._states: dict[str, PageSnapshot] = {}
        self._req_id = 0
        self._pending: tuple[int, str, bool] | None = None
        self._current_id = 0
        self._current_url = ""
        self._stop = False
        self._thread: threading.Thread | None = None
        self._mem_order: list[str] = []
        self._pw = None
        self._context = None
        self._page = None
        if cache_dir is None:
            from ...core.paths import cache_dir as _cache_root
            cache_dir = _cache_root() / "pages"
        self.cache_dir = Path(cache_dir).expanduser()
        # Persistent WebKit profile keeps cookies, storage and challenge
        # clearance across page loads and service restarts.
        self._profile_dir = self.cache_dir.parent / "webkit-profile"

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
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        # Keep the persistent WebKit profile (cookies/challenge clearance).

    # -- internals ---------------------------------------------------------
    def _ensure_thread_locked(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._run, name="wigimod-pages", daemon=True)
            self._thread.start()

    def _cache_key(self, url: str) -> str:
        return hashlib.sha1(url.encode("utf-8")).hexdigest()

    def _load_disk_cache(self, url: str) -> PageSnapshot | None:
        key = self._cache_key(url)
        meta_p = self.cache_dir / f"{key}.json"
        bin_p = self.cache_dir / f"{key}.bgrx"
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            if meta.get("url") != url or int(meta.get("w", 0)) != self.width:
                return None
            if time.time() - float(meta.get("ts", 0)) > 6 * 3600:
                return None
            # Cached screenshots from older engines or pre-field-metadata
            # releases are misses so WebKit renders a fresh result.
            if meta.get("engine") != _CACHE_ENGINE or "fields" not in meta:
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
            meta_tmp = self.cache_dir / f"{key}.json.tmp"
            meta_tmp.write_text(json.dumps({
                "engine": _CACHE_ENGINE,
                "url": url, "w": w, "h": h, "ts": time.time(),
                "fields": [[round(float(v), 1) for v in f] for f in fields],
            }), encoding="utf-8")
            meta_tmp.replace(self.cache_dir / f"{key}.json")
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

    def _start_playwright(self):
        _configure_playwright_environment()
        from playwright.sync_api import sync_playwright
        return sync_playwright().start()

    def _close_browser(self) -> None:
        ctx, pw = self._context, self._pw
        self._page = None
        self._context = None
        self._pw = None
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        if pw is not None:
            try:
                pw.stop()
            except Exception:
                pass

    def _ensure_browser(self) -> None:
        if self._context is not None and self._page is not None and not self._page.is_closed():
            return
        self._close_browser()
        _configure_playwright_environment()
        try:
            self._pw = self._start_playwright()
        except Exception as exc:
            raise RuntimeError(f"Playwright WebKit is not available: {exc}") from exc
        try:
            self._profile_dir.mkdir(parents=True, exist_ok=True)
            self._context = self._pw.webkit.launch_persistent_context(
                user_data_dir=str(self._profile_dir),
                headless=True,
                viewport={"width": self.width, "height": self.height},
                device_scale_factor=1,
            )
            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        except Exception as exc:
            self._close_browser()
            raise RuntimeError(f"Playwright WebKit launch failed: {exc}") from exc

    def _wait_cancelable(self, page, seconds: float, rid: int) -> bool:
        end = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end:
            if self._is_cancelled(rid):
                return False
            step = min(0.1, max(0.01, end - time.monotonic()))
            page.wait_for_timeout(max(1, int(step * 1000)))
        return not self._is_cancelled(rid)

    def _render(self, url: str, rid: int) -> None:
        cached = self._load_disk_cache(url)
        if cached is not None:
            if self._is_cancelled(rid):
                return
            self._publish(PageSnapshot(url, "ready", rid, cached.width, cached.height,
                                       cached.data, from_cache=True, fields=cached.fields))
            return
        if self._is_cancelled(rid):
            return
        self._ensure_browser()
        if self._is_cancelled(rid):
            return
        page = self._page
        if page is None:
            raise RuntimeError("Playwright WebKit page is unavailable")
        started = time.monotonic()
        deadline = started + self.timeout
        try:
            page.goto(
                url,
                wait_until="commit",
                timeout=max(1000, int(min(15.0, self.timeout) * 1000)),
            )
        except Exception as exc:
            name = type(exc).__name__
            if "Timeout" in name or "Timeout" in str(exc):
                raise RuntimeError("Page timed out") from exc
            detail = str(exc).strip().splitlines()[0] if str(exc).strip() else name
            raise RuntimeError(f"Could not load the page: {detail}") from exc
        if self._is_cancelled(rid):
            return
        # Wait for document completion (bounded), then give page scripts a
        # short settle window for JS-rendered content/challenge clearance.
        ready_deadline = min(deadline, time.monotonic() + 6.0)
        while time.monotonic() < ready_deadline:
            if self._is_cancelled(rid):
                return
            try:
                state = page.evaluate("document.readyState")
            except Exception:
                state = ""
            if state == "complete":
                break
            if not self._wait_cancelable(page, 0.1, rid):
                return
        settle = max(0.0, min(0.9, deadline - time.monotonic()))
        if settle > 0 and not self._wait_cancelable(page, settle, rid):
            return
        try:
            raw_fields = page.evaluate(_FIELDS_JS)
        except Exception:
            raw_fields = []
        fields = _normalise_fields(raw_fields, self.width, self.height)
        png = page.screenshot(type="png", full_page=False,
                              timeout=max(1000, int(min(10.0, self.timeout) * 1000)))
        if self._is_cancelled(rid):
            return
        data, w, h = self._decode_png(png)
        self._store_disk_cache(url, w, h, data, fields)
        self._publish(PageSnapshot(url, "ready", rid, w, h, data, fields=fields))

    def _decode_png(self, source: bytes | bytearray | Path) -> tuple[bytes, int, int]:
        from PIL import Image
        import numpy as np
        stream = io.BytesIO(bytes(source)) if isinstance(source, (bytes, bytearray)) else source
        with Image.open(stream) as im:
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
        try:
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
                    if not self._is_cancelled(rid):
                        self._publish(PageSnapshot(url, "error", rid, error=str(exc)))
        finally:
            self._close_browser()
