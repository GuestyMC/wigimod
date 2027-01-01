"""Network content provider: MET Norway weather + RSS/Atom feeds + disk cache.

Everything here is stdlib-only (urllib + ElementTree) and runs on the
ContentService background thread.  MET Norway requires a descriptive
User-Agent, rounded coordinates (max 4 decimals) and that clients honour the
HTTP cache expiry; the provider forwards the Expires header so the scheduler can
wait at least as long as the server asks (clamped to 5-60 minutes).
"""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import gzip
import html as _html
import json
from pathlib import Path
import re
import time
from typing import Any
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from ...platforms.content import (
    ContentProvider,
    ContentSnapshot,
    DayForecast,
    FeedItem,
    FeedSnapshot,
    HourForecast,
    WeatherSnapshot,
    content_from_dict,
    content_to_dict,
)

USER_AGENT = "WigiMod/1.0 (personal WigiDash dashboard)"
MAX_BYTES = 3_000_000
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _http_get(url: str, timeout: float = 6.0, accept: str = "*/*") -> tuple[bytes, dict[str, str]]:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Encoding": "identity",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("response too large")
        headers = {k.lower(): v for k, v in resp.headers.items()}
    if headers.get("content-encoding", "").lower() == "gzip":
        raw = gzip.decompress(raw)
    return raw, headers


def _clean_text(value: str | None, limit: int = 280) -> str:
    if not value:
        return ""
    s = _TAG_RE.sub(" ", value)
    s = _html.unescape(s)
    s = _html.unescape(s)
    s = _WS_RE.sub(" ", s).strip()
    if len(s) > limit:
        s = s[: max(0, limit - 1)].rstrip() + "…"
    return s


def _clean_title(value: str | None, limit: int = 220) -> str:
    if not value:
        return ""
    s = _html.unescape(value)
    s = _WS_RE.sub(" ", s).strip()
    if len(s) > limit:
        s = s[: max(0, limit - 1)].rstrip() + "…"
    return s


def _safe_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# MET Norway (locationforecast 2.0 compact)
# ---------------------------------------------------------------------------

def parse_metno(payload: dict | bytes | str, location: dict) -> WeatherSnapshot:
    if isinstance(payload, (bytes, bytearray)):
        payload = json.loads(payload.decode("utf-8", "replace"))
    elif isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict):
        raise ValueError("MET Norway payload is not an object")
    props = payload.get("properties") or {}
    meta = props.get("meta") or {}
    timeseries = props.get("timeseries") or []
    if not timeseries:
        raise ValueError("MET Norway response has no forecast timeseries")

    first = timeseries[0]
    data = first.get("data") or {}
    instant = (data.get("instant") or {}).get("details") or {}

    def _symbol(entry: dict) -> str:
        d = entry.get("data") or {}
        for key in ("next_1_hours", "next_6_hours", "next_12_hours"):
            block = d.get(key) or {}
            code = (block.get("summary") or {}).get("symbol_code")
            if code:
                return str(code)
        return ""

    def _precip(entry: dict) -> float:
        d = entry.get("data") or {}
        for key in ("next_1_hours", "next_6_hours", "next_12_hours"):
            det = (d.get(key) or {}).get("details") or {}
            if "precipitation_amount" in det:
                v = _safe_float(det.get("precipitation_amount"))
                return float(v) if v is not None else 0.0
        return 0.0

    hourly: list[HourForecast] = []
    for entry in timeseries[:16]:
        edata = (entry.get("data") or {}).get("instant", {}).get("details", {})
        temp = _safe_float(edata.get("air_temperature"))
        if temp is None:
            continue
        hourly.append(HourForecast(
            time_iso=str(entry.get("time") or ""),
            temp_c=temp,
            symbol=_symbol(entry),
            precip_mm=_precip(entry),
        ))

    # Aggregate daily min/max and pick a representative daytime symbol.
    days: dict[str, dict] = {}
    for entry in timeseries:
        iso = str(entry.get("time") or "")
        if len(iso) < 10:
            continue
        day = iso[:10]
        edata = (entry.get("data") or {}).get("instant", {}).get("details", {})
        temp = _safe_float(edata.get("air_temperature"))
        if temp is None:
            continue
        bucket = days.setdefault(day, {"min": temp, "max": temp, "symbol_mid": "", "symbol_any": "", "precip": 0.0})
        bucket["min"] = min(bucket["min"], temp)
        bucket["max"] = max(bucket["max"], temp)
        sym = _symbol(entry)
        if sym:
            if not bucket["symbol_any"]:
                bucket["symbol_any"] = sym
            # Prefer a forecast around midday for the daily icon.
            try:
                hour = int(iso[11:13])
            except Exception:
                hour = 12
            if 10 <= hour <= 15 or not bucket["symbol_mid"]:
                bucket["symbol_mid"] = sym
        bucket["precip"] += _precip(entry)

    daily: list[DayForecast] = []
    for day in sorted(days)[:5]:
        b = days[day]
        daily.append(DayForecast(
            date_iso=day,
            temp_min_c=round(float(b["min"]), 1),
            temp_max_c=round(float(b["max"]), 1),
            symbol=str(b["symbol_mid"] or b["symbol_any"] or ""),
            precip_mm=round(float(b["precip"]), 1),
        ))

    today = daily[0] if daily else None
    temp_c = _safe_float(instant.get("air_temperature"))
    return WeatherSnapshot(
        location_id=str(location.get("id") or ""),
        name=str(location.get("name") or ""),
        lat=float(location.get("lat") or 0.0),
        lon=float(location.get("lon") or 0.0),
        units=str(location.get("units") or "metric"),
        temp_c=temp_c,
        symbol=_symbol(first),
        humidity=_safe_float(instant.get("relative_humidity")),
        wind_speed_ms=_safe_float(instant.get("wind_speed")),
        wind_dir_deg=_safe_float(instant.get("wind_from_direction")),
        pressure_hpa=_safe_float(instant.get("air_pressure_at_sea_level")),
        cloud_pct=_safe_float(instant.get("cloud_area_fraction")),
        high_c=today.temp_max_c if today else None,
        low_c=today.temp_min_c if today else None,
        hourly=tuple(hourly),
        daily=tuple(daily),
        updated_iso=str(meta.get("updated_at") or ""),
    )


