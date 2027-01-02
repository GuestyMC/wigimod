import json
import time
from pathlib import Path

import cairo
import numpy as np
import pytest

from wigimod.backends.linux.webpage_loader import WebKitPageLoader
from wigimod.core.engine import Engine, NullInput
from wigimod.core.geometry import load_config
from wigimod.core.state import DashboardState
from wigimod.platforms.browser import PageLoader, PageSnapshot
from wigimod.platforms.input import InputEvent, TouchSample
from wigimod.platforms.virtual import VirtualDisplay
from wigimod.ui.browser import BrowserView, IE_BLUE
from wigimod.ui.text import load_fonts

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "config" / "dashboard.default.json"


class FakeLoader(PageLoader):
    def __init__(self, auto_ready: bool = False):
        self.requests: list[tuple[str, bool, int]] = []
        self.states: dict[str, PageSnapshot] = {}
        self.rid = 0
        self.auto_ready = auto_ready
        self.ready_factory = None

    def request(self, url: str, *, force: bool = False) -> int:
        self.rid += 1
        self.requests.append((url, force, self.rid))
        if self.auto_ready and self.ready_factory is not None:
            self.states[url] = self.ready_factory(url, self.rid)
        else:
            self.states[url] = PageSnapshot(url, "loading", self.rid)
        return self.rid

    def latest(self, url: str):
        return self.states.get(url)

    def complete(self, url: str, snap: PageSnapshot):
        self.states[url] = snap


def _image_bytes(w: int, h: int, top_rgb=(20, 120, 200), bottom_rgb=(240, 240, 240), split=0.5):
    arr = np.zeros((h, w, 4), dtype=np.uint8)
    split_row = int(h * split)
    r, g, b = top_rgb
    arr[:split_row, :, 0] = b
    arr[:split_row, :, 1] = g
    arr[:split_row, :, 2] = r
    arr[:split_row, :, 3] = 255
    r, g, b = bottom_rgb
    arr[split_row:, :, 0] = b
    arr[split_row:, :, 1] = g
    arr[split_row:, :, 2] = r
    arr[split_row:, :, 3] = 255
    return arr.tobytes()


def _ctx():
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 1024, 600)
    return surf, cairo.Context(surf)


def _pixels(surf):
    surf.flush()
    return np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(600, surf.get_stride() // 4, 4)


def _key_rect(view, kid):
    for k, label, kind, rect in view._key_rects:
        if k == kid:
            return rect
    raise AssertionError(f"key {kid!r} not found")


def _tap_key(view, state, kid):
    r = _key_rect(view, kid)
    view.handle_tap(r.x + r.w / 2, r.y + r.h / 2, state)


def _state(cfg):
    st = DashboardState(cfg, started_mono=0.0)
    return st


def test_browser_view_loading_ready_scroll_and_chrome():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    url = "https://example.com/news/story"
    st = _state(cfg)
    view = BrowserView(url, cfg, st, 1, loader)
    assert view.key == "browser:1" and view.raw_touch is True
    assert view.regions[0].rect.x - cfg.active_inset >= 0
    surf, ctx = _ctx()
    # First frame starts the launch splash; advance past it to see the loading page.
    view.frame(ctx, st, 1.0, set())
    view.frame(ctx, st, 1.6, set())
    assert loader.requests and loader.requests[0][0] == url and loader.requests[0][1] is False
    # Complete with a tall webpage image.
    data = _image_bytes(1016, 1400, split=0.15)
    loader.complete(url, PageSnapshot(url, "ready", 1, 1016, 1400, data))
    view.frame(ctx, st, 1.7, set())
    assert view._surface is not None and view._max_scroll == pytest.approx(1400 - view._content.h)
    # Bottom app bar is dark; address field is slightly lighter; page shows above it.
    arr = _pixels(surf)
    bar_px = arr[view._bar.y + 4, view._bar.x + 200]
    assert int(bar_px[:3].max()) < 60
    addr_px = arr[view._address_rect.y + 6, view._address_rect.right - 20]
    assert 35 < int(addr_px[0]) < 80 and int(addr_px[0]) == int(addr_px[2])
    content_px = arr[view._content.y + 20, view._content.x + 400]
    # Synthetic top region is RGB (20,120,200) -> BGRX (200,120,20,255)
    assert int(content_px[0]) > 150 and int(content_px[2]) < 80
    # Drag upward to scroll down the page.
    c = view._content
    t = 2.0
    view.on_sample(TouchSample("down", c.x + 200, c.y + 420, t), t)
    for i in range(1, 12):
        view.on_sample(TouchSample("down", c.x + 200, c.y + 420 - i * 22, t + i * 0.016), t + i * 0.016)
    view.on_sample(TouchSample("up", c.x + 200, c.y + 420 - 11 * 22, t + 0.2), t + 0.2)
    view.frame(ctx, st, t + 0.25, set())
    assert view._target > 200 and view._scroll > 0
    # Bottom of the screenshot is now visible in the content region.
    arr = _pixels(surf)
    bot_px = arr[view._content.y + 20, view._content.x + 400]
    assert int(bot_px[0]) > 180 and int(bot_px[1]) > 180 and int(bot_px[2]) > 180
    # Back/Forward are disabled at the start of history (like a real browser).
    bx, by = view._back_rect.x + 20, view._back_rect.y + 20
    assert view.handle_tap(bx, by, None) is None
    view.on_sample(TouchSample("down", bx, by, 3.0), 3.0)
    view.on_sample(TouchSample("up", bx, by, 3.1), 3.1)
    assert view.take_action() is None
    view.on_sample(TouchSample("down", c.x + 100, c.y + 200, 4.0), 4.0)
    view.on_sample(TouchSample("up", c.x + 220, c.y + 202, 4.15), 4.15)
    assert view.take_action() is None
    # Refresh control reloads with force=True.
    before = len(loader.requests)
    rx, ry = view._refresh_btn_rect.x + 20, view._refresh_btn_rect.y + 20
    view.on_sample(TouchSample("down", rx, ry, 5.0), 5.0)
    view.on_sample(TouchSample("up", rx, ry, 5.05), 5.05)
    assert len(loader.requests) == before + 1 and loader.requests[-1][1] is True


def test_browser_view_error_state_and_retry_button():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    url = "https://offline.example/story"
    st = _state(cfg)
    view = BrowserView(url, cfg, st, 2, loader)
    surf, ctx = _ctx()
    loader.complete(url, PageSnapshot(url, "error", 1, error="Could not load the page"))
    view.frame(ctx, st, 1.0, set())
    view.frame(ctx, st, 1.6, set())
    rr = view._retry_rect()
    before = len(loader.requests)
    assert view.handle_tap(rr.x + 10, rr.y + 10, st) is None
    assert len(loader.requests) == before + 1 and loader.requests[-1][1] is True
    # Missing browser engine reports a clean error instead of raising.
    v2 = BrowserView("https://example.com", cfg, st, 3, None)
    v2.frame(ctx, st, 1.0, set())
    v2.frame(ctx, st, 1.6, set())
    assert v2._state.status == "error"


def test_browser_opened_from_rss_detail_and_back_stack():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    eng = Engine(cfg, _state(cfg), VirtualDisplay(), NullInput(), browser_loader=loader)
    world_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "world")
    eng._show_dashboard(world_idx, 4)
    news = next(t for t in cfg.pages[world_idx].tiles if t.type == "rss")
    eng._handle_event(InputEvent("tap", news.rect(cfg.grid).x + 40, news.rect(cfg.grid).y + 40, 0, 0), 1.0)
    assert eng.detail is not None and eng.detail.tile_type == "rss"
    rss_detail = eng.detail
    x0, w, top, row_h = rss_detail._rows_geometry()
    url = "https://example.com/story-1"
    # With no content loaded in this test, inject a feed snapshot with three stories.
    from wigimod.platforms.content import ContentSnapshot, ContentUpdate, FeedSnapshot, FeedItem
    items = (
        FeedItem(title="Story one", link=url, source="BBC News"),
        FeedItem(title="Story two", link="https://example.com/story-2", source="BBC News"),
        FeedItem(title="Story three", link="https://example.com/story-3", source="BBC News"),
    )
    eng.state.apply_content_update(ContentUpdate(1, ContentSnapshot(feeds={
        "bbc": FeedSnapshot(source_id="bbc", name="BBC News", url="https://example.com/rss", items=items)}), None, 1.0), 1.0)
    eng._handle_event(InputEvent("tap", x0 + 80, top + 10, 0, 0), 2.0)
    assert isinstance(eng.detail, BrowserView)
    view = eng.detail
    assert eng._current_scene_id.startswith("browser:")
    assert loader.requests and loader.requests[-1][0] == url
    assert eng.detail.plan(2).slot == 1
    # The browser opens the tapped story plus the rest of the feed as tabs.
    assert [t["url"] for t in view._tabs] == [
        url, "https://example.com/story-2", "https://example.com/story-3"]
    assert [t["title"] for t in view._tabs] == ["Story one", "Story two", "Story three"]
    # Back from the browser returns to the RSS story list, then back to the dashboard.
    back_x = eng.detail._back_rect.x + 20
    back_y = eng.detail._back_rect.y + 20
    eng._handle_event(InputEvent("tap", back_x, back_y, 0, 0), 3.0)
    assert eng.detail is rss_detail and eng.detail.tile_type == "rss"
    eng._handle_event(InputEvent("swipe_right", 500, 300, 500, 300), 4.0)
    assert eng.detail is None and eng.page_idx == world_idx


