from pathlib import Path
import ast
import hashlib
import json
import zipfile

root = Path(__file__).parent
project = root.parent
files = {str(p.relative_to(root)).replace('\\', '/'): p for p in root.rglob('*') if p.is_file()
         and p.suffix not in {'.zip', '.pyc'} and '__pycache__' not in p.parts}
for name in ['infer.py', 'pipeline.py', 'test_infer.py', 'test_pipeline.py', 'benchmark_pipeline.py']:
    files['inference/' + name] = project / 'deployment' / name
for name in ['tebu_detector_float32.tflite', 'age_classifier_float32.tflite', 'age_metadata.json', 'pipeline_manifest.json']:
    files['inference/models/' + name] = project / 'deployment/models' / name
for name in ['20260822_123942.jpg', '20260822_121737.jpg']:
    parent = 'kurang 1 tahun' if '123942' in name else 'lebih dari 1 tahun'
    files['inference/examples/' + name] = project / 'dataset_umur' / parent / name
for path in files.values():
    if path.suffix == '.py':
        ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
manifest = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in files.items()}
with zipfile.ZipFile(root / 'integration.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
    for name, path in files.items(): archive.write(path, name)
    archive.writestr('integration_manifest.json', json.dumps(manifest, indent=2))
print(json.dumps({'files': len(files), 'bytes': (root/'integration.zip').stat().st_size}))
