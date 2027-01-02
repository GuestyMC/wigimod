"""Headless Chromium metadata helper: locate clickable text fields on a page.

The on-device browser renders pages as tall BGRx screenshots.  To let text-field
taps open the on-screen keyboard (and keep taps on empty page areas inert), we
query Chromium's DOM via the DevTools protocol for the bounding boxes of
visible input/textarea/select/contenteditable elements in viewport pixels.
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import queue
import re
import socket
import struct
import subprocess
import threading
import time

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
    out.push([r.left + scrollX, r.top + scrollY, r.width, r.height]);
    if (out.length >= 64) break;
  }
  return out;
})()
"""


class _Cancelled(Exception):
    pass


def _ws_connect(url: str, timeout: float = 5.0):
    m = re.match(r"ws://([^:/]+):(\d+)(/.*)$", url)
    if not m:
        raise ValueError(f"bad websocket url: {url}")
    host, port, path = m.group(1), int(m.group(2)), m.group(3)
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    req = (
        f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
        f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    sock.sendall(req.encode("ascii"))
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("websocket handshake closed")
        buf += chunk
    head, rest = buf.split(b"\r\n\r\n", 1)
    if b" 101 " not in head.split(b"\r\n", 1)[0] + b" ":
        raise ConnectionError(f"websocket handshake failed: {head[:120]!r}")
    return sock, rest


def _ws_send(sock: socket.socket, text: str) -> None:
    data = text.encode("utf-8")
    mask = os.urandom(4)
    header = bytearray([0x81])
    n = len(data)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", n)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", n)
    header += mask
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    sock.sendall(bytes(header) + masked)


class _WSReader:
    def __init__(self, sock: socket.socket, rest: bytes = b""):
        self.sock = sock
        self.buf = rest

    def _need(self, n: int) -> None:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError
            self.buf += chunk

    def recv_text(self) -> str:
        while True:
            self._need(2)
            b0, b1 = self.buf[0], self.buf[1]
            op = b0 & 0x0F
            n = b1 & 0x7F
            idx = 2
            if n == 126:
                self._need(4)
                n = struct.unpack(">H", self.buf[2:4])[0]
                idx = 4
            elif n == 127:
                self._need(10)
                n = struct.unpack(">Q", self.buf[2:10])[0]
                idx = 10
            self._need(idx + n)
            payload = self.buf[idx:idx + n]
            self.buf = self.buf[idx + n:]
            if op == 1:
                return payload.decode("utf-8", "replace")
            if op == 9:  # ping -> pong
                mask = os.urandom(4)
                hdr = bytes([0x8A, 0x80 | len(payload)]) + mask
                self.sock.sendall(hdr + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
                continue
            if op == 8:
                raise EOFError


def _kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name != "nt":
            os.killpg(os.getpgid(proc.pid), 15)
        else:
            proc.terminate()
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=1.0)
    except Exception:
        try:
            if os.name != "nt":
                os.killpg(os.getpgid(proc.pid), 9)
            else:
                proc.kill()
        except Exception:
            pass


