set -eu
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
cd /home/tebupi/programTebu
venv/bin/python manage.py shell -c "from tebupi_web.models import CaptureHistory; from tebupi_web.views import kiosk_pid; from django.conf import settings; print('Kiosk PID:',kiosk_pid()); print('Capture rows:',CaptureHistory.objects.count()); print('Mailer keys:',list(settings.MAILERS['default'])); latest=CaptureHistory.objects.latest('id'); print('Latest result:',latest.detection_result); print('Raw and annotated files:',bool(latest.raw_image),bool(latest.image))"
systemctl --user show tebupi-camera.service tebupi-web.service -p ActiveState -p MainPID -p MemoryCurrent -p MemoryPeak
journalctl --user -u tebupi-camera.service -u tebupi-web.service --since '-3 minutes' --no-pager -n 25
free -h
cat kiosk.log | tail -10
sed -n '1,160p' venv/lib/python3.13/site-packages/django/core/checks/mail.py
