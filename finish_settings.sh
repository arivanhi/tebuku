set -eu
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
cd /home/tebupi/programTebu
python3 - <<'PY'
from pathlib import Path
import secrets,os
root=Path.cwd(); secret=root/'.tebupi_secret'
if not secret.exists():
    fd=os.open(secret,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'w') as out: out.write(secrets.token_urlsafe(64))
settings=root/'tebupi_core/settings.py'
marker='# TEBUPI SECRET AND MAIL CONFIG'
if marker not in settings.read_text():
    with settings.open('a') as out:
        out.write("\n# TEBUPI SECRET AND MAIL CONFIG\nSECRET_KEY = (BASE_DIR / '.tebupi_secret').read_text().strip()\nMAILERS = {'default': {'BACKEND': 'django.core.mail.backends.smtp.EmailBackend'}}\n")
with (root/'.gitignore').open('a') as out:
    out.write('\n# Local inference/deployment files\n.venv-inference/\n.tebupi_secret\nstaticfiles/\nverification_*.json\n')
PY
venv/bin/python manage.py check
venv/bin/python manage.py check --deploy
systemctl --user restart tebupi-camera.service tebupi-web.service
python3 - <<'PY'
from pathlib import Path
import os,signal,shlex,time,subprocess
# Restart only managed kiosks of this application, including the legacy default-profile window.
for p in Path('/proc').iterdir():
    if not p.name.isdigit():continue
    try:
        if p.stat().st_uid!=os.getuid():continue
        raw=[s.decode() for s in p.joinpath('cmdline').read_bytes().split(b'\0') if s]
        args=shlex.split(raw[0]) if len(raw)==1 else raw
        if args and Path(args[0]).name=='chromium' and '--kiosk' in args and any(x in args for x in ['http://localhost:3000','http://127.0.0.1:3000/']):
            os.kill(int(p.name),signal.SIGTERM)
    except (OSError,ValueError,UnicodeError):pass
time.sleep(2)
env=os.environ.copy();env.update({'WAYLAND_DISPLAY':'wayland-0','DISPLAY':':0'})
with open('kiosk.log','a') as log:
    subprocess.Popen([str(Path.cwd()/'start_kiosk.sh')],env=env,stdout=log,stderr=log,start_new_session=True)
PY
