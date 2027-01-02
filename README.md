<p align="center"><img src="assets/logo-256.png" width="112" height="112" alt="WigiMod logo"></p>

# WigiMod

**A Windows Phone / Windows 8 Metro live-tile dashboard for the G.SKILL WigiDash (1024×600 touchscreen, USB-C) on Fedora Linux and Windows 10/11.**

Flat WP-authentic tiles in bundled **Selawik** on an 8×4 Metro grid, a Windows Phone status strip, staggered live-tile flips, an on-device customize mode with a tile gallery, **MET Norway weather** and **RSS/Atom news tiles**, a **Browser tile on the Start page and a Browser page/tab** that opens the **on-device Windows 8 Internet Explorer view** (real per-tab back/forward history and a Start-screen Home button; RSS stories open in the same browser as tabs), 12-hour clock support, single-accent and colorful themes, validated data-only **community themes**, and a Windows 8-styled **extra virtual monitor page with touchscreen/pointer input** — all driven by a locked 60 fps renderer and a decoupled USB transport that sends only changed row bands, capped at 30 pushes per second. Open source under the **MIT License**. Ships with a GTK4 control panel and RPM on Linux, and a self-contained Windows installer that adds a 5×4 WigiDash Manager widget plus a Win32 control panel.

![WigiMod Start page with the on-device Browser tile](docs/images/start.png)

## Phase 2: customization + Metro fidelity + extra-monitor touchscreen

