export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
ps -eo pid,ppid,stat,args | grep -E 'chromium|kiosk|labwc|camera_service|gunicorn' | grep -v grep | cut -c1-260
ls /run/user/$(id -u)/wayland*
tail -15 /home/tebupi/programTebu/kiosk.log
curl -fsS http://127.0.0.1:3000/api/model/status
