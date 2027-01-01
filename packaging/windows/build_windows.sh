#!/usr/bin/env bash
# Build the complete Windows deliverable:
#  - control panel configurator exe (mingw-w64)
#  - WigiDash Manager widget DLL (net472, WPF)
#  - self-contained Python 3.12 engine (embeddable runtime + wheels)
#  - NSIS installer with everything (dist/WigiMod-Setup-1.0.0.exe)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$ROOT/packaging/windows"
cd "$ROOT"
cp -f "$ROOT/config/dashboard.json" "$HERE/stage/default-dashboard.json"
cp -f "$ROOT/LICENSE" "$HERE/stage/LICENSE"
cp -f "$ROOT/THIRD_PARTY_NOTICES.md" "$HERE/stage/THIRD_PARTY_NOTICES.md"
# Control-panel configurator (Win32 C, cross-compiled with mingw-w64)
echo "==> compiling wigimod-gui.exe"
x86_64-w64-mingw32-gcc -O2 -mwindows -s \
  -o "$HERE/stage/wigimod-gui.exe" "$HERE/wigimod_gui.c" \
  -lcomctl32 -lshell32 -lshlwapi -lole32 -luuid -lcomdlg32
"$HERE/build_widget.sh"
# Preview + widget 1016x592 crop
if [ -f "$ROOT/artifacts/wigidash-start.png" ]; then
  "$ROOT/.venv/bin/python" - "$ROOT" <<'PY'
import sys
from PIL import Image
from pathlib import Path
root = Path(sys.argv[1])
img = Image.open(root / "artifacts" / "wigidash-start.png").convert("RGB")
crop = img.crop((4, 4, 1020, 596))
crop.save(root / "packaging/windows/stage/preview_5x4.png")
crop.save(root / "packaging/windows/stage/widget/preview_5x4.png")
crop.resize((200, 145), Image.LANCZOS).save(root / "packaging/windows/stage/thumb.png")
crop.resize((200, 145), Image.LANCZOS).save(root / "packaging/windows/stage/widget/thumb.png")
PY
fi
"$HERE/build_engine.sh" "$HERE/stage/widget/engine"
echo "==> building NSIS installer"
if command -v makensis >/dev/null 2>&1; then
  NSIS_SHARE="${WIGIMOD_NSIS_SHARE:-/tmp/opencode/nsis-share}"
  if [ ! -x "$NSIS_SHARE/Stubs/zlib-x86-unicode" ] && [ ! -x /usr/share/nsis/Stubs/zlib-x86-unicode ]; then
    # Fedora's mingw-nsis-base ships only the amd64-unicode stubs while its
    # makensis defaults to x86-unicode.  Build a private share directory with
    # the existing stubs aliased for the default name (the produced installer
    # is still a normal NSIS package for amd64 Windows).
    rm -rf "$NSIS_SHARE"
    mkdir -p "$NSIS_SHARE"
    cp -a /usr/share/nsis/Include /usr/share/nsis/Plugins /usr/share/nsis/Contrib /usr/share/nsis/Bin "$NSIS_SHARE/"
    mkdir -p "$NSIS_SHARE/Stubs"
    cp -a /usr/share/nsis/Stubs/* "$NSIS_SHARE/Stubs/"
    for kind in zlib zlib_solid bzip2 bzip2_solid lzma lzma_solid; do
      cp -f "$NSIS_SHARE/Stubs/${kind}-amd64-unicode" "$NSIS_SHARE/Stubs/${kind}-x86-unicode"
    done
  fi
  (cd "$HERE" && NSISDIR="$NSIS_SHARE" makensis -V2 installer.nsi)
else
  echo "makensis not found; skipping installer (stage is ready)" >&2
  exit 0
fi
ls -lh "$ROOT/dist/WigiMod-Setup-1.0.0.exe"