def test_browser_tabs_gallery_switch_through_engine_touch():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    eng = Engine(cfg, _state(cfg), VirtualDisplay(), NullInput(), browser_loader=loader)
    world_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "world")
    eng._show_dashboard(world_idx, 4)
    news = next(t for t in cfg.pages[world_idx].tiles if t.type == "rss")
    eng._handle_event(InputEvent("tap", news.rect(cfg.grid).x + 40, news.rect(cfg.grid).y + 40, 0, 0), 1.0)
    rss_detail = eng.detail
    x0, w, top, row_h = rss_detail._rows_geometry()
    from wigimod.platforms.content import ContentSnapshot, ContentUpdate, FeedSnapshot, FeedItem
    items = (
        FeedItem(title="Story one", link="https://example.com/story-1", source="BBC News"),
        FeedItem(title="Story two", link="https://example.com/story-2", source="BBC News"),
        FeedItem(title="Story three", link="https://example.com/story-3", source="BBC News"),
    )
    eng.state.apply_content_update(ContentUpdate(1, ContentSnapshot(feeds={
        "bbc": FeedSnapshot(source_id="bbc", name="BBC News", url="https://example.com/rss", items=items)}), None, 1.0), 1.0)
    eng._handle_event(InputEvent("tap", x0 + 80, top + 10, 0, 0), 2.0)
    view = eng.detail
    assert isinstance(view, BrowserView) and len(view._tabs) == 3
    # Tap the Tabs app-bar button with raw touch.
    tb = view._tabs_btn_rect
    cx, cy = tb.x + tb.w / 2, tb.y + tb.h / 2
    eng.input._offer(TouchSample("down", cx, cy, 2.10)); eng._drain_input(2.10)
    eng.input._offer(TouchSample("up", cx, cy, 2.16)); eng._drain_input(2.16)
    assert view._tabs_open
    surf, ctx = _ctx()
    for i in range(12):
        view.frame(ctx, eng.state, 2.2 + i / 60.0, set())
    assert view._tabs_anim > 0.35
    cards = view._tab_card_rects()
    card = cards[1][1]
    sx, sy = card.x + card.w / 2, card.y + card.h / 2 - 8
    eng.input._offer(TouchSample("down", sx, sy, 3.0)); eng._drain_input(3.0)
    eng.input._offer(TouchSample("up", sx, sy, 3.06)); eng._drain_input(3.06)
    assert not view._tabs_open and view._active_tab == 1
    assert view.url == "https://example.com/story-2"
    assert loader.requests[-1][0] == "https://example.com/story-2" and loader.requests[-1][1] is False
    # Back returns to the RSS detail and preserves the browser tab list stack.
    back = view._back_rect
    eng.input._offer(TouchSample("down", back.x + 20, back.y + 20, 4.0)); eng._drain_input(4.0)
    eng.input._offer(TouchSample("up", back.x + 20, back.y + 20, 4.06)); eng._drain_input(4.06)
    assert eng.detail is rss_detail and eng.detail.tile_type == "rss"


def test_browser_raw_touch_back_button_through_engine():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), browser_loader=loader)
    world_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "world")
    eng._show_dashboard(world_idx, 4)
    eng._open_browser("https://example.com/a")
    view = eng.detail
    assert isinstance(view, BrowserView)
    bx, by = view._back_rect.x + 20, view._back_rect.y + 20
    eng.input._offer(TouchSample("down", bx, by, 10.0))
    eng._drain_input(10.0)
    assert isinstance(eng.detail, BrowserView)
    eng.input._offer(TouchSample("up", bx, by, 10.05))
    eng._drain_input(10.05)
    assert eng.detail is None and eng.page_idx == world_idx


def test_webkit_loader_decode_cache_and_invalid_url(tmp_path):
    from PIL import Image
    png = tmp_path / "x.png"
    Image.new("RGB", (8, 6), (10, 20, 30)).save(png)
    loader = WebKitPageLoader(width=8, height=6, cache_dir=tmp_path / "cache")
    data, w, h = loader._decode_png(png)
    assert (w, h) == (8, 6) and len(data) == 8 * 6 * 4
    assert tuple(data[0:4]) == (30, 20, 10, 255)
    rid = loader.request("javascript:alert(1)")
    snap = loader.latest("javascript:alert(1)")
    assert snap is not None and snap.status == "error" and rid > 0
    # Disk cache roundtrip avoids launching WebKit.
    loader._store_disk_cache("https://example.com/x", 8, 6, data)
    cached = loader._load_disk_cache("https://example.com/x")
    assert cached is not None and cached.status == "ready" and cached.data == data
    fields = ((12.5, 20.0, 200.0, 32.0),)
    loader._store_disk_cache("https://example.com/y", 8, 6, data, fields)
    cached = loader._load_disk_cache("https://example.com/y")
    assert cached is not None and cached.fields == fields
    # Old cache metadata without field hit-boxes is treated as a cache miss.
    import hashlib
    old_key = hashlib.sha1("https://example.com/old".encode()).hexdigest()
    (tmp_path / "cache" / f"{old_key}.bgrx").write_bytes(data)
    (tmp_path / "cache" / f"{old_key}.json").write_text(json.dumps({
        "url": "https://example.com/old", "w": 8, "h": 6, "ts": time.time(),
    }))
    assert loader._load_disk_cache("https://example.com/old") is None
    loader.close()


class _FakePlaywrightPage:
    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.closed = False
        self.gotos = []
        self.evaluations = []

    def is_closed(self):
        return self.closed

    def goto(self, url, **kwargs):
        self.gotos.append((url, kwargs))

    def evaluate(self, expression):
        self.evaluations.append(expression)
        if expression == "document.readyState":
            return "complete"
        return [[12.5, 20.0, 80.0, 24.0], [1.0, 2.0, 2.0, 2.0]]

    def wait_for_timeout(self, ms):
        pass

    def screenshot(self, **kwargs):
        import io
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (self.width, self.height), (10, 20, 30)).save(buf, "PNG")
        return buf.getvalue()

    def close(self):
        self.closed = True


class _FakePlaywrightContext:
    def __init__(self, width, height):
        self.page = _FakePlaywrightPage(width, height)
        self.pages = [self.page]
        self.closed = False

    def close(self):
        self.closed = True
        self.page.close()


class _FakePlaywright:
    def __init__(self, width, height):
        self.launches = []
        self.stopped = False
        self.context = None
        outer = self

        class _WebKit:
            def launch_persistent_context(self, **kwargs):
                outer.launches.append(kwargs)
                outer.context = _FakePlaywrightContext(width, height)
                return outer.context

        self.webkit = _WebKit()

    def stop(self):
        self.stopped = True


def test_webkit_loader_uses_one_persistent_context_and_reuses_page(tmp_path):
    import time
    fake = _FakePlaywright(32, 24)
    loader = WebKitPageLoader(width=32, height=24, timeout=2.0, cache_dir=tmp_path / "cache")
    loader._start_playwright = lambda: fake
    try:
        loader.request("https://example.com/a")
        deadline = time.time() + 2.0
        while time.time() < deadline:
            snap = loader.latest("https://example.com/a")
            if snap is not None and snap.status == "ready":
                break
            time.sleep(0.01)
        assert snap is not None and snap.status == "ready"
        assert snap.fields == ((12.5, 20.0, 80.0, 24.0),)
        assert snap.width == 32 and snap.height == 24
        # Second URL reuses the same persistent context and page.
        loader.request("https://example.com/b")
        deadline = time.time() + 2.0
        while time.time() < deadline:
            snap2 = loader.latest("https://example.com/b")
            if snap2 is not None and snap2.status == "ready":
                break
            time.sleep(0.01)
        assert snap2 is not None and snap2.status == "ready"
        assert len(fake.launches) == 1
        launch = fake.launches[0]
        assert launch["headless"] is True
        assert launch["viewport"] == {"width": 32, "height": 24}
        assert launch["device_scale_factor"] == 1
        assert Path(launch["user_data_dir"]) == tmp_path / "webkit-profile"
        assert Path(launch["user_data_dir"]).is_dir()
        assert [u for u, _ in fake.context.page.gotos] == [
            "https://example.com/a", "https://example.com/b"]
        # Both pages are in the disk cache with WebKit field metadata.
        cached = loader._load_disk_cache("https://example.com/a")
        assert cached is not None and cached.fields == snap.fields
        # A ready page is reused without navigating again (unless forced).
        calls = len(fake.context.page.gotos)
        loader.request("https://example.com/a")
        time.sleep(0.05)
        assert len(fake.context.page.gotos) == calls
        # Old engine/cache metadata is ignored.
        import hashlib
        old_key = hashlib.sha1("https://example.com/old".encode()).hexdigest()
        (tmp_path / "cache" / f"{old_key}.bgrx").write_bytes(snap.data)
        (tmp_path / "cache" / f"{old_key}.json").write_text(json.dumps({
            "engine": "other", "url": "https://example.com/old", "w": 32, "h": 24,
            "ts": time.time(), "fields": [[1, 2, 30, 20]],
        }))
        assert loader._load_disk_cache("https://example.com/old") is None
    finally:
        loader.close()
    assert fake.context.closed and fake.stopped


