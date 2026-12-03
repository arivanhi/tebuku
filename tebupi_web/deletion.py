"""Durable deletion jobs; all paths are restricted to active media/outbox."""
import calendar
from datetime import datetime
from datetime import timezone as utc_timezone
import json
import os
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from archive_spool import ensure_root,spool_root,sync_directory,utc_now
from .archive import archive_lock,remove_committed
from .models import CaptureHistory

def retention_cutoff(now=None):
    local=(now or timezone.now()).astimezone(ZoneInfo('Asia/Bangkok'))
    year,month=(local.year-1,12) if local.month==1 else (local.year,local.month-1)
    return local.replace(year=year,month=month,day=min(local.day,calendar.monthrange(year,month)[1]))

def expired_records(now=None):
    cutoff=retention_cutoff(now)
    return CaptureHistory.objects.exclude(review_status='verified').filter(
        Q(captured_at__lt=cutoff)|Q(captured_at__isnull=True,created_at__lt=cutoff)
    )

def publish_job(ids,pending_cutoff=None,reason='manual',root=None):
    root=Path(root) if root is not None else spool_root();ensure_root(root)
    jobs=root/'deletion_jobs';jobs.mkdir(exist_ok=True,mode=0o700)
    job_id=uuid.uuid4().hex
    job={'job_id':job_id,'ids':sorted(set(ids)),'pending_cutoff':pending_cutoff,'reason':reason,'created_at':utc_now()}
    temp=jobs/(job_id+'.tmp')
    with temp.open('x') as stream:
        json.dump(job,stream);stream.flush();os.fsync(stream.fileno())
    os.replace(temp,jobs/(job_id+'.json'));sync_directory(jobs)
    return job_id

def safe_unlink(name):
    if not name:return
    root=Path(settings.MEDIA_ROOT).resolve();target=(root/name).resolve()
    if target==root or not target.is_relative_to(root):raise ValueError('Path foto di luar direktori media')
    target.unlink(missing_ok=True)

def remove_queued(folder,root):
    trash=root/'deleting';trash.mkdir(exist_ok=True,mode=0o700)
    target=trash/uuid.UUID(folder.name).hex
    folder.rename(target);sync_directory(root/'ready');sync_directory(trash)
    remove_committed(target)

def run_job(job_id,root=None):
    root=Path(root) if root is not None else spool_root();job_id=uuid.UUID(str(job_id)).hex
    path=root/'deletion_jobs'/(job_id+'.json')
    deleted=pending=0
    with archive_lock(root):
        trash=root/'deleting'
        if trash.exists():
            for folder in trash.iterdir():
                uuid.UUID(folder.name);remove_committed(folder)
        if not path.exists():return {'deleted':0,'pending_deleted':0}
        job=json.loads(path.read_text())
        is_retention=job.get('reason')=='monthly_retention'
        protected_events={event.hex for event in CaptureHistory.objects.filter(
            review_status='verified',event_id__isnull=False
        ).values_list('event_id',flat=True)} if is_retention else set()
        # Clean an old queued event before deleting its DB row, so it cannot be reinserted.
        if job['pending_cutoff']:
            cutoff=datetime.fromisoformat(job['pending_cutoff'])
            for event in (root/'ready').iterdir():
                if event.name in protected_events:continue
                try:
                    data=json.loads((event/'event.json').read_text());queued=datetime.fromisoformat(data['queued_at'])
                except (OSError,ValueError,KeyError):queued=datetime.fromtimestamp(event.stat().st_mtime,utc_timezone.utc)
                if queued<=cutoff:
                    remove_queued(event,root);pending+=1
        ids=job['ids']
        for offset in range(0,len(ids),100):
            rows=list(CaptureHistory.objects.filter(id__in=ids[offset:offset+100]))
            for row in rows:
                # A persisted job may predate the operator's verification.
                # Manual deletion remains possible after explicit confirmation.
                if is_retention and row.review_status=='verified':continue
                if row.event_id:
                    event=root/'ready'/row.event_id.hex
                    if event.exists():remove_queued(event,root)
                safe_unlink(row.raw_image.name);safe_unlink(row.image.name)
                row.delete();deleted+=1
        path.unlink();sync_directory(path.parent)
    return {'deleted':deleted,'pending_deleted':pending}

def retry_jobs(root=None):
    root=Path(root) if root is not None else spool_root()
    jobs=root/'deletion_jobs'
    if not jobs.exists():return
    for path in sorted(jobs.glob('*.json')):run_job(path.stem,root)
