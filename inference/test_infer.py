"""Verify preprocessing geometry, NMS and quantization used on the Pi."""
import unittest
from unittest.mock import patch
import numpy as np
import infer


class FakeRuntime:
    def __init__(self, **kwargs):
        self.tensor = None

    def allocate_tensors(self):
        pass

    def get_input_details(self):
        return [{'index': 0, 'shape': [1, 32, 32, 3], 'dtype': np.float32}]

    def get_output_details(self):
        return [{'index': 1, 'dtype': np.float32}]

    def set_tensor(self, index, tensor):
        self.tensor = tensor

    def invoke(self):
        pass

    def get_tensor(self, index):
        return np.array([[[0.5], [0.5], [0.5], [0.25], [0.9]]], dtype=np.float32)


class InferenceTests(unittest.TestCase):
    def test_nms_suppresses_duplicate_but_keeps_separate_stalk(self):
        boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [20, 0, 30, 10]], dtype=float)
        keep = infer.nms(boxes, np.array([0.9, 0.8, 0.7]), 0.45)
        self.assertEqual(keep.tolist(), [0, 2])

    def test_nms_empty(self):
        self.assertEqual(infer.nms(np.empty((0, 4)), np.empty(0), 0.45).size, 0)

    def test_int8_roundtrip_and_clipping(self):
        detail = {'dtype': np.int8, 'quantization': (1 / 255, -128)}
        values = np.array([-1, 0, 0.5, 1, 2], dtype=np.float32)
        quantized = infer.quantize(values, detail)
        self.assertEqual(quantized.tolist(), [-128, -128, -1, 127, 127])
        np.testing.assert_allclose(infer.dequantize(quantized, detail),
                                   np.clip(values, 0, 1), atol=1 / 255)

    def test_letterbox_inverse_and_bgr_to_rgb(self):
        with patch('infer.interpreter_class', return_value=FakeRuntime):
            detector = infer.Detector('unused.tflite', resize_mode='letterbox')
            frame = np.zeros((16, 32, 3), dtype=np.uint8)
            frame[:, :, 0] = 255
            result = detector.predict(frame)
            self.assertEqual(result['count'], 1)
            np.testing.assert_allclose(result['detections'][0]['xyxy'], [8, 4, 24, 12])
            np.testing.assert_allclose(detector.runtime.tensor[0, 8, 0], [0, 0, 1])
            np.testing.assert_allclose(detector.runtime.tensor[0, 0, 0], np.full(3, 114 / 255), atol=1e-7)

    def test_stretch_inverse_uses_distinct_horizontal_vertical_scales(self):
        with patch('infer.interpreter_class', return_value=FakeRuntime):
            result = infer.Detector('unused.tflite', resize_mode='stretch').predict(
                np.zeros((16, 32, 3), dtype=np.uint8))
            np.testing.assert_allclose(result['detections'][0]['xyxy'], [8, 6, 24, 10])

    def test_confidence_filter_can_return_no_detections(self):
        with patch('infer.interpreter_class', return_value=FakeRuntime):
            result = infer.Detector('unused.tflite', conf=0.95).predict(np.zeros((16, 32, 3), dtype=np.uint8))
            self.assertEqual(result['count'], 0)


if __name__ == '__main__':
    unittest.main()