def test_mirror_start_chip_wins_over_stale_mirror_touch():
    cfg = load_config(MAIN)
    st = _state(cfg)

    class FakeMirror:
        width, height = 1016, 592
        alive = True
        ready = True
        def __init__(self, *a, **k):
            self.events = []
        def start(self): pass
        def close(self): self.alive = False
        def restart(self): pass
        def latest(self): return 0, None
        def touch_down(self, nx, ny): self.events.append(("down", round(nx, 3), round(ny, 3)))
        def touch_move(self, nx, ny): self.events.append(("move", round(nx, 3), round(ny, 3)))
        def touch_up(self): self.events.append(("up",))

    sources = []
    def factory(w, h, fps):
        s = FakeMirror(w, h, fps); sources.append(s); return s
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), mirror_factory=factory)
    mirror_idx = next(i for i, p in enumerate(cfg.pages) if p.kind == "mirror")
    assert mirror_idx == 0
    eng._show_dashboard(mirror_idx, 4)
    view = eng.dash_views[mirror_idx]
    r = view.rect
    # Press on desktop content, then (without lifting) touch the START chip.
    chip_x, chip_y = view._chip.x + view._chip.w / 2, view._chip.y + view._chip.h / 2
    # Pressing just outside the visible chip but inside the generous hit padding still exits.
    edge_x, edge_y = view._chip.x - 8, view._chip.y - 8
    assert view.in_exit_chip(edge_x, edge_y)
    eng.input._offer(TouchSample("down", r.x + 300, r.y + 200, 1.0)); eng._drain_input(1.0)
    assert eng._mirror_touch and sources[0].events[-1][0] == "down"
    assert view._cursor is not None and view._cursor[2] is True
    eng.input._offer(TouchSample("down", chip_x, chip_y, 1.05)); eng._drain_input(1.05)
    assert not eng._mirror_touch
    assert sources[0].events[-1][0] == "up"
    eng.input._offer(TouchSample("up", chip_x, chip_y, 1.10)); eng._drain_input(1.10)
    eng._drain_input(1.30)  # lift grace -> tap on START chip
    assert eng.page_idx == eng._start_page_index() and eng._current_scene_id == "dash:start"


def test_mirror_pointer_chip_warps_host_pointer_on_demand():
    cfg = load_config(MAIN)
    st = _state(cfg)

    class FakeMirror:
        width, height = 1016, 592
        alive = True
        ready = True
        def __init__(self, *a, **k):
            self.warps = []
        def start(self): pass
        def close(self): pass
        def restart(self): pass
        def latest(self): return 0, None
        def touch_down(self, nx, ny): pass
        def touch_move(self, nx, ny): pass
        def touch_up(self): pass
        def warp_pointer(self, nx=0.5, ny=0.5): self.warps.append((nx, ny))

    sources = []
    def factory(w, h, fps):
        s = FakeMirror(w, h, fps); sources.append(s); return s
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), mirror_factory=factory)
    eng._show_dashboard(0, 4)
    view = eng.dash_views[0]
    pc = view._pointer_chip
    assert view.status_hit(pc.x + 20, pc.y + 15, len(cfg.pages)) == "warp_pointer"
    assert view.in_exit_chip(pc.x - 5, pc.y - 7)
    cx, cy = pc.x + pc.w / 2, pc.y + pc.h / 2
    eng.input._offer(TouchSample("down", cx, cy, 1.0)); eng._drain_input(1.0)
    eng.input._offer(TouchSample("up", cx, cy, 1.05)); eng._drain_input(1.05)
    eng._drain_input(1.30)
    assert sources[0].warps == [(0.5, 0.5)]
    assert eng.page_idx == 0  # still on Desktop


def test_browser_topbar_touch_tolerates_zero_coordinates_on_lift():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    view = BrowserView("https://example.com/a", cfg, _state(cfg), 5, loader, exit_on_back=True)
    # Back button: press/drag/flick with a lift report at (0, 0).
    bx, by = view._back_rect.x + 24, view._back_rect.y + 20
    view.on_sample(TouchSample("down", bx, by, 1.0), 1.0)
    view.on_sample(TouchSample("down", bx + 2, by + 1, 1.02), 1.02)
    view.on_sample(TouchSample("up", 0.0, 0.0, 1.08), 1.08)
    assert view.take_action() == "back"
    # Refresh button with a zero-coordinate lift still reloads.
    before = len(loader.requests)
    rx, ry = view._refresh_btn_rect.x + 20, view._refresh_btn_rect.y + 20
    view.on_sample(TouchSample("down", rx, ry, 2.0), 2.0)
    view.on_sample(TouchSample("up", 0.0, 0.0, 2.05), 2.05)
    assert len(loader.requests) == before + 1


def test_browser_app_bar_hits_reach_panel_edges():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    view = BrowserView("https://example.com/a", cfg, st, 6, loader)
    assert view._tabs_btn_rect.right == view.rect.right
    assert view._tabs_btn_rect.bottom == view.rect.bottom
    # Extreme bottom-right corner opens the Tabs gallery.
    x, y = view.rect.right - 1, view.rect.bottom - 1
    view.on_sample(TouchSample("down", x, y, 1.0), 1.0)
    view.on_sample(TouchSample("up", x, y, 1.05), 1.05)
    assert view._tabs_open is True
    # Refresh hit area reaches the bottom edge of the app bar.
    v2 = BrowserView("https://example.com/a", cfg, st, 7, loader)
    before = len(loader.requests)
    rx = v2._refresh_btn_rect.x + 10
    ry = v2.rect.bottom - 1
    v2.on_sample(TouchSample("down", rx, ry, 1.0), 1.0)
    v2.on_sample(TouchSample("up", rx, ry, 1.05), 1.05)
    assert len(loader.requests) == before + 1 and loader.requests[-1][1] is True
    # Extreme bottom-left corner triggers Back.
    v3 = BrowserView("https://example.com/a", cfg, st, 8, loader, exit_on_back=True)
    bx, by = v3.rect.x, v3.rect.bottom - 1
    v3.on_sample(TouchSample("down", bx, by, 1.0), 1.0)
    v3.on_sample(TouchSample("up", bx, by, 1.05), 1.05)
    assert v3.take_action() == "back"


def test_browser_launch_splash_and_slide_animation():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    view = BrowserView("https://example.com/a", cfg, st, 9, loader)
    surf, ctx = _ctx()
    view.frame(ctx, st, 10.0, set())  # establishes the launch clock
    arr = _pixels(surf)
    corner = arr[view.rect.y + 8, view.rect.x + 8].copy()
    # IE blue splash fills the panel; outside the active inset stays background.
    assert int(corner[0]) > 150 and int(corner[2]) < 80
    assert int(arr[2, 1022][:3].max()) < 20
    cy = view.rect.y + view.rect.h // 2
    cx = view.rect.x + view.rect.w // 2
    glyph = arr[cy - 90:cy + 90, cx - 90:cx + 90].copy()
    assert int(glyph[..., :3].min(axis=2).max()) > 220
    # Still full splash early on.
    view.frame(ctx, st, 10.1, set())
    arr = _pixels(surf)
    early = arr[view.rect.y + 8, view.rect.x + 8].copy()
    assert int(early[0]) > 150 and int(early[2]) < 80
    # Mid-fade: blue overlay thins out while the page/app bar slide in.
    view.frame(ctx, st, 10.34, set())
    arr = _pixels(surf)
    mid = arr[view.rect.y + 8, view.rect.x + 8].copy()
    assert int(mid[2]) > int(early[2]) + 50 and int(mid[1]) > int(early[1]) + 40
    early_bar = arr[view._bar.y + 8, view._bar.x + 300].copy()
    view.frame(ctx, st, 10.6, set())
    arr = _pixels(surf)
    late_bar = arr[view._bar.y + 8, view._bar.x + 300].copy()
    # App bar has now slid up into place and is dark.
    assert int(late_bar[:3].max()) < 60
    assert int(early_bar[:3].sum()) > int(late_bar[:3].sum()) + 80
    # Page area is revealed above the app bar.
    top = arr[view._content.y + 10, view._content.x + 500]
    assert int(top[:3].min()) > 200


