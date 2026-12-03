set -eu
export XDG_RUNTIME_DIR=/run/user/$(id -u)
export DBUS_SESSION_BUS_ADDRESS=unix:path=$XDG_RUNTIME_DIR/bus
cd /home/tebupi/programTebu
python3 - <<'PY'
from pathlib import Path
import hashlib,json
root=Path('/home/tebupi/programTebu')
expected={'tebupi_web/views.py':'16d6acb7d762f7c86a9e45da37d99ca3227c45120079379eff7c8766ade389c8',
 'tebupi_web/models.py':'5646d78ca25054193388b7b1b6acc4951e2e571437b6d1606e11485d75e02264',
 'tebupi_web/templates/index.html':'86f90b9aa88c9fb980d9ef82ccb13886c2e617a70c1bd2155bc92909961117fe',
 'start_kiosk.sh':'ae20de9a26d160d8338108100ba6d1687cf2e9f3261701ccda95d277f4243056'}
for name,digest in expected.items():
    if hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest:
        raise RuntimeError('Source changed since inspection: '+name)
print('Original source versions verified')
PY
venv/bin/python manage.py shell -c "from tebupi_web.models import CaptureHistory; print('Capture rows before:',CaptureHistory.objects.count())"
python3 - <<'PY'
from pathlib import Path
import os,signal,time
# Stop only the old app and its camera children, identified before changing files.
mine=os.getuid(); rows={}
for p in Path('/proc').iterdir():
    if not p.name.isdigit(): continue
    try:
        if p.stat().st_uid!=mine: continue
        args=p.joinpath('cmdline').read_bytes().split(b'\0')
        status=p.joinpath('status').read_text()
        parent=int(next(line for line in status.splitlines() if line.startswith('PPid:')).split()[1])
        rows[int(p.name)]=(parent,args)
    except (OSError,StopIteration): pass
web={pid for pid,(_,args) in rows.items() if b'manage.py' in args and b'runserver' in args}
children={pid for pid,(parent,args) in rows.items() if parent in web and args and b'rpicam-vid' in args[0]}
for pid in children|web:
    try: os.kill(pid,signal.SIGTERM)
    except ProcessLookupError: pass
time.sleep(2)
print('Stopped legacy web/camera processes:',sorted(web|children))
PY
python3 - <<'PY'
from pathlib import Path
import json,shutil
root=Path('/home/tebupi/programTebu'); stage=Path('/home/tebupi/tebu_staging_20261014')
manifest=json.loads((stage/'integration_manifest.json').read_text())
skip={'build_template.py','prepare_bundle.py','backup.sh','additional_read.sh','install_dependencies.sh'}
for name in manifest:
    if name in skip: continue
    target=root/name; target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(stage/name,target)
settings=root/'tebupi_core/settings.py'
marker='# TEBUPI DEPLOYMENT 20261014'
if marker not in settings.read_text():
    addition='''
# TEBUPI DEPLOYMENT 20261014
import os as _tebu_os
import socket as _tebu_socket
DEBUG = _tebu_os.environ.get('TEBU_DEBUG', '0') == '1'
ALLOWED_HOSTS = ['localhost', '127.0.0.1', 'tebupi', 'tebupi.local', '192.168.7.175']
try:
    ALLOWED_HOSTS += _tebu_socket.gethostbyname_ex(_tebu_socket.gethostname())[2]
except OSError:
    pass
ALLOWED_HOSTS += [host for host in _tebu_os.environ.get('TEBU_ALLOWED_HOSTS', '').split(',') if host]
STATIC_ROOT = BASE_DIR / 'staticfiles'
MIDDLEWARE = [item for item in MIDDLEWARE if item != 'whitenoise.middleware.WhiteNoiseMiddleware']
MIDDLEWARE.insert(1, 'whitenoise.middleware.WhiteNoiseMiddleware')
WHITENOISE_MAX_AGE = 60
'''
    with settings.open('a') as out: out.write(addition)
# Old DEBUG-only media helper is inactive; explicit guarded media route handles photos.
units=Path.home()/'.config/systemd/user'; units.mkdir(parents=True,exist_ok=True)
for name in ['tebupi-camera.service','tebupi-web.service']:
    shutil.copy2(stage/name,units/name)
(root/'start_kiosk.sh').chmod(0o755)
PY
venv/bin/python manage.py check
venv/bin/python manage.py migrate --noinput
venv/bin/python manage.py collectstatic --noinput --verbosity 0
venv/bin/python manage.py shell -c "from tebupi_web.models import CaptureHistory; print('Capture rows after:',CaptureHistory.objects.count())"
systemctl --user daemon-reload
systemctl --user enable --now tebupi-camera.service tebupi-web.service
for attempt in $(seq 1 60); do
    if curl -fsS --max-time 2 http://127.0.0.1:3000/api/model/status >/dev/null; then break; fi
    sleep 1
done
curl -fsS --max-time 10 http://127.0.0.1:3000/api/model/status
systemctl --user is-active tebupi-camera.service tebupi-web.service
python3 - <<'PY'
from pathlib import Path
import os,signal,subprocess,time
# Replace only the legacy kiosk browser with the dedicated managed profile.
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit(): continue
    try:
        args=proc.joinpath('cmdline').read_bytes().split(b'\0')
        if proc.stat().st_uid==os.getuid() and args and b'chromium' in args[0] and b'--kiosk' in args and any(b'localhost:3000' in x for x in args):
            os.kill(int(proc.name),signal.SIGTERM)
    except OSError: pass
time.sleep(1)
env=os.environ.copy(); env['XDG_RUNTIME_DIR']='/run/user/'+str(os.getuid())
env['WAYLAND_DISPLAY']='wayland-0'; env['DISPLAY']=':0'
log=open('/home/tebupi/programTebu/kiosk.log','a')
subprocess.Popen(['/home/tebupi/programTebu/start_kiosk.sh'],env=env,stdout=log,stderr=log,start_new_session=True)
desktop=Path(subprocess.run(['xdg-user-dir','DESKTOP'],capture_output=True,text=True).stdout.strip())
if desktop.is_dir():
    shortcut=desktop/'TebuPi.desktop'
    shortcut.write_text('[Desktop Entry]\nType=Application\nName=TebuPi\nExec=/home/tebupi/programTebu/start_kiosk.sh\nTerminal=false\nIcon=camera-photo\n')
    shortcut.chmod(0o755)
print('Managed kiosk launched')
PY
