%global debug_package %{nil}
%global __os_install_post %{nil}

Name:           wigimod
Version:        1.2.2
Release:        1%{?dist}
Summary:        Metro live-tile dashboard for G.SKILL WigiDash (Linux and Windows)
License:        MIT AND OFL-1.1 AND GPL-3.0-or-later AND LGPL-2.1-or-later AND Apache-2.0 AND BSD-3-Clause AND Zlib
URL:            https://github.com/GuestyMC/wigimod
Source0:        %{name}-%{version}.tar.gz
BuildArch:      x86_64
BuildRequires:  gcc
BuildRequires:  pkgconfig(libpipewire-0.3)
Requires:       python3
Requires:       python3-cairo
Requires:       python3-pillow
Requires:       python3-gobject
Requires:       gtk4
Requires:       at-spi2-core
Requires:       ffmpeg
Requires:       python3-numpy
Requires:       python3-pyusb
Requires:       libusb1
Requires:       gstreamer1
Requires:       gstreamer1-plugins-base
Requires:       pipewire-libs
Requires:       pipewire-gstreamer
Requires:       xdg-desktop-portal
Requires:       xdg-desktop-portal-gnome

%description
WigiMod is an open-source Windows Phone / Windows 8 Metro live-tile dashboard
for the G.SKILL WigiDash touchscreen, with an on-device editor, live-tile
flips, a Browser tile and on-device Internet Explorer view, black/white and
community themes, extra virtual monitor with touchscreen input, CLI and a GTK4
control panel. Windows support is provided as a WigiDash Manager widget and
Win32 control panel.

%prep
%setup -q

%build
gcc %{optflags} -O2 -Wall -Wextra -Wno-unused-parameter -o wigimod-mirror-capture \
    wigimod/backends/linux/mirror_capture.c $(pkg-config --cflags --libs libpipewire-0.3)

%install
mkdir -p %{buildroot}/usr/lib/wigimod
cp -a wigimod %{buildroot}/usr/lib/wigimod/
cp -a assets %{buildroot}/usr/lib/wigimod/
cp -a config %{buildroot}/usr/lib/wigimod/
cp -a themes %{buildroot}/usr/lib/wigimod/
cp -a playwright greenlet %{buildroot}/usr/lib/wigimod/
cp -a playwright-browsers %{buildroot}/usr/lib/wigimod/
install -Dm755 wigimod-mirror-capture %{buildroot}/usr/libexec/wigimod/wigimod-mirror-capture
install -Dm644 THEMES.md %{buildroot}/usr/share/doc/wigimod/THEMES.md
install -Dm644 LICENSE %{buildroot}%{_licensedir}/%{name}/LICENSE
install -Dm644 THIRD_PARTY_NOTICES.md %{buildroot}%{_licensedir}/%{name}/THIRD_PARTY_NOTICES.md
install -Dm644 LICENSES/playwright-LICENSE %{buildroot}%{_licensedir}/%{name}/playwright-LICENSE
install -Dm644 LICENSES/greenlet-LICENSE %{buildroot}%{_licensedir}/%{name}/greenlet-LICENSE
install -Dm644 LICENSES/greenlet-LICENSE.PSF %{buildroot}%{_licensedir}/%{name}/greenlet-LICENSE.PSF
install -Dm644 LICENSES/icu74-copyright %{buildroot}%{_licensedir}/%{name}/icu74-copyright
install -Dm644 LICENSES/libjpeg-turbo8-copyright %{buildroot}%{_licensedir}/%{name}/libjpeg-turbo8-copyright
install -Dm755 packaging/wigimod-cli %{buildroot}/usr/bin/wigimod
install -Dm755 packaging/wigimod-gui %{buildroot}/usr/bin/wigimod-gui
install -Dm755 packaging/wigimod-run %{buildroot}/usr/bin/wigimod-run
install -Dm644 packaging/wigimod.service %{buildroot}/usr/lib/systemd/user/wigimod.service
install -Dm644 packaging/wigimod.desktop %{buildroot}/usr/share/applications/wigimod.desktop
install -Dm644 packaging/wigimod.svg %{buildroot}/usr/share/icons/hicolor/scalable/apps/wigimod.svg
mkdir -p %{buildroot}/usr/share/wigimod
cp -a contrib/gnome-extension %{buildroot}/usr/share/wigimod/
install -Dm644 contrib/xdg-desktop-portal-1.21.1-virtual-touch.patch %{buildroot}/usr/share/wigimod/xdg-desktop-portal-1.21.1-virtual-touch.patch
install -Dm644 README.md %{buildroot}/usr/share/doc/wigimod/README.md

%post
update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
gtk-update-icon-cache /usr/share/icons/hicolor >/dev/null 2>&1 || true

%files
/usr/bin/wigimod
/usr/bin/wigimod-gui
/usr/bin/wigimod-run
/usr/lib/wigimod
/usr/libexec/wigimod/wigimod-mirror-capture
/usr/lib/systemd/user/wigimod.service
/usr/share/applications/wigimod.desktop
/usr/share/icons/hicolor/scalable/apps/wigimod.svg
/usr/share/wigimod
/usr/share/doc/wigimod
%license %{_licensedir}/%{name}/LICENSE
%license %{_licensedir}/%{name}/THIRD_PARTY_NOTICES.md
%license %{_licensedir}/%{name}/playwright-LICENSE
%license %{_licensedir}/%{name}/greenlet-LICENSE
%license %{_licensedir}/%{name}/greenlet-LICENSE.PSF
%license %{_licensedir}/%{name}/icu74-copyright
%license %{_licensedir}/%{name}/libjpeg-turbo8-copyright

%changelog
* Fri Jan 01 2027 WigiMod <noreply@example.invalid> - 1.2.2-1
- Center the videos tile icon vertically and play glyph precisely in its
  film-strip frame.
* Fri Jan 01 2027 WigiMod <noreply@example.invalid> - 1.2.1-1
- Fix the wide clock-tile date flip face (month/year overlap) and make global
  12-hour clock settings consistent across all clock and weather faces.
- Redesign the control panel videos tile icon with a clean centered film strip
  and play glyph.
* Fri Jan 01 2027 WigiMod <noreply@example.invalid> - 1.2.0-1
- Add a desktop on-screen keyboard that opens when tapping text fields in the
  mirrored desktop (AT-SPI focus detection + portal keyboard injection).
- Add screen recording start/stop tiles to the control panel, saving H.264
  MP4s to ~/Videos/WigiMod (up to 5 minutes, via the live service).
- Add MPRIS volume down/mute/up controls to the Now Playing detail view.
- Fix the webpage-field keyboard being dismissed by a digitizer bounce tap and
  fix clipped descenders in large detail-view titles.
* Fri Jan 01 2027 WigiMod <noreply@example.invalid> - 1.1.0-1
- Replace the old headless browser backend with a persistent Playwright
  WebKit browser (persistent profile, reusable page/process, DOM text-field
  detection) and bundle the WebKit runtime in the RPM.
* Fri Jan 01 2027 WigiMod <noreply@example.invalid> - 1.0.2-1
- Invalidate pre-1.0.1 page cache entries without DOM text-field metadata so
  webpage inputs (e.g. DuckDuckGo's Search privately box) become tappable.
- Browser Home/Back/Forward fixes, detected text-field keyboard,
  Cloudflare-friendly headless browser profile/flags, tile text ellipsis,
  Edge browser logo alignment and control-panel screenshot tile.
* Fri Jan 01 2027 WigiMod <noreply@example.invalid> - 1.0.0-1
- Initial packaged build with GTK4 control panel and extra virtual monitor.
