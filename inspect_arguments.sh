python3 - <<'PY'
from pathlib import Path
import json
for pid in [3521,46527]:
    p=Path('/proc')/str(pid)/'cmdline'
    if p.exists():
        data=p.read_bytes()
        print(json.dumps({'pid':pid,'nul_count':data.count(b'\0'),'argv':[s.decode(errors='replace') for s in data.split(b'\0') if s]}))
PY
