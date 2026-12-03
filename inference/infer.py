"""Lightweight YOLO11 detection: LiteRT + NumPy + OpenCV, without PyTorch."""
from pathlib import Path
import argparse
import json
import time
import cv2
import numpy as np


def interpreter_class():
    try:
        from ai_edge_litert.interpreter import Interpreter
    except ImportError:
        try:
            from tflite_runtime.interpreter import Interpreter
        except ImportError:
            from tensorflow.lite.python.interpreter import Interpreter
    return Interpreter


def nms(boxes, scores, threshold):
    order = scores.argsort()[::-1]
    keep = []
    areas = np.maximum(0, boxes[:, 2] - boxes[:, 0]) * np.maximum(0, boxes[:, 3] - boxes[:, 1])
    while order.size:
        i = order[0]
        keep.append(i)
        rest = order[1:]
        left = np.maximum(boxes[i, :2], boxes[rest, :2])
        right = np.minimum(boxes[i, 2:], boxes[rest, 2:])
        inter = np.maximum(0, right - left).prod(axis=1)
        overlap = inter / np.maximum(areas[i] + areas[rest] - inter, 1e-9)
        order = rest[overlap <= threshold]
    return np.asarray(keep, dtype=np.int64)


def quantize(values, detail):
    dtype = detail['dtype']
    if np.issubdtype(dtype, np.integer):
        scale, zero = detail['quantization']
        if scale <= 0:
            raise ValueError('Invalid quantization scale')
        limits = np.iinfo(dtype)
        return np.clip(np.rint(values / scale + zero), limits.min, limits.max).astype(dtype)
    return values.astype(dtype)


def dequantize(values, detail):
    if np.issubdtype(detail['dtype'], np.integer):
        scale, zero = detail['quantization']
        if scale <= 0:
            raise ValueError('Invalid output quantization scale')
        return (values.astype(np.float32) - zero) * scale
    return values.astype(np.float32)


class Detector:
    def __init__(self, model, threads=4, conf=0.25, iou=0.45, resize_mode='stretch'):
        self.runtime = interpreter_class()(model_path=str(model), num_threads=threads)
        self.runtime.allocate_tensors()
        self.input = self.runtime.get_input_details()[0]
        outputs = self.runtime.get_output_details()
        if len(outputs) != 1:
            raise ValueError('Expected one raw detection output, no segmentation/NMS')
        self.output = outputs[0]
        _, self.height, self.width, channels = self.input['shape']
        if channels != 3:
            raise ValueError('Expected NHWC RGB input')
        self.conf, self.iou = conf, iou
        if resize_mode not in ('stretch', 'letterbox'):
            raise ValueError('resize_mode must be stretch or letterbox')
        self.resize_mode = resize_mode

    def predict(self, frame):
        started = time.perf_counter()
        height, width = frame.shape[:2]
        if self.resize_mode == 'stretch':
            canvas = cv2.resize(frame, (self.width, self.height))
            left = top = 0
            scale_x, scale_y = self.width / width, self.height / height
        else:
            ratio = min(self.width / width, self.height / height)
            resized_w, resized_h = round(width * ratio), round(height * ratio)
            left = round((self.width - resized_w) / 2 - 0.1)
            top = round((self.height - resized_h) / 2 - 0.1)
            canvas = np.full((self.height, self.width, 3), 114, dtype=np.uint8)
            canvas[top:top + resized_h, left:left + resized_w] = cv2.resize(frame, (resized_w, resized_h))
            scale_x = scale_y = ratio
        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32)[None] / 255.0
        self.runtime.set_tensor(self.input['index'], quantize(rgb, self.input))
        invoke_start = time.perf_counter()
        self.runtime.invoke()
        inference_ms = (time.perf_counter() - invoke_start) * 1000
        predictions = dequantize(self.runtime.get_tensor(self.output['index']), self.output)[0]
        if predictions.shape[0] == 5:
            predictions = predictions.T
        if predictions.ndim != 2 or predictions.shape[1] != 5:
            raise ValueError(f'Expected one-class YOLO11 output [N,5], got {predictions.shape}')
        predictions = predictions[predictions[:, 4] >= self.conf]
        scores = predictions[:, 4]
        # Ultralytics YOLO11 TFLite export produces normalized xywh coordinates.
        xywh = predictions[:, :4] * [self.width, self.height, self.width, self.height]
        boxes = np.concatenate((xywh[:, :2] - xywh[:, 2:] / 2,
                                xywh[:, :2] + xywh[:, 2:] / 2), axis=1)
        keep = nms(boxes, scores, self.iou)[:300]
        boxes, scores = boxes[keep], scores[keep]
        boxes[:, [0, 2]] = np.clip((boxes[:, [0, 2]] - left) / scale_x, 0, width)
        boxes[:, [1, 3]] = np.clip((boxes[:, [1, 3]] - top) / scale_y, 0, height)
        detections = [{'class_id': 0, 'label': 'tebu', 'confidence': float(score),
                       'xyxy': box.tolist()} for box, score in zip(boxes, scores)
                      if box[2] > box[0] and box[3] > box[1]]
        return {'detections': detections, 'count': len(detections),
                'inference_ms': inference_ms, 'total_ms': (time.perf_counter() - started) * 1000}


