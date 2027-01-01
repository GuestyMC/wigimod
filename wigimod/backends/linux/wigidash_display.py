"""G.SKILL WigiDash Linux display backend.

The transport is the same class-interface protocol used by the ElmorLabs
WigiDash Linux package's EusiIf/driver code (and independently documented by
the open Linux drivers):

  * class control transfers: OUT bmRequestType 0x21, IN bmRequestType 0xA1
  * bulk OUT endpoint 0x01 carries RGB565 pixels, little-endian, 1016x592
  * 0x91 declares a page region (x, y, width, height, ...); wValue=(page<<8)|id
  * 0x61 [offset u32, length u32] + bulk write puts pixels in that region
  * 0x70 0x20|page|(transition<<2) shows a hardware page (0..3 wipe, 4 none)
  * 0x33 reads the 8-byte touch/status report

The 3 hardware pages and per-region writes are what allow a real 60 Hz update
on a USB 2.0 link that only sustains ~15 MB/s: the engine renders a full frame
every tick, while this backend sends only the changed row bands of each
animated region to the panel.  All USB I/O runs on the sender thread.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import logging
import struct
import threading
import time
from typing import Iterable

import numpy as np
import usb.core
import usb.util

from ...core.geometry import Rect
from ...core.rtsched import promote_current_thread
from ...platforms.display import DisplayBackend, DisplayStats, Region, ScenePlan

log = logging.getLogger("wigimod.wigidash")

VID = 0x28DA
PID = 0xEF01
EP_OUT = 0x01
REQ_OUT = 0x21
REQ_IN = 0xA1
FW_W, FW_H = 1016, 592

CMD_MODE = 0x00
CMD_FIRMWARE = 0x04
CMD_UID = 0x05
CMD_WAKE = 0x12
CMD_CONFIG_GET = 0x10
CMD_BRIGHTNESS_GET = 0x50
CMD_BRIGHTNESS_SET = 0x51
CMD_TOUCH = 0x33
CMD_REGION_ADD = 0x91
CMD_REGION_REMOVE = 0x92
CMD_REGION_WRITE = 0x61
CMD_REGION_WRITE_ABORT = 0x63
CMD_SHOW_PAGE = 0x70
CMD_CLEAR_PAGE = 0x90

TRANSITION_EAST, TRANSITION_WEST, TRANSITION_NORTH, TRANSITION_SOUTH, TRANSITION_NONE = 0, 1, 2, 3, 4


def _page_region(page: int, region: int) -> int:
    return ((page & 0xFF) << 8) | (region & 0xFF)


class WigiDashLink:
    """One libusb handle shared by the display sender and touch poller.

    libusb allows only one owner to claim the vendor interface, so both
    directions share this single handle.  An RLock serializes calls while the
    handle is being used; libusb transfers on the same handle are otherwise
    thread-safe.  Bulk writes are short (row bands), so touch polling is not
    starved, while the initial full-page write briefly blocks polling.
    """

    def __init__(self) -> None:
        self.dev = None
        self.firmware = ""
        self.uid = b""
        self.brightness: int | None = None
        self._lock = threading.RLock()
        self.write_retries = 0
        self.write_failures = 0

    # -- lifecycle ---------------------------------------------------------
    def open(self) -> None:
        with self._lock:
            self._close_unlocked()
            dev = usb.core.find(idVendor=VID, idProduct=PID)
            if dev is None:
                raise RuntimeError("WigiDash (28da:ef01) not found")
            try:
                dev.set_configuration()
            except usb.core.USBError:
                pass  # already configured
            self.dev = dev
            try:
                # Exact handshake order used by the ElmorLabs driver: queries, then wake.
                self._read_u(CMD_UID, 13)
                mode = self._read_u(CMD_MODE, 3)
                if mode[:2] != b"WD":
                    raise RuntimeError(f"device is not in application mode ({mode!r}); replug the panel if it sits on its boot logo")
                fw = self._read_u(CMD_FIRMWARE, 64).split(b"\x00", 1)[0].decode("ascii", "replace")
                self._read_u(CMD_CONFIG_GET, 48)
                b = self._read_u(CMD_BRIGHTNESS_GET, 1)
                self.brightness = b[0] if b else None
                self._write_u(CMD_WAKE, 0, b"")
                self.uid = self._read_u(CMD_UID, 13)
                self.firmware = fw
            except Exception:
                self._close_unlocked()
                raise

    def _close_unlocked(self) -> None:
        if self.dev is not None:
            try:
                usb.util.dispose_resources(self.dev)
            except Exception:
                pass
            self.dev = None

    def close(self) -> None:
        with self._lock:
            self._close_unlocked()

    # -- locked primitives -------------------------------------------------
    def _read_u(self, req: int, length: int, timeout: int = 1500) -> bytes:
        if self.dev is None:
            raise RuntimeError("device closed")
        return self.dev.ctrl_transfer(REQ_IN, req, 0, 0, length, timeout=timeout).tobytes()

    def _write_u(self, req: int, value: int, data: bytes = b"", timeout: int = 1500) -> None:
        if self.dev is None:
            raise RuntimeError("device closed")
        self.dev.ctrl_transfer(REQ_OUT, req, value, 0, data, timeout=timeout)

    def read_ctrl(self, req: int, length: int, timeout: int = 1500) -> bytes:
        with self._lock:
            return self._read_u(req, length, timeout)

    def write_ctrl(self, req: int, value: int = 0, data: bytes = b"", timeout: int = 1500) -> None:
        with self._lock:
            self._write_u(req, value, data, timeout)

    def bulk_write(self, data: bytes, timeout: int = 3000) -> int:
        with self._lock:
            if self.dev is None:
                raise RuntimeError("device closed")
            written = self.dev.write(EP_OUT, data, timeout=timeout)
            if written != len(data):
                raise IOError(f"short bulk write: {written}/{len(data)}")
            return written

    def touch_report(self, timeout: int = 250) -> bytes | None:
        """Return the 8-byte status/touch report, or None if unavailable/idle."""
        with self._lock:
            if self.dev is None:
                return None
            try:
                return self.dev.ctrl_transfer(REQ_IN, CMD_TOUCH, 0, 0, 8, timeout=timeout).tobytes()
            except usb.core.USBTimeoutError:
                return None
            except Exception:
                return None


class WigiDashUsb:
    """Display-side protocol wrapper over a shared WigiDashLink."""

    def __init__(self, link: WigiDashLink | None = None) -> None:
        self.link = link or WigiDashLink()

    @property
    def firmware(self) -> str:
        return self.link.firmware

    @property
    def uid(self) -> bytes:
        return self.link.uid

    @property
    def brightness(self) -> int | None:
        return self.link.brightness

    def open(self) -> None:
        self.link.open()

    def close(self) -> None:
        self.link.close()

    def set_brightness(self, percent: int) -> None:
        percent = max(0, min(100, int(percent)))
        self.link.write_ctrl(CMD_BRIGHTNESS_SET, 0, bytes([percent]))

    def clear_page(self, page: int) -> None:
        self.link.write_ctrl(CMD_CLEAR_PAGE, page, b"")

    def add_region(self, page: int, region: int, x: int, y: int, w: int, h: int) -> None:
        # struct WidgetConfig: x, y, w, h (s16 LE each), base colour 0, draw addr 0, flags 0
        data = struct.pack("<hhhh", int(x), int(y), int(w), int(h)) + b"\x00" * 12
        self.link.write_ctrl(CMD_REGION_ADD, _page_region(page, region), data)

    def remove_region(self, page: int, region: int) -> None:
        self.link.write_ctrl(CMD_REGION_REMOVE, _page_region(page, region), b"")

    def write_region(self, page: int, region: int, offset: int, pixels: bytes, *, attempts: int = 3, timeout_ms: int = 300) -> None:
        header = struct.pack("<II", int(offset), len(pixels))
        last_exc: Exception | None = None
        for attempt in range(attempts):
            # Keep the 0x61 setup and its bulk payload atomic with respect to
            # touch polls sharing this handle.
            with self.link._lock:
                try:
                    self.link.write_ctrl(CMD_REGION_WRITE, _page_region(page, region), header)
                    # 300 ms is generous for a 1.2 MB full frame (~80 ms at
                    # 15 MB/s) and any row band; it only bites when the panel
                    # NAKs mid-transfer, in which case we recover quickly.
                    self.link.bulk_write(pixels, timeout=timeout_ms)
                    return
                except Exception as exc:
                    last_exc = exc
                    self.link.write_retries += 1
                    log.info("region write recovery page=%d region=%d bytes=%d (%s); retrying after 0x63", page, region, len(pixels), exc)
                    # 0x63 clears the panel's pending-write state.  The first
                    # write after some page/show transitions can accept one
                    # 512-byte packet and then NAK; clearing and retrying the
                    # exact same region write succeeds without a reconnect.
                    try:
                        self.link.write_ctrl(CMD_REGION_WRITE_ABORT, 0, b"")
                    except Exception:
                        pass
                    if "device closed" in str(exc).lower():
                        break
            time.sleep(0.002)
        assert last_exc is not None
        self.link.write_failures += 1
        raise last_exc

    def show_page(self, page: int, transition: int = TRANSITION_NONE) -> None:
        transition = max(0, min(4, int(transition)))
        self.link.write_ctrl(CMD_SHOW_PAGE, (0x20 | (page & 0x03) | (transition << 2)) & 0xFF, b"")


class _Submission:
    __slots__ = ("seq", "scene_id", "plan", "snapshot", "dirty")

    def __init__(self, seq: int, scene_id: str, plan: ScenePlan, snapshot: bytes, dirty: frozenset[str]) -> None:
        self.seq = seq
        self.scene_id = scene_id
        self.plan = plan
        self.snapshot = snapshot
        self.dirty = dirty


class _ShowRequest:
    __slots__ = ("scene_id", "plan", "transition", "min_seq")

    def __init__(self, scene_id: str, plan: ScenePlan, transition: int, min_seq: int) -> None:
        self.scene_id = scene_id
        self.plan = plan
        self.transition = transition
        self.min_seq = min_seq


@dataclass
class _ActiveScene:
    scene_id: str
    plan: ScenePlan
    slot: int
    region_ids: tuple[str, ...]
    dynamic_mask: tuple[bool, ...]


class WigiDashDisplayBackend(DisplayBackend):
    """Single-framebuffer display backend with coalesced row-band pushes.

    Hardware-verified transport (matching the working protocol in the Linux
    WigiDash ecosystem): each page has exactly one full-screen region 0 of
    1016x592 RGB565.  The sender keeps the last pixels sent per page, diffs the
    newest rendered frame against them, and pushes only changed full-width row
    bands into region 0 (offset = row * 2032).  If nothing changed, nothing is
    sent -- static tiles and paused pages cost zero bandwidth.

    The engine still submits at its internal 60 fps.  This backend keeps only
    the freshest snapshot in a mailbox and rate-limits actual device pushes to
    ``push_hz`` (capped at 30 Hz), so queued work is always coalesced.
    """

    def __init__(self, *, brightness: int = 80, push_hz: float = 30.0, reconnect_delay: float = 1.0) -> None:
        self.brightness = int(brightness)
        self.push_hz = max(1.0, min(30.0, float(push_hz)))
        self.min_push_interval = 1.0 / self.push_hz
        self.reconnect_delay = float(reconnect_delay)
        self.link = WigiDashLink()
        self._usb = WigiDashUsb(self.link)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cond = threading.Condition()
        self._pending_show: _ShowRequest | None = None
        self._latest: dict[int, _Submission] = {}
        self._submit_seq = 0
        self._desired_scene: str | None = None
        self._desired_plan: ScenePlan | None = None
        self._desired_transition = 0

        # Sender-thread-only state.
        self._configured: set[int] = set()
        self._sent: dict[int, np.ndarray] = {}
        self._last_raw_snapshot: bytes | None = None
        self._active: _ActiveScene | None = None
        self._last_processed_seq = -1
        self._last_push_done = 0.0
        self._connected = False
        self._last_error: str | None = None
        self._connects = 0
        self._pushes_total = 0

        # Stats.
        self._stats_lock = threading.Lock()
        self._frame_times: deque[float] = deque()
        self._byte_times: deque[tuple[float, int]] = deque()
        self._band_times: deque[float] = deque()
        self._bytes_total = 0
        self._frames_sent = 0
        self._skipped = 0
        self._page = 0
        self._tx_fps = 0.0
        self._tx_mbps = 0.0
        self._bands_s = 0.0
        self._full_paints = 0
        self._band_pushes = 0

    # -- public API --------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wigimod-usb-display", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        self._usb.close()

    def show_scene(self, scene_id: str, plan: ScenePlan, transition: int = 4) -> None:
        with self._cond:
            self._desired_scene = scene_id
            self._desired_plan = plan
            self._desired_transition = transition
            self._pending_show = _ShowRequest(scene_id, plan, transition, self._submit_seq + 1)
            self._cond.notify_all()

    def submit(self, scene_id: str, plan: ScenePlan, snapshot: bytes, dirty_static: frozenset[str] = frozenset()) -> None:
        """Mailbox submit: at 60 fps the newest snapshot replaces older unread ones."""
        with self._cond:
            self._submit_seq += 1
            slot = plan.slot
            prev = self._latest.get(slot)
            if prev is not None and prev.seq > self._last_processed_seq:
                self._skipped += 1
            # Keep the slot and plan from the scene request; the Linux backend
            # paints one full-active-area framebuffer per hardware page.
            self._latest[slot] = _Submission(self._submit_seq, scene_id, plan, snapshot, dirty_static)
            self._cond.notify_all()

    def _prune_stats_locked(self, now: float) -> None:
        cutoff = now - 1.0
        while self._frame_times and self._frame_times[0] < cutoff:
            self._frame_times.popleft()
        while self._byte_times and self._byte_times[0][0] < cutoff:
            self._byte_times.popleft()
        while self._band_times and self._band_times[0] < cutoff:
            self._band_times.popleft()
        self._tx_fps = float(len(self._frame_times))
        self._tx_mbps = float(sum(b for _, b in self._byte_times)) / 1e6
        self._bands_s = float(len(self._band_times))

    def stats(self) -> DisplayStats:
        with self._stats_lock:
            # Keep the 1 s rolling rates fresh even while the page is static
            # and no new pushes are happening.
            self._prune_stats_locked(time.monotonic())
            return DisplayStats(
                connected=self._connected,
                tx_fps=self._tx_fps,
                tx_mbps=self._tx_mbps,
                bands_per_second=self._bands_s,
                bytes_total=self._bytes_total,
                frames_sent=self._frames_sent,
                skipped_snapshots=self._skipped,
                reconnects=self._connects,
                last_error=self._last_error,
                page=self._page,
                extra={
                    "firmware": self._usb.firmware,
                    "write_retries": self.link.write_retries,
                    "write_failures": self.link.write_failures,
                    "push_hz_cap": self.push_hz,
                    "pushes": self._pushes_total,
                    "full_paints": self._full_paints,
                    "band_pushes": self._band_pushes,
                },
            )

    # -- sender thread -----------------------------------------------------
    def _connect(self) -> bool:
        try:
            self._usb.open()
            self._usb.set_brightness(self.brightness)
            self._connected = True
            self._connects += 1
            self._last_error = None
            log.info("WigiDash connected: firmware=%s uid=%s (exclusive interface claim)",
                     self._usb.firmware, self._usb.uid.hex())
            return True
        except Exception as exc:
            self._connected = False
            self._last_error = f"{type(exc).__name__}: {exc}"
            return False

    def _drop_connection(self, exc: Exception) -> None:
        self._connected = False
        self._last_error = f"{type(exc).__name__}: {exc}"
        log.warning("WigiDash USB error: %s; will reconnect", exc)
        self._usb.close()
        self._configured.clear()
        self._sent.clear()
        self._last_raw_snapshot = None
        self._active = None

    def _wait_for_latest(self, req: _ShowRequest) -> _Submission | None:
        with self._cond:
            while not self._stop.is_set():
                sub = self._latest.get(req.plan.slot)
                if sub is not None and sub.scene_id == req.scene_id and sub.seq >= req.min_seq:
                    return sub
                if self._pending_show is not None and self._pending_show is not req:
                    return None
                self._cond.wait(0.02)
        return None

    def _has_work(self) -> bool:
        with self._cond:
            if self._pending_show is not None:
                return True
            if self._active is not None:
                cand = self._latest.get(self._active.slot)
                if (cand is not None and cand.seq > self._last_processed_seq
                        and cand.scene_id == self._active.scene_id):
                    return True
        return False

    def _run(self) -> None:
        promote_current_thread()
        next_connect = 0.0
        while not self._stop.is_set():
            if not self._connected:
                now = time.monotonic()
                if now < next_connect:
                    self._stop.wait(min(0.05, next_connect - now))
                    continue
                if not self._connect():
                    next_connect = time.monotonic() + self.reconnect_delay
                    continue
                if self._desired_scene is not None and self._desired_plan is not None:
                    with self._cond:
                        self._latest.pop(self._desired_plan.slot, None)
                        self._pending_show = _ShowRequest(self._desired_scene, self._desired_plan, TRANSITION_NONE, 0)
                continue

            if not self._has_work():
                with self._cond:
                    if self._pending_show is None:
                        self._cond.wait(0.05)
                continue

            # Rate cap: while waiting, fresh 60 fps snapshots overwrite older
            # unread ones in the mailbox (coalescing); nothing is queued.
            wait = self._last_push_done + self.min_push_interval - time.monotonic()
            if wait > 0.0005:
                with self._cond:
                    self._cond.wait(wait)
                continue

            req: _ShowRequest | None = None
            sub: _Submission | None = None
            with self._cond:
                if self._pending_show is not None:
                    req = self._pending_show
                    self._pending_show = None
                elif self._active is not None:
                    cand = self._latest.get(self._active.slot)
                    if (cand is not None and cand.seq > self._last_processed_seq
                            and cand.scene_id == self._active.scene_id):
                        sub = cand

            try:
                push_start = time.monotonic()
                if req is not None:
                    sub = self._wait_for_latest(req)
                    if sub is None:
                        continue
                    push_start = time.monotonic()
                    self._process_show(req, sub)
                    self._last_processed_seq = sub.seq
                    self._last_push_done = push_start
                elif sub is not None:
                    push_start = time.monotonic()
                    wrote = self._process_update(sub)
                    self._last_processed_seq = sub.seq
                    if wrote:
                        self._last_push_done = push_start
            except Exception as exc:
                log.debug("WigiDash USB failure", exc_info=True)
                self._drop_connection(exc)
                next_connect = time.monotonic() + 0.4

    # -- framebuffer conversion and row-band diff --------------------------
    @staticmethod
    def _active_rgb565(snapshot: bytes, inset: int = 4) -> np.ndarray:
        """Crop the logical 1024x600 BGRX frame to the 1016x592 active area."""
        arr = np.frombuffer(snapshot, dtype=np.uint8).reshape(600, 1024, 4)
        crop = arr[inset:inset + FW_H, inset:inset + FW_W]
        out = (crop[..., 2] >> 3).astype(np.uint16)
        out <<= 11
        out |= (crop[..., 1] >> 2).astype(np.uint16) << 5
        out |= (crop[..., 0] >> 3)
        return out

    @staticmethod
    def _row_bands(prev: np.ndarray, cur: np.ndarray, merge_gap: int = 2) -> list[tuple[int, int]]:
        changed = np.any(prev != cur, axis=1)
        if not changed.any():
            return []
        if changed.all():
            return [(0, int(cur.shape[0]))]
        idx = np.flatnonzero(changed)
        bands: list[tuple[int, int]] = []
        start = int(idx[0])
        end = start + 1
        for i in idx[1:]:
            i = int(i)
            if i <= end + merge_gap:
                end = i + 1
            else:
                bands.append((start, end))
                start = i
                end = i + 1
        bands.append((start, end))
        return bands

    def push_region(self, page: int, previous: np.ndarray | None, current: np.ndarray) -> tuple[int, int]:
        """Push changed row bands of the page framebuffer (region 0).

        Returns (bytes_written, band_count).  `previous is None` paints the
        whole 1016x592 frame; otherwise only rows whose RGB565 pixels changed
        are sent, using offset = top_row * 2032 into region 0.  Equal frames
        write nothing, so static content has zero bandwidth cost.
        """
        if previous is None:
            payload = current.tobytes()
            self._usb.write_region(page, 0, 0, payload)
            self._full_paints += 1
            return len(payload), 1
        if current.shape == previous.shape and np.array_equal(current, previous):
            return 0, 0
        total = 0
        bands = 0
        for top, bottom in self._row_bands(previous, current, merge_gap=2):
            payload = current[top:bottom].tobytes()
            self._usb.write_region(page, 0, top * FW_W * 2, payload)
            total += len(payload)
            bands += 1
        self._band_pushes += 1
        return total, bands

    def _configure_page(self, page: int) -> None:
        """Clear the page and declare the single full-active-area region 0."""
        self._usb.clear_page(page)
        self._usb.add_region(page, 0, 0, 0, FW_W, FW_H)
        self._configured.add(page)
        self._sent.pop(page, None)

    def _process_show(self, req: _ShowRequest, sub: _Submission) -> None:
        plan = sub.plan
        page = plan.slot
        # Every scene uses the same single full-page region layout, so a page
        # configured once stays usable across dashboard/detail switches.
        if page not in self._configured or page not in self._sent:
            self._configure_page(page)
        current = self._active_rgb565(sub.snapshot, plan.inset)
        previous = self._sent.get(page)
        nbytes, bands = self.push_region(page, previous, current)
        self._sent[page] = current
        self._last_raw_snapshot = sub.snapshot
        self._active = _ActiveScene(sub.scene_id, plan, page, ("page",), (True,))
        self._usb.show_page(page, req.transition)
        self._note_frame(nbytes, bands=bands)
        with self._stats_lock:
            self._page = page
        self._pushes_total += 1
        log.info("scene '%s' -> hardware page %d (single framebuffer, transition=%d, %d changed band(s), %d bytes)",
                 sub.scene_id, page, req.transition, bands, nbytes)

    def _process_update(self, sub: _Submission) -> bool:
        active = self._active
        if active is None or active.slot != sub.plan.slot or active.scene_id != sub.scene_id:
            return False
        # Fast path: the logical frame is byte-identical to the last one we
        # converted (common on mirror/static pages between source frames).
        if self._last_raw_snapshot is not None and sub.snapshot == self._last_raw_snapshot:
            return False
        page = active.slot
        current = self._active_rgb565(sub.snapshot, sub.plan.inset)
        previous = self._sent.get(page)
        nbytes, bands = self.push_region(page, previous, current)
        if nbytes == 0:
            self._last_raw_snapshot = sub.snapshot
            return False
        self._sent[page] = current
        self._last_raw_snapshot = sub.snapshot
        self._note_frame(nbytes, bands=bands)
        with self._stats_lock:
            self._frames_sent += 1
        self._pushes_total += 1
        return True

    def _note_frame(self, nbytes: int, *, bands: int = 0) -> None:
        now = time.monotonic()
        with self._stats_lock:
            self._frame_times.append(now)
            self._byte_times.append((now, nbytes))
            for _ in range(max(0, bands)):
                self._band_times.append(now)
            self._bytes_total += nbytes
            self._prune_stats_locked(now)