def test_browser_keyboard_types_url_layers_and_go():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    url = "https://example.com/a"
    view = BrowserView(url, cfg, st, 11, loader)
    ar = view._address_rect
    view.handle_tap(ar.x + ar.w / 2, ar.y + ar.h / 2, st)
    assert view._keyboard_open and view._edit_fresh and view._edit_text == url
    assert view._key_rects
    # Shift produces uppercase, then resets after a letter; DEL removes a char.
    _tap_key(view, st, "shift")
    assert view._edit_shift
    assert any(k == "a" and label == "A" for k, label, _kind, _r in view._key_rects)
    _tap_key(view, st, "a")
    assert view._edit_text == "A" and not view._edit_shift and not view._edit_fresh
    _tap_key(view, st, "b")
    assert view._edit_text == "Ab"
    _tap_key(view, st, "del")
    assert view._edit_text == "A"
    _tap_key(view, st, "sym")
    assert view._edit_layer == "123"
    _tap_key(view, st, "1")
    assert view._edit_text == "A1"
    _tap_key(view, st, "abc")
    assert view._edit_layer == "abc"
    _tap_key(view, st, "space")
    assert view._edit_text == "A1 "
    _tap_key(view, st, "del")
    assert view._edit_text == "A1"
    # Hide the keyboard via the close button with raw touch.
    hk = view._hide_kbd_rect
    view.on_sample(TouchSample("down", hk.x + hk.w / 2, hk.y + hk.h / 2, 2.0), 2.0)
    view.on_sample(TouchSample("up", hk.x + hk.w / 2, hk.y + hk.h / 2, 2.05), 2.05)
    assert not view._keyboard_open
    # Reopen from the address bar, type a fresh URL (first key replaces selection), GO.
    view.handle_tap(ar.x + ar.w / 2, ar.y + ar.h / 2, st)
    assert view._keyboard_open and view._edit_fresh and view._edit_text == url
    for ch in "example.com":
        _tap_key(view, st, ch)
    assert view._edit_text == "example.com"
    before = len(loader.requests)
    go = _key_rect(view, "go")
    gx, gy = go.x + go.w / 2, go.y + go.h / 2
    view.on_sample(TouchSample("down", gx, gy, 3.0), 3.0)
    view.on_sample(TouchSample("up", gx, gy, 3.05), 3.05)
    assert not view._keyboard_open
    assert view.url == "https://example.com"
    assert len(loader.requests) == before + 1 and loader.requests[-1][0] == "https://example.com"
    assert view._tabs[view._active_tab]["url"] == "https://example.com"
    assert view._normalise_url("hello world").startswith("https://duckduckgo.com/?q=hello+world")
    assert view._normalise_url("localhost:8000") == "http://localhost:8000"


def test_browser_keyboard_slide_animation():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    view = BrowserView("https://example.com/a", cfg, st, 15, loader)
    surf, ctx = _ctx()
    view.frame(ctx, st, 10.0, set())
    view.frame(ctx, st, 10.7, set())
    ar = view._address_rect
    view.handle_tap(ar.x + ar.w / 2, ar.y + ar.h / 2, st)
    assert view._keyboard_open
    view.frame(ctx, st, 10.7 + 1 / 60.0, set())
    assert 0.0 < view._kbd_anim < 1.0
    assert view._key_rects
    for i in range(30):
        view.frame(ctx, st, 10.7 + (i + 2) / 60.0, set())
    assert view._kbd_anim == 1.0
    # Closing slides the keyboard down and retains keys during the animation.
    hr = view._hide_kbd_rect
    view.on_sample(TouchSample("down", hr.x + hr.w / 2, hr.y + hr.h / 2, 11.22), 11.22)
    view.on_sample(TouchSample("up", hr.x + hr.w / 2, hr.y + hr.h / 2, 11.24), 11.24)
    assert not view._keyboard_open
    view.frame(ctx, st, 11.25, set())
    assert 0.0 < view._kbd_anim < 1.0
    for i in range(30):
        view.frame(ctx, st, 11.25 + (i + 1) / 60.0, set())
    assert view._kbd_anim == 0.0
    assert not view._key_rects


def test_browser_tabs_gallery_select_new_tab_and_close():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    tabs = [
        {"url": "https://example.com/one", "title": "Story one"},
        {"url": "https://example.com/two", "title": "Story two"},
        {"url": "https://example.com/three", "title": "Story three"},
        {"url": "https://example.com/four", "title": "Story four"},
    ]
    url = tabs[0]["url"]
    view = BrowserView(url, cfg, st, 12, loader, tabs=tabs)
    surf, ctx = _ctx()
    # A ready page screenshot feeds the active tab thumbnail.
    data = _image_bytes(1016, 800, top_rgb=(220, 30, 30), bottom_rgb=(30, 120, 220), split=0.3)
    loader.complete(url, PageSnapshot(url, "ready", 1, 1016, 800, data))
    view.frame(ctx, st, 10.0, set())
    view.frame(ctx, st, 10.7, set())
    assert view._surface is not None
    assert [t["url"] for t in view._tabs] == [t["url"] for t in tabs]
    # Open the Tabs gallery with a raw touch on the app bar.
    tb = view._tabs_btn_rect
    tx, ty = tb.x + tb.w / 2, tb.y + tb.h / 2
    view.on_sample(TouchSample("down", tx, ty, 11.0), 11.0)
    view.on_sample(TouchSample("up", tx, ty, 11.05), 11.05)
    assert view._tabs_open
    for i in range(18):
        view.frame(ctx, st, 11.1 + i / 60.0, set())
    assert view._tabs_anim > 0.9
    cards = view._tab_card_rects()
    assert len(cards) == 4
    # Active tab thumbnail shows page pixels, not a blank card.
    _i0, card0, _c0 = cards[0]
    arr = _pixels(surf)
    thumb = arr[card0.y + 20, card0.x + 20]
    assert int(thumb[2]) > 150 and int(thumb[0]) < 100
    # Select the third tab: gallery closes and loads its URL.
    _i2, card2, _c2 = cards[2]
    view.handle_tap(card2.x + card2.w / 2, card2.y + card2.h / 2 - 10, st)
    assert not view._tabs_open and view._active_tab == 2
    assert view.url == tabs[2]["url"]
    assert loader.requests[-1][0] == tabs[2]["url"]
    # Reopen the gallery and close the second tab with its X.
    view.handle_tap(tx, ty, st)
    assert view._tabs_open
    cards = view._tab_card_rects()
    c1 = cards[1][2]
    view.handle_tap(c1.x + c1.w / 2, c1.y + c1.h / 2, st)
    assert len(view._tabs) == 3 and view._active_tab == 1
    assert view.url == tabs[2]["url"] and view._tabs_open
    # New-tab button adds a blank tab and opens the keyboard.
    plus = view._tabs_plus_rect()
    view.handle_tap(plus.x + plus.w / 2, plus.y + plus.h / 2, st)
    assert len(view._tabs) == 4 and view._active_tab == 3
    assert view._tabs[-1]["url"] == "" and view._keyboard_open and not view._tabs_open
    assert view._state.status == "idle" and view._surface is None
    for ch in "example.org":
        _tap_key(view, st, ch)
    _tap_key(view, st, "go")
    assert not view._keyboard_open and view.url == "https://example.org"
    assert view._tabs[-1]["url"] == "https://example.org"
    assert loader.requests[-1][0] == "https://example.org"
    # Closing the last remaining tab returns to the previous detail/page.
    solo = BrowserView(url, cfg, st, 13, loader, tabs=[tabs[0]])
    solo.frame(ctx, st, 20.0, set())
    solo._tabs_open = True
    solo._tabs_anim = 1.0
    close = solo._tab_card_rects()[0][2]
    solo.handle_tap(close.x + close.w / 2, close.y + close.h / 2, st)
    assert solo._tabs == [] and solo.take_action() == "back"
    # Tapping dimmed page content outside the gallery dismisses it.
    dismiss = BrowserView(url, cfg, st, 14, loader, tabs=tabs[:2])
    dismiss._tabs_open = True
    dismiss._tabs_anim = 1.0
    dismiss.handle_tap(dismiss._content.x + 60, dismiss._content.y + 60, st)
    assert not dismiss._tabs_open


def test_mirror_chip_corner_hits_reach_active_edges_without_overlap():
    cfg = load_config(MAIN)
    st = _state(cfg)
    from wigimod.ui.mirror import MirrorView
    view = MirrorView(cfg.pages[0], cfg, st, None)
    r = view.rect
    # Extreme bottom-left and bottom-right of the START/POINTER hit areas.
    assert view.status_hit(r.x, r.bottom - 1, 3) == "go_start"
    assert view.status_hit(view._pointer_chip.x + 5, r.bottom - 1, 3) == "warp_pointer"
    assert view.status_hit(view._chip.right - 4, view._chip.y + 10, 3) == "go_start"
    # Pointer hit area does not steal the right edge of the START chip.
    assert not view.in_pointer_chip(view._chip.right - 2, view._chip.y + 10)


