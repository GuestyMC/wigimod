"""External content (MET Norway weather + RSS/Atom feeds) service.

All network I/O runs on a dedicated background thread and is never touched by
the 60 fps render loop.  The service publishes immutable snapshots that the
engine polls once per frame; failed refreshes keep the last good data and mark
it stale so the UI can show cached values instead of blanking out.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import threading
import time
from typing import Any


# ---------------------------------------------------------------------------
# Immutable snapshot model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HourForecast:
    time_iso: str = ""
    temp_c: float = 0.0
    symbol: str = ""
    precip_mm: float = 0.0


@dataclass(frozen=True)
class DayForecast:
    date_iso: str = ""
    temp_min_c: float = 0.0
    temp_max_c: float = 0.0
    symbol: str = ""
    precip_mm: float = 0.0


@dataclass(frozen=True)
class WeatherSnapshot:
    location_id: str = ""
    name: str = ""
    lat: float = 0.0
    lon: float = 0.0
    units: str = "metric"
    temp_c: float | None = None
    symbol: str = ""
    humidity: float | None = None
    wind_speed_ms: float | None = None
    wind_dir_deg: float | None = None
    pressure_hpa: float | None = None
    cloud_pct: float | None = None
    high_c: float | None = None
    low_c: float | None = None
    hourly: tuple[HourForecast, ...] = ()
    daily: tuple[DayForecast, ...] = ()
    updated_iso: str = ""
    fetched_mono: float = 0.0
    next_refresh_s: float = 0.0
    error: str | None = None
    stale: bool = False


@dataclass(frozen=True)
class FeedItem:
    title: str = ""
    link: str = ""
    source: str = ""
    published: str = ""
    summary: str = ""
    published_ts: float = 0.0


@dataclass(frozen=True)
class FeedSnapshot:
    source_id: str = ""
    name: str = ""
    url: str = ""
    items: tuple[FeedItem, ...] = ()
    fetched_mono: float = 0.0
    error: str | None = None
    stale: bool = False


@dataclass(frozen=True)
class ContentSnapshot:
    weather: dict[str, WeatherSnapshot] = field(default_factory=dict)
    feeds: dict[str, FeedSnapshot] = field(default_factory=dict)


@dataclass(frozen=True)
class ContentUpdate:
    seq: int = 0
    content: ContentSnapshot = field(default_factory=ContentSnapshot)
    error: str | None = None
    published_mono: float = 0.0


# ---------------------------------------------------------------------------
# Serialization (disk cache)
# ---------------------------------------------------------------------------

def _obj_to_dict(obj) -> dict:
    if hasattr(obj, "__dataclass_fields__"):
        return {k: _value_to_json(getattr(obj, k)) for k in obj.__dataclass_fields__}
    return {}


def _value_to_json(v):
    if hasattr(v, "__dataclass_fields__"):
        return _obj_to_dict(v)
    if isinstance(v, tuple):
        return [_value_to_json(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _value_to_json(val) for k, val in v.items()}
    return v


def content_to_dict(content: ContentSnapshot) -> dict:
    return {
        "version": 1,
        "weather": {k: _obj_to_dict(v) for k, v in content.weather.items()},
        "feeds": {k: _obj_to_dict(v) for k, v in content.feeds.items()},
    }


def _make(cls, data: dict, fields: set[str] | None = None):
    if not isinstance(data, dict):
        return cls()
    allowed = fields if fields is not None else set(cls.__dataclass_fields__)
    return cls(**{k: data[k] for k in data if k in allowed})


def content_from_dict(data: Any) -> ContentSnapshot | None:
    if not isinstance(data, dict):
        return None
    try:
        weather: dict[str, WeatherSnapshot] = {}
        for key, raw in (data.get("weather") or {}).items():
            if not isinstance(raw, dict):
                continue
            raw = dict(raw)
            raw["hourly"] = tuple(_make(HourForecast, h) for h in (raw.get("hourly") or []) if isinstance(h, dict))
            raw["daily"] = tuple(_make(DayForecast, d) for d in (raw.get("daily") or []) if isinstance(d, dict))
            snap = _make(WeatherSnapshot, raw)
            weather[str(key)] = snap
        feeds: dict[str, FeedSnapshot] = {}
        for key, raw in (data.get("feeds") or {}).items():
            if not isinstance(raw, dict):
                continue
            raw = dict(raw)
            raw["items"] = tuple(_make(FeedItem, it) for it in (raw.get("items") or []) if isinstance(it, dict))
            snap = _make(FeedSnapshot, raw)
            feeds[str(key)] = snap
        return ContentSnapshot(weather=weather, feeds=feeds)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Provider interface
# ---------------------------------------------------------------------------

class ContentProvider(ABC):
    """Fetches external content.  Implementations run off the render thread."""

    def load_cache(self) -> ContentSnapshot | None:
        return None

    def store_cache(self, content: ContentSnapshot) -> None:
        pass

    @abstractmethod
    def fetch_weather(self, location: dict) -> WeatherSnapshot:
        raise NotImplementedError

    @abstractmethod
    def fetch_feed(self, source: dict) -> FeedSnapshot:
        raise NotImplementedError

    def close(self) -> None:
        pass


# ---------------------------------------------------------------------------
# Configuration normalization
# ---------------------------------------------------------------------------

def _slug(value: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(value or "").strip().lower()).strip("-")
    return s or fallback


def normalize_content_config(raw: dict | None) -> dict:
    """Validate + normalize the ``content`` block of dashboard.json."""
    raw = raw if isinstance(raw, dict) else {}
    weather_raw = raw.get("weather") if isinstance(raw.get("weather"), dict) else {}
    feed_raw = raw.get("feeds")
    # Accept either the user-facing dashboard.json shape or the already
    # normalized dict stored on DashboardConfig.content.
    if "locations" in raw or "sources" in raw:
        locs_raw = raw.get("locations") or []
        sources_raw = raw.get("sources") or []
        normalized = True
    else:
        normalized = False
        if isinstance(feed_raw, dict):
            sources_raw = feed_raw.get("sources") or []
        elif isinstance(feed_raw, list):
            sources_raw = feed_raw
        else:
            sources_raw = []
        locs_raw = weather_raw.get("locations") or []
    if not isinstance(sources_raw, list):
        raise ValueError("content.feeds.sources must be a list")
    if not isinstance(locs_raw, list):
        raise ValueError("content.weather.locations must be a list")

    locations: list[dict] = []
    seen_loc: set[str] = set()
    for i, loc in enumerate(locs_raw):
        if not isinstance(loc, dict):
            raise ValueError("content.weather.locations entries must be objects")
        lid = _slug(loc.get("id") or loc.get("name") or "", f"loc-{i + 1}")
        if lid in seen_loc:
            raise ValueError(f"duplicate weather location id {lid!r}")
        try:
            lat = float(loc.get("lat"))
            lon = float(loc.get("lon"))
        except (TypeError, ValueError):
            raise ValueError(f"weather location {lid!r} needs numeric lat and lon") from None
        if not -90.0 <= lat <= 90.0 or not -180.0 <= lon <= 180.0:
            raise ValueError(f"weather location {lid!r} has out-of-range coordinates")
        units = str(loc.get("units") or "metric").strip().lower()
        if units not in ("metric", "imperial"):
            raise ValueError(f"weather location {lid!r} units must be 'metric' or 'imperial'")
        seen_loc.add(lid)
        locations.append({
            "id": lid,
            "name": str(loc.get("name") or lid.replace("-", " ").title()),
            "lat": lat,
            "lon": lon,
            "units": units,
        })

    sources: list[dict] = []
    seen_src: set[str] = set()
    for i, src in enumerate(sources_raw):
        if not isinstance(src, dict):
            raise ValueError("content.feeds.sources entries must be objects")
        url = str(src.get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError(f"RSS feed #{i + 1} needs an http(s) URL")
        name = str(src.get("name") or url).strip()
        sid = _slug(src.get("id") or name, f"feed-{i + 1}")
        base, n = sid, 2
        while sid in seen_src:
            sid = f"{base}-{n}"
            n += 1
        seen_src.add(sid)
        sources.append({"id": sid, "name": name, "url": url})

    refs = raw.get("refresh") if isinstance(raw.get("refresh"), dict) else {}
    def _minutes(value, default: float, lo: float, hi: float) -> float:
        try:
            v = float(value)
        except (TypeError, ValueError):
            v = default
        return max(lo, min(hi, v))

    if normalized:
        wm = raw.get("weather_minutes", 20.0)
        fm = raw.get("feeds_minutes", 10.0)
    else:
        wm = refs.get("weather_minutes", weather_raw.get("refresh_minutes"))
        fm = refs.get("feeds_minutes", feed_raw.get("refresh_minutes") if isinstance(feed_raw, dict) else None)
    return {
        "locations": locations,
        "sources": sources,
        "weather_minutes": _minutes(wm, 20.0, 1.0, 360.0),
        "feeds_minutes": _minutes(fm, 10.0, 1.0, 360.0),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class ContentService:
    """Polls a ContentProvider on a background thread and publishes snapshots."""

    def __init__(self, provider: ContentProvider, config: dict | None = None) -> None:
        self.provider = provider
        norm = normalize_content_config(config)
        self.locations: list[dict] = norm["locations"]
        self.sources: list[dict] = norm["sources"]
        self.weather_interval = float(norm["weather_minutes"]) * 60.0
        self.feeds_interval = float(norm["feeds_minutes"]) * 60.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._seq = 0
        self._weather_due: dict[str, float] = {loc["id"]: 0.0 for loc in self.locations}
        self._feeds_due: dict[str, float] = {src["id"]: 0.0 for src in self.sources}
        self._force_after: dict[str, float] = {}

        # Seed placeholders for every configured source so tiles know names
        # before the first network response arrives.
        weather: dict[str, WeatherSnapshot] = {
            loc["id"]: WeatherSnapshot(
                location_id=loc["id"], name=loc["name"], lat=loc["lat"], lon=loc["lon"], units=loc["units"],
            )
            for loc in self.locations
        }
        feeds: dict[str, FeedSnapshot] = {
            src["id"]: FeedSnapshot(source_id=src["id"], name=src["name"], url=src["url"])
            for src in self.sources
        }
        cached = None
        try:
            cached = provider.load_cache()
        except Exception:
            cached = None
        if cached is not None:
            for lid, snap in weather.items():
                c = cached.weather.get(lid)
                if c is not None:
                    weather[lid] = WeatherSnapshot(
                        location_id=lid, name=snap.name, lat=snap.lat, lon=snap.lon, units=snap.units,
                        temp_c=c.temp_c, symbol=c.symbol, humidity=c.humidity, wind_speed_ms=c.wind_speed_ms,
                        wind_dir_deg=c.wind_dir_deg, pressure_hpa=c.pressure_hpa, cloud_pct=c.cloud_pct,
                        high_c=c.high_c, low_c=c.low_c, hourly=c.hourly, daily=c.daily,
                        updated_iso=c.updated_iso, fetched_mono=c.fetched_mono,
                        next_refresh_s=c.next_refresh_s, error=None, stale=True,
                    )
            for sid, snap in feeds.items():
                c = cached.feeds.get(sid)
                if c is not None:
                    feeds[sid] = FeedSnapshot(
                        source_id=sid, name=snap.name, url=snap.url, items=c.items,
                        fetched_mono=c.fetched_mono, error=None, stale=True,
                    )
        self._content = ContentSnapshot(weather=weather, feeds=feeds)
        self._latest = ContentUpdate(0, self._content, None, 0.0)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None or (not self.locations and not self.sources):
            return
        self._thread = threading.Thread(target=self._run, name="wigimod-content", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None
        try:
            self.provider.close()
        except Exception:
            pass

    def close(self) -> None:
        self.stop()

    def latest(self) -> ContentUpdate:
        with self._lock:
            return self._latest

    def refresh(self) -> None:
        """Force a refresh of every source (rate limited to once every 2 s)."""
        now = time.monotonic()
        with self._lock:
            for key in self._weather_due:
                self._weather_due[key] = 0.0
                self._force_after[key] = now + 2.0
            for key in self._feeds_due:
                self._feeds_due[key] = 0.0
                self._force_after[key] = now + 2.0
        self._wake.set()

    # -- publishing --------------------------------------------------------
    def _error_summary(self, content: ContentSnapshot) -> str | None:
        errs = [f"{w.name or w.location_id}: {w.error}" for w in content.weather.values() if w.error]
        errs += [f"{f.name or f.source_id}: {f.error}" for f in content.feeds.values() if f.error]
        return "; ".join(errs) if errs else None

    def _publish(self, content: ContentSnapshot) -> None:
        now = time.monotonic()
        with self._lock:
            self._content = content
            self._seq += 1
            self._latest = ContentUpdate(self._seq, content, self._error_summary(content), now)

    def _store_cache(self, content: ContentSnapshot) -> None:
        try:
            self.provider.store_cache(content)
        except Exception:
            pass

    # -- worker ------------------------------------------------------------
    def _run(self) -> None:
        while not self._stop.is_set():
            now = time.monotonic()
            did_work = False
            for loc in self.locations:
                lid = loc["id"]
                if now >= self._weather_due.get(lid, 0.0):
                    if now < self._force_after.get(lid, 0.0):
                        self._weather_due[lid] = self._force_after[lid]
                        continue
                    try:
                        snap = self.provider.fetch_weather(loc)
                        snap = WeatherSnapshot(
                            location_id=lid, name=loc["name"], lat=loc["lat"], lon=loc["lon"], units=loc["units"],
                            temp_c=snap.temp_c, symbol=snap.symbol, humidity=snap.humidity,
                            wind_speed_ms=snap.wind_speed_ms, wind_dir_deg=snap.wind_dir_deg,
                            pressure_hpa=snap.pressure_hpa, cloud_pct=snap.cloud_pct,
                            high_c=snap.high_c, low_c=snap.low_c, hourly=snap.hourly, daily=snap.daily,
                            updated_iso=snap.updated_iso, fetched_mono=time.monotonic(),
                            next_refresh_s=snap.next_refresh_s, error=None, stale=False,
                        )
                        interval = self.weather_interval
                        if snap.next_refresh_s > 0:
                            interval = max(300.0, min(3600.0, float(snap.next_refresh_s)))
                    except Exception as exc:
                        prev = self._content.weather.get(lid) or WeatherSnapshot(
                            location_id=lid, name=loc["name"], lat=loc["lat"], lon=loc["lon"], units=loc["units"])
                        snap = WeatherSnapshot(
                            location_id=lid, name=loc["name"], lat=loc["lat"], lon=loc["lon"], units=loc["units"],
                            temp_c=prev.temp_c, symbol=prev.symbol, humidity=prev.humidity,
                            wind_speed_ms=prev.wind_speed_ms, wind_dir_deg=prev.wind_dir_deg,
                            pressure_hpa=prev.pressure_hpa, cloud_pct=prev.cloud_pct,
                            high_c=prev.high_c, low_c=prev.low_c, hourly=prev.hourly, daily=prev.daily,
                            updated_iso=prev.updated_iso, fetched_mono=prev.fetched_mono,
                            next_refresh_s=prev.next_refresh_s, error=f"{type(exc).__name__}: {exc}", stale=True,
                        )
                        interval = self.weather_interval
                    self._weather_due[lid] = time.monotonic() + interval
                    content = ContentSnapshot(
                        weather={**self._content.weather, lid: snap},
                        feeds=self._content.feeds,
                    )
                    self._publish(content)
                    self._store_cache(content)
                    did_work = True
            for src in self.sources:
                sid = src["id"]
                if now >= self._feeds_due.get(sid, 0.0):
                    if now < self._force_after.get(sid, 0.0):
                        self._feeds_due[sid] = self._force_after[sid]
                        continue
                    try:
                        snap = self.provider.fetch_feed(src)
                        snap = FeedSnapshot(
                            source_id=sid, name=src["name"], url=src["url"], items=snap.items,
                            fetched_mono=time.monotonic(), error=None, stale=False,
                        )
                    except Exception as exc:
                        prev = self._content.feeds.get(sid) or FeedSnapshot(
                            source_id=sid, name=src["name"], url=src["url"])
                        snap = FeedSnapshot(
                            source_id=sid, name=src["name"], url=src["url"], items=prev.items,
                            fetched_mono=prev.fetched_mono, error=f"{type(exc).__name__}: {exc}", stale=True,
                        )
                    self._feeds_due[sid] = time.monotonic() + self.feeds_interval
                    content = ContentSnapshot(
                        weather=self._content.weather,
                        feeds={**self._content.feeds, sid: snap},
                    )
                    self._publish(content)
                    self._store_cache(content)
                    did_work = True
            if self._stop.is_set():
                break
            now = time.monotonic()
            due_times = list(self._weather_due.values()) + list(self._feeds_due.values())
            next_due = min(due_times) if due_times else now + 60.0
            wait = max(0.1, min(30.0, next_due - now))
            if did_work:
                wait = min(wait, 0.25)
            self._wake.wait(wait)
            self._wake.clear()
