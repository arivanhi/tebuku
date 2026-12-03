set -eu
project=/home/tebupi/programTebu
stage=/home/tebupi/tebu_staging_20261014
backup=/home/tebupi/tebu_backups/20261014_before_integration
mkdir -p "$stage"
tar -xzf "$backup/programTebu.tar.gz" -C "$stage"
python3 - <<'PY'
from pathlib import Path
import zipfile,json,hashlib
stage=Path('/home/tebupi/tebu_staging_20261014')
with zipfile.ZipFile('/home/tebupi/tebu_backups/20261014_before_integration/integration.zip') as archive:
    for name in archive.namelist():
        if not (stage/name).resolve().is_relative_to(stage): raise RuntimeError('Unsafe archive')
    archive.extractall(stage)
manifest=json.loads((stage/'integration_manifest.json').read_text())
for name,wanted in manifest.items():
    assert hashlib.sha256((stage/name).read_bytes()).hexdigest()==wanted,name
print('Staging hashes verified:',len(manifest))
PY
cd "$stage"
"$project/.venv-inference/bin/python" -m unittest test_camera_service -v
"$project/.venv-inference/bin/python" -m unittest discover -s inference -p 'test_*.py' -v
"$project/venv/bin/python" manage.py test tebupi_web --settings=tebupi_core.test_settings --noinput -v 2
"$project/venv/bin/python" manage.py makemigrations --check --dry-run
"$project/.venv-inference/bin/python" inference/benchmark_pipeline.py --detector inference/models/tebu_detector_float32.tflite --age inference/models/age_classifier_float32.tflite --age-metadata inference/models/age_metadata.json --image inference/examples/20260822_123942.jpg --runs 10 --threads 3 --output benchmark_pi_young.json
vcgencmd get_throttled
vcgencmd measure_temp
