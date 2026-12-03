set -eu
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
cd /home/tebupi/programTebu
.venv-inference/bin/python verify_live.py
venv/bin/python manage.py check --deploy
venv/bin/python manage.py shell -c "from tebupi_web.models import CaptureHistory; from tebupi_web.views import kiosk_pid; print('Kiosk PID:',kiosk_pid()); print('Capture rows:',CaptureHistory.objects.count()); latest=CaptureHistory.objects.latest('id'); print('Latest result:',latest.detection_result); print('Raw and annotated files:',bool(latest.raw_image),bool(latest.image))"
systemctl --user show tebupi-camera.service tebupi-web.service -p ActiveState -p MainPID -p MemoryCurrent -p MemoryPeak
journalctl --user -u tebupi-camera.service -u tebupi-web.service --since '-3 minutes' --no-pager -n 35
free -h
