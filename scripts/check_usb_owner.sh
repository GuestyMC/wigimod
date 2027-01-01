#!/usr/bin/env bash
# Show which processes currently hold the WigiDash USB device node open.
set -euo pipefail
node=""
for d in /sys/bus/usb/devices/*; do
  [[ -f "$d/idVendor" && -f "$d/idProduct" ]] || continue
  if [[ "$(cat "$d/idVendor")" == "28da" && "$(cat "$d/idProduct")" == "ef01" ]]; then
    bus="$(printf '%03d' "$(cat "$d/busnum")")"
    dev="$(printf '%03d' "$(cat "$d/devnum")")"
    node="/dev/bus/usb/$bus/$dev"
    break
  fi
done
if [[ -z "$node" ]]; then
  echo "WigiDash 28da:ef01 not found"
  exit 1
fi
echo "WigiDash node: $node"
ls -l "$node"
if systemctl --user is-active --quiet wigimod.service 2>/dev/null; then
  echo "holder: wigimod.service (active user service, pid $(systemctl --user show -p MainPID --value wigimod.service))"
fi
if command -v fuser >/dev/null 2>&1; then
  holders="$(fuser "$node" 2>/dev/null || true)"
  for pid in $holders; do
    echo "holder: pid=$pid cmd=$(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null || echo '<protected by CAP_SYS_NICE>')"
  done
  if [[ -z "$holders" ]]; then
    echo "fuser: no unprivileged holders visible (a CAP_SYS_NICE service's fds are hidden from your user; 'sudo fuser -v $node' shows them)"
  fi
fi
