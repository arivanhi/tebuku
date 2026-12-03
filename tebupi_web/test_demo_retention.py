from datetime import datetime,timezone as utc
import json,os,tempfile
from pathlib import Path
from unittest.mock import patch
from django.db import OperationalError
from django.test import TestCase,override_settings,Client
from .models import CaptureHistory
from .deletion import retention_cutoff,expired_records,publish_job,run_job,retry_jobs
from archive_spool import enqueue

class FeatureTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)/'spool';self.media=Path(self.temp.name)/'media';self.media.mkdir()
        self.env=patch.dict(os.environ,{'TEBU_ARCHIVE_ROOT':str(self.root),'TEBU_ARCHIVE_MIN_FREE_BYTES':'0'});self.env.start()
        self.setting=override_settings(MEDIA_ROOT=self.media);self.setting.enable()
    def tearDown(self):self.setting.disable();self.env.stop();self.temp.cleanup()
    def row(self,name='test',observed=None):
        (self.media/(name+'_raw.jpg')).write_bytes(b'raw');(self.media/(name+'_boxes.jpg')).write_bytes(b'boxes')
        return CaptureHistory.objects.create(raw_image=name+'_raw.jpg',image=name+'_boxes.jpg',config_snapshot={},captured_at=observed)
    def plan(self,scope='selected',ids=None):
        return self.client.post('/dataset/delete/plan',{'scope':scope,'ids':ids or []}).json()
    def confirm(self,plan):return self.client.post('/dataset/delete/confirm',{'token':plan['token'],'confirmation':'DELETE'})
    def test_default_is_live_preview_and_demo_remains_available(self):
        with patch('tebupi_web.backend.call',return_value={'config':{'zoom':1}}):
            self.assertEqual(self.client.get('/').status_code,200)
        self.assertEqual(self.client.get('/demo/').status_code,200)
    def test_demo_is_real_backend_result_and_not_stored_as_capture(self):
        result={'count':2,'detections':[{},{}],'age':{'accepted':True,'mature':False}}
        with patch('tebupi_web.backend.call',return_value={'result':result,'demo':True}) as call:
            response=self.client.post('/api/demo/detect',{'sample':'young'})
        self.assertEqual(response.status_code,200);self.assertEqual(response.json()['result'],result)
        call.assert_called_once_with('/demo',{'sample':'young'},timeout=120)
        self.assertEqual(CaptureHistory.objects.count(),0)
    def test_demo_rejects_arbitrary_file_path(self):
        with patch('tebupi_web.backend.call') as call:
            self.assertEqual(self.client.post('/api/demo/detect',{'sample':'../../secret'}).status_code,400)
        call.assert_not_called()
    def test_plan_never_deletes_and_cancel_preserves_photos(self):
        row=self.row();p=self.plan(ids=[row.pk]);self.assertEqual(p['count'],1)
        self.assertEqual(CaptureHistory.objects.count(),1);self.assertTrue((self.media/'test_raw.jpg').exists())
    def test_selected_deletes_only_selected_files_and_record(self):
        chosen=self.row('chosen');other=self.row('other')
        response=self.confirm(self.plan(ids=[chosen.pk]));self.assertEqual(response.status_code,200)
        self.assertFalse(CaptureHistory.objects.filter(pk=chosen.pk).exists());self.assertTrue(CaptureHistory.objects.filter(pk=other.pk).exists())
        self.assertFalse((self.media/'chosen_raw.jpg').exists());self.assertFalse((self.media/'chosen_boxes.jpg').exists())
        self.assertTrue((self.media/'other_raw.jpg').exists())
    def test_all_snapshot_keeps_images_captured_after_confirmation_plan(self):
        old=self.row('old');plan=self.plan('all');new=self.row('new')
        self.assertEqual(self.confirm(plan).status_code,200)
        self.assertFalse(CaptureHistory.objects.filter(pk=old.pk).exists());self.assertTrue(CaptureHistory.objects.filter(pk=new.pk).exists())
    def test_all_removes_old_pending_events_without_reingestion(self):
        eid=enqueue(b'raw',b'boxes',{'count':0}, {},'live',4,4,'2026-09-01T00:00:00+00:00')
        plan=self.plan('all');self.assertEqual(self.confirm(plan).status_code,200)
        self.assertFalse((self.root/'ready'/eid).exists())
    def test_confirmation_and_signed_token_are_required(self):
        row=self.row();self.assertEqual(self.client.get('/dataset/delete/confirm').status_code,405)
        self.assertEqual(self.client.post('/dataset/delete/confirm',{'token':'bad','confirmation':'DELETE'}).status_code,400)
        self.assertEqual(self.client.post('/dataset/delete/confirm',{'token':self.plan(ids=[row.pk])['token']}).status_code,400)
        self.assertEqual(CaptureHistory.objects.count(),1)
    def test_csrf_protects_deletion(self):
        response=Client(enforce_csrf_checks=True).post('/dataset/delete/plan',{'scope':'all'})
        self.assertEqual(response.status_code,403)
    def test_retention_calendar_month_handles_leap_year_and_month_end(self):
        leap=datetime(2024,3,31,5,0,tzinfo=utc.utc);normal=datetime(2025,3,31,5,0,tzinfo=utc.utc)
        self.assertEqual(retention_cutoff(leap).day,29);self.assertEqual(retention_cutoff(normal).day,28)
        self.assertEqual(retention_cutoff(datetime(2026,1,15,tzinfo=utc.utc)).year,2025)
    def test_retention_only_deletes_expired_pending_and_keeps_verified_samples(self):
        now=datetime(2026,10,15,0,0,tzinfo=utc.utc)
        old=self.row('expired',datetime(2026,9,14,0,0,tzinfo=utc.utc));new=self.row('fresh',datetime(2026,9,16,0,0,tzinfo=utc.utc))
        verified_old=self.row('verified_old',datetime(2026,8,10,0,0,tzinfo=utc.utc))
        verified_old.review_status='verified';verified_old.save()
        ids=list(expired_records(now).values_list('id',flat=True));self.assertEqual(ids,[old.pk])
        run_job(publish_job(ids,reason='test_retention'))
        self.assertFalse((self.media/'expired_raw.jpg').exists());self.assertTrue((self.media/'fresh_raw.jpg').exists())
        self.assertTrue((self.media/'verified_old_raw.jpg').exists())
    def test_legacy_uses_created_at_for_retention(self):
        row=self.row();CaptureHistory.objects.filter(pk=row.pk).update(created_at=datetime(2026,8,1,tzinfo=utc.utc))
        self.assertIn(row.pk,list(expired_records(datetime(2026,10,15,tzinfo=utc.utc)).values_list('id',flat=True)))
    def test_path_outside_media_is_not_deleted(self):
        secret=Path(self.temp.name)/'outside.jpg';secret.write_bytes(b'keep')
        row=self.row();row.raw_image='../outside.jpg';row.save();job=publish_job([row.pk])
        with self.assertRaises(ValueError):run_job(job)
        self.assertEqual(secret.read_bytes(),b'keep');self.assertTrue((self.root/'deletion_jobs'/(job+'.json')).exists())
    def test_deletion_retries_after_database_error(self):
        row=self.row();job=publish_job([row.pk])
        with patch.object(CaptureHistory,'delete',side_effect=OperationalError('database unavailable')):
            with self.assertRaises(OperationalError):run_job(job)
        self.assertTrue((self.root/'deletion_jobs'/(job+'.json')).exists())
        retry_jobs();self.assertEqual(CaptureHistory.objects.count(),0)