# ---------------------------------------------------------------------------
# RSS 2.0 / Atom
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _parse_date(raw: str) -> float:
    if not raw:
        return 0.0
    s = raw.strip()
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _child_text(node: ET.Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in list(node):
        if _local(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def parse_feed(payload: bytes | str, source: dict) -> FeedSnapshot:
    if isinstance(payload, str):
        payload = payload.encode("utf-8", "replace")
    root = ET.fromstring(payload)
    kind = _local(root.tag)
    items: list[FeedItem] = []
    feed_title = ""

    if kind == "feed":
        # Atom
        feed_title = _child_text(root, "title")
        for entry in (c for c in list(root) if _local(c.tag) == "entry"):
            title = _child_text(entry, "title")
            if not title:
                continue
            link = ""
            for c in list(entry):
                if _local(c.tag) == "link":
                    rel = (c.attrib.get("rel") or "alternate").lower()
                    href = c.attrib.get("href") or c.text or ""
                    if href and rel == "alternate":
                        link = href.strip()
                        break
                    if href and not link:
                        link = href.strip()
            published_raw = _child_text(entry, "published", "updated", "issued") or next(
                (c.text.strip() for c in list(entry) if _local(c.tag) == "published" and c.text), "")
            summary = _clean_text(_child_text(entry, "summary", "content", "description"))
            ts = _parse_date(published_raw)
            items.append(FeedItem(title=_clean_title(title, 220), link=link, source=str(source.get("name") or feed_title),
                                  published=published_raw, summary=summary, published_ts=ts))
    else:
        # RSS 2.0 or RDF/RSS 1.0
        channel = next((c for c in list(root) if _local(c.tag) == "channel"), root)
        feed_title = _child_text(channel, "title")
        nodes = [c for c in list(channel) if _local(c.tag) == "item"]
        if not nodes:
            nodes = [c for c in list(root) if _local(c.tag) == "item"]
        for it in nodes:
            title = _child_text(it, "title")
            if not title:
                continue
            link = _child_text(it, "link")
            if not link:
                for c in list(it):
                    if _local(c.tag) == "guid" and (c.text or "").strip().lower().startswith(("http://", "https://")):
                        link = c.text.strip()
                        break
            published_raw = _child_text(it, "pubdate", "published", "updated", "date")
            summary = _clean_text(_child_text(it, "description", "summary", "encoded", "content"))
            # Hacker News RSS puts only "Article URL: ... Comments URL: ..." metadata
            # in the description; the title already links to the story.
            if summary.startswith("Article URL:"):
                summary = ""
            ts = _parse_date(published_raw)
            items.append(FeedItem(title=_clean_title(title, 220), link=link.strip(), source=str(source.get("name") or feed_title),
                                  published=published_raw, summary=summary, published_ts=ts))

    # Deduplicate by title, preserve feed order.
    seen: set[str] = set()
    unique: list[FeedItem] = []
    for item in items:
        key = item.title.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    if not unique:
        raise ValueError("feed contains no readable items")
    return FeedSnapshot(
        source_id=str(source.get("id") or ""),
        name=str(source.get("name") or feed_title or source.get("url") or ""),
        url=str(source.get("url") or ""),
        items=tuple(unique[:25]),
    )


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------

class NetworkContentProvider(ContentProvider):
    def __init__(self, cache_path: str | Path | None = None, timeout: float = 6.0) -> None:
        if cache_path is None:
            from ...core.paths import cache_dir
            cache_path = cache_dir() / "content.json"
        self.cache_path = Path(cache_path).expanduser()
        self.timeout = float(timeout)

    # -- disk cache --------------------------------------------------------
    def load_cache(self) -> ContentSnapshot | None:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        return content_from_dict(data)

    def store_cache(self, content: ContentSnapshot) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(content_to_dict(content)), encoding="utf-8")
            tmp.replace(self.cache_path)
        except Exception:
            pass

    # -- fetchers ----------------------------------------------------------
    def fetch_weather(self, location: dict) -> WeatherSnapshot:
        lat = round(float(location.get("lat", 0.0)), 4)
        lon = round(float(location.get("lon", 0.0)), 4)
        url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat:.4f}&lon={lon:.4f}"
        raw, headers = _http_get(url, timeout=self.timeout, accept="application/json")
        snap = parse_metno(raw, location)
        next_refresh = 1200.0
        exp = headers.get("expires")
        if exp:
            try:
                when = parsedate_to_datetime(exp)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                delta = when.timestamp() - time.time()
                next_refresh = max(300.0, min(3600.0, delta))
            except Exception:
                pass
        return WeatherSnapshot(**{**snap.__dict__, "next_refresh_s": next_refresh})

    def fetch_feed(self, source: dict) -> FeedSnapshot:
        url = str(source.get("url") or "")
        raw, _headers = _http_get(url, timeout=self.timeout, accept="application/rss+xml, application/atom+xml, application/xml, text/xml, */*")
        return parse_feed(raw, source)


# Historical name kept for imports/tests; the provider is pure stdlib and works
# identically on Linux and Windows.
LinuxContentProvider = NetworkContentProvider
