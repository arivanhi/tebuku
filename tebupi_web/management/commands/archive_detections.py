import json
import logging
import os
import signal
import threading
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from archive_spool import ensure_root,spool_root,utc_now
from tebupi_web.archive import ingest_event
from tebupi_web.deletion import retry_jobs

LOG=logging.getLogger(__name__)

class Command(BaseCommand):
    help='Persist every queued inference photo into database/media, retrying without discarding events.'
    def add_arguments(self,parser): parser.add_argument('--once',action='store_true')
    def handle(self,*args,**options):
        root=spool_root();ensure_root(root);stop=threading.Event();saved=0
        if not options['once']:
            for signum in (signal.SIGTERM,signal.SIGINT):
                signal.signal(signum,lambda *_:stop.set())
        while not stop.is_set():
            try:retry_jobs(root)
            except Exception:
                LOG.exception('Pending deletion retained for retry')
                state={'updated_at':utc_now(),'saved_this_process':saved,'pending':sum(p.is_dir() for p in (root/'ready').iterdir()),'error':'Penghapusan arsip belum selesai; periksa penyimpanan'}
                temp=root/'worker_status.tmp';temp.write_text(json.dumps(state));os.replace(temp,root/'worker_status.json')
                if options['once']:raise
                stop.wait(2);continue
            error=None;events=sorted((root/'ready').iterdir(),key=lambda p:p.stat().st_mtime)
            for event in events:
                if stop.is_set(): break
                try:
                    close_old_connections();ingest_event(event.name,root);saved+=1
                except Exception:
                    LOG.exception('Archive event %s retained for retry',event.name)
                    error='Foto menunggu penyimpanan; periksa database/ruang arsip'
                    break
            state={'updated_at':utc_now(),'saved_this_process':saved,
                   'pending':sum(p.is_dir() for p in (root/'ready').iterdir()),'error':error}
            temp=root/'worker_status.tmp';temp.write_text(json.dumps(state));os.replace(temp,root/'worker_status.json')
            if options['once']:
                if error: raise RuntimeError(error)
                return
            stop.wait(1)
