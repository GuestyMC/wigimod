import copy
import json
import time
from pathlib import Path

import cairo
import pytest

from wigimod.backends.linux.content_provider import (
    LinuxContentProvider,
    parse_feed,
    parse_metno,
)
from wigimod.core.engine import Engine, NullInput
from wigimod.core.geometry import Rect, TileSpec, load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.content import (
    ContentProvider,
    ContentService,
    ContentSnapshot,
    ContentUpdate,
    DayForecast,
    FeedItem,
    FeedSnapshot,
    HourForecast,
    WeatherSnapshot,
    content_from_dict,
    content_to_dict,
    normalize_content_config,
)
from wigimod.platforms.media import MediaState
from wigimod.platforms.sensors import SensorReading
from wigimod.platforms.virtual import VirtualDisplay
from wigimod.ui.dashboard import DashboardView
from wigimod.ui.details import create_detail
from wigimod.ui.editor import EditorSession
from wigimod.ui.faces import draw_tile_face
from wigimod.ui.text import load_fonts
from wigimod.ui.tiles import create_tile

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"


def _weather(loc_id="home", name="New York", units="metric"):
    return WeatherSnapshot(
        location_id=loc_id, name=name, lat=40.7185, lon=-74.0025, units=units,
        temp_c=5.0, symbol="clearsky_day", humidity=57.0, wind_speed_ms=3.0,
        wind_dir_deg=310.0, pressure_hpa=1023.0, cloud_pct=10.0, high_c=5.4, low_c=2.0,
        hourly=tuple(HourForecast(f"2027-01-01T{18 + i:02d}:00:00Z", 5.0 - i * 0.5,
                                  "partlycloudy_day" if i % 3 else "clearsky_day",
                                  0.2 if i % 4 == 0 else 0.0) for i in range(12)),
        daily=tuple(DayForecast(f"2027-01-{1 + i:02d}", -1.0 - i, 5.0 + i, "cloudy", 0.4 * i) for i in range(5)),
        updated_iso="2027-01-01T17:00:00Z", stale=False,
    )


def _feed(source_id="bbc", name="BBC News"):
    items = tuple(FeedItem(
        title=f"Headline number {i} about a fairly long news event that wraps",
        link=f"https://example.com/{source_id}/{i}", source=name,
        published="2h", summary="A short summary of the story for the tile face.",
        published_ts=time.time() - 3600 * (i + 1),
    ) for i in range(12))
    return FeedSnapshot(source_id=source_id, name=name, url="https://example.com/feed.xml", items=items)


def _state(cfg=None):
    cfg = cfg or load_config(MAIN)
    st = DashboardState(cfg, started_mono=0.0)
    st.apply_reading(SensorReading(
        ts=1.0, cpu_name="AMD Ryzen 9 5950X 16-Core Processor", cpu_cores=16, cpu_threads=32,
        cpu_temp_c=63.0, cpu_load_pct=27.0, cpu_clock_mhz=4325.0,
        gpu_name="NVIDIA GeForce RTX 2070 SUPER", gpu_temp_c=52.0, gpu_load_pct=34.0,
        gpu_clock_mhz=1875.0, gpu_mem_used_mb=2345.0, gpu_mem_total_mb=8192.0,
        ram_total_gb=31.2, ram_used_gb=13.1, ram_available_gb=18.1, ram_percent=42.0,
        net_rx_bps=1_250_000.0, net_tx_bps=183_000.0, net_interface="WLAN",
    ), 0.0)
    st.apply_media_update(1, MediaState(
        available=True, player="Spotify", title="Charlie's Inferno",
        artist="That Handsome Devil", album="Life is Hard", playback_status="Playing",
        position_s=2.0, length_s=224.0, can_control=True), None, 1.0)
    content = ContentSnapshot(
        weather={"home": _weather()},
        feeds={"bbc": _feed("bbc", "BBC News"), "hn": _feed("hn", "Hacker News"), "verge": _feed("verge", "The Verge")},
    )
    st.apply_content_update(ContentUpdate(1, content, None, 1.0), 1.0)
    for i in range(30):
        st.tick(i * 0.05, 0.05)
    return st


