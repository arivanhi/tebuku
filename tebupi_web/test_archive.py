import base64
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zipfile
from unittest.mock import patch
from django.core.management import call_command
from django.db import OperationalError
from django.test import TestCase,override_settings
from archive_spool import enqueue
from .archive import ingest_event
from .models import CaptureHistory

class ArchiveTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)/'queue';self.media=Path(self.temp.name)/'media'
        self.env=patch.dict(os.environ,{'TEBU_ARCHIVE_ROOT':str(self.root),'TEBU_ARCHIVE_MIN_FREE_BYTES':'0'})
        self.env.start();self.settings=override_settings(MEDIA_ROOT=str(self.media));self.settings.enable()
    def tearDown(self):
        self.settings.disable();self.env.stop();self.temp.cleanup()
    def event(self,source='live'):
        return enqueue(b'raw-unpainted',b'annotated-boxes',{'detections':[],'count':0,'age':None,'frame_status':'presence_rejected'},
                       {'zoom':1},source,640,480,datetime.now(timezone.utc).isoformat(),frame_id=12,session_id='test')
    def test_every_rejected_frame_is_saved_with_pending_review(self):
        eid=self.event();row=ingest_event(eid)
        self.assertEqual(row.source,'live');self.assertEqual(row.review_status,'pending');self.assertEqual(row.review_labels,{})
        self.assertEqual(row.raw_image.read(),b'raw-unpainted');self.assertEqual(row.image.read(),b'annotated-boxes')
        self.assertIsNone(row.inference_result['age']);self.assertIsNotNone(row.captured_at)
        self.assertEqual(row.inference_result['archive_metadata']['width'],640)
        self.assertFalse((self.root/'ready'/eid).exists())
    def test_repeated_ingestion_does_not_duplicate_database_or_files(self):
        eid=self.event('capture');first=ingest_event(eid);second=ingest_event(eid)
        self.assertEqual(first.pk,second.pk);self.assertEqual(CaptureHistory.objects.count(),1)
        self.assertEqual(len(list(self.media.rglob('*.jpg'))),2)
    def test_database_failure_keeps_original_event_for_retry(self):
        eid=self.event()
        with patch('tebupi_web.archive.CaptureHistory.objects.create',side_effect=OperationalError('offline')):
            with self.assertRaises(OperationalError):ingest_event(eid)
        self.assertEqual((self.root/'ready'/eid/'raw.jpg').read_bytes(),b'raw-unpainted')
        self.assertEqual(CaptureHistory.objects.count(),0)
        ingest_event(eid);self.assertEqual(CaptureHistory.objects.count(),1)
    def test_checksum_failure_is_not_inserted_or_discarded(self):
        eid=self.event();(self.root/'ready'/eid/'raw.jpg').write_bytes(b'corrupt')
        with self.assertRaises(ValueError):ingest_event(eid)
        self.assertTrue((self.root/'ready'/eid/'event.json').exists());self.assertEqual(CaptureHistory.objects.count(),0)
    def test_replay_after_committed_row_cleans_remaining_outbox(self):
        eid=self.event()
        with patch('tebupi_web.archive.remove_committed',side_effect=OSError('simulated crash')):
            with self.assertRaises(OSError):ingest_event(eid)
        self.assertEqual(CaptureHistory.objects.count(),1)
        ingest_event(eid);self.assertEqual(CaptureHistory.objects.count(),1)
        self.assertFalse((self.root/'ready'/eid).exists())
    def test_capture_request_reuses_worker_row_without_duplicate(self):
        eid=self.event('capture');row=ingest_event(eid)
        with patch('tebupi_web.backend.call',return_value={'archive_event_id':eid}):
            response=self.client.post('/capture',HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code,200);self.assertEqual(CaptureHistory.objects.count(),1)
        self.assertEqual(self.client.session['last_capture_id'],row.pk)
    def test_full_disk_does_not_publish_partial_event(self):
        with patch('archive_spool.shutil.disk_usage') as disk:
            disk.return_value.free=0
            with self.assertRaises(OSError):self.event()
        self.assertEqual(list((self.root/'ready').iterdir()),[])
    def test_export_contains_raw_photos_and_no_fake_ground_truth(self):
        row=ingest_event(self.event());out=Path(self.temp.name)/'dataset.zip'
        call_command('export_detection_dataset',output=str(out),through_id=row.pk)
        with zipfile.ZipFile(out) as archive:
            entries=archive.namelist();self.assertFalse(any(p.startswith('labels/') for p in entries))
            record=json.loads(archive.read('manifest.jsonl'))
            self.assertEqual(record['review_status'],'pending');self.assertFalse(record['automatically_verified'])
            self.assertEqual(archive.read(record['image']),b'raw-unpainted')
    def test_gallery_filter_and_pagination(self):
        ingest_event(self.event('capture'));ingest_event(self.event('live'))
        response=self.client.get('/dataset/?source=live')
        self.assertEqual(response.status_code,200);self.assertEqual(response.context['page'].paginator.count,1)
        self.assertContains(response,'Foto asli');self.assertContains(response,'Live')
    def test_worker_restart_drains_pending_events_once(self):
        self.event();self.event('capture')
        call_command('archive_detections',once=True);call_command('archive_detections',once=True)
        self.assertEqual(CaptureHistory.objects.count(),2)
        self.assertEqual(json.loads((self.root/'worker_status.json').read_text())['pending'],0)
