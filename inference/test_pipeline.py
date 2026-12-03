import unittest
import numpy as np
from pipeline import Pipeline, age_input, tile_regions


class FakeDetector:
    def __init__(self, empty=False):
        self.empty = empty

    def predict(self, frame):
        return {'detections': [] if self.empty else [
            {'xyxy': [0, 0, 10, 10], 'confidence': 0.9, 'label': 'tebu', 'class_id': 0}]}


class FakeAge:
    def __init__(self, mature, confidence=0.9):
        self.mature, self.confidence = mature, confidence
        self.calls = 0

    def predict(self, frame):
        self.calls += 1
        return {'class_id': int(self.mature), 'mature': self.mature, 'confidence': self.confidence,
                'display': 'Matang (>1 tahun)' if self.mature else 'Belum matang (<1 tahun)'}


class PipelineTests(unittest.TestCase):
    def test_presence_rejection_skips_detector_and_age(self):
        from unittest.mock import Mock
        detector, age = Mock(), Mock()
        guard = Mock()
        guard.predict.return_value = {'accepted': False, 'tebu_probability': 0.01}
        result = Pipeline(detector, age, presence=guard).predict(self.frame())
        self.assertEqual(result['frame_status'], 'presence_rejected')
        self.assertIsNone(result['age'])
        self.assertEqual(result['detections'], [])
        detector.predict.assert_not_called()
        age.predict.assert_not_called()

    def test_presence_acceptance_keeps_real_detections_and_age(self):
        from unittest.mock import Mock
        guard = Mock()
        guard.predict.return_value = {'accepted': True, 'tebu_probability': 0.99}
        result = Pipeline(FakeDetector(), FakeAge(True), presence=guard).predict(self.frame())
        self.assertEqual(result['count'], 1)
        self.assertTrue(result['age']['mature'])

    @staticmethod
    def frame(height=100, width=100):
        return np.random.default_rng(42).integers(0, 256, (height, width, 3), dtype=np.uint8)

    def test_no_detection_does_not_invent_age(self):
        age = FakeAge(True)
        result = Pipeline(FakeDetector(empty=True), age).predict(self.frame())
        self.assertIsNone(result['age'])
        self.assertEqual(age.calls, 0)

    def test_older_class_is_mature(self):
        result = Pipeline(FakeDetector(), FakeAge(True)).predict(self.frame())
        self.assertTrue(result['age']['mature'])
        self.assertEqual(result['age']['class_id'], 1)

    def test_younger_class_is_not_mature(self):
        result = Pipeline(FakeDetector(), FakeAge(False)).predict(self.frame())
        self.assertFalse(result['age']['mature'])
        self.assertFalse(result['mixed_age_supported'])

    def test_uncertain_prediction_does_not_assert_maturity(self):
        result = Pipeline(FakeDetector(), FakeAge(True, 0.55)).predict(self.frame())
        self.assertIsNone(result['age']['mature'])
        self.assertFalse(result['age']['accepted'])

    def test_tiled_boxes_are_offset_and_deduplicated(self):
        age = FakeAge(False)
        result = Pipeline(FakeDetector(), age).predict(self.frame(1000, 1000))
        self.assertTrue(result['tiled_detection_used'])
        self.assertEqual(result['count'], 6)
        self.assertEqual(age.calls, 1)
        self.assertTrue(any(box['xyxy'][0] == 450 for box in result['detections']))
        self.assertTrue(any(box['xyxy'][1] == 500 for box in result['detections']))

    def test_uniform_frame_is_rejected_before_models_run(self):
        age = FakeAge(True)
        result = Pipeline(FakeDetector(), age).predict(np.full((100, 100, 3), 114, dtype=np.uint8))
        self.assertEqual(result['frame_status'], 'insufficient_visual_detail')
        self.assertEqual(result['count'], 0)
        self.assertIsNone(result['age'])
        self.assertEqual(age.calls, 0)

    def test_age_input_preserves_aspect_ratio_and_rgb_order(self):
        frame = np.zeros((16, 32, 3), dtype=np.uint8)
        frame[:, :, 0] = 255
        value = age_input(frame, 32)
        self.assertEqual(value.shape, (1, 32, 32, 3))
        np.testing.assert_allclose(value[0, 8, 0], [0, 0, 1])
        np.testing.assert_allclose(value[0, 0, 0], [114 / 255] * 3, atol=1e-7)


if __name__ == '__main__':
    unittest.main()
