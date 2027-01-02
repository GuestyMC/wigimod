WigiMod for Windows (WigiDash Manager widget + control panel)
=============================================================
Requirements: Windows 10/11 x64 and G.SKILL WigiDash Manager.

WigiMod is open source under the MIT License. Bundled third-party components
(Selawik fonts under SIL OFL 1.1, the Windows engine runtime packages, etc.)
retain their own licenses; see LICENSE and THIRD_PARTY_NOTICES.md.

Installed files
---------------
* %APPDATA%\G.SKILL\WigiDashManager\Widgets\7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11\
    7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11.dll   WigiMod widget adapter (5x4)
    preview_5x4.png, thumb.png                 widget preview art
    default-dashboard.json                     default layout template
    engine\                                    self-contained Python 3.12 engine
                                               (numpy, Pillow, pycairo, pyusb,
                                                Playwright + WebKit, WigiMod core,
                                                themes, assets, Selawik fonts,
                                                LICENSE)
* %LOCALAPPDATA%\WigiMod\wigimod-gui.exe        WigiMod Control Panel
* %LOCALAPPDATA%\WigiMod\LICENSE                MIT license
* %LOCALAPPDATA%\WigiMod\THIRD_PARTY_NOTICES.md third-party notices
* %APPDATA%\WigiMod\dashboard.json             shared user configuration

Using the widget in WigiDash Manager
------------------------------------
1. Close WigiDash Manager completely (including the tray icon) and reopen it,
   or install while it is closed.
2. Add a page/space in WigiDash Manager, select the 5x4 **WigiMod** widget
   from the widget list and place it on the page. It fills the whole display
   (1016x592 active area).
3. HWiNFO sensors exposed by the Manager are mapped automatically to CPU/GPU/RAM/
   network tiles. Enable HWiNFO in WigiDash Manager if sensor tiles show "—".
4. The widget launches the bundled engine automatically as an isolated child
   process. It renders the same 60 fps Cairo dashboard, live tiles, weather,
   RSS, on-device browser, themes and edit mode as the Linux version. It does
   not open the USB panel directly, so it never conflicts with Manager.
5. Tap tiles for detail views; swipe to change pages; long-press a tile to
   enter customize mode (tap the on-tile corner buttons / modals to edit,
   resize, recolor, unpin or add tiles, then tap done to save). Swipe left/
   right changes pages; swipe up/down scrolls webpages in the on-device IE
   view. Tap the **Browser** tile on the Start page to open the on-device
   Windows 8.1 Internet Explorer view at browser.home (blank browser.home
   opens a new-tab page with the on-screen keyboard); tapping a story in a
   News tile opens it in the same browser with sibling stories as tabs. The
   browser has real per-tab Back/Forward history (disabled at the history
   ends), Home returns to the WigiMod Start screen, tapping a detected webpage
   text field opens the on-screen keyboard. Webpages render in a persistent
   headless Playwright WebKit context (bundled profile/cookies and engine), with
   DOM text-field hit boxes and a short settle window for JS-rendered content.

Control Panel and live reload
-----------------------------
WigiMod Control Panel edits the same %APPDATA%\WigiMod\dashboard.json shared
with the widget: background (black/white), accent, one-accent/colorful tiles,
FPS chip, live tile flips, 12-hour clock, brightness, extra-monitor FPS,
browser home URL, built-in/community themes (Apply theme / Import zip / Themes
folder) and "Edit JSON" for weather locations, feeds and per-tile options.
Theme/clock/browser-home changes are picked up live by the running widget
(about 0.35 s) without restarting WigiDash Manager; layout edits saved from
the on-device editor apply immediately too.

Engine bridge (advanced)
------------------------
The widget runs:
    engine\python.exe -m wigimod.bridge --config %APPDATA%\WigiMod\dashboard.json
The bridge protocol is newline JSON on stdin and framed 1016x592 BGRX frames
on stdout (see docs/WINDOWS_BACKEND.md). You can also run the engine standalone
for previews/tests with engine\python.exe -m wigimod preview -o preview.png
or run it directly over USB with engine\python.exe -m wigimod run if the
WigiDash WinUSB driver is bound and WigiDash Manager is not running.

Themes and branding
-------------------
Built-in and community themes live in engine\themes and the control-panel
themes folder; see engine\THEMES.md for the data-only theme format. The app
mark is the Cobalt rounded-square W in engine\assets\logo.svg (plus PNGs and
monochrome variants).

Uninstall
---------
Use Apps & features or the uninstaller in %LOCALAPPDATA%\WigiMod. Your
%APPDATA%\WigiMod\dashboard.json is preserved.