def _check_regions(regions, inset=4):
    assert 0 < len(regions) <= 20
    for r in regions:
        rc = r.rect
        assert rc.x - inset >= 0 and rc.y - inset >= 0
        assert rc.x - inset + rc.w <= 1016 and rc.y - inset + rc.h <= 592


# ---------------------------------------------------------------------------
# Parsing + content service
# ---------------------------------------------------------------------------

def test_metno_parser_extracts_current_hourly_and_daily():
    payload = {
        "properties": {
            "meta": {"updated_at": "2027-01-01T05:20:22Z"},
            "timeseries": [
                {"time": "2027-01-01T06:00:00Z", "data": {
                    "instant": {"details": {"air_temperature": -0.6, "relative_humidity": 82.7,
                                            "wind_speed": 2.2, "wind_from_direction": 341.2,
                                            "air_pressure_at_sea_level": 1025.1, "cloud_area_fraction": 0.0}},
                    "next_1_hours": {"summary": {"symbol_code": "clearsky_night"}, "details": {"precipitation_amount": 0.0}}}},
                {"time": "2027-01-01T12:00:00Z", "data": {
                    "instant": {"details": {"air_temperature": 3.2}},
                    "next_1_hours": {"summary": {"symbol_code": "partlycloudy_day"}, "details": {"precipitation_amount": 0.4}}}},
                {"time": "2027-01-02T12:00:00Z", "data": {
                    "instant": {"details": {"air_temperature": 4.0}},
                    "next_1_hours": {"summary": {"symbol_code": "rain"}, "details": {"precipitation_amount": 1.5}}}},
            ],
        }
    }
    snap = parse_metno(payload, {"id": "home", "name": "Test", "lat": 40.7, "lon": -74.0, "units": "metric"})
    assert snap.temp_c == -0.6 and snap.symbol == "clearsky_night"
    assert snap.humidity == 82.7 and snap.wind_speed_ms == 2.2 and snap.wind_dir_deg == 341.2
    assert snap.pressure_hpa == 1025.1 and snap.cloud_pct == 0.0
    assert snap.high_c == 3.2 and snap.low_c == -0.6
    assert len(snap.hourly) == 3 and snap.hourly[1].precip_mm == 0.4
    assert len(snap.daily) == 2 and snap.daily[1].symbol == "rain" and snap.daily[1].temp_min_c == 4.0
    assert snap.updated_iso == "2027-01-01T05:20:22Z"
    with pytest.raises(ValueError):
        parse_metno({"properties": {"timeseries": []}}, {"id": "x"})


