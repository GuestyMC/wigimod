"""Record the exact rendered frames to H.264 with ffmpeg for proof-of-60 demos."""
from __future__ import annotations

import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ..core.rtsched import promote_current_thread


class FrameRecorder:
    """Writes each rendered bgr0 frame (Cairo RGB24, 1024x600) to ffmpeg at 60 fps.

    Encoding happens on a worker thread; if the encoder ever falls behind the
    queue drops a frame and counts it (the FPS overlay shows render truth, the
    drop count is reported in the run metrics).
    """

    def __init__(self, path: str | Path, width: int = 1024, height: int = 600, fps: int = 60,
                 crf: int = 17, preset: str = "veryfast") -> None:
        self.path = Path(path)
        self.width, self.height, self.fps = width, height, fps
        self.crf, self.preset = crf, preset
        self.frames_written = 0
        self.frames_dropped = 0
        self.started = False
        self.finished = False
        self._q: "queue.Queue[bytes | None]" = queue.Queue(maxsize=24)
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None
        self._error: str | None = None

    def _cmd(self) -> list[str]:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("ffmpeg not found (install ffmpeg to record proof videos)")
        return [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{self.width}x{self.height}",
            "-framerate", str(self.fps), "-i", "-",
            "-an", "-c:v", "libx264", "-preset", self.preset, "-crf", str(self.crf),
            "-tune", "animation", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            str(self.path),
        ]

    def start(self) -> None:
        if self.started:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._proc = subprocess.Popen(self._cmd(), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self._thread = threading.Thread(target=self._writer, name="wigimod-recorder", daemon=True)
        self.started = True
        self.finished = False
        self._thread.start()

    def feed(self, snapshot: bytes) -> None:
        if not self.started or self.finished or not isinstance(snapshot, (bytes, bytearray)) or len(snapshot) != self.width * self.height * 4:
            return
        try:
            self._q.put_nowait(snapshot)
        except queue.Full:
            self.frames_dropped += 1

    def _writer(self) -> None:
        promote_current_thread()
        assert self._proc is not None and self._proc.stdin is not None
        stdin = self._proc.stdin
        try:
            while True:
                frame = self._q.get()
                if frame is None:
                    break
                stdin.write(frame)
                self.frames_written += 1
            stdin.flush()
            stdin.close()
            rc = self._proc.wait(timeout=30)
            if rc != 0:
                err = self._proc.stderr.read().decode("utf-8", "replace") if self._proc.stderr else ""
                self._error = err.strip() or f"ffmpeg exited {rc}"
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            try:
                self._proc.kill()
            except Exception:
                pass

    def request_finish(self) -> None:
        """Non-blocking: tell the encoder no more frames are coming."""
        if self.finished:
            return
        self.finished = True
        if self.started:
            try:
                self._q.put_nowait(None)
            except queue.Full:
                # Writer will drain one frame soon; hand the sentinel to a helper thread.
                def later():
                    try:
                        self._q.put(None, timeout=15)
                    except Exception:
                        self._error = self._error or "recorder queue full at finish"
                threading.Thread(target=later, daemon=True).start()

    def wait(self) -> dict:
        """Join the encoder and return the recording summary."""
        if not self.finished:
            self.request_finish()
        if self.started and self._thread is not None:
            self._thread.join(timeout=30)
            if self.frames_written == 0 and self._error is None:
                self._error = "no frames were recorded"
        return {"frames": self.frames_written, "dropped": self.frames_dropped, "error": self._error, "path": str(self.path)}

    def finish(self) -> dict:
        self.request_finish()
        return self.wait()


def record_color_test(path: str) -> dict:
    """Tiny sanity helper used by tests: record a solid frame with known bytes."""
    rec = FrameRecorder(path, width=16, height=16, fps=60, crf=0, preset="ultrafast")
    rec.start()
    # bgr0 solid red-ish pixel: B=0x10, G=0x80, R=0xF0, pad=0
    rec.feed(bytes([0x10, 0x80, 0xF0, 0x00]) * (16 * 16))
    time.sleep(0.05)
    return rec.finish()
