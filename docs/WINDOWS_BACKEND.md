# Windows: WigiDash Manager widget + bundled engine

WigiMod runs on Windows 10/11 as a **5×4 WigiDash Manager widget** that hosts
the same Python/Cairo 60 fps dashboard engine used on Linux, plus a Win32
control panel for configuration. The installer is self-contained: it bundles
the widget DLL, CPython 3.12 embeddable, numpy/Pillow/pycairo/pyusb,
Playwright/WebKit, fonts, themes and the WigiMod Python package.

```
WigiDash Manager ── IWidgetObject/IWidgetInstance ──▶ WigiModWidget DLL (C#)
       ▲                                             │ stdout: framed BGRX frames
       │ WidgetUpdated(Bitmap 1016×592)              │ stdin : newline JSON events
       │ ClickEvent / SensorUpdated                  ▼
       └────────────────────────────────────  engine\python.exe -m wigimod.bridge
                                               (full 60 fps core, weather/RSS,
                                                browser, themes, GSMTC media)
```

## Install layout

`packaging/windows/build_windows.sh` builds all pieces and
`dist/WigiMod-Setup-1.2.2.exe` installs:

```
%APPDATA%\G.SKILL\WigiDashManager\Widgets\7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11\
  7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11.dll   widget (net472, WPF)
  preview_5x4.png / thumb.png                Manager preview art
  default-dashboard.json                     default config template
  engine\python.exe                          CPython 3.12 embeddable
  engine\Lib\site-packages\                  numpy, Pillow, pycairo, pyusb,
                                               Playwright + greenlet
  engine\playwright-browsers\webkit-2413\    bundled headless Playwright WebKit
  engine\wigimod\                            portable core (no Linux imports)
  engine\assets\fonts, engine\themes\        bundled Selawik fonts and themes
  engine\LICENSE, THIRD_PARTY_NOTICES.md     open-source license notices
%LOCALAPPDATA%\WigiMod\wigimod-gui.exe        Win32 control panel
%LOCALAPPDATA%\WigiMod\LICENSE                MIT license
%LOCALAPPDATA%\WigiMod\THIRD_PARTY_NOTICES.md third-party notices
%APPDATA%\WigiMod\dashboard.json              shared configuration
```

WigiDash Manager loads widgets from
`Widgets\<GUID>\<GUID>.dll`; the engine folder is resolved relative to that
DLL (`<widget folder>\engine\python.exe`). The DLL never touches USB; Manager
remains the single display owner. `RemoveWidgetInstance`/`OnRemove` stop the
engine process, unsubscribe sensors and stop monitoring HWiNFO items.

## Widget behaviour

- **Display:** `WigiModWidget` supports `WidgetSize(5, 4)` = 1016×592. The
  Python bridge backend crops the engine's 1024×600 active inset 4 and writes
  framed frames on stdout:

  ```
  u32 payload_len (=1016*592*4) | u32 width | u32 height | u32 seq | BGRX rows
  ```

  Identical consecutive frames are skipped; `RequestUpdate()` forces a frame.
  `ReaderSupervisor` recreates the process with backoff if it exits.
  `%APPDATA%\WigiMod\dashboard.json` is created from the bundled default on
  first launch.

- **Input:** ClickEvent coordinates (1016×592) get the 4 px inset and map to the
  logical 1024×600 canvas:
  `Single→tap`, `Long→long_press`, `SwipeLeft/Right→swipe_left/right`,
  `SwipeUp/Down→scroll_down/up` (synthesized short drag so the on-device browser
  scrolls), `Double/None` ignored. Raw `touch_down/move/up` JSON messages are
  also accepted by `BridgeInputSource` for drag paths (e.g. custom input
  sources). Long-press enters customize mode; `EditorSession.handle_tap` makes
  the DONE/THEME/+ADD buttons, gallery, colours, options and theme swatches
  work with discrete widget clicks. Drag-to-move remains raw-touch only.

- **Start page:** the bridge opens on the page named `start` (or the first tile
  page) instead of the leftmost Linux-only Desktop mirror placeholder. The
  Desktop page still exists in the layout and shows a Windows-specific
  placeholder if visited.

- **HWiNFO sensors:** `WigiModInstance` enumerates `IWidgetManager.GetSensorList()`,
  maps names/units to `SensorReading` fields, calls `AddMonitoringItem` and
  forwards `SensorUpdated` values as 2 Hz sensor batches. Mapping is name/unit
  based because HWiNFO IDs differ between machines. `SensorMapping` handles CPU
  temp/load/clock, GPU temp/load/clock/VRAM, physical memory %, used/available/
  total, and network down/up with GHz/kB/MB scale conversion.
  `WindowsSensorProvider` also merges a small Win32 fallback (CPU load, CPU
  model/core count, RAM) so tiles show data even before the first sensor batch.

- **Media:** `WindowsMediaProvider` uses Windows GSMTC through the bundled
  `gsmtc.ps1` helper (`powershell.exe -NoProfile -NonInteractive -File ...`);
  it works with any media session Windows exposes (Spotify, browsers, Media
  Player, etc.) and forwards play/pause/next/previous controls. If the helper is
  unavailable it falls back to bridge `{"type":"media",...}` updates.