def annotate(frame, result):
    output = frame.copy()
    for detection in result['detections']:
        x1, y1, x2, y2 = map(round, detection['xyxy'])
        cv2.rectangle(output, (x1, y1), (x2, y2), (0, 220, 80), 2)
        cv2.putText(output, f"tebu {detection['confidence']:.2f}", (x1, max(15, y1 - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 220, 80), 1)
    cv2.putText(output, f"Tebu: {result['count']} | {result['inference_ms']:.0f} ms", (10, 25),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 220, 80), 2)
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', required=True)
    parser.add_argument('--source', required=True, help='Photo, image directory, video, USB camera index, or picamera')
    parser.add_argument('--output', default='output')
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--conf', type=float, default=0.25)
    parser.add_argument('--iou', type=float, default=0.45)
    parser.add_argument('--resize-mode', choices=['stretch', 'letterbox'], default='stretch')
    parser.add_argument('--show', action='store_true')
    parser.add_argument('--max-frames', type=int, default=0)
    args = parser.parse_args()
    if args.threads < 1 or not 0 <= args.conf <= 1 or not 0 <= args.iou <= 1:
        parser.error('Invalid threads/conf/iou')
    cv2.setNumThreads(1)
    detector = Detector(args.model, args.threads, args.conf, args.iou, args.resize_mode)
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    source = Path(args.source)
    extensions = {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}
    files = sorted(p for p in source.iterdir() if p.suffix.lower() in extensions) if source.is_dir() else [source]
    if source.is_dir() or (source.is_file() and source.suffix.lower() in extensions):
        for path in files:
            frame = cv2.imread(str(path))
            if frame is None:
                raise ValueError(f'Cannot read {path}')
            result = detector.predict(frame)
            (out / (path.stem + '.json')).write_text(json.dumps(result, indent=2))
            cv2.imwrite(str(out / (path.stem + '.jpg')), annotate(frame, result))
            print(json.dumps({'image': str(path), **result}), flush=True)
        return
    camera = None
    capture = None
    if args.source == 'picamera':
        from picamera2 import Picamera2
        camera = Picamera2()
        camera.configure(camera.create_video_configuration(main={'size': (640, 480), 'format': 'RGB888'}))
        camera.start()
    else:
        capture = cv2.VideoCapture(int(args.source) if args.source.isdecimal() else args.source)
        if not capture.isOpened():
            raise RuntimeError(f'Cannot open camera/video {args.source}')
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    frame_number = 0
    try:
        with (out / 'camera.jsonl').open('w') as log:
            while True:
                if camera:
                    frame = camera.capture_array()  # Picamera2 RGB888 uses BGR byte order for OpenCV.
                else:
                    ok, frame = capture.read()
                    if not ok:
                        break
                result = detector.predict(frame)
                frame_number += 1
                log.write(json.dumps({'frame': frame_number, **result}) + '\n')
                log.flush()
                if args.show:
                    cv2.imshow('Deteksi tebu', annotate(frame, result))
                    if cv2.waitKey(1) & 0xFF == ord('q'):
                        break
                if args.max_frames and frame_number >= args.max_frames:
                    break
    finally:
        if camera:
            camera.stop()
            camera.close()
        if capture:
            capture.release()
        if args.show:
            cv2.destroyAllWindows()


if __name__ == '__main__':
    main()
