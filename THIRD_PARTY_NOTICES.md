# Third-party notices

WigiMod itself is released under the [MIT License](LICENSE). The following
third-party components are included in the source tree, the Linux package, or
the self-contained Windows installer, and remain under their own licenses.

## Selawik fonts

- Files: `assets/fonts/Selawik-*.ttf`
- License: SIL Open Font License 1.1 (OFL-1.1), with reserved font name
  "Selawik"
- Copyright: Microsoft Corporation
- Full license text: [`assets/fonts/Selawik-LICENSE.txt`](assets/fonts/Selawik-LICENSE.txt)

Selawik is used for all dashboard and control-panel typography as an
open-source, metric-compatible replacement for Segoe UI. No Microsoft Segoe UI
font files are redistributed.

## GNOME Shell extension (optional)

- Folder: `contrib/gnome-extension/topbar-all-monitors@fa8i.github.io/`
- License: GPL-3.0-or-later
- Copyright: 2026 Fabian
- Full license text: [`contrib/gnome-extension/topbar-all-monitors.LICENSE`](contrib/gnome-extension/topbar-all-monitors.LICENSE)

This optional extension is copied to `/usr/share/wigimod/` by the RPM for
reference; it is not installed into the user's GNOME extensions directory.

## xdg-desktop-portal virtual-input patch

- File: `contrib/xdg-desktop-portal-1.21.1-virtual-touch.patch`
- Upstream project: xdg-desktop-portal
- License: LGPL-2.1-or-later (inherits the licensing of the patched upstream
  source files)

The patch is a small diff against upstream xdg-desktop-portal 1.21.1 and does
not contain the upstream source tree. It is included for users who need to
rebuild their distribution's `xdg-desktop-portal` to route touch/pointer input
to virtual ScreenCast streams.

## Bundled Playwright WebKit browser runtime (Linux RPM and Windows installer)

The on-device browser uses Playwright's persistent headless WebKit engine.
`packaging/bundle_webkit_linux.sh` stages the Python packages and headless
WebKit runtime in the Linux RPM, and `packaging/windows/build_engine.sh` stages
the equivalent Windows packages and WebKit browser in the installer:

| Component | Version at time of writing | License |
|---|---|---|
| Playwright (Python package + driver) | 1.66.1 | Apache-2.0 |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |
| Playwright WebKit build | 27.2 (revision 2413) | LGPL-2.1-or-later and BSD-style licenses (includes WebKit and third-party components) |
| ICU runtime (Linux bundle) | 74.2 (`libicu74`, Ubuntu 24.04) | MIT / Unicode license |
| libjpeg-turbo runtime (Linux bundle) | 2.1.5 (`libjpeg-turbo8`, Ubuntu 24.04) | BSD-3-Clause, Zlib and IJG-style licenses |

The RPM installs Playwright, greenlet, ICU 74 and libjpeg-turbo 8 license and
copyright files under `/usr/share/licenses/wigimod/`; the Playwright driver
carries its own LICENSE inside `playwright/driver/`. The Windows wheels retain their license metadata
inside `Lib/site-packages/*.dist-info/`. The bundled WebKit runtime is
redistributed unmodified apart from adding the two Linux compatibility
libraries listed above beside the Playwright WPE bundle libraries.

## Bundled Windows engine components

`packaging/windows/build_engine.sh` assembles a self-contained Windows runtime
under the widget's `engine\` directory from upstream binary distributions:

| Component | Version at time of writing | License |
|---|---|---|
| CPython embeddable runtime | 3.12.10 | Python Software Foundation License 2.0 (PSF-2.0) |
| NumPy | 2.6.0 | BSD-3-Clause plus bundled component licenses (0BSD, MIT, CC0-1.0) |
| Pillow | 13.0.0 | MIT-CMU (HPND) |
| pycairo | 1.29.2 | LGPL-2.1-only OR MPL-1.1 |
| pyusb | 1.3.1 | BSD-3-Clause |
| Playwright | 1.66.1 | Apache-2.0 |
| greenlet | 3.5.6 | MIT AND PSF-2.0 |

The embedded distributions retain their own license files and metadata inside
`Lib/site-packages/` and the CPython runtime directory. The exact versions are
determined by the wheel cache at build time; see each package's `*.dist-info`
metadata for the authoritative license files.

## System/runtime dependencies (not bundled in source)

The Linux build uses system packages whose licenses remain with those
projects: Python, PyGObject, GTK 4, Cairo, NumPy, Pillow, PyUSB, libusb,
PipeWire, GStreamer, xdg-desktop-portal, at-spi2-core (desktop text-field detection), and FFmpeg (recording), plus
the system libraries used by the bundled Playwright WebKit engine (GTK/GLib,
GStreamer, libsoup, ICU, fontconfig/freetype, and related graphics/codec
libraries). WigiMod imports these at runtime and does not redistribute them
in the source tree; the Linux RPM and Windows installer bundle the Playwright
WebKit runtime as described above.

## WigiDash trademark and platform

WigiMod is an independent project and is not affiliated with G.SKILL or
ElmorLabs. "WigiDash" is a trademark of its owner. The WigiDash Manager widget
framework DLL is supplied by WigiDash Manager at runtime and is not
redistributed by WigiMod; the `WigiDashWidgetFrameworkStub` directory contains
only an API-compatible compile-time stub written for this project under the
MIT License.
