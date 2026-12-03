"""Durable camera outbox. No Django/database dependency in the inference process."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid

DEFAULT_ROOT = Path(__file__).resolve().parent / 'var' / 'detection_archive'
MODEL_VERSION = 'tebu-age-presence-fp32-20261014-prototype-v2'

def utc_now():
    return datetime.now(timezone.utc).isoformat()

def spool_root():
    return Path(os.environ.get('TEBU_ARCHIVE_ROOT', str(DEFAULT_ROOT)))

def ensure_root(root):
    for path in (root, root/'tmp', root/'ready'):
        path.mkdir(parents=True, exist_ok=True, mode=0o700)

def sync_directory(path):
    fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try: os.fsync(fd)
    finally: os.close(fd)

def write_synced(path, body):
    with path.open('xb') as stream:
        stream.write(body); stream.flush(); os.fsync(stream.fileno())

def enqueue(raw, annotated, result, config, source, width, height, captured_at,
            frame_id=None, generation=None, session_id=None, root=None):
    if source not in ('live', 'capture'): raise ValueError('Invalid source')
    root = Path(root) if root is not None else spool_root()
    ensure_root(root)
    reserve = int(os.environ.get('TEBU_ARCHIVE_MIN_FREE_BYTES', str(512*1024*1024)))
    if shutil.disk_usage(root).free - len(raw) - len(annotated) < reserve:
        raise OSError('Ruang arsip hampir penuh; pindahkan data sebelum merekam lagi')
    event_id = uuid.uuid4().hex
    temporary = root/'tmp'/event_id
    temporary.mkdir(mode=0o700)
    event = {'schema_version':1, 'event_id':event_id, 'source':source,
             'captured_at':captured_at, 'queued_at':utc_now(),
             'width':int(width), 'height':int(height), 'result':result, 'config':config,
             'model_version':MODEL_VERSION, 'frame_id':frame_id, 'generation':generation,
             'session_id':session_id, 'review_status':'pending',
             'label_scope':'model_prediction_only_not_ground_truth',
             'raw_sha256':hashlib.sha256(raw).hexdigest(),
             'annotated_sha256':hashlib.sha256(annotated).hexdigest()}
    try:
        write_synced(temporary/'raw.jpg',raw)
        write_synced(temporary/'annotated.jpg',annotated)
        write_synced(temporary/'event.json',json.dumps(event,ensure_ascii=False,allow_nan=False).encode())
        sync_directory(temporary)
        temporary.rename(root/'ready'/event_id)
        sync_directory(root/'ready')
    except Exception:
        # Only our own incomplete staging files; committed ready events are retained.
        for name in ('event.json','raw.jpg','annotated.jpg'):
            (temporary/name).unlink(missing_ok=True)
        if temporary.exists(): temporary.rmdir()
        raise
    return event_id
