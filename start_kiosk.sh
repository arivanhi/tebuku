#!/bin/bash
set -eu
sleep 3
cd /home/tebupi/programTebu
systemctl --user start tebupi-camera.service tebupi-ble.service tebupi-web.service
ready=0
for attempt in $(seq 1 90); do
    if curl -fsS --max-time 2 http://127.0.0.1:3000/api/health/ >/dev/null; then
        ready=1
        break
    fi
    sleep 1
done
if [ "$ready" -ne 1 ]; then
    echo 'TebuPi database is not ready; refusing to open an error page in kiosk.' >&2
    exit 1
fi
mkdir -p /home/tebupi/.cache
pidfile=/home/tebupi/.cache/tebupi-kiosk.pid
if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    exit 0
fi
# The dedicated profile distinguishes this kiosk from ordinary Chromium windows.
chromium --ozone-platform=wayland --enable-features=UseOzonePlatform --enable-wayland-ime --kiosk --noerrdialogs --disable-infobars --start-maximized --no-first-run \
    --user-data-dir=/home/tebupi/.cache/tebupi-kiosk http://127.0.0.1:3000/ &
kiosk_pid=$!
printf '%s\n' "$kiosk_pid" > "$pidfile"
trap 'rm -f "$pidfile"' EXIT
wait "$kiosk_pid" || true
# Exit Kiosk leaves services running and never respawns this browser.
