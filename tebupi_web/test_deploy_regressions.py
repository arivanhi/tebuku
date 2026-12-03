import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from archive_spool import enqueue

from .deletion import publish_job, run_job
from .models import CaptureHistory


class DeploymentRegressions(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'spool'
        self.media = Path(self.temp.name) / 'media'
        self.media.mkdir()
        self.env = patch.dict(os.environ, {'TEBU_ARCHIVE_ROOT': str(self.root), 'TEBU_ARCHIVE_MIN_FREE_BYTES': '0'})
        self.env.start()
        self.settings_override = override_settings(MEDIA_ROOT=self.media)
        self.settings_override.enable()

    def tearDown(self):
        self.settings_override.disable()
        self.env.stop()
        self.temp.cleanup()

    def row(self):
        (self.media / 'raw.jpg').write_bytes(b'original')
        (self.media / 'boxes.jpg').write_bytes(b'annotated')
        return CaptureHistory.objects.create(
            raw_image='raw.jpg', image='boxes.jpg', config_snapshot={},
            captured_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        )

    def test_old_retention_job_keeps_sample_verified_after_job_creation(self):
        row = self.row()
        job = publish_job([row.pk], reason='monthly_retention')
        row.review_status = 'verified'
        row.save(update_fields=['review_status'])
        result = run_job(job)
        self.assertEqual(result['deleted'], 0)
        self.assertTrue(CaptureHistory.objects.filter(pk=row.pk).exists())
        self.assertEqual((self.media / 'raw.jpg').read_bytes(), b'original')

    def test_explicit_manual_delete_still_deletes_verified_sample(self):
        row = self.row()
        row.review_status = 'verified'
        row.save(update_fields=['review_status'])
        result = run_job(publish_job([row.pk], reason='manual'))
        self.assertEqual(result['deleted'], 1)
        self.assertFalse(CaptureHistory.objects.filter(pk=row.pk).exists())

    def test_queued_retention_preserves_verified_pending_event_files(self):
        event_id = enqueue(b'raw', b'boxes', {'count': 0}, {}, 'capture', 4, 4, '2026-08-01T00:00:00+00:00')
        row = self.row()
        row.event_id = uuid.UUID(event_id)
        row.save(update_fields=['event_id'])
        job = publish_job([row.pk], pending_cutoff='2027-01-01T00:00:00+00:00', reason='monthly_retention')
        row.review_status = 'verified'
        row.save(update_fields=['review_status'])
        run_job(job)
        self.assertTrue((self.root / 'ready' / event_id).exists())
        self.assertTrue(CaptureHistory.objects.filter(pk=row.pk).exists())

    def test_capture_sample_bootstrap_escapes_html_script_terminator(self):
        row = self.row()
        row.review_labels = {'catatan': '</script><script id="sample-injection">alert(1)</script>'}
        row.save(update_fields=['review_labels'])
        session = self.client.session
        session['last_capture_id'] = row.pk
        session.save()
        with patch('tebupi_web.backend.call', return_value={'config': {'zoom': 1}}), \
             patch('tebupi_web.views.get_network_status', return_value={}):
            response = self.client.get('/')
        html = response.content.decode()
        self.assertNotIn('</script><script', html)
        self.assertNotIn('<script id="sample-injection">', html)
        found = re.search(r'<script id="capture-sample-data" type="application/json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(found)
        self.assertEqual(json.loads(found.group(1)), row.review_labels)