def test_mirror_top_edge_and_edges_route_to_virtual_monitor():
    cfg = load_config(MAIN)
    st = _state(cfg)

    class FakeMirror:
        width, height = 1016, 592
        alive = True
        ready = True
        def __init__(self, *a, **k):
            self.pts = []
            self.buttons = []
        def start(self): pass
        def close(self): pass
        def restart(self): pass
        def latest(self): return 0, None
        def touch_down(self, nx, ny): self.pts.append((round(nx, 4), round(ny, 4))); self.buttons.append(True)
        def touch_move(self, nx, ny): self.pts.append((round(nx, 4), round(ny, 4)))
        def touch_up(self): self.buttons.append(False)

    sources = []
    def factory(w, h, fps):
        s = FakeMirror(w, h, fps); sources.append(s); return s
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), mirror_factory=factory)
    eng._show_dashboard(0, 4)
    view = eng.dash_views[0]
    r = view.rect
    # Very top edge (GNOME top bar) was previously swallowed by the status-strip guard.
    eng.input._offer(TouchSample("down", r.x + 508, r.y, 1.0)); eng._drain_input(1.0)
    assert sources[0].buttons == [True]
    assert sources[0].pts[-1] == (0.5, 0.0)
    eng.input._offer(TouchSample("up", r.x + 508, r.y, 1.05)); eng._drain_input(1.05)
    # Right and bottom outer edges route too.
    eng.input._offer(TouchSample("down", r.right - 1, r.bottom - 1, 2.0)); eng._drain_input(2.0)
    assert sources[0].buttons == [True, False, True]
    assert sources[0].pts[-1][0] > 0.99 and sources[0].pts[-1][1] > 0.99
    eng.input._offer(TouchSample("up", r.right - 1, r.bottom - 1, 2.05)); eng._drain_input(2.05)


def test_mirror_drag_bounce_does_not_make_repeated_clicks():
    cfg = load_config(MAIN)
    st = _state(cfg)

    class FakeMirror:
        width, height = 1016, 592
        alive = True
        ready = True
        def __init__(self, *a, **k):
            self.events = []
        def start(self): pass
        def close(self): pass
        def restart(self): pass
        def latest(self): return 0, None
        def touch_down(self, nx, ny): self.events.append(("down", round(nx, 3), round(ny, 3)))
        def touch_move(self, nx, ny): self.events.append(("move", round(nx, 3), round(ny, 3)))
        def touch_up(self): self.events.append(("up",))

    sources = []
    def factory(w, h, fps):
        s = FakeMirror(w, h, fps); sources.append(s); return s
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), mirror_factory=factory)
    eng._show_dashboard(0, 4)
    r = eng.dash_views[0].rect
    x1, y1 = r.x + 200, r.y + 200
    x2, y2 = r.x + 260, r.y + 210
    # Contact, drag, premature digitizer lift, contact resumes at same spot.
    for kind, x, y, t in (
        ("down", x1, y1, 1.00),
        ("down", x1 + 30, y1 + 5, 1.016),
        ("up", x1 + 30, y1 + 5, 1.032),
        ("down", x1 + 32, y1 + 6, 1.048),
        ("down", x2, y2, 1.10),
        ("up", x2, y2, 1.15),
    ):
        eng.input._offer(TouchSample(kind, x, y, t))
        eng._drain_input(t)
    eng._drain_input(1.24)
    kinds = [e[0] for e in sources[0].events]
    # One touch_down, continuous moves, one touch_up — no up/down click storm.
    assert kinds.count("down") == 1 and kinds.count("up") == 1
    assert kinds.count("move") >= 2
    assert kinds[0] == "down" and kinds[-1] == "up"


def test_single_tap_deduplicates_bounce_on_tiles(tmp_path):
    cfg = load_config(MAIN)
    st = _state(cfg)
    from wigimod.core.engine import Engine, NullInput
    from wigimod.platforms.virtual import VirtualDisplay
    from wigimod.ui.tiles import create_tile
    from wigimod.core.geometry import TileSpec
    # Use the engine tap dedupe directly on a media play/pause badge.
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    eng = Engine(cfg, st, VirtualDisplay(), NullInput())
    eng._show_dashboard(start_idx, 4)
    calls = []
    class StubMedia:
        def control(self, action): calls.append(action)
    eng.media = StubMedia()
    from wigimod.platforms.media import MediaState
    from wigimod.platforms.input import InputEvent
    eng.state.apply_media_update(1, MediaState(available=True, player="T", title="S", artist="A",
                                               playback_status="Playing", position_s=1, length_s=10,
                                               can_control=True), None, 1.0)
    tile = next(t for t in eng.dash_views[start_idx].tiles if t.type_name == "media")
    r = tile.rect
    eng._handle_event(InputEvent("tap", r.right - 20, r.y + 24, 0, 0), 2.0)
    eng._handle_event(InputEvent("tap", r.right - 20, r.y + 24, 0, 0), 2.08)
    assert calls == ["play_pause"]


def _raw_tap(view, x, y, t):
    view.on_sample(TouchSample("down", x, y, t), t)
    view.on_sample(TouchSample("up", x, y, t + 0.05), t + 0.05)


def test_browser_back_forward_history_and_home_button():
    load_fonts()
    cfg = load_config(MAIN)
    assert cfg.browser_home == "https://duckduckgo.com/"
    loader = FakeLoader()
    st = _state(cfg)
    a = "https://example.com/a"
    b = "https://example.com/b"
    view = BrowserView(a, cfg, st, 31, loader)
    assert not view._can_back() and not view._can_forward()
    # A fresh history entry at the end disables Forward.
    _raw_tap(view, view._forward_rect.x + 20, view._forward_rect.y + 20, 1.0)
    assert view.url == a and len(loader.requests) == 1
    view._navigate_to(b)
    assert view.url == b and view._can_back() and not view._can_forward()
    assert view._tabs[0]["history"] == [a, b]
    # Back button steps through in-tab history instead of leaving the browser.
    _raw_tap(view, view._back_rect.x + 20, view._back_rect.y + 20, 2.0)
    assert view.url == a and view.take_action() is None
    assert not view._can_back() and view._can_forward()
    assert loader.requests[-1][0] == a
    # Forward button is now live and returns to B.
    _raw_tap(view, view._forward_rect.x + 20, view._forward_rect.y + 20, 3.0)
    assert view.url == b and view.take_action() is None
    assert view._can_back() and not view._can_forward()
    # Navigating again truncates the forward branch.
    view._navigate_to("https://example.com/c")
    view._history_step(-1)
    view._history_step(-1)
    assert view.url == a and view._can_forward()
    view._navigate_to("https://example.com/d")
    assert view._tabs[0]["history"] == [a, "https://example.com/d"]
    assert not view._can_forward()
    # Home emits the Start-screen action without mutating this tab's history.
    _raw_tap(view, view._home_btn_rect.x + 20, view._home_btn_rect.y + 20, 4.0)
    assert view.take_action() == "home"
    assert view.url == "https://example.com/d"
    assert view._tabs[0]["history"] == [a, "https://example.com/d"]
    # Back at the start of history is disabled on a browser page; swipe-right too.
    view2 = BrowserView(a, cfg, st, 32, loader)
    bx, by = view2._back_rect.x + 20, view2._back_rect.y + 20
    assert view2.handle_tap(bx, by, st) is None
    # Swipe-right steps through in-tab history first, then no-ops at the start.
    view2._navigate_to(b)
    view2.on_sample(TouchSample("down", view2._content.x + 100, view2._content.y + 200, 6.0), 6.0)
    view2.on_sample(TouchSample("up", view2._content.x + 240, view2._content.y + 200, 6.15), 6.15)
    assert view2.url == a and view2.take_action() is None
    view2.on_sample(TouchSample("down", view2._content.x + 100, view2._content.y + 200, 7.0), 7.0)
    view2.on_sample(TouchSample("up", view2._content.x + 240, view2._content.y + 200, 7.15), 7.15)
    assert view2.take_action() is None and view2.url == a
    # Detail browser instances still close back to their caller at history start.
    view3 = BrowserView(a, cfg, st, 34, loader, exit_on_back=True)
    assert view3.handle_tap(bx, by, st) == "back"


