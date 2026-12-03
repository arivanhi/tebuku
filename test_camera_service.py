import base64
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch, Mock
import numpy as np
import camera_service as module


class ServiceTests(unittest.TestCase):
    def test_config_rejects_invalid_nan_and_zoom(self):
        for data in ({'zoom': 0}, {'brightness': 'nan'}, {'focus': 11}, []):
            with self.assertRaises((ValueError, TypeError)):
                module.validated_config(data)

    def test_focus_and_zoom_command(self):
        options = module.camera_options(module.validated_config({'zoom': 2, 'focus': 3}))
        self.assertEqual(options[options.index('--roi') + 1], '0.2500,0.2500,0.5000,0.5000')
        self.assertIn('manual', options)

    def test_two_subscribers_share_owner_and_unsubscribe(self):
        service = module.CameraService()
        service.subscribe(True); service.subscribe(False)
        self.assertEqual((service.clients, service.model_clients), (2, 1))
        service.unsubscribe(True); service.unsubscribe(False)
        self.assertEqual((service.clients, service.model_clients), (0, 0))

    def test_config_invalidates_previous_frame_and_prediction(self):
        service = module.CameraService()
        service.latest = service.annotated = (1, 0, b'jpg', 0)
        service.last_result = {'age': 'old'}
        with patch.object(service, 'terminate_stream') as stop:
            service.configure({'zoom': 2})
        stop.assert_called_once()
        self.assertIsNone(service.latest)
        self.assertIsNone(service.last_result)
        self.assertEqual(service.generation, 1)

    def test_capture_busy_does_not_start_camera(self):
        service = module.CameraService()
        service.capture_lock.acquire()
        with self.assertRaises(BlockingIOError):
            service.capture()
        service.capture_lock.release()

    def test_capture_failure_resumes_and_does_not_predict(self):
        service = module.CameraService()
        with patch('camera_service.shutil.which', return_value='fake-camera'), \
             patch('camera_service.subprocess.run', return_value=Mock(returncode=1, stderr=b'failed')), \
             patch.object(service, 'predict') as predict:
            with self.assertRaises(RuntimeError):
                service.capture()
        predict.assert_not_called()
        self.assertFalse(service.paused)
        self.assertFalse(service.capture_lock.locked())

    def test_capture_timeout_resumes(self):
        service = module.CameraService()
        with patch('camera_service.shutil.which', return_value='fake-camera'), \
             patch('camera_service.subprocess.run', side_effect=subprocess.TimeoutExpired('capture', 20)):
            with self.assertRaises(subprocess.TimeoutExpired):
                service.capture()
        self.assertFalse(service.paused)
        self.assertFalse(service.capture_lock.locked())

    def test_success_releases_camera_before_predict(self):
        service = module.CameraService()
        frame = np.random.default_rng(1).integers(0, 255, (120, 160, 3), dtype=np.uint8)
        jpeg = module.encode(frame)
        def capture(cmd, **kwargs):
            Path(cmd[cmd.index('-o') + 1]).write_bytes(jpeg)
            return Mock(returncode=0)
        def predict(actual):
            self.assertFalse(service.paused)
            self.assertEqual(actual.shape, frame.shape)
            return {'detections': [], 'count': 0, 'age': None}
        with patch('camera_service.shutil.which', return_value='fake-camera'), \
             patch('camera_service.subprocess.run', side_effect=capture), patch.object(service, 'predict', side_effect=predict):
            data = service.capture()
        self.assertEqual(base64.b64decode(data['raw_jpeg']), jpeg)
        self.assertTrue(data['annotated_jpeg'])

    def test_start_runs_preview_camera_worker_without_live_inference_worker(self):
        service = module.CameraService()
        with patch('camera_service.threading.Thread') as thread_cls:
            fake_worker = Mock()
            thread_cls.return_value = fake_worker
            service.start()
        names = [call.kwargs.get('name') for call in thread_cls.call_args_list]
        self.assertEqual(names, ['camera-owner'])

    def test_termination_targets_only_owned_process(self):
        service = module.CameraService()
        child = Mock()
        child.poll.return_value = None
        service.process = child
        service.terminate_stream()
        child.terminate.assert_called_once()
        self.assertIsNone(service.process)


if __name__ == '__main__':
    unittest.main()
