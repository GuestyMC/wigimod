#!/usr/bin/env bash
# Render the 60 fps proof clip using real-time scheduling (needs sudo once),
# then install/start a normal user service that keeps WigiMod on the panel.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ "${1:-}" != "--service-only" ]]; then
  UID_REAL="$(id -u)"
  GID_REAL="$(id -g)"
  RUN_DIR="${XDG_RUNTIME_DIR:-/run/user/$UID_REAL}"
  BUS="unix:path=$RUN_DIR/bus"
  echo "==> Rendering proof video with real-time render thread (25 s warm-up + 22 s recording)"
  sudo chrt -f 50 setpriv --reuid="$UID_REAL" --regid="$GID_REAL" --init-groups \
    env HOME="$HOME" USER="${USER:-$USER}" LOGNAME="${LOGNAME:-$USER}" \
        XDG_RUNTIME_DIR="$RUN_DIR" DBUS_SESSION_BUS_ADDRESS="$BUS" \
        "$ROOT/.venv/bin/python" -m wigimod run --demo \
          --record "$ROOT/artifacts/wigimod-60fps.mp4" --record-start 25 --record-seconds 22 \
          --exit-after-record --metrics "$ROOT/artifacts/wigimod-60fps.json" \
          --log-file "$ROOT/artifacts/wigimod-proof.log"
fi

if [[ ! -x "$ROOT/build/wigimod-mirror-capture" ]] && command -v gcc >/dev/null 2>&1 && pkg-config --exists libpipewire-0.3; then
  echo "==> Building native PipeWire capture helper"
  mkdir -p "$ROOT/build"
  gcc -O2 -Wall -Wextra -Wno-unused-parameter -o "$ROOT/build/wigimod-mirror-capture" \
    "$ROOT/wigimod/backends/linux/mirror_capture.c" \
    $(pkg-config --cflags --libs libpipewire-0.3)
fi
if [[ ! -x "$ROOT/.venv/bin/python-rt" ]]; then
  echo "==> Creating CAP_SYS_NICE venv Python for the real-time render thread (sudo required once)"
  "$ROOT/scripts/setup_rt.sh"
fi
mkdir -p "$HOME/.config/systemd/user"
sed "s#%h/wigimod#$ROOT#g" "$ROOT/contrib/wigimod.service" > "$HOME/.config/systemd/user/wigimod.service"
systemctl --user daemon-reload
systemctl --user enable wigimod.service
systemctl --user restart wigimod.service
systemctl --user --no-pager --lines=5 status wigimod.service || true