- **Customize mode, no JSON hand-editing.** Long-press any tile (~0.55 s) or tap the status-strip **EDIT** button. Tiles shrink to 90% and show compact flat corner controls: **×** unpin, **diagonal arrows** cycle sizes (1×1, 2×2, 3×2/4×2 wide, plus 1×2 tall), the **colour dot** opens the 20-colour Windows Phone accent palette, and option tiles (Weather, News, Clock) show a **sliders glyph** for location/units/feed/12–24h selection. Drag a tile to rearrange it; collisions displace the other tile to the nearest free slot (or the move is rejected with a toast). **+ ADD** opens the gallery of built-ins (including Browser, Weather and News feed), unpinned tiles and individual sensor tiles. **THEME** toggles the black/white background. **DONE** validates and atomically saves back to the same JSON file.
- **Windows Phone / Windows 8 fidelity.** Top status strip with edit/back action on the left, page dots in the centre, live clock and optional FPS chip right-aligned. Authentic Windows Phone 8 accent presets (Lime, Green, Emerald, Teal, Cyan, Cobalt, Indigo, Violet, Pink, Magenta, Crimson, Red, Orange, Amber, Yellow, Brown, Olive, Steel, Mauve, Taupe) with crisp **white text/glyphs on every accent tile** (including orange and green). Typography uses the bundled open-source **Selawik** family (Light/Regular/SemiBold/Bold, SIL OFL 1.1; metric-compatible open replacement for Segoe UI) from `assets/fonts/` — no proprietary Windows fonts are required or bundled; flat sharp-cornered tiles, no gradients/shadows/rounded chrome.
- **Staggered live-tile flips.** Every tile flips on its own schedule from its primary face to an alternate face (temperature-first for CPU/GPU, available RAM, live throughput, big calendar date, now-playing with music note) and back, with an ease-in-out vertical Metro slide clipped inside the tile. Per-tile offsets plus a per-index stagger mean tiles never flip as one block.
- **Responsive faces + sensors.** Tiles render small/medium/wide/tall layouts without clipping. A generic **Sensor** tile can display any of 11 sensor bindings (CPU load/temp/clock, GPU load/temp/clock/VRAM, RAM %/used, network down/up), each with its own compact/ring/wide layout and detail view.
- **Extra virtual monitor + touchscreen/pointer.** The **Desktop** page is always the leftmost page (index 0) and is full-bleed 1016×592. It asks `xdg-desktop-portal` **RemoteDesktop + ScreenCast** to create a new **virtual extra monitor** (1016×592, extended to the right of the desktop while the page is active), captures it through a small native PipeWire helper (`build/wigimod-mirror-capture`, built from `mirror_capture.c`) and injects panel touches as real touchscreen events (`NotifyTouchDown/Motion/Up`, slot 0; absolute pointer + left button only as a fallback if touchscreen permission was declined), so touch behaves like touch and never hijacks the host mouse. Capture is damage-driven: the helper reads `SPA_META_Cursor` from metadata-mode buffers (including zero-sized cursor-only updates that GStreamer's `pipewiresrc` drops) and reports cursor position to `MirrorSource`. `MirrorView` draws the host pointer locally at 60 fps, so the panel updates smoothly when the cursor moves onto the extra monitor even on Mutter 50 where embedded-cursor frames stall. Panel touches reach every edge including the GNOME top bar; a 65 ms lift grace merges digitizer bounce/contact resume into the same drag (no double-click storms) and duplicate taps are debounced. `MirrorView` also draws an immediate local Metro touch cursor overlay at the touched position. The virtual monitor disappears cleanly when you leave; the **START** chip is a large bottom-left touch target hit-tested before mirror input (so a stale touch can never swallow it) and always jumps to the Start tile page; the **POINTER** chip beside it warps the host's normal mouse pointer onto the extra monitor on demand, where it then behaves like a normal host cursor (clicks, drags, cursor movement mirrored). If the helper is not built, the worker falls back to `gst-launch-1.0 pipewiresrc → fdsink` with embedded cursor. Tapping a text field in an AT-SPI-accessible host app (button, entry, browser input, etc.) automatically raises a Metro on-screen desktop keyboard; typed keys, backspace and enter are injected as real portal keyboard events into the focused host text box. The panel asks for keyboard permission once in the portal prompt.
- **Weather + RSS + Windows 8 IE.** A MET Norway (`locationforecast/2.0/compact`) weather tile (current conditions, high/low, wind/humidity/pressure/cloud, 8-hour strip, 5-day outlook + detail view) and rotating RSS/Atom headline tiles (BBC News, Hacker News, The Verge by default) live on the **World** page. The **Start** page has a dedicated **Browser** tile (Cobalt IE/Edge-inspired emblem with the home domain) that opens the on-device **Windows 8.1 Internet Explorer clone** at `browser.home` — or a blank new-tab page with the on-screen keyboard when `browser.home` is empty; an optional per-tile `options.url` overrides the home URL for that tile. The layout also includes a dedicated **Browser page/tab** (`"kind": "browser"`) in the device pivot/pages list, so `start / world / browser / desktop` all appear in the title strip and page dots; tapping the **browser** pivot title (or swiping to it) shows the full browser directly; **Home** returns to the WigiMod Start screen while **Back/Forward** walk per-tab browser history (disabled at the ends, and a new navigation after Back trims the forward branch). Swapping browser pages keeps each browser's tabs/history state. Tapping a story in an RSS detail view opens the same browser with up to six sibling feed stories as tabs. The real webpage fills the screen above a dark bottom app bar with circular Metro back/forward/home/refresh/tabs/keyboard buttons and a dark address field; **Back and Forward genuinely walk per-tab navigation history**, **Home** returns to the WigiMod Start/home screen (the two Back/Forward buttons behave like a real browser: they walk per-tab history, dim/disable at the ends, and a new navigation after Back trims the forward branch), menus/overlays still take priority for Back, and each tab preserves its own history position; a slide-up **Tabs** gallery shows up to six tabs with live page thumbnail for the active tab and close/new-tab controls; tapping the address bar (or an actual webpage text field, detected from the page DOM) opens the slide-up **on-screen URL/search keyboard** (QWERTY + 123 symbol layer, SHIFT, DEL, SPACE, GO, close) with select-all-on-open URL editing from the address bar, empty search/address entry from page fields, and search fallback for non-URLs; taps on non-field areas and scroll drags do not open it. Tapping outside an open keyboard closes it. A persistent headless Playwright WebKit context keeps cookies/storage in a persistent profile, reuses its browser/page across navigations and service restarts, and gives JS-rendered content a short settle window; the on-device view remains screenshot-based with DOM text-field detection. Launching plays a Metro blue IE splash/zoom, page/app-bar slide-in, page-change slide and ease-out tab/keyboard slide animations. Webpages load off-thread in persistent Playwright WebKit, are cached in memory and on disk, scroll with touch drag/inertia, and support swipe-right back (browser history; no-op at the start of history), refresh/retry and loading/error/blank states. Content refresh runs in a background thread with disk cache and stale-on-error behaviour.
- **More to customize.** `render.live_flip` toggles tile flip faces; Weather tiles can pick location and metric/imperial units; RSS tiles can pick any configured feed; Clock tiles can choose 12/24-hour; Browser tiles open `browser.home` (or `options.url`) and can be added, resized or recolored like any tile; all editable on-device through the **options (sliders)** corner control or in the GTK4 **WigiMod Control Panel**, which also edits service state, autostart, theme, FPS chip, brightness, extra-monitor FPS, weather location/coordinates/units, feed list, browser home/cache and refresh intervals.
- **Themes, 12-hour clock and colorful mode.** `theme.background` accepts `"black"`, `"white"` or any `#RRGGBB`; `theme.accent` picks one shared accent, or `theme.tiles: "colorful"` gives adjacent tiles distinct Windows Phone accents (white ink throughout) while per-tile `options.accent` overrides still win. `clock.hour12: true` switches the status-strip clock, clock tiles/details and weather hourly labels to 12-hour lowercase am/pm; it is editable in the control panel and in the on-device THEME modal. **Community themes** (`THEMES.md`) are data-only folders/zips with `theme.json` plus PNG/JPEG/SVG wallpaper/glyphs; import validates types, paths, symlinks, SVG safety, sizes and unreferenced files, then writes the resolved theme block into `dashboard.json` and applies live without a service restart. The control panel **themes** page previews, imports, exports, duplicates, deletes and applies themes.


## Proof run

- **Local captures/metrics/logs:** the proof video, metrics JSON, logs, details and form captures are written under `artifacts/` by the commands below and are ignored by git; the table records the measured proof run.

| Measurement (recording window 25–47 s) | Result |
|---|---|
| Internal render loop, 1 s samples | **60.00 fps mean / min / max** in the recording window (60.013 fps over the whole run) |
| Recorded frames | **1320 / 1320** (60 fps × 22.0 s, 0 dropped by recorder) |
| Frame interval, whole run | p50 **16.667 ms**, p95 **16.667 ms**, p99 **16.669 ms**, max 20.045 ms, 0 dropped ticks |
| Panel link | connected, firmware `WigiDash-1.0_20241006_1755`, **0 write retries, 0 failures** |
| Device push rate (`display.device_push_hz = 30`) | **28.14 fps mean** in the window (min 7.0 on quiet detail frames, max 30.0), **5.89 MB/s mean** (0.14–9.97 MB/s) |
| Scene tour | dashboard → CPU → GPU → memory → network → now playing → clock details, each closed with a back swipe on WigiDash hardware pages |

The proof clip was recorded while other heavy jobs were running on the same machine, with the render loop scheduled under `chrt -f 50` and Python's cyclic GC paused during the run (see **Real-time scheduling** below). The FPS chip now lives in the right side of the Windows Phone status strip and shows the live internal render rate. **Panel pushes are deliberately capped at 30 Hz** — the USB 2.0 link cannot carry 1.2 MB full frames at 60 fps, so the renderer runs at 60 and the panel link receives coalesced changed row bands at ≤30 Hz.

## Design

- **Metro, not dark mode.** Solid-colour tiles on pure black (or white) with flat fills, sharp corners, bold Selawik typography and white on-accent ink. Default accents: Cobalt CPU, Emerald GPU, Orange clock, Indigo RAM, Teal network, Magenta media, Cobalt browser. Per-tile `options.accent` overrides with any `#RRGGBB` (or `#FA6800` etc.).
- **Status strip.** 30 px WP strip across the top, aligned to the same 22 px outer margin as the tiles: edit/customize glyph + **EDIT** (or back arrow + **START** on the Desktop/extra-monitor page / **BACK** in the gallery), centred page dots, right-aligned live `HH:MM` clock, and an optional live FPS chip to its left. Tap the FPS/time area to toggle the chip (`"show_fps"`, `--no-fps` also work).
- **Type.** Bundled **[Selawik](assets/fonts/Selawik-LICENSE.txt)** Light/Regular/SemiBold/Bold from `assets/fonts/Selawik-*.ttf` (Microsoft's SIL OFL 1.1, metric-compatible open replacement for Segoe UI). The renderer selects these open faces on Linux (fontconfig) and Windows (GDI `AddFontResourceExW`); no Windows font files are copied or redistributed.
- **Media transport.** The pause/play badge in the media tile's top-right corner toggles playback directly; tapping elsewhere opens the media detail view, whose large transport buttons control previous / play-pause / next over MPRIS. The media worker runs out-of-process so D-Bus never touches the render loop.
- **Live tiles.** Values don't snap:
  - Rings, bars and sparklines chase each new reading with frame-rate-independent exponential smoothing at 60 fps.
  - Numeric readouts are mechanical **rolling digits** that roll briefly on every sensor update and rest cleanly between updates. The clock time and media title use the classic Metro **slide/flip** (old content leaves upward while new content arrives from below, ease-in-out-cubic).
  - **Per-tile staggered face flips:** each tile also flips between its primary face and alternate face on its own period/offset, so the dashboard feels alive without all tiles moving together.
  - The clock has a continuous sweep-seconds bar; network sparklines scroll continuously on a 20 s window; media has an equaliser and progress bar.
  - Network graphs auto-scale with damped peaks.
- **Details.** Tap any tile to open a full-bleed detail view in that tile's accent colour (large ring/analog clock, stats, history graph, sensor readout, or media transport controls). The Now Playing detail also shows MPRIS volume down / mute / up controls with a live percentage bar when the player exposes `Volume`; long track titles wrap with ellipsis and title descenders are no longer clipped. Tap **BACK** or swipe right anywhere to return. Detail layouts use the same ink/accent palette as the tile, including light accents where ink is black.
- **Extra monitor page.** Full-bleed 1016×592 virtual monitor; see above. `mirror.fps` defaults to 30. `mirror.source` defaults to `"portal"`; `"none"` keeps the placeholder without starting a portal session. The capture worker runs damage-driven without `videorate`/keepalive buffering.
- **Pages.** Layout lives in JSON; the four default pages are **Desktop (leftmost, index 0) → Start (index 1) → World (index 2) → Browser (index 3)**; the device **boots on the Start/home page on every restart**, swiping left/right cycles through the pages with a hardware wipe, and tapping the centre dots advances. Page kinds are `tiles`, `mirror`, and `browser` (a dedicated full-screen on-device browser page). The **browser** title also appears in each tile page's pivot header and is tappable; `config/dashboard-2page.example.json` shows two tile pages.

## Architecture

```
┌──────────────────────────── wigimod.core (platform-agnostic) ───────────────────────────┐
│ Engine: fixed-step 60 Hz scheduler, FPS meter, scene/navigation, input dispatch, editor  │
│ State:  SensorReading/MediaState targets → Smoothed values + histories → 60 fps          │
│ Views:  DashboardView (status strip + flipped tiles) · DetailView · EditorSession        │
│         MirrorView (Win8 Desktop tile + capture surface)                                 │
│ UI:     Cairo renderer, Selawik text helpers, rolling digits, vector icons, WP palette   │
└───────────────┬──────────────────────────┬─────────────────────────┬────────────────────┘
        DisplayBackend (ABC)       InputSource (ABC)          SensorService / MediaService
                │                          │                         │   (own threads/process)
   ┌────────────┴────────────┐   ┌─────────┴──────────┐   ┌──────────┴─────────────────────┐
   │ Linux: WigiDash USB     │   │ Linux: touch 0x33  │   │ Linux: /sys hwmon+k10temp,     │
   │  single region 0 + row  │   │ (shared USB handle)│   │ nvidia-smi/amdgpu, /proc, MPRIS│
   │  bands, ≤30 Hz pushes   │   │ taps/swipes/long-  │   │ workers; virtual monitor+touch │
   │ Windows: IWidgetObject /│   │ press              │   │ capture helper (PipeWire)      │
   │  IWidgetInstance 5x4    │   │ Windows: ClickEvent│   │ Windows: IWidgetManager        │
   └─────────────────────────┘   └────────────────────┘   └────────────────────────────────┘
```

- **Core never touches hardware.** It only calls the abstractions. `docs/WINDOWS_BACKEND.md` maps each abstraction to the WigiDash Manager widget framework.
- **One render loop, fixed 60 Hz.** Absolute deadlines (`time.monotonic`), hybrid sleep/spin, fixed-step animation. The FPS meter is a rolling one-second window; `artifacts/wigimod-60fps.json` keeps per-frame interval percentiles and per-second telemetry.
- **Sensors never block the UI.** `SensorService` polls on its own daemon thread at 1–2 Hz (`sensors.poll_hz`, default 2.0; values outside 1–2 are rejected). A failed read publishes the last good snapshot with an error flag; state keeps its targets and the UI continues. No snapping, no exceptions in the render loop.
- **MPRIS and the virtual monitor are isolated.** D-Bus/GI calls can hold Python's GIL for tens of milliseconds, so now-playing and MPRIS volume controls are collected/handled by a tiny worker process (`wigimod.backends.linux.mpris_worker`) and the extra-monitor worker (`wigimod.backends.linux.mirror_worker`) owns the portal session, PipeWire capture (native cursor-metadata helper or GStreamer fallback) and touch/pointer D-Bus injection (JSON commands on stdin). The worker is spawned with the venv's **plain** `python` rather than the `CAP_SYS_NICE` `python-rt` binary: a file-capability process is non-dumpable, which made xdg-desktop-portal refuse `/proc/<pid>/root` with `AccessDenied` and show no prompt. Neither worker touches the render loop. The mirror reader thread copies the newest frame at the source's fps.
- **Real-time scheduling (optional but recommended for 60.0).** The proof run used:
  ```sh
  sudo chrt -f 50 setpriv --reuid=1000 --regid=1000 --init-groups \
    env HOME=$HOME XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
    .venv/bin/python -m wigimod run --demo --record artifacts/wigimod-60fps.mp4 \
      --record-start 25 --record-seconds 22 --exit-after-record \
      --metrics artifacts/wigimod-60fps.json --log-file artifacts/wigimod-proof.log
  ```
  `chrt` raises the render thread before privileges are dropped, so MPRIS still connects to the desktop user's session bus. Without RT, render FPS can dip briefly when other machine load preempts the process; FPS and dropped-tick counts are always reported honestly rather than hidden.

## Display transport: single framebuffer region, row bands, coalescing, 30 Hz cap

The WigiDash link sustains about **15 MB/s**; one 1016×592 RGB565 frame is 1.2 MB (77–90 ms, ~12–15 fps). Full-frame streaming can never hit 60 fps.

1. The engine renders the full 1024×600 canvas at 60 fps internally (this is also what gets recorded).
2. On Linux, **each hardware page is configured with exactly one region 0 covering the full 1016×592 active area.** Overlapping multi-region overlays were removed: on this hardware they corrupted the panel (garbled bands/tearing). A single full-page framebuffer with row-band writes was verified clean on the device.
3. Each `submit()` mails the newest snapshot to the sender. At most **30 pushes per second** leave the process (`display.device_push_hz`, hard-capped at 30). While the sender waits for its next slot, newer 60 fps snapshots overwrite the mailbox — updates are coalesced, never queued.
4. The sender converts the active crop and diffs RGB565 rows against the last pixels sent. Changed rows are sent as row bands at `offset = top_row × 2032` using `0x61`+bulk; bands with a gap of ≤2 rows are merged when cheaper than another USB control transfer. Identical snapshots are skipped before conversion (common on static/extra-monitor pages between changes). Page swipes: forward/next uses hardware transition `0`, reverse/previous uses `1` (the earlier mapping was backwards).
5. **Nothing is written when nothing changed** — pushes are event-driven; static regions cost zero bandwidth. In the proof window the link averaged **5.89 MB/s** at **28.14 pushes/s**, with **0 retries**.
6. **Protocol recovery.** After some page/show sequences the panel occasionally accepts a single 512-byte packet and NAKs the rest of a write. The backend detects the short transfer, sends `0x63` to clear the pending state, and retries the same region write (up to 3 attempts) inside the same connection.

## Touch, gestures, single writer

- Touch reports come from the panel's `0x33` 8-byte status read (shared with the display's single libusb handle, so there is only one interface owner).
- **Tap** fires after a short lift-grace window (absorbs digitiser bounce); **swipe left/right** fires once when the horizontal distance is unambiguous; **long-press** fires once after holding still for ~0.55 s (`GestureRecognizer.long_press_s`). Duplicate taps within 0.28 s and 54 px are coalesced globally, the touch input filters single-report 1→2→1 contact bounce and repeated lifts before it reaches gestures, and the browser view adds its own 0.24 s activation / 0.09 s same-key debounce plus a post-key cross-control grace period (0.14 s, widened to 0.26 s after a ≥0.30 s hold). Details close on **swipe right** or **BACK**. Media tile badge and detail transport buttons dispatch `play_pause / next / previous` over MPRIS. On the Desktop/extra-monitor page, raw content-area touches (including the top edge / GNOME top bar and outer panel edges) are routed as real touchscreen events to the virtual monitor (`touch_down` / `touch_move` / `touch_up`, pointer fallback only if touchscreen permission was declined); a 65 ms lift grace merges bounce/resumed contact at the same point into one drag, and status-strip taps/swipes still navigate. Inside the on-device IE view, raw touches drive page drag/inertia scroll, tab/keyboard overlays and the on-screen keyboard directly.
- In customize mode raw contact samples are routed directly to the editor (press/drag/release) rather than the gesture recognizer; the status strip and modals handle their own hit tests.
- Coordinates are mapped with the 4 px active-area inset; `input.offset_x/offset_y/invert_x/invert_y` in JSON are available for calibration.
- **One writer only.** The app opens the WigiDash with libusb and claims interface 0 exclusively; another manager (`wigix`, `wigi_linux`, a second `wigimod`) cannot claim it at the same time and receives `EBUSY`. The app logs its exclusive claim and reconnects with backoff if the device disappears. Do not run another dashboard daemon alongside it. Check with `fuser -v /dev/bus/usb/005/00X` or `./scripts/check_usb_owner.sh`.

## Layout JSON

The canvas is 1024×600 (active framebuffer 1016×592, inset 4 px). Layout follows the **Metro 8-column grid**: 8×4 cells of **112×104** with **8 px gutters**, **36 px** left/right margins, **128 px** top margin (under the 30 px status strip and pivot band) and a **32 px** bottom margin; content area `Rect(36, 128, 952, 440)`. Tiles share **14 px internal padding**, a shared big-number baseline per row, one small flat white glyph top-right and secondary/tile-name text of at least 16 px. The tracked template is `config/dashboard.default.json`; copy it to local `config/dashboard.json` (ignored by git) to customize, as shown in the abridged example:

```json
{
  "canvas": {"width": 1024, "height": 600, "active_inset": 4},
  "grid": {"cols": 8, "rows": 4, "unit_w": 112, "unit_h": 104, "gutter": 8, "margin_x": 36, "margin_y": 128},
  "render": {"fps": 60, "show_fps": true, "live_flip": true},
  "sensors": {"poll_hz": 2.0, "network_interfaces": "auto"},
  "media": {"poll_hz": 1.0},
  "content": {
    "refresh": {"weather_minutes": 20, "feeds_minutes": 10},
    "weather": {"locations": [{"id": "home", "name": "New York", "lat": 40.7185, "lon": -74.0025, "units": "metric"}]},
    "feeds": {"sources": [
      {"id": "bbc", "name": "BBC News", "url": "https://feeds.bbci.co.uk/news/rss.xml"},
      {"id": "hn", "name": "Hacker News", "url": "https://hnrss.org/frontpage"},
      {"id": "verge", "name": "The Verge", "url": "https://www.theverge.com/rss/index.xml"}
    ]}
  },
  "browser": {"home": "https://duckduckgo.com/"},
  "theme": {"preset": "colorful", "background": "#000000", "accent": "#0050EF", "tiles": "colorful",
            "tile_colors": {"cpu": "#1BA1E2", "gpu": "#D80073", "ram": "#AA00FF", "network": "#A4C400",
                            "clock": "#FA6800", "media": "#A20025", "weather": "#00ABA9", "rss": "#F0A30A",
                            "browser": "#0050EF", "sensor": "#F0A30A"}},
  "clock": {"hour12": false},
  "status": {"height": 30, "time_right": true},
  "pages": [
    {"id": "desktop", "title": "Desktop", "kind": "mirror", "mirror": {"fps": 30, "source": "portal"}},
    {"id": "start", "title": "start", "kind": "tiles", "tiles": [
      {"id": "cpu", "type": "cpu", "col": 0, "row": 0, "cols": 2, "rows": 2},
      {"id": "gpu", "type": "gpu", "col": 2, "row": 0, "cols": 2, "rows": 2},
      {"id": "browser", "type": "browser", "col": 4, "row": 0, "cols": 2, "rows": 2},
      {"id": "clock", "type": "clock", "col": 6, "row": 0, "cols": 2, "rows": 2},
      {"id": "ram", "type": "ram", "col": 0, "row": 2, "cols": 2, "rows": 2},
      {"id": "net", "type": "network", "col": 2, "row": 2, "cols": 2, "rows": 2},
      {"id": "media", "type": "media", "col": 4, "row": 2, "cols": 4, "rows": 2}
    ]},
    {"id": "world", "title": "world", "kind": "tiles", "tiles": [
      {"id": "weather", "type": "weather", "col": 0, "row": 0, "cols": 4, "rows": 2, "options": {"location": "home"}},
      {"id": "news-bbc", "type": "rss", "col": 4, "row": 0, "cols": 2, "rows": 2, "options": {"source": "bbc"}},
      {"id": "news-hn", "type": "rss", "col": 6, "row": 0, "cols": 2, "rows": 2, "options": {"source": "hn"}},
      {"id": "weather-wide", "type": "weather", "col": 0, "row": 2, "cols": 4, "rows": 2, "options": {"location": "home"}},
      {"id": "clock-world", "type": "clock", "col": 4, "row": 2, "cols": 4, "rows": 2}
    ]},
    {"id": "browser", "title": "browser", "kind": "browser"}
  ]
}
```

- Tile rectangles use `x = margin_x + col × (unit_w + gutter)`, `y = margin_y + row × (unit_h + gutter)`, `w = cols × unit_w + (cols−1) × gutter`, `h = rows × unit_h + (rows−1) × gutter` (e.g. `x = 36 + col × 120`, `y = 128 + row × 112`).
- Tile modules live in [`wigimod/ui/tiles/`](wigimod/ui/tiles): `cpu.py`, `gpu.py`, `ram.py`, `network.py`, `clock.py`, `media.py`, `sensor.py`, `weather.py`, `rss.py`, `browser.py`; responsive small/medium/wide/tall faces and alt flip faces live in [`wigimod/ui/faces.py`](wigimod/ui/faces.py) and [`wigimod/ui/metro_tiles.py`](wigimod/ui/metro_tiles.py). The `browser` tile opens the on-device IE view at the startup `browser.home` (or an optional `options.url`); `browser.home` empty opens a blank new-tab keyboard page. In the browser, Home returns to the Start screen and Back/Forward navigate per-tab history with disabled states at the ends. Tile options include `accent`, `sensor`, `location`, `units` (`"metric"`/`"imperial"`), `source` (feed id), `hour12`, `rotate_s`, `url`; sensor bindings are `cpu_load`, `cpu_temp`, `cpu_clock`, `gpu_load`, `gpu_temp`, `gpu_clock`, `gpu_mem_used`, `ram_percent`, `ram_used`, `net_rx`, `net_tx`.
- Overlapping cells, duplicate tile ids, unknown tile types, canvas overflow, `render.fps != 60`, sensor rates outside 1–2 Hz, bad `theme.background`, unknown page kinds, bad weather coordinates/units, bad feed URLs and `device_push_hz > 30` are rejected with a clear error.
- **Pages:** each page entry has `"kind": "tiles"` (default), `"kind": "mirror"` with a `"mirror"` options object (`fps`, `source`; `"source": "none"` disables capture and keeps the styled placeholder), or `"kind": "browser"` for the dedicated full-screen browser page (opens `browser.home`; blank opens the new-tab keyboard). **Desktop is leftmost (index 0)**; the floating START chip jumps to the page named `start` (or first tile page). Linux hardware slots: leftmost page → 0, detail/browser views → 1, later tile pages → 2 (reconfigured on switch). `config/dashboard-2page.example.json` shows two tile pages.

## Customize mode and the extra monitor in detail

- **Entering/leaving:** long-press (hold still ≈0.55 s) a tile or tap **EDIT** in the status strip. **DONE** validates the edited layout with the same loader used at startup, writes it atomically (`*.tmp` + `os.replace`) to the config path, reloads all views/pages and returns to the page. If validation fails, the old file is left untouched and a toast explains why. **THEME** opens the on-device theme modal (background, one accent/colorful, 24h/12h, 20 accent swatches).
- **Manipulation:** drag a tile → snap to the nearest grid cell → overlapping tiles are displaced into the nearest free slots; if space is insufficient the move reverts with a toast. Resize cycles through the tile's supported presets and only applies if there is room. Unpin moves the tile to the page's `unpinned` list. Colour opens the WP palette modal; the sliders control opens weather/RSS/clock source options. THEME toggles black/white.
- **Gallery:** lists unpinned tiles first (tap to pin back), then built-ins (CPU, GPU, RAM, Network, Clock & date, Now playing, Weather, News feed, Browser) and the 11 sensor tiles. New tiles get unique ids and auto-place into the nearest free space; if the page is full a toast asks you to unpin/shrink first.
- **Extra-monitor + touchscreen/pointer worker:** `wigimod/backends/linux/mirror_worker.py` creates a portal session on `org.freedesktop.portal.RemoteDesktop`, calls `SelectDevices` (TOUCHSCREEN|POINTER fallback, persisted restore token), `ScreenCast.SelectSources` on the same session (**VIRTUAL** source), then `RemoteDesktop.Start`. The restore token is saved to `~/.config/wigimod/screencast.json` with profile `virtual-touch-keyboard-v1`. When the native helper is available, the worker asks for portal cursor mode **metadata** and spawns `mirror-capture` on the portal PipeWire fd/node; it requests BGRx 1016×592 and the `SPA_META_Cursor` metadata, writes complete frames to stdout and emits `WIGIMOD-CURSOR` position lines that `MirrorSource` reads from stderr. When only the cursor moves, Mutter may send a zero-size metadata buffer; the helper still forwards the cursor update, so `MirrorView` moves the host arrow locally at 60 fps without waiting for a video frame. Without the helper, the worker falls back to `gst-launch-1.0 pipewiresrc fd=… path=<node> ! video/x-raw,format=BGRx,width=1016,height=592 ! fdsink` with portal cursor mode embedded (note: Mutter 50 can stop painting embedded cursor moves, and `pipewiresrc` drops zero-size cursor-only buffers, which is why the native helper is the default). A short-lived 1×1 X11 window supplies the initial damage repaint. Incoming panel touches are injected primarily as real touchscreen events (`NotifyTouchDown` / `NotifyTouchMotion` / `NotifyTouchUp`, slot 0) so desktop windows scroll/drag/tap like touch; only if touchscreen access was declined does it fall back to absolute pointer + `NotifyPointerButton BTN_LEFT`. After a clean tap the worker queries AT-SPI for a focused editable widget on the virtual monitor and emits `WIGIMOD-TEXTFIELD 1`; `MirrorView` then raises the desktop keyboard and key commands are injected through `NotifyKeyboardKeycode` (with Shift for shifted symbols). A `pointer_move` command warps the host pointer onto the virtual monitor on demand (POINTER chip); normal mouse movement/clicks then work there. The panel view also draws its own immediate 60 fps touch-cursor overlay. `MirrorSource` reads exact-size BGRx frames on a thread, parses cursor metadata and sends touch/pointer commands over stdin; `MirrorView` wraps the newest frame in a Cairo surface and draws the host cursor overlay. A stale un-lifted mirror touch can never swallow the **START** chip: `in_exit_chip()` covers a generous area out to the left/bottom panel edges and is tested before mirror input, releasing any lingering touch. While the desktop keyboard is open, taps on keys go only to the keyboard, taps outside dismiss it without clicking the desktop, and the START/POINTER chips stay covered until it closes. The virtual monitor disappears when the page/session closes.

## Sensors and media

| Data | Linux source |
|---|---|
| CPU temperature | `/sys/class/hwmon` (`k10temp`, else `zenpower`/`coretemp`/`cpu_thermal`) |
| CPU load | `/proc/stat` delta, 2 Hz |
| CPU clock | average `cpufreq/scaling_cur_freq` (fallback `/proc/cpuinfo`) |
| GPU temp/load/clock/VRAM | `nvidia-smi` query (0.8 s timeout, retried with backoff) or `amdgpu` hwmon/sysfs |
| RAM | `/proc/meminfo` (`MemTotal−MemAvailable`) |
| Network | `/proc/net/dev` deltas over non-virtual interfaces (`sensors.network_interfaces`: `"auto"` or comma list); displayed in MB/s (10⁶ B/s) |
| Now playing | MPRIS2 (Firefox, Spotify, VLC, Rhythmbox, …) in an isolated worker process |
| Extra virtual monitor | xdg-desktop-portal RemoteDesktop + ScreenCast (VIRTUAL) + PipeWire/GStreamer worker |

First sensor sample may lack delta-based values (load/network) for ~0.5 s; tiles show `—` until data is available. Missing GPU hwmon does not block other metrics. If the MPRIS worker is unavailable, the media tile shows its idle state and still animates.

## Install and run on Fedora

```sh
sudo dnf install libusb1 python3-cairo python3-pillow python3-gobject python3-numpy python3-pyusb \
  gtk4 at-spi2-core ffmpeg gstreamer1 gstreamer1-plugins-base pipewire-gstreamer xdg-desktop-portal-gnome
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e . pytest
.venv/bin/playwright install webkit

# one-time USB permissions for the desktop user
./scripts/install_udev.sh          # installs contrib/70-wigidash.rules via sudo

.venv/bin/python -m wigimod doctor
cp config/dashboard.default.json config/dashboard.json                # local, ignored by git
.venv/bin/python -m wigimod preview -o artifacts/preview.png      # no hardware needed
.venv/bin/python -m wigimod run -c config/dashboard.json --log-file artifacts/wigimod.log
```

The on-device browser uses Playwright's headless WebKit build. The RPM bundles WebKit plus the Ubuntu 24.04 `libicu74` / `libjpeg-turbo8` compatibility libraries it needs on Fedora; when running from source on Fedora, replicate the download/extract steps in [`packaging/bundle_webkit_linux.sh`](packaging/bundle_webkit_linux.sh) into the downloaded `webkit-*/minibrowser-wpe/sys/lib` directory (the loader skips Playwright's Ubuntu host validation). The extra-monitor page needs a running desktop portal (`xdg-desktop-portal` + `xdg-desktop-portal-gnome`) and the GStreamer PipeWire plugin (`pipewire-gstreamer`); without them the page still works as a styled placeholder. **Portal touch fix:** upstream xdg-desktop-portal 1.21.1/1.22.2 rejects `NotifyPointerMotionAbsolute` / `NotifyTouchDown` on virtual streams (`check_position()` sees size 0 and ignores the stream id — upstream issue #2077 / PR #2078). On this machine `/usr/libexec/xdg-desktop-portal` was rebuilt from 1.21.1 with [`contrib/xdg-desktop-portal-1.21.1-virtual-touch.patch`](contrib/xdg-desktop-portal-1.21.1-virtual-touch.patch) and installed (original kept at `/usr/libexec/xdg-desktop-portal.orig`). The patch also allows stream lookup by PipeWire node id and treats unknown virtual-stream size as unbounded so absolute/touch input reaches Mutter. The first visit to **Desktop** pops the GNOME share-screen + remote-control dialog; approve it once (the restore token persists the grant).

`wigimod` is also installed as a console command by the editable install. The CLI:

- `run` — live device (default); `--no-device` renders without opening USB; `--demo` runs the scripted tour through the normal tap event path; `--record FILE --record-seconds 22 --record-start 25 [--exit-after-record]`; `--metrics FILE`; `--no-fps`; `--brightness 0–100`; `--duration SEC`.
- `preview -o out.png --seconds 3 [--page start|world|desktop]` — headless frame capture with live sensors/content (no portal session).
- `wigimod-gui` — GTK4 **WigiMod Control Panel** (also in the app menu): service start/stop/restart, autostart, screenshot + screen recording start/stop, theme, FPS chip, live-tile flips, brightness, extra-monitor FPS, weather location/lat/lon/units, RSS feed list, refresh intervals, config folder and live log.
- `doctor` — checks config, udev rule, firmware/mode, Cairo/numpy/fonts/ffmpeg, sensors and media (Windows branch checks config, pycairo/numpy, browser, sensors and GSMTC).
- `themes list|validate|import|apply|export|duplicate|delete` — manages data-only themes (`--config` selects dashboard.json); used by the Windows control panel too.

**Run a single display owner at boot/login:** `./scripts/install_service.sh --service-only` creates a private `.venv/bin/python-rt` copy with `CAP_SYS_NICE` (via `./scripts/setup_rt.sh`, one sudo prompt), writes a user service from `contrib/wigimod.service` (`systemctl --user enable --now wigimod.service`) and starts it with `--rt` so the render thread and helper threads inherit `SCHED_FIFO` priority 50. The mirror worker demotes itself to `SCHED_OTHER` before starting GStreamer so capture never competes with the render loop. Stop other WigiDash tools before starting WigiMod.

## GUI, packages and on-device browser

- **GTK4 control panel:** `wigimod-gui` (or the *WigiMod Control Panel* desktop entry) is a near-black Zune-style panel with huge lowercase pivots (**home / dashboard / browser / monitor / themes / stats / log**), a clean Cobalt-tile **W** logo ([`assets/logo.svg`](assets/logo.svg) + PNGs, also the desktop icon), a **screenshot** tile that asks the running service to save the current 1024×600 display frame as a PNG under `~/Pictures/WigiMod/wigidash-YYYYmmdd-HHMMSS.png`, a **screen record** tile that starts/stops H.264 MP4 recording of the rendered WigiDash screen (saved under `~/Videos/WigiMod/wigidash-YYYYmmdd-HHMMSS.mp4`, up to 5 minutes, with live `rec m:ss` status) plus a **videos** tile to open the folder, service start/stop, autostart, live metrics and filtered log, a real-time dashboard editor (theme/accent/colorful, FPS chip, flips, 12-hour clock, brightness, monitor fps, weather, feeds), a dedicated **browser** page (sets the startup `browser.home` for the on-device **Browser** page/tile and RSS browser view; the in-browser Home button returns to Start; quick DuckDuckGo/blank presets, persistent WebKit renderer, page-cache size/open/clear, tab/navigation reference), and a **themes** page with previews, zip/folder import, export, duplicate, delete and live apply. It only shows the save bar when values changed and saves with validation. `packaging/build_rpm.sh` builds `dist/wigimod-1.2.1-1.fc44.x86_64.rpm` (installed on this machine; includes `themes/`, `THEMES.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md` and the compiled `/usr/libexec/wigimod/wigimod-mirror-capture` helper).
- **Windows setup:** `dist/WigiMod-Setup-1.2.1.exe` (NSIS, built with mingw64-nsis) installs the 5×4 **WigiMod** WigiDash Manager widget (`%APPDATA%\G.SKILL\WigiDashManager\Widgets\7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11\`) with a self-contained CPython 3.12 engine (numpy, Pillow, pycairo, pyusb, Playwright + WebKit, bundled fonts/themes/config), plus the Win32 **WigiMod Control Panel** (`%LOCALAPPDATA%\WigiMod\wigimod-gui.exe`) and default `%APPDATA%\WigiMod\dashboard.json`. The widget relays frames over a framed binary stdout bridge and receives taps/swipes/HWiNFO sensor batches over JSON stdin; themes, 12-hour clock, browser home, weather/RSS and all tile/detail/browser features run from the same portable Python core. GSMTC media is read/controlled through a bundled PowerShell helper; HWiNFO sensors are auto-mapped by name/unit; Playwright WebKit is bundled for the on-device IE view; bundled Selawik fonts register process-wide through GDI (no Windows font files are redistributed). The Start page includes the same **Browser** tile; the Win32 control panel edits `browser.home` and changes save live; the installer includes `LICENSE` and `THIRD_PARTY_NOTICES.md`. Theme/clock/accent settings save live from the control panel. The extra-monitor capture page is Linux-only (Windows shows its placeholder). Rebuild with `packaging/windows/build_windows.sh`; see [`docs/WINDOWS_BACKEND.md`](docs/WINDOWS_BACKEND.md).
- **On-device IE:** tap the **Browser** pivot tab/page (or the **Browser** tile on the Start page, or a story in an RSS detail view, which opens that story with up to six sibling feed stories as tabs). The Browser page/tab is listed alongside `start`, `world` and `desktop` in the tile-page pivot header and page dots. It renders the real webpage off-thread in a persistent headless Playwright WebKit context (1016×2400 viewport, reusable browser/page across navigations and restarts, persistent `~/.cache/wigimod/webkit-profile` cookies/storage), caches screenshots and DOM text-field hit boxes under `~/.cache/wigimod/pages/` (6-hour disk cache + 3-page memory cache), and provides a dark bottom app bar (back/forward/home/refresh/tabs/keyboard), real per-tab history with active Forward state and disabled Back/Forward at history ends, Home returning to the WigiMod Start screen, startup `browser.home` (blank opens a new-tab page with the keyboard), slide-up Tabs gallery with live active-page thumbnail, slide-up on-screen URL keyboard (abc/123, SHIFT, DEL, SPACE, GO), Metro launch splash + slide-in animations, touch drag/inertial scrolling, swipe-right back, refresh/retry and error/blank/loading screens. No host browser window is opened. The **Browser** tile is a first-class dashboard tile: resizable (1×1 through 4×2), recolorable, available in the on-device gallery, and its live face shows the configured startup domain, the legacy Edge mark and a globe glyph; it opens `browser.home` (the startup page) or `options.url` if set. Its artwork is the legacy Microsoft Edge-style blue **e**/swirl logo (see the logo assets below), also used for the browser launch splash, loading/error states and app-bar favicon.

## Tests

```sh
.venv/bin/python -m pytest -q        # 126 passed
```

Covers Metro grid/config validation (8×4 112×104 units, 8 px gutters, 36/128 px margins, 30 px status strip, content/weather/RSS validation, 12-hour clock, colors/colorful mode, white theme), the two-page example, the main config's tile + mirror pages, smoothing/never-snap behaviour, flip/easing primitives, rolling-counter state, gesture edge cases (bounce, rollover, missed lift, long-press), sensor-service failure retention, headless 60 fps loop, scene/navigation dispatch from raw touch samples, status/detail/FPS toggles, media tile badge + detail transport/volume controls + live-recording request + immediate optimistic MPRIS control, editor save/validate/atomic write, DONE touch-sequence swallow regression, drag displacement, gallery modal, staggered flip schedules, sensor tiles + detail views for every catalog binding, white ink on orange/green, theme validation/import/export/duplicate/delete/apply + live reload + wallpaper/glyph/opacity rendering, mirror placeholder/status actions, mirrored-frame drawing, host-cursor metadata overlay, mirror touchscreen routing + edges/top-bar routing + START/POINTER chips + bounce merge + desktop keyboard text-field trigger/typing, weather/RSS parsing and tiles, browser tile registry/gallery/face/front-alt + Browser page/tab in the device pivot/pages list + Browser tab tap/raw-touch routing + real browser history Back/Forward/disabled ends + Home-to-Start navigation + blank-home keyboard + browser logo drawing/assets + control-panel screenshot request saving the live rendered frame + control-panel screen recording MP4 + Start-page placement + Browser tile launching configured home and blank home keyboard + live browser-home reload + on-device IE loading/error/scroll/back/forward/home/history + launch splash/slide + keyboard layouts/typing/GO + tabs gallery/open/switch/new/close/thumbnail + app-bar edge hits + RSS multi-tab handoff, Playwright WebKit persistent context/PNG decode/disk cache, region-plan bounds, RGB565 conversion, row-band diffing, static-region zero-bandwidth behaviour, the 30 Hz push cap, and touch-input coordinate mapping/lift/bounce filtering, plus the Windows bridge (framed display crop/coalescing/request/wake, sensor aliases, media updates/control, raw touch, path overrides, end-to-end bridge subprocess, Windows CLI dispatch and discrete-tap editor flow).

## Logo, license and open source

WigiMod is open source under the **[MIT License](LICENSE)**. Third-party components keep their own licenses; see **[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)** and the bundled license files:

- **Selawik fonts** (`assets/fonts/Selawik-*.ttf`) — SIL Open Font License 1.1, [`assets/fonts/Selawik-LICENSE.txt`](assets/fonts/Selawik-LICENSE.txt).
- **Optional GNOME Shell extension** (`contrib/gnome-extension/`) — GPL-3.0-or-later, [`contrib/gnome-extension/topbar-all-monitors.LICENSE`](contrib/gnome-extension/topbar-all-monitors.LICENSE).
- **xdg-desktop-portal virtual-touch patch** (`contrib/xdg-desktop-portal-1.21.1-virtual-touch.patch`) — LGPL-2.1-or-later (inherits upstream licensing).
- **Windows engine runtime** — CPython 3.12 embeddable (PSF-2.0), NumPy (BSD-3-Clause and component licenses), Pillow (MIT-CMU), pycairo (LGPL-2.1-only OR MPL-1.1), pyusb (BSD-3-Clause); details in `THIRD_PARTY_NOTICES.md`.

### Logo files

The normal WigiMod mark is a flat Cobalt rounded-square tile with a crisp white **W** — the same artwork used in the control-panel header and the desktop icon. Files for use in docs, packaging, stores or wallpapers:

| Asset | Light/Cobalt | Monochrome white |
|---|---|---|
| SVG | [`assets/logo.svg`](assets/logo.svg) | [`assets/logo-mono.svg`](assets/logo-mono.svg) |
| PNG 512 px | [`assets/logo-512.png`](assets/logo-512.png) | [`assets/logo-mono-512.png`](assets/logo-mono-512.png) |
| PNG 256 px | [`assets/logo-256.png`](assets/logo-256.png) | — |
| PNG 128 px | [`assets/logo-128.png`](assets/logo-128.png) | — |
| PNG 64 px | [`assets/logo-64.png`](assets/logo-64.png) | — |

### Browser logo

The legacy Microsoft Edge-style blue **e**/swirl mark (transparent background) is provided as [`assets/browser.svg`](assets/browser.svg), 64/128/256/512 px PNGs ([`browser-64.png`](assets/browser-64.png), [`browser-128.png`](assets/browser-128.png), [`browser-256.png`](assets/browser-256.png), [`browser-512.png`](assets/browser-512.png)), and [`browser-mark-512.png`](assets/browser-mark-512.png). The runtime draws the same silhouette tinted to the dashboard ink (white on the Browser tile and launch splash; Edge blue on white pages/favicon).

The icon source is [`assets/icon.svg`](assets/icon.svg) (and [`packaging/wigimod.svg`](packaging/wigimod.svg) for the desktop entry). No Microsoft Segoe UI font files are included or redistributed; all UI text uses the bundled open-source Selawik family.

`.gitignore` excludes virtual environments, Python/tool caches, build outputs, logs, generated `artifacts/`, and local configuration (`config/dashboard.json`, `.env*`, local override files). Tracked config is the sanitized template `config/dashboard.default.json`.

## Relationship to the ElmorLabs WigiDash Linux package

`ElmorLabs-WigiDash/Linux_WigiDash_Package` is a monolithic Qt/QML application (`wigi_linux`), not a reusable driver library; its `EUsbIf`/`Wigidash_worker` code talks to the panel with class control requests (`0x21`/`0xA1`), page regions (`0x91`/`0x92`), region writes (`0x61`+bulk+`0x63`), page switches (`0x70`) and touch status (`0x33`). WigiMod's Linux backend implements that same protocol directly over libusb so it can decouple rendering from USB, coalesce row-band updates and own tap/swipe/long-press gestures. No ElmorLabs code is copied or linked. See [`docs/PROTOCOL.md`](docs/PROTOCOL.md) for the command table and measured link behaviour.

## Windows port: backend swap, not rewrite

The renderer, tile engine, animations, state, editor and navigation have no Linux-only imports. The implemented Windows backend is:

- **Display + input:** [WigiDashWidgetBackend.cs](wigimod/backends/windows/WigiDashWidgetBackend.cs) implements `IWidgetObject` / `IWidgetInstance` (5×4 = 1016×592) as a WigiDash Manager widget. It launches the bundled engine, receives framed BGRX frames and raises `WidgetUpdated`, forwarding `ClickEvent` as tap/long-press/swipe/scroll events.
- **Engine + services:** [bridge.py](wigimod/bridge.py) runs the normal 60 fps `Engine` with `BridgeDisplayBackend` / `BridgeInputSource`, `WindowsSensorProvider` (HWiNFO batches + Win32 CPU/RAM fallback), `WindowsMediaProvider` (GSMTC helper), the portable network content provider and persistent Playwright WebKit browser loader; paths/caches use `%APPDATA%\WigiMod` and `%LOCALAPPDATA%\WigiMod\cache`.
- **Direct USB fallback:** `wigimod run` on Windows can use pyusb/WinUSB through the same WigiDash display/touch backend when WigiDash Manager is not running. The extra virtual monitor capture page remains Linux-only.

The full protocol, install layout, build script and validation checklist are in [`docs/WINDOWS_BACKEND.md`](docs/WINDOWS_BACKEND.md).

## Notes and limitations

- Device visual updates are capped at 30 Hz by design; the 60 fps loop, animation and proof recording are internal render output.
- The proof video is a direct capture of rendered frames, not a camera recording.
- The Desktop page creates a **new virtual extra monitor** (1016×592) and injects touchscreen events through the combined RemoteDesktop + ScreenCast portal (absolute pointer fallback only if touchscreen was declined); GNOME requires one interactive approval on first use (or after a token/profile reset). The virtual monitor is active only while the Desktop page/session is active and disappears when you leave. The desktop mirror now opens its own on-screen keyboard when a text field is tapped in an AT-SPI-accessible host app and injects keys as real portal keyboard events (the portal asks once for keyboard permission; the restore token uses profile `virtual-touch-keyboard-v1`). The on-device IE view still has its own on-screen URL keyboard. Capture is damage-driven; the native PipeWire helper reads cursor metadata and `MirrorView` draws the host cursor locally (so cursor movement updates the panel even when Mutter 50 stops embedding cursor frames), only changed row bands are sent over USB, and local touch feedback is drawn at 60 fps. The POINTER chip places the host pointer on the extra monitor on demand.
- The **Browser** page/tile opens the in-app Windows 8.1 IE view (persistent headless Playwright WebKit renderer) rather than a host browser window; **Home** returns to the WigiMod Start screen, while Back/Forward walk per-tab history like a real browser. Set the startup `browser.home` in the control panel's **browser** pivot (or per-tile `options.url`) and leave it empty for a blank new-tab keyboard page. RSS story rows continue to open with sibling feed tabs.
- Weather data is from **MET Norway** (`api.met.no/weatherapi/locationforecast/2.0/compact`) with a descriptive User-Agent, 4-decimal coordinates and HTTP `Expires` respected; weather/RSS caches are stored in `~/.cache/wigimod/content.json` and stale data is kept on refresh failures. RSS/first load requires network access; Playwright WebKit (bundled with the RPM and Windows installer) is required for on-device IE webpage rendering (a clear error/retry screen is shown if unavailable).
- The running user service uses `--rt` plus `OPENBLAS_NUM_THREADS=1` / `OMP_NUM_THREADS=1` to keep the helper thread set small; occasional host-level preemption can still show 59 on the FPS chip, and logs report actual rates rather than hiding them.
- MPRIS artwork is not fetched; the media tile shows title, artist, state, equaliser and progress. The Now Playing detail adds MPRIS volume controls when the active player exposes `Volume`; players without a writable volume property keep the transport controls only.
- The media equaliser animates while a player reports `Playing`; a paused track remains static with a play glyph.
- The Linux backend uses WigiDash hardware pages 0 and 1 for the dashboard and detail view and page 2 for a second dashboard page. The WigiDash test unit reported brightness `0x32` = 50% at discovery; WigiMod sets the configured brightness (80 by default) on connect.
- Not affiliated with G.SKILL or ElmorLabs. "WigiDash" is a trademark of its owner.
