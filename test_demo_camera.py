import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import cv2,numpy as np
import camera_service as module

class DemoCameraTests(unittest.TestCase):
    def test_demo_runs_prediction_without_camera_or_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);examples=root/'inference/examples';examples.mkdir(parents=True)
            cv2.imwrite(str(examples/'20260822_123942.jpg'),np.full((120,80,3),90,dtype=np.uint8))
            service=module.CameraService();result={'count':1,'detections':[{'xyxy':[1,1,8,20],'confidence':.8}],
                'age':{'accepted':True,'mature':False,'confidence':.91},'total_ms':11}
            with patch('camera_service.ROOT',root),patch.object(service,'predict',return_value=result) as predict,patch.object(service,'archive') as archive:
                answer=service.demo('young')
            self.assertEqual(answer['result'],result);self.assertTrue(answer['demo']);predict.assert_called_once();archive.assert_not_called()
    def test_unknown_demo_does_not_read_arbitrary_path(self):
        service=module.CameraService()
        with self.assertRaises(ValueError):service.demo('../../etc/passwd')
