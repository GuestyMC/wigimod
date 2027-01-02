"""MPRIS2 now-playing provider (Firefox, Spotify, VLC, Rhythmbox, mpv, ...)."""
from __future__ import annotations

from dataclasses import replace
import time

from ...platforms.media import VOLUME_STEP, MediaProvider, MediaState

try:  # PyGObject is present on Fedora Workstation desktops.
    import gi
    gi.require_version("Gio", "2.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import Gio, GLib
except Exception:  # pragma: no cover - optional dependency
    Gio = None  # type: ignore[assignment]
    GLib = None  # type: ignore[assignment]

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
ROOT_IFACE = "org.mpris.MediaPlayer2"


def _clean_player_name(name: str) -> str:
    low = name.lower()
    if "firefox" in low:
        return "Mozilla Firefox"
    if "spotify" in low:
        return "Spotify"
    if "vlc" in low:
        return "VLC"
    if "rhythmbox" in low:
        return "Rhythmbox"
    # Drop reverse-DNS tokens leaking from some clients' Identity strings.
    parts = [p for p in name.split() if not p.lower().startswith("org.")]
    return " ".join(parts).strip() or name


class MprisMediaProvider(MediaProvider):
    def __init__(self) -> None:
        self._bus = None
        self._current_bus: str | None = None
        self._last = MediaState()
        self._last_error = ""
        self._mute_restore = 0.5

    def describe(self) -> str:
        return "linux-mpris"

    def _session(self):
        if self._bus is not None:
            return self._bus
        if Gio is None:
            return None
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except Exception:
            self._bus = None
        return self._bus

    def _call(self, bus_name: str, path: str, iface: str, method: str, params, reply: str, timeout: int = 350):
        bus = self._session()
        if bus is None:
            raise RuntimeError("no session bus")
        return bus.call_sync(
            bus_name, path, iface, method, params,
            GLib.VariantType.new(reply), Gio.DBusCallFlags.NONE, timeout, None,
        ).unpack()

    def _read_player(self, bus_name: str) -> MediaState | None:
        (props,) = self._call(
            bus_name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "GetAll",
            GLib.Variant("(s)", (PLAYER_IFACE,)), "(a{sv})",
        )
        meta = props.get("Metadata") or {}
        title = str(meta.get("xesam:title") or "").strip()
        artists_raw = meta.get("xesam:artist") or []
        if isinstance(artists_raw, str):
            artists = artists_raw
        else:
            artists = ", ".join(str(a) for a in artists_raw if a)
        album = str(meta.get("xesam:album") or "").strip()
        length_us = meta.get("mpris:length") or 0
        try:
            length_s = max(0.0, float(length_us) / 1_000_000.0)
        except Exception:
            length_s = 0.0
        try:
            pos_s = max(0.0, float(props.get("Position") or 0.0) / 1_000_000.0)
        except Exception:
            pos_s = 0.0
        status = str(props.get("PlaybackStatus") or "Stopped")
        player = ""
        try:
            (root,) = self._call(bus_name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "GetAll",
                                 GLib.Variant("(s)", (ROOT_IFACE,)), "(a{sv})")
            player = str(root.get("Identity") or "")
        except Exception:
            pass
        if not player:
            player = bus_name[len(MPRIS_PREFIX):] if bus_name.startswith(MPRIS_PREFIX) else bus_name
        player = _clean_player_name(player)
        has_track = bool(title or artists or album)
        volume = None
        if props.get("Volume") is not None:
            try:
                volume = max(0.0, min(1.0, float(props.get("Volume"))))
            except (TypeError, ValueError):
                volume = None
        return MediaState(
            available=has_track,
            player=player,
            title=title,
            artist=artists,
            album=album,
            playback_status=status,
            position_s=pos_s,
            length_s=length_s,
            art_url=str(meta.get("mpris:artUrl") or ""),
            updated_mono=time.monotonic(),
            can_control=bool(props.get("CanControl", True)),
            volume=volume,
        )

    def read(self, now: float) -> MediaState:
        if Gio is None:
            return MediaState()
        try:
            (names,) = self._call(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                "ListNames", None, "(as)",
            )
            candidates = [n for n in names if n.startswith(MPRIS_PREFIX)]
            best: MediaState | None = None
            best_rank = -1
            best_bus: str | None = None
            for bus_name in candidates:
                try:
                    st = self._read_player(bus_name)
                except Exception:
                    continue
                if st is None:
                    continue
                if not st.available:
                    continue
                rank = 2 if st.playback_status == "Playing" else (1 if st.playback_status == "Paused" else 0)
                if rank > best_rank:
                    best, best_rank, best_bus = st, rank, bus_name
            if best is None:
                # Remember the last seen player bus so controls still work if paused metadata briefly drops.
                self._last = MediaState(available=False, updated_mono=time.monotonic())
                return self._last
            self._current_bus = best_bus
            if best.volume is not None and best.volume > 0.001:
                self._mute_restore = best.volume
            self._last = best
            self._last_error = ""
            return best
        except Exception as exc:
            self._last_error = f"{type(exc).__name__}: {exc}"
            # Session bus hiccup: keep the last known track, but mark it stale/not playing.
            return self._last

    def _get_volume(self, bus_name: str) -> float | None:
        if self._last.volume is not None:
            return self._last.volume
        try:
            st = self._read_player(bus_name)
            return st.volume if st is not None else None
        except Exception:
            return None

    def _set_volume(self, bus_name: str, value: float) -> None:
        vol = max(0.0, min(1.0, float(value)))
        self._call(bus_name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "Set",
                   GLib.Variant("(ssv)", (PLAYER_IFACE, "Volume", GLib.Variant("d", vol))),
                   "()", timeout=500)
        self._last = replace(self._last, volume=vol)

    def _control_volume(self, bus_name: str, action: str) -> None:
        vol = self._get_volume(bus_name)
        if vol is None:
            return
        if action == "volume_up":
            self._set_volume(bus_name, min(1.0, vol + VOLUME_STEP))
        elif action == "volume_down":
            self._set_volume(bus_name, max(0.0, vol - VOLUME_STEP))
        elif action == "mute":
            if vol > 0.001:
                self._mute_restore = vol
                self._set_volume(bus_name, 0.0)
            else:
                self._set_volume(bus_name, self._mute_restore if self._mute_restore > 0.001 else 0.5)

    def control(self, action: str) -> None:
        bus_name = self._current_bus
        if not bus_name:
            return
        try:
            if action in ("volume_up", "volume_down", "mute"):
                self._control_volume(bus_name, action)
                return
            methods = {"play_pause": "PlayPause", "next": "Next", "previous": "Previous", "play": "Play", "pause": "Pause"}
            method = methods.get(action)
            if not method:
                return
            self._call(bus_name, MPRIS_PATH, PLAYER_IFACE, method, None, "()", timeout=400)
        except Exception:
            pass

    def close(self) -> None:
        self._bus = None
