cd /home/tebupi/programTebu
cat /home/tebupi/.cache/tebupi-kiosk.pid
python3 - <<'PY'
from pathlib import Path
import os,json
for p in Path('/proc').iterdir():
    if not p.name.isdigit():continue
    try:
        args=p.joinpath('cmdline').read_bytes().split(b'\0')
        if p.stat().st_uid==os.getuid() and args and (b'--kiosk' in args or b'start_kiosk.sh' in args[0]):
            print(json.dumps({'pid':int(p.name),'args':[os.fsdecode(a) for a in args if a]}))
    except OSError:pass
PY