def extract_text_fields(browser: str, url: str, width: int, height: int,
                        timeout: float, profile_dir: str | Path,
                        popen_kwargs: dict | None = None,
                        should_cancel=None,
                        user_agent: str | None = None) -> list[tuple[float, float, float, float]] | None:
    """Return clickable field rectangles for ``url`` or None when cancelled.

    The page is loaded in a quick headless Chromium CDP session matching the
    screenshot viewport size.
    """
    if not browser or not url:
        return []
    profile = Path(profile_dir)
    try:
        profile.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    cmd = [
        browser, "--headless=new", "--no-sandbox", "--disable-gpu",
        "--hide-scrollbars", "--force-device-scale-factor=1",
        "--disable-extensions", "--no-first-run", "--disable-sync",
        "--disable-background-networking", "--metrics-recording-only",
        "--disable-blink-features=AutomationControlled",
        f"--user-data-dir={profile}",
        f"--window-size={int(width)},{int(height)}",
        "--remote-debugging-port=0", "about:blank",
    ]
    if user_agent:
        cmd.insert(2, f"--user-agent={user_agent}")
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", **(popen_kwargs or {}),
        )
    except Exception:
        return []
    lines: queue.Queue = queue.Queue()

    def _drain() -> None:
        try:
            for line in iter(proc.stderr.readline, ""):
                lines.put(line)
        except Exception:
            pass
        finally:
            lines.put(None)

    threading.Thread(target=_drain, name="wigimod-cdp-stderr", daemon=True).start()
    ws_url = None
    deadline = time.monotonic() + max(1.0, min(float(timeout), 12.0))
    try:
        while time.monotonic() < deadline:
            if should_cancel is not None and should_cancel():
                raise _Cancelled
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                if proc.poll() is not None:
                    break
                continue
            if line is None:
                break
            m = re.search(r"DevTools listening on (ws://\S+)", line)
            if m:
                ws_url = m.group(1)
                break
        if not ws_url:
            return []
        remaining = max(0.5, deadline - time.monotonic())
        sock, rest = _ws_connect(ws_url, timeout=min(5.0, remaining))
        reader = _WSReader(sock, rest)
        seq = 0

        def send(method: str, params: dict | None = None, session: str | None = None) -> dict:
            nonlocal seq
            seq += 1
            rid = seq
            msg = {"id": rid, "method": method, "params": params or {}}
            if session:
                msg["sessionId"] = session
            _ws_send(sock, json.dumps(msg))
            while True:
                if should_cancel is not None and should_cancel():
                    raise _Cancelled
                if time.monotonic() > deadline:
                    raise TimeoutError("cdp timeout")
                obj = json.loads(reader.recv_text())
                if obj.get("id") == rid:
                    return obj

        target = send("Target.createTarget", {"url": "about:blank"})
        tid = target["result"]["targetId"]
        attached = send("Target.attachToTarget", {"targetId": tid, "flatten": True})
        sess = attached["result"]["sessionId"]
        send("Page.enable", session=sess)
        send("Runtime.enable", session=sess)
        send("Emulation.setDeviceMetricsOverride", {
            "width": int(width), "height": int(height), "deviceScaleFactor": 1, "mobile": False,
        }, session=sess)
        send("Page.navigate", {"url": url}, session=sess)
        while time.monotonic() < deadline:
            if should_cancel is not None and should_cancel():
                raise _Cancelled
            try:
                r = send("Runtime.evaluate", {"expression": "document.readyState",
                                             "returnByValue": True}, session=sess)
            except socket.timeout:
                continue
            st = r.get("result", {}).get("result", {}).get("value")
            if st == "complete":
                break
            time.sleep(0.15)
        time.sleep(0.35)
        if should_cancel is not None and should_cancel():
            raise _Cancelled
        r = send("Runtime.evaluate", {"expression": _FIELDS_JS, "returnByValue": True}, session=sess)
        raw = r.get("result", {}).get("result", {}).get("value")
        fields: list[tuple[float, float, float, float]] = []
        if isinstance(raw, list):
            for item in raw:
                try:
                    x, y, w, h = (float(item[0]), float(item[1]), float(item[2]), float(item[3]))
                except Exception:
                    continue
                if w >= 16 and h >= 14 and y < height and y + h > 0:
                    fields.append((round(x, 1), round(y, 1), round(w, 1), round(h, 1)))
                if len(fields) >= 64:
                    break
        try:
            _ws_send(sock, json.dumps({"id": seq + 1, "method": "Browser.close", "params": {}}))
        except Exception:
            pass
        try:
            sock.close()
        except Exception:
            pass
        return fields
    except _Cancelled:
        return None
    except Exception:
        return []
    finally:
        _kill_tree(proc)
