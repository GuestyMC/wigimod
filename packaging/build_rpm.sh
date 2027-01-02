#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
VERSION=1.2.1
STAGE="$ROOT/packaging/rpmbuild"
rm -rf "$STAGE"
mkdir -p "$STAGE/SOURCES" "$STAGE/BUILD" "$STAGE/RPMS" "$STAGE/SRPMS" "$STAGE/BUILDROOT" "$STAGE/SPECS"
# Stage only installation payload files.
STAGEROOT="$STAGE/stage/wigimod-$VERSION"
mkdir -p "$STAGEROOT"
cp -a wigimod assets themes THEMES.md README.md LICENSE THIRD_PARTY_NOTICES.md "$STAGEROOT/"
mkdir -p "$STAGEROOT/config"
cp -a config/dashboard-2page.example.json config/dashboard.default.json "$STAGEROOT/config/"
cp config/dashboard.default.json "$STAGEROOT/config/dashboard.json"
mkdir -p "$STAGEROOT/contrib" "$STAGEROOT/packaging"
cp -a contrib/gnome-extension "$STAGEROOT/contrib/"
cp -a contrib/xdg-desktop-portal-1.21.1-virtual-touch.patch "$STAGEROOT/contrib/"
cp packaging/wigimod-cli packaging/wigimod-gui packaging/wigimod-run \
   packaging/wigimod.service packaging/wigimod.desktop packaging/wigimod.svg "$STAGEROOT/packaging/"
"$ROOT/packaging/bundle_webkit_linux.sh" "$STAGEROOT"
rm -rf "$STAGEROOT/wigimod"/__pycache__ "$STAGEROOT/wigimod"/*/__pycache__ "$STAGEROOT/wigimod"/*/*/__pycache__
tar -C "$STAGE/stage" -czf "$STAGE/SOURCES/wigimod-$VERSION.tar.gz" "wigimod-$VERSION"
cp packaging/wigimod.spec "$STAGE/SPECS/"
rpmbuild -bb --define "_topdir $STAGE" "$STAGE/SPECS/wigimod.spec"
mkdir -p "$ROOT/dist"
cp "$STAGE"/RPMS/*/wigimod-$VERSION-*.rpm "$ROOT/dist/"
ls -l "$ROOT/dist"/wigimod-*.rpm
