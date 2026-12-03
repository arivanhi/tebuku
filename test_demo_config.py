from pathlib import Path
import tempfile,unittest
from unittest.mock import patch
import cv2,numpy as np
import camera_service as module

class DemoConfigTests(unittest.TestCase):
    def test_preview_adjustments_apply_without_model_and_do_not_change_camera(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);examples=root/'inference/examples';examples.mkdir(parents=True)
            cv2.imwrite(str(examples/'20260822_123942.jpg'),np.full((120,80,3),50,dtype=np.uint8))
            service=module.CameraService();original=service.config.copy()
            with patch('camera_service.ROOT',root),patch.object(service,'predict') as predict,patch.object(service,'archive') as archive:
                data=service.demo('young',{'brightness':.5,'contrast':1,'zoom':2},False)
            predict.assert_not_called();archive.assert_not_called();self.assertIsNone(data['result'])
            self.assertEqual(service.config,original)
            import base64
            image=cv2.imdecode(np.frombuffer(base64.b64decode(data['raw_jpeg']),np.uint8),1)
            self.assertAlmostEqual(float(image.mean()),100,delta=2)
    def test_zoom_out_of_range_is_not_processed(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);examples=root/'inference/examples';examples.mkdir(parents=True)
            cv2.imwrite(str(examples/'20260822_123942.jpg'),np.zeros((120,80,3),dtype=np.uint8))
            with patch('camera_service.ROOT',root):
                with self.assertRaises(ValueError):module.CameraService().demo('young',{'zoom':9})
