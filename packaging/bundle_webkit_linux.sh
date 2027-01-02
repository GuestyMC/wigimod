#!/usr/bin/env bash
# Stage the Playwright Python runtime and headless WebKit browser for the RPM.
#
# The WebKit Playwright build targets Ubuntu 24.04 and needs libicu74 and
# libjpeg-turbo8 (Fedora ships newer sonames), so those Ubuntu runtime
# libraries are staged beside the bundled WPE WebKit libraries.  Only the
# headless WPE MiniBrowser subtree is copied (the GTK viewer is unused).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${1:?usage: bundle_webkit_linux.sh DEST_DIR}"
VENV_PY="${WIGIMOD_VENV_PY:-$ROOT/.venv/bin/python}"
CACHE="${WIGIMOD_LINUX_WEBKIT_CACHE:-$ROOT/packaging/.cache}"
mkdir -p "$CACHE" "$DEST"

SITE="$("$VENV_PY" - <<'PY'
from pathlib import Path
import greenlet, playwright
print(Path(playwright.__file__).resolve().parent.parent)
PY
)"
WEBKIT_REV="$("$VENV_PY" - <<'PY'
import json
from pathlib import Path
import playwright
p = Path(playwright.__file__).resolve().parent / "driver" / "package" / "browsers.json"
data = json.loads(p.read_text(encoding="utf-8"))
print(next(str(b["revision"]) for b in data["browsers"] if b["name"] == "webkit"))
PY
)"
echo "==> staging Playwright Python + WebKit revision $WEBKIT_REV"
PLAYWRIGHT_SKIP_VALIDATE_HOST_REQUIREMENTS=1 "$ROOT/.venv/bin/playwright" install webkit >/dev/null 2>&1 || true
BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$HOME/.cache/ms-playwright}"
SRC="$BROWSERS_PATH/webkit-$WEBKIT_REV"
if [ ! -x "$SRC/pw_run.sh" ] || [ ! -x "$SRC/minibrowser-wpe/MiniBrowser" ]; then
  echo "error: Playwright WebKit $WEBKIT_REV not found under $BROWSERS_PATH" >&2
  echo "       run: $ROOT/.venv/bin/playwright install webkit" >&2
  exit 1
fi

rm -rf "$DEST/playwright" "$DEST/greenlet" "$DEST/LICENSES" "$DEST/playwright-browsers"
mkdir -p "$DEST/LICENSES" "$DEST/playwright-browsers/webkit-$WEBKIT_REV"
cp -a "$SITE/playwright" "$DEST/playwright"
cp -a "$SITE/greenlet" "$DEST/greenlet"
find "$DEST/playwright" "$DEST/greenlet" -type d -name '__pycache__' -prune -exec rm -rf {} +
cp "$SITE"/playwright-*.dist-info/licenses/LICENSE "$DEST/LICENSES/playwright-LICENSE"
cp "$SITE"/greenlet-*.dist-info/licenses/LICENSE "$DEST/LICENSES/greenlet-LICENSE"
cp "$SITE"/greenlet-*.dist-info/licenses/LICENSE.PSF "$DEST/LICENSES/greenlet-LICENSE.PSF"

BROWSER_DEST="$DEST/playwright-browsers/webkit-$WEBKIT_REV"
cp -a "$SRC/pw_run.sh" "$SRC/protocol.json" "$SRC/INSTALLATION_COMPLETE" "$BROWSER_DEST/"
cp -a "$SRC/minibrowser-wpe" "$BROWSER_DEST/"

# Ubuntu 24.04 compatibility libraries for the Playwright WebKit build.
fetch_deb() {
  local name="$1" url="$2"
  if [ ! -f "$CACHE/$name" ]; then
    echo "==> downloading $name"
    curl -fL --retry 3 --max-time 180 -o "$CACHE/$name.tmp" "$url"
    mv "$CACHE/$name.tmp" "$CACHE/$name"
  fi
}
ICU_DEB="libicu74_74.2-1ubuntu3_amd64.deb"
JPEG_DEB="libjpeg-turbo8_2.1.5-2ubuntu2_amd64.deb"
fetch_deb "$ICU_DEB" "http://mirrors.kernel.org/ubuntu/pool/main/i/icu/$ICU_DEB"
fetch_deb "$JPEG_DEB" "http://mirrors.kernel.org/ubuntu/pool/main/libj/libjpeg-turbo/$JPEG_DEB"
for deb in "$ICU_DEB" "$JPEG_DEB"; do
  work="$CACHE/extract-${deb%.deb}"
  rm -rf "$work"
  mkdir -p "$work"
  (cd "$work" && ar x "$CACHE/$deb" && tar -xf data.tar.*)
done
SYS_LIB="$BROWSER_DEST/minibrowser-wpe/sys/lib"
ICU_WORK="$CACHE/extract-${ICU_DEB%.deb}"
JPEG_WORK="$CACHE/extract-${JPEG_DEB%.deb}"
cp -a "$ICU_WORK"/usr/lib/x86_64-linux-gnu/libicu*.so.74* "$SYS_LIB/"
cp -a "$JPEG_WORK"/usr/lib/x86_64-linux-gnu/libjpeg.so.8* "$SYS_LIB/"
cp "$ICU_WORK/usr/share/doc/libicu74/copyright" "$DEST/LICENSES/icu74-copyright"
cp "$JPEG_WORK/usr/share/doc/libjpeg-turbo8/copyright" "$DEST/LICENSES/libjpeg-turbo8-copyright"

MISSING="$(LD_LIBRARY_PATH="$BROWSER_DEST/minibrowser-wpe/lib:$SYS_LIB" \
  ldd "$BROWSER_DEST/minibrowser-wpe/bin/MiniBrowser" 2>/dev/null | grep 'not found' || true)"
if [ -n "$MISSING" ]; then
  echo "error: bundled WebKit still has missing libraries:" >&2
  echo "$MISSING" >&2
  exit 1
fi
echo "==> Playwright WebKit staged at $DEST"