- **Content and on-device browser:** `WindowsContentProvider` is the same
  stdlib MET Norway/RSS network provider and cache as Linux (cache under
  `%LOCALAPPDATA%\WigiMod\cache`). `WebKitPageLoader` (shared with Linux)
  runs a persistent headless Playwright WebKit page using the bundled
  `engine\playwright-browsers\webkit-2413` runtime; the worker thread owns one
  browser context/page, keeps cookies and storage in
  `%LOCALAPPDATA%\WigiMod\cache\webkit-profile` across requests and service
  restarts, extracts DOM text-field hit boxes, decodes screenshots with Pillow
  and caches them under `%LOCALAPPDATA%\WigiMod\cache\pages`. The layout includes a dedicated
  **Browser** page/tab (`kind: "browser"`, listed in the device pivot as
  `browser` next to start/world/desktop) plus a **Browser** tile on Start;
  both open the on-device IE view at the startup `browser.home` (blank opens
  the new-tab keyboard; an optional per-tile `options.url` overrides it), and
  News story taps open the same view with sibling tabs. The on-device IE view
  has full per-tab browser Back/Forward history (disabled at the history
  ends), Home returns to the WigiMod Start screen, and tabs/keyboard support
  works from Widget clicks; page scroll uses SwipeUp/SwipeDown. Tapping a
  detected webpage text field opens the on-screen keyboard; non-field taps
  and scroll drags do not. WebKit renders with its native user-agent, a
  persistent profile and a short settle window for JS-rendered content.

- **Fonts/themes:** `load_fonts()` registers bundled Selawik faces process-wide
  with GDI `AddFontResourceExW(FR_PRIVATE)`; Cairo's Win32 backend resolves
  them without a system install. Only the open-source Selawik faces (SIL OFL
  1.1) are staged and installed; no proprietary Segoe UI font files are
  bundled. Built-in themes, wallpapers and PNG/JPEG glyphs
  work; SVG assets additionally need Rsvg/GI (PNG/JPEG work out of the box).
  Theme/clock/accent changes saved to `dashboard.json` hot-reload live (~0.35 s),
  same as Linux; layout changes saved from the on-device editor apply live too.

- **Control panel:** the Win32 `wigimod-gui.exe` edits background, accent,
  one-accent/colorful tiles, FPS chip, live tile flips, 12-hour clock, browser
  home, brightness, extra-monitor FPS, and built-in/community themes
  (Apply theme / Import zip / Themes folder); "Edit JSON" opens `dashboard.json`
  for weather locations, feeds and per-tile options. Saved theme,
  clock and browser-home settings are picked up by the running widget without
  restarting Manager. The portable engine also supports MPRIS-style volume
  actions (`volume_up`, `volume_down`, `mute`) and the live control-panel MP4
  recording request/status protocol on Linux; the Win32 control panel itself
  remains focused on configuration, themes and browser settings.

- **Direct USB fallback:** `wigimod run` on Windows uses the same pyusb/WinUSB
  display/touch backend if WigiDash Manager is closed and the WinUSB driver is
  bound (otherwise use the Manager widget). The extra-monitor capture page is
  Linux-only; Windows shows its styled placeholder.

## Bridge protocol

stdin (UTF-8 JSON lines, C#/wrapper → engine):

```json
{"type":"tap","x":210,"y":155}
{"type":"long_press","x":210,"y":155}
{"type":"swipe_left","x":600,"y":300}
{"type":"swipe_right","x":410,"y":300}
{"type":"scroll_down","x":500,"y":300}
{"type":"scroll_up","x":500,"y":300}
{"type":"touch_down","x":210,"y":155}
{"type":"touch_move","x":210,"y":165}
{"type":"touch_up","x":210,"y":170}
{"type":"sensors","ts":123.4,"values":{"cpu_temp_c":61,"cpu_load_pct":22}}
{"type":"media","available":true,"title":"Song","artist":"Artist","playback_status":"Playing","position_s":12.5,"length_s":201}
{"type":"media_play_pause"}
{"type":"media_next"} | {"type":"media_previous"}
{"type":"sleep"} | {"type":"wake"} | {"type":"request_frame"} | {"type":"reload"}
{"type":"fps","visible":true}
{"type":"quit"}
```

stdout is binary frames only. stderr carries logs plus optional
`WIGIMOD-CTL <json>` lines (e.g. `{"type":"media_control","action":"next"}`).

`python -m wigimod.bridge --config <json> --width 1016 --height 592` can also
be run standalone for diagnostics or tests; `--duration`, `--metrics`,
`--no-content`, `--no-browser`, `--no-native-media` and `--no-native-sensors`
are available for headless tests.

## Building

Linux build machine (requires mingw-w64, makensis, .NET SDK for the widget,
network on first engine staging):

```sh
packaging/windows/build_windows.sh
```

It compiles `wigimod-gui.exe`, builds `7d2e...dll` against
`WigiDashWidgetFrameworkStub/` (or pass `FRAMEWORK_DLL=...` to compile against
the real Manager DLL), stages the CPython 3.12 embeddable engine, wheels and Playwright WebKit,
then builds `dist/WigiMod-Setup-1.2.2.exe`. The build copies the MIT
`LICENSE` and `THIRD_PARTY_NOTICES.md` into both the installer and the staged
engine.

Windows build machine: open the `WigiModWidget` project with the .NET SDK /
Visual Studio against `WigiDashWidgetFramework.dll` from
`C:\Program Files (x86)\G.SKILL\WigiDash Manager\`, or use the release
installer. The compile stub is never installed; WigiDash Manager provides the
real framework DLL at runtime.

## Automated checks

`tests/test_windows_bridge.py` exercises the bridge display framing/cropping,
changed-frame coalescing, RequestUpdate/pause/wake, sensor aliases and numeric
filtering, media bridge updates + control fallback, raw touch mapping, Windows
path overrides, an end-to-end `python -m wigimod.bridge` subprocess stream, the
Windows CLI dispatch path on headless preview, and discrete-tap editor flow.
The C# widget compiles with zero warnings against the framework API surface.
Actual WigiDash Manager UI/WPF execution and HWiNFO/GSMTC hardware behaviour
require a Windows 10/11 machine with Manager and HWiNFO.
