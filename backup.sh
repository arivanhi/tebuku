set -eu
cd /home/tebupi/programTebu
backup=/home/tebupi/tebu_backups/20261014_before_integration
mkdir -p "$backup"
tar --exclude=./venv --exclude=./.venv-inference -czf "$backup/programTebu.tar.gz" .
cp /home/tebupi/.config/labwc/autostart "$backup/labwc-autostart"
docker exec tebupi-mysql-db sh -c 'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; exec mysqldump -uroot --single-transaction --routines --triggers --no-tablespaces tebupi_db' > "$backup/tebupi_db.sql"
test -s "$backup/tebupi_db.sql"
sha256sum "$backup/programTebu.tar.gz" "$backup/tebupi_db.sql" > "$backup/SHA256SUMS"
chmod 700 "$backup"
chmod 600 "$backup"/*
du -h "$backup"/*
python3 - <<'PY'
from pathlib import Path
import json,zlib,base64
names=['tebupi_core/settings.py','tebupi_core/urls.py','tebupi_web/migrations/0001_initial.py']
# Source sent only to local filesystem; settings may contain DB credentials.
data={n:Path(n).read_text() for n in names}
Path('/home/tebupi/tebu_backups/20261014_before_integration/additional_sources.json').write_text(json.dumps(data))
PY