def test_rss_and_atom_parsers_clean_html_and_hn_metadata():
    rss = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
      <item><title><![CDATA[Big <story> &amp; more]]></title>
        <link>https://example.com/a</link>
        <description><![CDATA[<p>Hello <b>world</b></p>]]></description>
        <pubDate>Fri, 01 Jan 2027 05:00:00 GMT</pubDate></item>
      <item><title>Duplicate</title><link>https://example.com/b</link></item>
      <item><title>Duplicate</title><link>https://example.com/c</link></item>
      <item><title>HN item</title><link>https://example.com/d</link>
        <description><![CDATA[<p>Article URL: https://example.com/d</p><p>Comments URL: https://news.ycombinator.com/item?id=1</p>]]></description></item>
    </channel></rss>"""
    snap = parse_feed(rss, {"id": "s", "name": "My Feed", "url": "https://example.com/rss"})
    assert snap.name == "My Feed" and len(snap.items) == 3
    assert snap.items[0].title == "Big <story> & more"
    assert snap.items[0].summary == "Hello world"
    assert snap.items[0].link == "https://example.com/a"
    assert snap.items[0].published_ts > 0
    assert snap.items[2].summary == ""
    atom = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
      <title>Atom Feed</title>
      <entry><title>Atom story</title><link rel="alternate" href="https://example.org/atom"/>
        <updated>2027-01-01T05:00:00Z</updated><summary>Atom summary</summary></entry>
    </feed>"""
    asnap = parse_feed(atom, {"id": "a", "name": "Atom", "url": "https://example.org/feed.xml"})
    assert len(asnap.items) == 1
    assert asnap.items[0].title == "Atom story" and asnap.items[0].link == "https://example.org/atom"
    assert asnap.items[0].summary == "Atom summary" and asnap.items[0].published_ts > 0
    with pytest.raises(Exception):
        parse_feed(b"<rss><channel></channel></rss>", {"id": "x", "name": "x", "url": "https://example.com"})


class _FakeProvider(ContentProvider):
    def __init__(self, cache=None):
        self.weather_calls = 0
        self.feed_calls = 0
        self.fail_weather = False
        self.fail_feed = False
        self.cache = cache
        self.stored: list[ContentSnapshot] = []

    def load_cache(self):
        return self.cache

    def store_cache(self, content):
        self.stored.append(content)

    def fetch_weather(self, location):
        self.weather_calls += 1
        if self.fail_weather:
            raise RuntimeError("offline")
        return WeatherSnapshot(
            temp_c=4.2, symbol="cloudy", humidity=60.0, wind_speed_ms=2.0,
            high_c=5.0, low_c=1.0,
            hourly=(HourForecast("2027-01-01T18:00:00Z", 4.2, "cloudy", 0.0),),
            daily=(DayForecast("2027-01-01", 1.0, 5.0, "cloudy", 0.0),),
            updated_iso="2027-01-01T17:00:00Z",
        )

    def fetch_feed(self, source):
        self.feed_calls += 1
        if self.fail_feed:
            raise RuntimeError("feed down")
        return FeedSnapshot(items=(FeedItem(title=f"{source['name']} headline", link="https://example.com/x",
                                             source=source["name"], summary="s"),))


def _raw_content():
    return {
        "refresh": {"weather_minutes": 20, "feeds_minutes": 10},
        "weather": {"locations": [{"id": "home", "name": "New York", "lat": 40.7185, "lon": -74.0025, "units": "metric"}]},
        "feeds": {"sources": [{"id": "bbc", "name": "BBC News", "url": "https://feeds.bbci.co.uk/news/rss.xml"}]},
    }


def test_content_service_publishes_snapshots_and_caches():
    prov = _FakeProvider()
    svc = ContentService(prov, _raw_content())
    initial = svc.latest()
    assert initial.content.weather["home"].name == "New York"
    assert initial.content.feeds["bbc"].name == "BBC News"
    svc.start()
    try:
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            upd = svc.latest()
            w = upd.content.weather.get("home")
            f = upd.content.feeds.get("bbc")
            if w and w.temp_c == 4.2 and f and f.items and upd.error is None:
                break
            time.sleep(0.02)
        upd = svc.latest()
        assert upd.content.weather["home"].temp_c == 4.2
        assert upd.content.feeds["bbc"].items[0].title == "BBC News headline"
        assert upd.error is None and prov.stored
    finally:
        svc.stop()


def test_content_service_keeps_cached_data_on_refresh_failure():
    cached = ContentSnapshot(
        weather={"home": WeatherSnapshot(temp_c=3.3, symbol="snow", hourly=(HourForecast("x", 3.3, "snow", 1.0),))},
        feeds={"bbc": FeedSnapshot(items=(FeedItem(title="Old cached story", link="https://example.com/old"),))},
    )
    prov = _FakeProvider(cache=cached)
    prov.fail_weather = True
    prov.fail_feed = True
    svc = ContentService(prov, _raw_content())
    assert svc.latest().content.weather["home"].stale is True
    svc.start()
    try:
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            upd = svc.latest()
            if upd.error and upd.content.weather["home"].error and upd.content.feeds["bbc"].error:
                break
            time.sleep(0.02)
        upd = svc.latest()
        w = upd.content.weather["home"]
        f = upd.content.feeds["bbc"]
        assert w.temp_c == 3.3 and w.stale is True and "offline" in (w.error or "")
        assert w.name == "New York" and w.units == "metric"
        assert f.items[0].title == "Old cached story" and f.stale is True and "feed down" in (f.error or "")
        assert upd.error and "New York" in upd.error and "BBC News" in upd.error
    finally:
        svc.stop()


def test_content_cache_roundtrip_and_normalization(tmp_path):
    content = ContentSnapshot(weather={"home": _weather()}, feeds={"bbc": _feed()})
    data = content_to_dict(content)
    restored = content_from_dict(data)
    assert restored is not None
    assert restored.weather["home"].temp_c == 5.0 and restored.weather["home"].hourly[1].symbol == "partlycloudy_day"
    assert restored.feeds["bbc"].items[0].link == "https://example.com/bbc/0"
    prov = LinuxContentProvider(cache_path=tmp_path / "content.json")
    prov.store_cache(content)
    loaded = prov.load_cache()
    assert loaded is not None and loaded.weather["home"].daily[0].temp_max_c == 5.0
    (tmp_path / "bad.json").write_text("{not json")
    assert LinuxContentProvider(cache_path=tmp_path / "bad.json").load_cache() is None

    raw = _raw_content()
    norm = normalize_content_config(raw)
    assert norm["locations"][0]["id"] == "home" and norm["sources"][0]["id"] == "bbc"
    assert normalize_content_config(norm) == norm
    assert normalize_content_config({})["locations"] == []


def test_config_validates_content_block_and_live_flip(tmp_path):
    raw = json.loads(MAIN.read_text())
    assert load_config(MAIN).live_flip is True
    raw2 = copy.deepcopy(raw)
    raw2["render"]["live_flip"] = False
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps(raw2))
    assert load_config(p).live_flip is False
    for mutate, match in (
        (lambda r: r["content"]["weather"]["locations"][0].__setitem__("lat", 200), "out-of-range"),
        (lambda r: r["content"]["weather"]["locations"][0].__setitem__("units", "kelvin"), "units"),
        (lambda r: r["content"]["feeds"]["sources"][0].__setitem__("url", "ftp://example.com/x"), "http"),
    ):
        bad = copy.deepcopy(raw)
        mutate(bad)
        p.write_text(json.dumps(bad))
        with pytest.raises(ValueError, match=match):
            load_config(p)


# ---------------------------------------------------------------------------
# Tiles, details and editor
# ---------------------------------------------------------------------------

def _surface():
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    return surf, cairo.Context(surf)


def test_weather_and_rss_tiles_render_every_variant_and_alt_face():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    surf, ctx = _surface()
    for kind in ("weather", "rss"):
        for cols, rows in ((1, 1), (1, 2), (2, 2), (3, 2), (4, 2)):
            spec = TileSpec(id=f"{kind}-{cols}x{rows}", type=kind, col=0, row=0, cols=cols, rows=rows,
                            options={"location": "home", "source": "bbc"})
            tile = create_tile(spec, cfg.grid, cfg)
            assert tile.variant() in ("small", "tall", "medium", "wide")
            draw_tile_face(ctx, tile, st, 3.0, alt=False)
            draw_tile_face(ctx, tile, st, 3.0, alt=True)
            _check_regions(tile.regions())


def test_weather_tile_handles_missing_and_imperial_units():
    load_fonts()
    cfg = load_config(MAIN)
    st = DashboardState(cfg, started_mono=0.0)  # no content yet
    surf, ctx = _surface()
    spec = TileSpec(id="w", type="weather", col=0, row=0, cols=2, rows=2,
                    options={"location": "home", "units": "imperial"})
    tile = create_tile(spec, cfg.grid, cfg)
    draw_tile_face(ctx, tile, st, 1.0, alt=False)  # loading placeholder
    draw_tile_face(ctx, tile, st, 1.0, alt=True)
    st.apply_content_update(ContentUpdate(1, ContentSnapshot(weather={"home": _weather()}), None, 1.0), 1.0)
    draw_tile_face(ctx, tile, st, 2.0, alt=False)
    draw_tile_face(ctx, tile, st, 2.0, alt=True)
    from wigimod.ui.weather_art import temp_text, wind_text
    assert temp_text(0.0, "metric") == "0°"
    assert temp_text(-0.2, "metric") == "0°"
    assert temp_text(0.0, "imperial") == "32°F" or temp_text(0.0, "imperial") == "32°"
    assert temp_text(10.0, "imperial", unit=True) == "50°F"
    assert "mph" in wind_text(10.0, "imperial") and "km/h" in wind_text(10.0, "metric")


def test_weather_and_rss_detail_views_render_and_handle_taps():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    surf, ctx = _surface()
    wspec = TileSpec(id="w", type="weather", col=0, row=0, cols=2, rows=2, options={"location": "home"})
    wtile = create_tile(wspec, cfg.grid, cfg)
    wd = create_detail(wtile, cfg, st, 1)
    _check_regions(wd.regions)
    wd.frame(ctx, st, 4.0, set())
    br = wd.base_rect
    assert wd.handle_tap(br.right - 200, br.y + 30, st) == "refresh_content"
    assert wd.handle_tap(br.x + 40, br.y + 36, st) == "back"
    assert wd.handle_tap(br.right - 40, br.y + 36, st) == "toggle_fps"

    rspec = TileSpec(id="r", type="rss", col=2, row=0, cols=2, rows=2, options={"source": "bbc"})
    rtile = create_tile(rspec, cfg.grid, cfg)
    rd = create_detail(rtile, cfg, st, 2)
    _check_regions(rd.regions)
    rd.frame(ctx, st, 4.0, set())
    rbr = rd.base_rect
    assert rd.handle_tap(rbr.right - 200, rbr.y + 30, st) == "refresh_content"
    x0, w, top, row_h = rd._rows_geometry()
    act = rd.handle_tap(x0 + 90, top + 10, st)
    assert act is not None and act.startswith("browse_url https://example.com/bbc/0")
    prev_r, next_r = rd._nav_rects()
    rd.handle_tap(next_r.x + 10, next_r.y + 10, st)
    assert rd.page == 1
    rd.handle_tap(prev_r.x + 10, prev_r.y + 10, st)
    assert rd.page == 0

    # Empty/error feeds still render a clean placeholder.
    st.apply_content_update(ContentUpdate(2, ContentSnapshot(weather={"home": _weather()}, feeds={
        "bbc": FeedSnapshot(source_id="bbc", name="BBC News", url="https://example.com/rss", error="timeout", stale=True),
    }), "BBC News: timeout", 2.0), 2.0)
    rd.frame(ctx, st, 5.0, set())
    wst = _state(cfg)
    wst.apply_content_update(ContentUpdate(2, ContentSnapshot(weather={"home": WeatherSnapshot(location_id="home", name="NY", error="offline")}, feeds={}), "offline", 2.0), 2.0)
    wd.frame(ctx, wst, 5.0, set())
    assert wd.handle_tap(br.right - 200, br.y + 30, wst) == "refresh_content"


def test_engine_content_refresh_and_open_url_dispatch():
    load_fonts()
    cfg = load_config(MAIN)
    calls = []

    class FakeContent:
        def refresh(self):
            calls.append("refresh")

        def latest(self):
            return ContentUpdate(0, ContentSnapshot(), None, 0.0)

    class FakeMedia:
        def latest(self):
            return 0, MediaState(), None

    eng = Engine(cfg, _state(cfg), VirtualDisplay(), NullInput(), content_service=FakeContent())
    eng._dispatch_detail_action("refresh_content")
    assert calls == ["refresh"]
    opened = []
    eng._open_url_async = lambda url: opened.append(url)
    eng._dispatch_detail_action("open_url https://example.com/story")
    assert opened == ["https://example.com/story"]
    eng._open_url_async("javascript:alert(1)")  # ignored by the real method's scheme check
    # Poll path merges content into state.
    eng._poll_services(1.0)
    assert eng.state.content is not None


def test_editor_gallery_and_options_cover_weather_rss_and_clock():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    raw = json.loads(MAIN.read_text())
    raw["pages"][0]["tiles"] = []
    raw["pages"][0]["unpinned"] = []
    ed = EditorSession(raw, 0, cfg, st, lambda r, i: None)
    kinds = [it.get("tile") for it in ed._gallery_items() if it["kind"] == "template"]
    assert "weather" in kinds and "rss" in kinds
    assert ed.add_template("weather") is True
    assert ed.add_template("rss") is True
    w = next(t for t in ed.tiles if t["type"] == "weather")
    r = next(t for t in ed.tiles if t["type"] == "rss")
    assert w["options"]["location"] == "home"
    assert r["options"]["source"] == "bbc"
    # Option badges exist for weather/rss/clock tiles.
    assert any(k == "options" for k, _, _ in ed._button_rects(w))
    assert any(k == "options" for k, _, _ in ed._button_rects(r))
    ed.options_tile = w["id"]
    ed.modal = "options"
    items = ed._option_items(w)
    assert any(it["key"] == "location" and it["value"] == "home" for it in items)
    assert any(it["key"] == "units" and it["value"] == "imperial" for it in items)
    px, py, pw, ph, pitems = ed._options_panel()
    imp = next(it for it in pitems if it.get("key") == "units" and it.get("value") == "imperial")
    idx = pitems.index(imp)
    cw, chh, gap = 356, 72, 12
    cx = px + 28 + (idx % 2) * (cw + gap)
    cy = py + 72 + (idx // 2) * (chh + 12)
    ed._modal_down(cx + 10, cy + 10, 0.0)
    assert w["options"]["units"] == "imperial" and ed.modal is None
    ed.modal = "options"; ed.options_tile = r["id"]
    pitems = ed._options_panel()[4]
    hn = next(it for it in pitems if it["key"] == "source" and it["value"] == "hn")
    idx = pitems.index(hn)
    cw, chh, gap = 356, 72, 12
    ed._modal_down(px + 28 + (idx % 2) * (cw + gap) + 10, py + 72 + (idx // 2) * (chh + 12) + 10, 0.0)
    assert r["options"]["source"] == "hn"
    # Sun to night clock option
    clock_raw = {"id": "c", "type": "clock", "col": 4, "row": 0, "cols": 1, "rows": 2}
    ed.tiles = [w, r, clock_raw]
    ed.rebuild()
    ed.modal = "options"; ed.options_tile = "c"
    pitems = ed._options_panel()[4]
    twelve = next(it for it in pitems if it.get("key") == "hour12" and it.get("value") is True)
    idx = pitems.index(twelve)
    px, py, pw, ph, _ = ed._options_panel()
    ed._modal_down(px + 28 + (idx % 2) * (cw + gap) + 10, py + 72 + (idx // 2) * (chh + 12) + 10, 0.0)
    assert next(t for t in ed.tiles if t["id"] == "c")["options"]["hour12"] is True
    # Render editor with options modal open.
    ed.modal = "options"; ed.options_tile = w["id"]
    surf, ctx = _surface()
    ed.frame(ctx, st, 2.0, set(), page_idx=0, page_count=3)
    # Edit mode hit-testing finds the options badge and opens the modal.
    ed.modal = None
    bx, by = next(((bx, by) for k, bx, by in ed._button_rects(w) if k == "options"))
    ed._down(bx + 12, by + 12, 0.0)
    assert ed.modal == "options" and ed.options_tile == w["id"]


def test_world_page_renders_and_weather_and_rss_are_reachable():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    view = DashboardView(cfg.pages[2], cfg, st)
    _check_regions(view.regions)
    surf, ctx = _surface()
    view.frame(ctx, st, 2.0, set(), page_idx=2, page_count=len(cfg.pages))
    assert {t.type_name for t in view.tiles} >= {"weather", "rss", "clock"}
    # Tapping the weather tile opens its detail; tapping BBC opens the story list.
    w = next(t for t in view.tiles if t.type_name == "weather")
    r = next(t for t in view.tiles if t.type_name == "rss")
    surf2, ctx2 = _surface()
    tile = create_tile(w.spec, cfg.grid, cfg)
    detail = create_detail(tile, cfg, st, 3)
    detail.frame(ctx2, st, 2.0, set())
    assert detail.tile_type == "weather"
    rtile = create_tile(r.spec, cfg.grid, cfg)
    rdetail = create_detail(rtile, cfg, st, 4)
    rdetail.frame(ctx2, st, 2.0, set())
    assert rdetail.tile_type == "rss" and rdetail.page == 0


def test_status_bar_margins_match_tile_grid():
    from wigimod.ui.statusbar import status_action
    cfg = load_config(MAIN)
    assert status_action(30, 13, cfg, 3) == "edit"
    assert status_action(512, 13, cfg, 3) == "page_next"
    assert status_action(980, 13, cfg, 3) == "toggle_fps"
    assert status_action(130, 13, cfg, 3) is None
