#!/usr/bin/env bash
# Assemble the self-contained Windows engine runtime for the WigiMod widget.
# Downloads CPython embeddable + binary wheels + Playwright WebKit browser,
# copies the portable WigiMod Python package, fonts, themes and config.
# Requires network on first run.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
PY_VER="${WIGIMOD_WIN_PYVER:-3.12.10}"
PY_ABI="${WIGIMOD_WIN_PYABI:-312}"
CACHE="${WIGIMOD_WINDOWS_CACHE:-$ROOT/packaging/windows/.cache}"
OUT="${1:-$ROOT/packaging/windows/stage/widget/engine}"
mkdir -p "$CACHE" "$OUT"
PYZIP="$CACHE/python-$PY_VER-embed-amd64.zip"
if [ ! -f "$PYZIP" ]; then
  echo "==> downloading CPython $PY_VER embeddable"
  curl -fL --retry 3 --max-time 180 -o "$PYZIP.tmp" \
    "https://www.python.org/ftp/python/$PY_VER/python-$PY_VER-embed-amd64.zip"
  mv "$PYZIP.tmp" "$PYZIP"
fi
WHEELDIR="$CACHE/wheels-$PY_ABI"
if [ ! -f "$WHEELDIR/.complete-playwright" ] || ! ls "$WHEELDIR"/playwright-*.whl >/dev/null 2>&1; then
  rm -rf "$WHEELDIR"
  mkdir -p "$WHEELDIR"
  echo "==> downloading Windows wheels"
  "$ROOT/.venv/bin/pip" download --only-binary=:all: \
    --platform win_amd64 --python-version "$PY_ABI" --implementation cp --abi "cp$PY_ABI" \
    --dest "$WHEELDIR" numpy Pillow pycairo pyusb "playwright==1.66.1"
  touch "$WHEELDIR/.complete-playwright"
fi
WEBKIT_REV="${WIGIMOD_WEBKIT_REV:-2413}"
WEBKIT_ZIP="$CACHE/webkit-$WEBKIT_REV-win64.zip"
if [ ! -f "$WEBKIT_ZIP" ]; then
  echo "==> downloading Playwright WebKit $WEBKIT_REV (Windows x64)"
  for url in \
    "https://cdn.playwright.dev/dbazure/download/playwright/builds/webkit/$WEBKIT_REV/webkit-win64.zip" \
    "https://playwright.azureedge.net/builds/webkit/$WEBKIT_REV/webkit-win64.zip" \
    "https://cdn.playwright.dev/builds/webkit/$WEBKIT_REV/webkit-win64.zip"; do
    if curl -fL --retry 3 --max-time 600 -o "$WEBKIT_ZIP.tmp" "$url"; then
      mv "$WEBKIT_ZIP.tmp" "$WEBKIT_ZIP"
      break
    fi
    rm -f "$WEBKIT_ZIP.tmp"
  done
fi
if [ ! -f "$WEBKIT_ZIP" ]; then
  echo "error: could not download Playwright WebKit $WEBKIT_REV" >&2
  exit 1
fi
rm -rf "$OUT"
mkdir -p "$OUT/Lib/site-packages"
(cd "$OUT" && unzip -q "$PYZIP")
# Embedded Python uses ._pth instead of site.py path setup.
printf 'python%s.zip\r\n.\r\nLib\\site-packages\r\nimport site\r\n' "$PY_ABI" > "$OUT/python$PY_ABI._pth"
# Unpack pure/plat wheels into Lib/site-packages (no pip needed at runtime).
"$ROOT/.venv/bin/python" - "$WHEELDIR" "$OUT/Lib/site-packages" <<'PY'
import sys, zipfile
from pathlib import Path
wheels = sorted(Path(sys.argv[1]).glob("*.whl"))
dest = Path(sys.argv[2])
for whl in wheels:
    with zipfile.ZipFile(whl) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.endswith("/"):
                continue
            # wheel .data dirs: purelib/platlib go into site-packages
            parts = Path(name).parts
            if len(parts) >= 3 and parts[0].endswith(".data") and parts[1] in ("purelib", "platlib"):
                rel = Path(*parts[2:])
            elif len(parts) >= 2 and parts[0].endswith(".data") and parts[1] in ("scripts", "headers"):
                continue
            else:
                rel = Path(*parts)
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))
    print("unpacked", whl.name)
PY
# Portable Python package + bundled assets/themes/config.
cp -a "$ROOT/wigimod" "$OUT/wigimod"
cp -a "$ROOT/assets" "$OUT/assets"
cp -a "$ROOT/themes" "$OUT/themes"
mkdir -p "$OUT/config" "$OUT/playwright-browsers/webkit-$WEBKIT_REV"
unzip -q "$WEBKIT_ZIP" -d "$OUT/playwright-browsers/webkit-$WEBKIT_REV"
: > "$OUT/playwright-browsers/webkit-$WEBKIT_REV/INSTALLATION_COMPLETE"
cp -a "$ROOT/config/dashboard-2page.example.json" "$ROOT/config/dashboard.default.json" "$OUT/config/"
cp "$ROOT/config/dashboard.default.json" "$OUT/config/dashboard.json"
find "$OUT" -type d -name '__pycache__' -prune -exec rm -rf {} +
# Windows bridge compatibility shim: embedded Python needs no extra files; make
# sure there are no POSIX-only bytecode caches and that the package imports on
# a normal interpreter path.
cp "$ROOT/config/dashboard.default.json" "$OUT/default-dashboard.json"
cp "$ROOT/THEMES.md" "$OUT/THEMES.md"
cp "$ROOT/LICENSE" "$OUT/LICENSE"
cp "$ROOT/THIRD_PARTY_NOTICES.md" "$OUT/THIRD_PARTY_NOTICES.md"
echo "==> engine staged at $OUT"
