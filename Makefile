PY ?= .venv/bin/python
CONFIG ?= $(if $(wildcard config/dashboard.json),config/dashboard.json,config/dashboard.default.json)

.PHONY: venv test doctor run preview proof install-service clean-artifacts mirror-capture

venv:
	python3 -m venv --system-site-packages .venv
	.venv/bin/pip install -q -e . pytest

test:
	$(PY) -m pytest -q

doctor:
	$(PY) -m wigimod doctor

mirror-capture:
	mkdir -p build
	gcc -O2 -Wall -Wextra -Wno-unused-parameter -o build/wigimod-mirror-capture \
		wigimod/backends/linux/mirror_capture.c \
		$$(pkg-config --cflags --libs libpipewire-0.3)

run: mirror-capture
	$(PY) -m wigimod run -c $(CONFIG) --log-file artifacts/wigimod.log

preview:
	$(PY) -m wigimod preview -c $(CONFIG) -o artifacts/wigimod-dashboard.png --seconds 3

# The proof run uses real-time scheduling for the render thread and a 25 s
# warm-up so scrolling graphs are full before the 22 s recording begins.
# It is run as the desktop user (for MPRIS/session bus access) after chrt:
#   sudo chrt -f 50 setpriv --reuid=1000 --regid=1000 --init-groups \
#        env HOME=$(HOME) XDG_RUNTIME_DIR=/run/user/1000 \
#        DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus \
#        .venv/bin/python -m wigimod run --demo --record artifacts/wigimod-60fps.mp4 \
#        --record-start 25 --record-seconds 22 --exit-after-record \
#        --metrics artifacts/wigimod-60fps.json --log-file artifacts/wigimod-proof.log
proof:
	sudo chrt -f 50 setpriv --reuid=$$(id -u) --regid=$$(id -g) --init-groups \
		env HOME=$$HOME USER=$$$${USER:-$$(id -un)} LOGNAME=$$$${LOGNAME:-$$(id -un)} \
		    XDG_RUNTIME_DIR=$$$${XDG_RUNTIME_DIR:-/run/user/$$(id -u)} \
		    DBUS_SESSION_BUS_ADDRESS=unix:path=$$$${XDG_RUNTIME_DIR:-/run/user/$$(id -u)}/bus \
		$(PY) -m wigimod run --demo --record artifacts/wigimod-60fps.mp4 \
			--record-start 25 --record-seconds 22 --exit-after-record \
			--metrics artifacts/wigimod-60fps.json --log-file artifacts/wigimod-proof.log

install-service:
	scripts/install_service.sh
