import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
import cv2
import numpy as np
from camera_service import CameraService,encode

class ArchiveCameraTests(unittest.TestCase):
    def test_one_inference_is_archived_once_for_multiple_model_subscribers(self):
        frame=np.random.default_rng(17).integers(0,255,(48,64,3),dtype=np.uint8);raw=encode(frame)
        service=CameraService();service.model_clients=2;service.interval=.01
        service.latest=(42,0,raw,time.monotonic())
        prediction={'count':0,'detections':[],'age':None,'frame_status':'presence_rejected'}
        def infer(actual):
            self.assertEqual(actual.shape,frame.shape)
            # Stop after this iteration, but still archive this completed inference.
            service.stopped.set();return prediction
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'TEBU_ARCHIVE_ROOT':folder,'TEBU_ARCHIVE_MIN_FREE_BYTES':'0'}), \
             patch.object(service,'predict',side_effect=infer):
            service.inference_loop()
            events=list((Path(folder)/'ready').iterdir());self.assertEqual(len(events),1)
            self.assertEqual((events[0]/'raw.jpg').read_bytes(),raw)
            data=json.loads((events[0]/'event.json').read_text())
            self.assertEqual(data['frame_id'],42);self.assertEqual(data['source'],'live')
            self.assertEqual(service.last_result['archive_event_id'],events[0].name)
    def test_preview_only_does_not_generate_dataset_rows(self):
        service=CameraService();service.latest=(1,0,b'not-used',time.monotonic());service.stopped.set()
        with patch.object(service,'archive') as archive:
            service.inference_loop()
        archive.assert_not_called()
    def test_archive_failure_is_visible_and_does_not_claim_saved(self):
        service=CameraService();frame=np.zeros((2,2,3),dtype=np.uint8)
        with patch('camera_service.enqueue',side_effect=OSError('disk full')):
            with self.assertRaises(RuntimeError):
                service.archive(b'raw',b'boxes',{}, {},'live',frame,'2026-10-15T00:00:00+00:00')
        self.assertIsNone(service.archive_last_event);self.assertIsNotNone(service.status()['archive_error'])
