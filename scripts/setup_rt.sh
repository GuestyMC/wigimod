#!/usr/bin/env bash
# Create a private copy of the venv Python with CAP_SYS_NICE so the render
# thread can use SCHED_FIFO when launched by a normal user service (--rt).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$(readlink -f /usr/bin/python3)"
DST="$ROOT/.venv/bin/python-rt"
if [[ ! -x "$DST" ]]; then
  cp "$SRC" "$DST"
fi
chmod 0755 "$DST"
sudo setcap cap_sys_nice+ep "$DST"
getcap "$DST"
"$DST" -c 'import sys, numpy, cairo; print("python-rt ok:", sys.executable, "numpy", numpy.__version__)'
