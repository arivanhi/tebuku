import json
from unittest.mock import patch
from django.test import TestCase
from tebupi_web.models import CaptureHistory

class DemoLayoutTests(TestCase):
    def test_demo_reuses_live_viewer_controls_and_is_labelled(self):
        response=self.client.get('/demo/')
        self.assertContains(response,'id="camera-view"');self.assertContains(response,'id="capture-button"')
        self.assertContains(response,'id="demo-detection-toggle"');self.assertContains(response,'MODE DEMO · Gambar contoh')
        self.assertContains(response,'id="contrast"');self.assertContains(response,'id="zoom"')
        self.assertContains(response,'id="exit-kiosk-modal"');self.assertContains(response,'id="demo-sample"')
        self.assertNotContains(response,'src="/video_feed')
    def test_preview_off_is_forwarded_without_fabricated_age(self):
        with patch('tebupi_web.backend.call',return_value={'result':None,'raw_jpeg':'raw','annotated_jpeg':'raw'}) as call:
            response=self.client.post('/api/demo/detect',{'sample':'mature','detection':'0','config':json.dumps({'zoom':2})})
        self.assertEqual(response.status_code,200)
        call.assert_called_once_with('/demo',{'sample':'mature','config':{'zoom':2},'detection':False},timeout=120)
        self.assertIsNone(response.json()['result']);self.assertEqual(CaptureHistory.objects.count(),0)
    def test_invalid_demo_settings_rejected(self):
        for extra in ({'config':'[]'},{'config':'invalid'},{'detection':'maybe'}):
            self.assertEqual(self.client.post('/api/demo/detect',{'sample':'young',**extra}).status_code,400)