def test_browser_home_blank_option_and_per_tab_history(tmp_path):
    import json
    load_fonts()
    raw = json.loads(MAIN.read_text())
    raw["browser"] = {"home": ""}
    p = tmp_path / "blank-home.json"
    p.write_text(json.dumps(raw))
    cfg = load_config(p)
    assert cfg.browser_home == ""
    loader = FakeLoader()
    st = _state(cfg)
    a = "https://example.com/one"
    b = "https://example.com/two"
    tabs = [{"url": a, "title": "One"}, {"url": b, "title": "Two"}]
    view = BrowserView(a, cfg, st, 33, loader, tabs=tabs)
    view._navigate_to("https://example.com/one-b")
    assert view._tabs[0]["history"] == [a, "https://example.com/one-b"]
    # Switching tabs preserves each tab's own history position.
    view._select_tab(1)
    assert view.url == b and not view._can_back()
    view._navigate_to("https://example.com/two-b")
    _raw_tap(view, view._back_rect.x + 20, view._back_rect.y + 20, 1.0)
    assert view.url == b
    view._select_tab(0)
    assert view.url == "https://example.com/one-b"
    _raw_tap(view, view._back_rect.x + 20, view._back_rect.y + 20, 2.0)
    assert view.url == a
    view._select_tab(1)
    assert view.url == b and view._can_forward()
    _raw_tap(view, view._forward_rect.x + 20, view._forward_rect.y + 20, 3.0)
    assert view.url == "https://example.com/two-b"
    # Home emits the Start-screen action and leaves history untouched.
    _raw_tap(view, view._home_btn_rect.x + 20, view._home_btn_rect.y + 20, 4.0)
    assert view.take_action() == "home"
    assert view.url == "https://example.com/two-b"
    assert view._tabs[1]["history"][-1] == "https://example.com/two-b"
    # Blank browser startup opens a new-tab page with the keyboard.
    before_requests = len(loader.requests)
    blank = BrowserView("", cfg, st, 35, loader)
    assert blank.url == "" and blank._state.status == "idle" and blank._keyboard_open
    assert len(loader.requests) == before_requests
    hk = blank._hide_kbd_rect
    blank.handle_tap(hk.x + hk.w / 2, hk.y + hk.h / 2, st)
    assert not blank._keyboard_open


def test_desktop_mirror_keyboard_opens_on_textfield_and_types():
    from wigimod.core.engine import Engine, NullInput
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)

    class FakeMirror:
        width, height = 1016, 592
        alive = True
        ready = True
        def __init__(self, *a, **k):
            self.events = []
            self.keys = []
            self.text_event = True
        def start(self): pass
        def close(self): pass
        def restart(self): pass
        def latest(self): return 0, None
        def cursor(self): return False, 0.0, 0.0
        def take_textfield_event(self):
            hit, self.text_event = self.text_event, False
            return hit
        def touch_down(self, nx, ny): self.events.append(("down", round(nx, 3), round(ny, 3)))
        def touch_move(self, nx, ny): self.events.append(("move", round(nx, 3), round(ny, 3)))
        def touch_up(self): self.events.append(("up",))
        def key_char(self, ch): self.keys.append(("char", ch))
        def key_special(self, name): self.keys.append(("special", name))

    sources = []
    def factory(w, h, fps):
        s = FakeMirror(w, h, fps); sources.append(s); return s
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), mirror_factory=factory)
    mirror_idx = next(i for i, p in enumerate(cfg.pages) if p.kind == "mirror")
    eng._show_dashboard(mirror_idx, 4)
    view = eng.dash_views[mirror_idx]
    src = sources[0]
    eng._render_frame(1.0, set())
    assert view.keyboard_open is True
    # Tapping on-screen keys does not send remote desktop touches.
    def tap_key(kid):
        r = view.keyboard.key_rect(kid)
        assert r is not None
        cx, cy = r.x + r.w / 2, r.y + r.h / 2
        t = 2.0 + len(src.keys) * 0.2
        eng.input._offer(TouchSample("down", cx, cy, t)); eng._drain_input(t)
        eng.input._offer(TouchSample("up", cx, cy, t + 0.05)); eng._drain_input(t + 0.05)
    tap_key("a")
    assert src.keys[-1] == ("char", "a")
    tap_key("shift")
    tap_key("b")
    assert src.keys[-1] == ("char", "B")
    tap_key("sym")
    tap_key("1")
    assert src.keys[-1] == ("char", "1")
    tap_key("del")
    assert src.keys[-1] == ("special", "backspace")
    tap_key("enter")
    assert src.keys[-1] == ("special", "enter")
    assert src.events == []
    # Tapping above the keyboard dismisses it and is swallowed, not sent to the desktop.
    above_x, above_y = view.rect.x + 500, view.rect.y + 100
    eng.input._offer(TouchSample("down", above_x, above_y, 5.0)); eng._drain_input(5.0)
    eng.input._offer(TouchSample("up", above_x, above_y, 5.05)); eng._drain_input(5.05)
    assert not view.keyboard_open and src.events == []


def test_mirror_source_textfield_event_and_key_commands():
    import io
    from wigimod.backends.linux.mirror_source import MirrorSource
    src = MirrorSource(1016, 592, 30)
    class FakeProc:
        stderr = io.BytesIO(b"WIGIMOD-TEXTFIELD 1\n")
    src._stderr_reader(FakeProc())
    assert src.take_textfield_event() is True
    assert src.take_textfield_event() is False
    class Stdin:
        def __init__(self): self.writes = []
        def write(self, data): self.writes.append(data)
        def flush(self): pass
    class FakeChild:
        def __init__(self): self.stdin = Stdin()
        def poll(self): return None
    child = FakeChild()
    src._proc = child
    src.key_char("a")
    src.key_special("enter")
    payloads = [json.loads(b.decode().strip()) for b in child.stdin.writes]
    assert payloads == [{"cmd": "key", "char": "a"}, {"cmd": "key", "key": "enter"}]


def test_mirror_worker_keycode_mapping():
    from wigimod.backends.linux.mirror_worker import char_to_keycode
    assert char_to_keycode("a") == (30, False)
    assert char_to_keycode("A") == (30, True)
    assert char_to_keycode("1") == (2, False)
    assert char_to_keycode("!") == (2, True)
    assert char_to_keycode("?") == (53, True)
    assert char_to_keycode(" ") == (57, False)
    assert char_to_keycode("\n") is None


def test_mirror_host_cursor_overlay_updates_without_new_frames():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    from wigimod.ui.mirror import MirrorView
    class FakeSource:
        width, height = 1016, 592
        alive = True
        ready = True
        def __init__(self):
            self.frame = bytes([40, 20, 10, 255]) * (self.width * self.height)
            self.visible = False
            self.cx = 0.0
            self.cy = 0.0
        def start(self): pass
        def close(self): pass
        def restart(self): pass
        def latest(self):
            return 1, self.frame  # sequence never changes: no new PipeWire video frame
        def touch_down(self, nx, ny): pass
        def touch_move(self, nx, ny): pass
        def touch_up(self): pass
        def cursor(self):
            return self.visible, self.cx, self.cy
    src = FakeSource()
    view = MirrorView(cfg.pages[0], cfg, st, src)
    surf, ctx = _ctx()
    view.frame(ctx, st, 1.0, set())
    base = _pixels(surf).copy()
    # Cursor metadata moves onto the virtual monitor; frame sequence is unchanged.
    src.visible, src.cx, src.cy = True, 300.0, 240.0
    view.frame(ctx, st, 1.0 + 1 / 60, set())
    arr = _pixels(surf)
    x0 = view.rect.x + 300
    y0 = view.rect.y + 240
    patch = arr[y0 - 4:y0 + 34, x0 - 4:x0 + 30]
    # White arrow fill appears at the cursor hotspot.
    assert int(patch[..., :3].max(axis=2).max()) > 230
    changed = np.any(np.abs(arr[..., :3].astype(int) - base[..., :3].astype(int)) > 20, axis=2)
    assert int(changed.sum()) > 40
    # Moving the metadata updates the overlay with the same static frame.
    src.cx, src.cy = 600.0, 180.0
    view.frame(ctx, st, 1.0 + 2 / 60, set())
    arr2 = _pixels(surf)
    x1 = view.rect.x + 600
    y1 = view.rect.y + 180
    assert int(arr2[y1 - 4:y1 + 30, x1 - 4:x1 + 28, :3].max(axis=2).max()) > 230
    # Hidden metadata removes it again.
    src.visible = False
    view.frame(ctx, st, 1.0 + 3 / 60, set())
    arr3 = _pixels(surf)
    assert np.array_equal(arr3, base)


def test_mirror_source_parses_cursor_metadata_lines():
    import io
    from wigimod.backends.linux.mirror_source import MirrorSource
    src = MirrorSource(1016, 592, 30)
    class FakeProc:
        stderr = io.BytesIO(b"WIGIMOD-CURSOR 1 300.5 240.25\n[mirror] hello\nWIGIMOD-CURSOR 1 9999 20\nWIGIMOD-CURSOR 0 0 0\n")
    src._stderr_reader(FakeProc())
    assert src.cursor() == (False, 0.0, 0.0)
    class FakeProc2:
        stderr = io.BytesIO(b"WIGIMOD-CURSOR 1 300.5 240.25\n")
    src._stderr_reader(FakeProc2())
    assert src.cursor() == (True, 300.5, 240.25)


