set -eu
cd /home/tebupi/programTebu
venv/bin/python - <<'PY'
from pathlib import Path
import json
names=['tebupi_core/settings.py','tebupi_core/urls.py','tebupi_web/migrations/0001_initial.py']
data={n:Path(n).read_text() for n in names}
Path('/home/tebupi/tebu_backups/20261014_before_integration/additional_sources.json').write_text(json.dumps(data))
PY
