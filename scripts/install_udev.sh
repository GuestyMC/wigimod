#!/usr/bin/env bash
# Install the udev rule that lets the logged-in desktop user open the WigiDash.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SUDO=${SUDO:-sudo}
$SUDO cp "$ROOT/contrib/70-wigidash.rules" /etc/udev/rules.d/70-wigidash.rules
$SUDO udevadm control --reload-rules
$SUDO udevadm trigger --subsystem-match=usb --attr-match=idVendor=28da
echo "Installed /etc/udev/rules.d/70-wigidash.rules (replug the panel if it was already open by another process)."