def test_browser_tile_registered_in_start_layout_gallery_and_renders():
    import json
    from wigimod.ui.tiles import REGISTRY, create_tile
    from wigimod.ui.editor import EditorSession
    from wigimod.ui.faces import draw_tile_face
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    assert "browser" in REGISTRY
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    spec = next(t for t in cfg.pages[start_idx].tiles if t.type == "browser")
    tile = create_tile(spec, cfg.grid, cfg)
    assert tile.type_name == "browser"
    assert tile.target_url() == cfg.browser_home
    assert tile.tap(tile.rect.x + 10, tile.rect.y + 10) == "open_browser"
    surf, ctx = _ctx()
    for alt in (False, True):
        draw_tile_face(ctx, tile, st, 2.0, alt=alt)
    surf.flush()
    arr = _pixels(surf)
    px = arr[spec.rect(cfg.grid).y + 8, spec.rect(cfg.grid).x + 8]
    ar, ag, ab = (int(round(c * 255)) for c in tile.palette.accent)
    assert abs(int(px[0]) - ab) <= 4 and abs(int(px[1]) - ag) <= 4 and abs(int(px[2]) - ar) <= 4
    # Gallery offers the Browser tile and adds it at 2x2 on an empty page.
    raw = json.loads(MAIN.read_text())
    raw["pages"][start_idx]["tiles"] = []
    raw["pages"][start_idx]["unpinned"] = []
    ed = EditorSession(raw, start_idx, cfg, st, lambda r, i: None)
    assert any(it.get("tile") == "browser" for it in ed._gallery_items())
    assert ed.add_template("browser") is True
    added = next(t for t in ed.tiles if t["type"] == "browser")
    assert added["cols"] == 2 and added["rows"] == 2


def test_browser_tile_tap_opens_config_home_and_blank_home_shows_keyboard(tmp_path):
    load_fonts()
    cfg = load_config(MAIN)
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    spec = next(t for t in cfg.pages[start_idx].tiles if t.type == "browser")
    r = spec.rect(cfg.grid)
    loader = FakeLoader()
    eng = Engine(cfg, _state(cfg), VirtualDisplay(), NullInput(), browser_loader=loader)
    eng._show_dashboard(start_idx, 4)
    eng._handle_event(InputEvent("tap", r.x + r.w / 2, r.y + r.h / 2, 0, 0), 1.0)
    assert isinstance(eng.detail, BrowserView)
    assert eng.detail.url == cfg.browser_home
    assert loader.requests[-1][0] == cfg.browser_home
    assert eng._current_scene_id.startswith("browser:")
    # Back returns to the dashboard.
    eng._dispatch_detail_action("back")
    assert eng.detail is None and eng._current_scene_id == "dash:start"

    # Empty browser.home opens the blank new-tab page with the keyboard up
    # and no network request.
    raw = json.loads(MAIN.read_text())
    raw["browser"] = {"home": ""}
    p = tmp_path / "blank-home.json"
    p.write_text(json.dumps(raw))
    cfg2 = load_config(p)
    loader2 = FakeLoader()
    eng2 = Engine(cfg2, _state(cfg2), VirtualDisplay(), NullInput(), browser_loader=loader2)
    eng2._show_dashboard(start_idx, 4)
    spec2 = next(t for t in cfg2.pages[start_idx].tiles if t.type == "browser")
    r2 = spec2.rect(cfg2.grid)
    eng2._handle_event(InputEvent("tap", r2.x + r2.w / 2, r2.y + r2.h / 2, 0, 0), 1.0)
    assert isinstance(eng2.detail, BrowserView)
    assert eng2.detail.url == "" and eng2.detail._state.status == "idle"
    assert eng2.detail._keyboard_open is True
    assert loader2.requests == []


def test_browser_home_live_reload_and_tile_option_override(tmp_path):
    load_fonts()
    raw = json.loads(MAIN.read_text())
    p = tmp_path / "live-home.json"
    p.write_text(json.dumps(raw))
    cfg = load_config(p)
    st = _state(cfg)
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), browser_loader=FakeLoader())
    start_idx = next(i for i, page in enumerate(cfg.pages) if page.id == "start")
    eng._show_dashboard(start_idx, 4)
    raw["browser"] = {"home": "example.com/live"}
    p.write_text(json.dumps(raw))
    eng._check_config_reload(10.0)
    eng._check_config_reload(11.0)
    assert eng.config.browser_home == "example.com/live"
    spec = next(t for t in cfg.pages[start_idx].tiles if t.type == "browser")
    from wigimod.ui.tiles import create_tile
    tile = create_tile(spec, cfg.grid, eng.config)
    assert tile.target_url() == "example.com/live"
    spec_override = spec.__class__(id="b2", type="browser", col=0, row=0, cols=2, rows=2,
                                   options={"url": "https://example.org/custom"})
    assert create_tile(spec_override, cfg.grid, eng.config).target_url() == "https://example.org/custom"


def test_browser_logo_assets_and_drawing():
    from pathlib import Path
    from wigimod.ui.browser_logo import draw_browser_emblem, draw_browser_logo
    root = Path(__file__).resolve().parents[1]
    assert (root / "assets" / "browser.svg").read_text().lstrip().startswith("<svg")
    for name in ("browser-64.png", "browser-128.png", "browser-256.png", "browser-512.png",
                 "browser-mark-512.png"):
        assert (root / "assets" / name).stat().st_size > 500
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 256, 256)
    ctx = cairo.Context(surf)
    draw_browser_logo(ctx, 128, 128, 256)
    surf.flush()
    arr = np.frombuffer(surf.get_data(), dtype=np.uint8).reshape(256, surf.get_stride() // 4, 4)
    # Original #0078D7 mark on a transparent background.
    opaque = arr[:, :, 3] > 200
    assert int(opaque.sum()) > 10000
    assert int(arr[:, :, 0][opaque].mean()) > 180  # R low-ish? ARGB32 memory order B,G,R,A
    blueish = arr[:, :, 0][opaque].mean()
    assert blueish > 150
    assert arr[0, 0, 3] == 0  # transparent corner, no square tile background
    surf2 = cairo.ImageSurface(cairo.FORMAT_ARGB32, 128, 128)
    ctx2 = cairo.Context(surf2)
    draw_browser_emblem(ctx2, 64, 64, 128, ink=(1.0, 1.0, 1.0))
    surf2.flush()
    arr2 = np.frombuffer(surf2.get_data(), dtype=np.uint8).reshape(128, surf2.get_stride() // 4, 4)
    assert int(arr2[:, :, 3].max()) > 200


def test_browser_page_appears_as_device_tab_and_opens_browser():
    from wigimod.ui.dashboard import DashboardView
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    start_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "start")
    browser_idx = next(i for i, p in enumerate(cfg.pages) if p.id == "browser")
    assert cfg.pages[browser_idx].kind == "browser"
    assert cfg.pages[browser_idx].title == "browser"
    # The Start page pivot/tab strip includes the Browser tab and hit-tests it.
    view = DashboardView(cfg.pages[start_idx], cfg, st)
    surf, ctx = _ctx()
    view.frame(ctx, st, 1.0, set(), page_idx=start_idx, page_count=len(cfg.pages))
    hit = next(((idx, rect) for idx, rect in view._pivot_rects if idx == browser_idx), None)
    assert hit is not None
    _, (rx, ry, rw, rh) = hit
    assert view.status_hit(rx + rw / 2.0, ry + rh / 2.0, len(cfg.pages)) == f"go_page:{browser_idx}"
    # Tapping the Browser tab navigates to the full browser page.
    loader = FakeLoader()
    eng = Engine(cfg, _state(cfg), VirtualDisplay(), NullInput(), browser_loader=loader)
    eng._show_dashboard(start_idx, 4)
    eng._render_frame(0.9, set())
    browser_page = eng.dash_views[browser_idx]
    assert isinstance(browser_page, BrowserView)
    eng._handle_event(InputEvent("tap", rx + rw / 2.0, ry + rh / 2.0, 0, 0), 1.0)
    assert eng.page_idx == browser_idx and eng._current_scene_id == "dash:browser"
    assert eng._current_plan.slot == 1 and eng.detail is None
    assert isinstance(eng._current_view, BrowserView)
    assert eng._current_view.url == cfg.browser_home
    assert loader.requests[-1][0] == cfg.browser_home
    surf2, ctx2 = _ctx()
    eng._render_frame(1.2, set())
    assert bytes(eng.surface.get_data())[:4] != b""
    # Raw touch samples route to the Browser page view (not the dashboard).
    content = browser_page._content
    eng.input._offer(TouchSample("down", content.x + 80, content.y + 160, 2.0))
    eng._drain_input(2.0)
    assert browser_page._press is not None
    eng.input._offer(TouchSample("up", content.x + 80, content.y + 160, 2.05))
    eng._drain_input(2.05)
    assert browser_page._press is None
    # Back at the start of history is disabled; Home returns to Start.
    bx, by = browser_page._back_rect.x + 20, browser_page._back_rect.y + 20
    eng._handle_event(InputEvent("tap", bx, by, 0, 0), 3.0)
    assert eng.page_idx == browser_idx and eng._current_scene_id == "dash:browser"
    hx, hy = browser_page._home_btn_rect.x + 20, browser_page._home_btn_rect.y + 20
    eng._handle_event(InputEvent("tap", hx, hy, 0, 0), 3.5)
    assert eng.page_idx == start_idx and eng._current_scene_id == "dash:start"


def test_browser_page_back_keyboard_and_page_reload(tmp_path):
    load_fonts()
    raw = json.loads(MAIN.read_text())
    raw["browser"] = {"home": ""}
    p = tmp_path / "blank-browser-page.json"
    p.write_text(json.dumps(raw))
    cfg = load_config(p)
    st = _state(cfg)
    start_idx = next(i for i, pg in enumerate(cfg.pages) if pg.id == "start")
    browser_idx = next(i for i, pg in enumerate(cfg.pages) if pg.id == "browser")
    loader = FakeLoader()
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), browser_loader=loader)
    eng._show_dashboard(start_idx, 4)
    eng._show_dashboard(browser_idx, 4)
    bv = eng.dash_views[browser_idx]
    assert isinstance(bv, BrowserView)
    assert bv.url == "" and bv._state.status == "idle" and bv._keyboard_open
    assert loader.requests == []
    hk = bv._hide_kbd_rect
    eng._handle_event(InputEvent("tap", hk.x + hk.w / 2, hk.y + hk.h / 2, 0, 0), 1.0)
    assert eng.page_idx == browser_idx and not bv._keyboard_open
    bx, by = bv._back_rect.x + 20, bv._back_rect.y + 20
    eng._handle_event(InputEvent("tap", bx, by, 0, 0), 1.4)
    assert eng.page_idx == browser_idx
    hx, hy = bv._home_btn_rect.x + 20, bv._home_btn_rect.y + 20
    eng._handle_event(InputEvent("tap", hx, hy, 0, 0), 1.8)
    assert eng.page_idx == start_idx and eng._current_scene_id == "dash:start"
    # Live config reload rebuilds browser pages and picks up browser.home.
    eng._show_dashboard(browser_idx, 4)
    raw["browser"] = {"home": "https://example.com/live"}
    p.write_text(json.dumps(raw))
    eng._check_config_reload(5.0)
    eng._check_config_reload(6.0)
    new_bv = eng.dash_views[browser_idx]
    assert isinstance(new_bv, BrowserView) and new_bv.url == "https://example.com/live"


