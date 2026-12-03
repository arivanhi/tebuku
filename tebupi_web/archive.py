"""Serial, idempotent outbox ingestion shared by capture requests and the worker."""
from contextlib import contextmanager
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import time
import uuid
from django.conf import settings
from django.db import transaction
from archive_spool import ensure_root, spool_root, sync_directory
from .models import CaptureHistory
from .results import result_text

@contextmanager
def archive_lock(root):
    ensure_root(root)
    with (root/'ingest.lock').open('a') as handle:
        deadline=time.monotonic()+15
        while True:
            try:
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB); break
            except BlockingIOError:
                if time.monotonic()>deadline: raise TimeoutError('Layanan arsip sedang sibuk')
                time.sleep(.05)
        try: yield
        finally: fcntl.flock(handle,fcntl.LOCK_UN)

def remove_committed(folder):
    for name in ('event.json','raw.jpg','annotated.jpg'):
        (folder/name).unlink(missing_ok=True)
    folder.rmdir()

def copy_verified(src,dest,expected):
    data=src.read_bytes()
    if hashlib.sha256(data).hexdigest()!=expected: raise ValueError('Checksum foto arsip tidak cocok')
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest()==expected: return
    temporary=dest.with_suffix('.jpg.part')
    with temporary.open('wb') as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())
    os.replace(temporary,dest)
    sync_directory(dest.parent)

def ingest_event(event_id,root=None):
    event_uuid=uuid.UUID(str(event_id))
    root=Path(root) if root is not None else spool_root()
    folder=root/'ready'/event_uuid.hex
    with archive_lock(root):
        existing=CaptureHistory.objects.filter(event_id=event_uuid).first()
        if existing:
            if folder.exists(): remove_committed(folder)
            return existing
        event=json.loads((folder/'event.json').read_text())
        if uuid.UUID(event['event_id'])!=event_uuid or event['source'] not in ('live','capture'):
            raise ValueError('Metadata arsip tidak valid')
        observed=datetime.fromisoformat(event['captured_at'])
        if observed.tzinfo is None: raise ValueError('Waktu foto harus memiliki zona waktu')
        media=Path(settings.MEDIA_ROOT)
        prefix=f"captures/archive/{observed:%Y/%m/%d}/{event_uuid.hex}"
        raw_name=prefix+'_raw.jpg'; image_name=prefix+'_boxes.jpg'
        copy_verified(folder/'raw.jpg',media/raw_name,event['raw_sha256'])
        copy_verified(folder/'annotated.jpg',media/image_name,event['annotated_sha256'])
        result={**event['result'], 'model_version':event['model_version'],
                'archive_metadata':{k:v for k,v in event.items() if k not in ('result','config')}}
        with transaction.atomic():
            capture=CaptureHistory.objects.create(event_id=event_uuid,source=event['source'],captured_at=observed,
                raw_image=raw_name,image=image_name,detection_result=result_text(event['result']),
                config_snapshot=event['config'],inference_result=result,review_status='pending',review_labels={})
        # Only after commit. A crash before cleanup is safely replayed using the unique event_id.
        remove_committed(folder)
        return capture

def health(root=None):
    root=Path(root) if root is not None else spool_root()
    try:
        state=json.loads((root/'worker_status.json').read_text())
        observed=datetime.fromisoformat(state['updated_at'])
        state['healthy']=(time.time()-observed.timestamp()<15 and not state.get('error'))
        return state
    except (OSError,ValueError,KeyError):
        return {'healthy':False,'error':'Layanan arsip belum siap'}
