"""Isolated MPRIS worker process.

D-Bus/GI calls occasionally hold Python's GIL for tens of milliseconds.  A
60 fps compositor cannot share an interpreter with that, so MPRIS polling runs
in this tiny helper process and communicates over newline-delimited JSON.
"""
from __future__ import annotations

import json
import select
import sys
import time

from .mpris_media import MprisMediaProvider


def _emit(provider: MprisMediaProvider) -> None:
    st = provider.read(time.monotonic())
    payload = {
        "available": st.available, "player": st.player, "title": st.title, "artist": st.artist,
        "album": st.album, "playback_status": st.playback_status, "position_s": st.position_s,
        "length_s": st.length_s, "art_url": st.art_url, "updated_mono": st.updated_mono,
        "can_control": st.can_control, "volume": st.volume,
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    try:
        poll_s = float(sys.argv[1]) if len(sys.argv) > 1 else 0.5
    except ValueError:
        poll_s = 0.5
    poll_s = max(0.2, min(5.0, poll_s))
    provider = MprisMediaProvider()
    stdin_fd = sys.stdin.fileno()
    _emit(provider)
    while True:
        try:
            ready, _, _ = select.select([stdin_fd], [], [], poll_s)
        except (InterruptedError, OSError):
            ready = []
        if ready:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if line:
                try:
                    msg = json.loads(line)
                    cmd = msg.get("cmd")
                    if cmd == "quit":
                        break
                    if cmd in ("play_pause", "next", "previous", "play", "pause",
                               "volume_up", "volume_down", "mute"):
                        provider.control(cmd)
                        time.sleep(0.05)
                except Exception:
                    pass
        _emit(provider)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