def test_browser_page_actual_history_back_forward_and_home_to_start():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    start_idx = next(i for i, pg in enumerate(cfg.pages) if pg.id == "start")
    browser_idx = next(i for i, pg in enumerate(cfg.pages) if pg.id == "browser")
    loader = FakeLoader()
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), browser_loader=loader)
    eng._show_dashboard(start_idx, 4)
    eng._show_dashboard(browser_idx, 4)
    bv = eng.dash_views[browser_idx]
    assert isinstance(bv, BrowserView)
    home = cfg.browser_home
    a = "https://example.com/a"
    b = "https://example.com/b"
    bv._navigate_to(a)
    bv._navigate_to(b)
    assert bv._tabs[0]["history"] == [home, a, b]

    def raw(x, y, t):
        eng.input._offer(TouchSample("down", x, y, t)); eng._drain_input(t)
        eng.input._offer(TouchSample("up", x, y, t + 0.05)); eng._drain_input(t + 0.05)
        eng._drain_input(t + 0.20)

    bx, by = bv._back_rect.x + 20, bv._back_rect.y + 20
    fx, fy = bv._forward_rect.x + 20, bv._forward_rect.y + 20
    raw(bx, by, 1.0)
    assert bv.url == a and bv._can_back() and bv._can_forward()
    raw(bx, by, 2.0)
    assert bv.url == home and not bv._can_back() and bv._can_forward()
    raw(bx, by, 3.0)  # disabled at history start: stays on the page
    assert bv.url == home and eng.page_idx == browser_idx
    raw(fx, fy, 4.0)
    assert bv.url == a and bv._can_back() and bv._can_forward()
    raw(fx, fy, 5.0)
    assert bv.url == b and bv._can_back() and not bv._can_forward()
    raw(fx, fy, 6.0)  # disabled at history end
    assert bv.url == b
    # Going back then navigating truncates the forward branch.
    raw(bx, by, 7.0)
    assert bv.url == a and bv._can_forward()
    bv._navigate_to("https://example.com/c")
    assert bv.url == "https://example.com/c"
    assert bv._tabs[0]["history"] == [home, a, "https://example.com/c"]
    assert not bv._can_forward()
    # Home returns to the Start page and preserves the browser history for next time.
    hx, hy = bv._home_btn_rect.x + 20, bv._home_btn_rect.y + 20
    raw(hx, hy, 8.0)
    assert eng.page_idx == start_idx and eng._current_scene_id == "dash:start"
    assert bv.url == "https://example.com/c" and bv._tabs[0]["history"] == [home, a, "https://example.com/c"]
    eng._show_dashboard(browser_idx, 4)
    assert eng._current_view is bv and bv.url == "https://example.com/c"


def test_browser_detail_home_returns_to_start_page():
    load_fonts()
    cfg = load_config(MAIN)
    st = _state(cfg)
    start_idx = next(i for i, pg in enumerate(cfg.pages) if pg.id == "start")
    loader = FakeLoader()
    eng = Engine(cfg, st, VirtualDisplay(), NullInput(), browser_loader=loader)
    eng._show_dashboard(start_idx, 4)
    eng._open_browser("https://example.com/story")
    view = eng.detail
    assert isinstance(view, BrowserView)
    hx, hy = view._home_btn_rect.x + 20, view._home_btn_rect.y + 20
    eng._handle_event(InputEvent("tap", hx, hy, 0, 0), 1.0)
    assert eng.detail is None and eng.page_idx == start_idx
    assert eng._current_scene_id == "dash:start"


def test_browser_tapping_page_field_opens_keyboard_and_searches():
    load_fonts()
    cfg = load_config(MAIN)
    loader = FakeLoader()
    st = _state(cfg)
    url = "https://example.com/page"
    view = BrowserView(url, cfg, st, 41, loader)
    data = _image_bytes(1016, 900)
    loader.complete(url, PageSnapshot(url, "ready", 1, 1016, 900, data,
                                      fields=((150, 150, 300, 44),)))
    surf, ctx = _ctx()
    view.frame(ctx, st, 1.0, set())
    view.frame(ctx, st, 1.6, set())
    c = view._content
    x, y = c.x + 200, c.y + 180
    # A scroll drag does not open the keyboard.
    view.on_sample(TouchSample("down", x, y, 2.0), 2.0)
    view.on_sample(TouchSample("down", x, y - 40, 2.05), 2.05)
    view.on_sample(TouchSample("up", x, y - 40, 2.1), 2.1)
    assert not view._keyboard_open
    # A bounce tap immediately after a scroll drag does not open the keyboard.
    view.on_sample(TouchSample("down", x, y, 2.15), 2.15)
    view.on_sample(TouchSample("up", x, y, 2.17), 2.17)
    assert not view._keyboard_open
    # A clean tap on a non-text area does nothing.
    view.on_sample(TouchSample("down", x + 500, y + 200, 2.5), 2.5)
    view.on_sample(TouchSample("up", x + 500, y + 200, 2.55), 2.55)
    assert not view._keyboard_open
    # A clean tap on the detected text field opens an empty on-screen keyboard.
    view.on_sample(TouchSample("down", x, y, 3.0), 3.0)
    view.on_sample(TouchSample("up", x, y, 3.05), 3.05)
    assert view._keyboard_open and view._edit_text == "" and not view._edit_fresh
    # A digitizer bounce/duplicate tap right after opening the field keyboard
    # must not dismiss it again.
    view.on_sample(TouchSample("down", x, y, 3.10), 3.10)
    view.on_sample(TouchSample("up", x, y, 3.12), 3.12)
    assert view._keyboard_open
    # Tapping the page again dismisses the keyboard.
    view.on_sample(TouchSample("down", x, y, 3.5), 3.5)
    view.on_sample(TouchSample("up", x, y, 3.55), 3.55)
    assert not view._keyboard_open
    # Open again, type a query, GO -> search results in per-tab history.
    view.on_sample(TouchSample("down", x, y, 4.0), 4.0)
    view.on_sample(TouchSample("up", x, y, 4.05), 4.05)
    assert view._keyboard_open and view._edit_text == ""
    for ch in "cats":
        _tap_key(view, st, ch)
    _tap_key(view, st, "go")
    assert not view._keyboard_open
    assert view.url == "https://duckduckgo.com/?q=cats"
    assert view._tabs[0]["history"] == [url, "https://duckduckgo.com/?q=cats"]
    _raw_tap(view, view._back_rect.x + 20, view._back_rect.y + 20, 5.0)
    assert view.url == url
