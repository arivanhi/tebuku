"""Detect sugarcane, then estimate the image/plot age class from folder labels."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import time
import cv2
import numpy as np
from PIL import Image, ImageOps
from infer import Detector, nms, interpreter_class, quantize, dequantize


def age_input(frame, size):
    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    image = ImageOps.contain(image, (size, size), Image.Resampling.BILINEAR)
    canvas = Image.new('RGB', (size, size), (114, 114, 114))
    canvas.paste(image, ((size - image.width) // 2, (size - image.height) // 2))
    return np.asarray(canvas, dtype=np.float32)[None] / 255.0


class AgeClassifier:
    def __init__(self, model, metadata=None, threads=4):
        self.lite = Path(model).suffix.lower() == '.tflite'
        if self.lite:
            if not metadata:
                raise ValueError('TFLite age model requires --age-metadata')
            self.metadata = json.loads(Path(metadata).read_text())
            self.runtime = interpreter_class()(model_path=str(model), num_threads=threads)
            self.runtime.allocate_tensors()
            self.input = self.runtime.get_input_details()[0]
            self.output = self.runtime.get_output_details()[0]
        else:
            import torch
            from torchvision import models
            torch.set_num_threads(threads)
            checkpoint = torch.load(model, map_location='cpu', weights_only=True)
            self.metadata = {key: value for key, value in checkpoint.items() if key != 'state_dict'}
            self.runtime = models.mobilenet_v3_small(weights=None)
            self.runtime.classifier[-1] = torch.nn.Linear(self.runtime.classifier[-1].in_features, 2)
            self.runtime.load_state_dict(checkpoint['state_dict'])
            self.runtime.eval()
        self.size = self.metadata['input_size']
        if self.metadata.get('multiview'):
            raise ValueError('This final runtime uses the selected single-frame classifier')

    def predict(self, frame):
        values = age_input(frame, self.size)
        if self.lite:
            self.runtime.set_tensor(self.input['index'], quantize(values, self.input))
            self.runtime.invoke()
            probabilities = dequantize(self.runtime.get_tensor(self.output['index']), self.output).reshape(-1)
        else:
            import torch
            preprocessing = self.metadata['preprocessing']
            values = (values - np.asarray(preprocessing['mean'], dtype=np.float32)) / np.asarray(preprocessing['std'], dtype=np.float32)
            tensor = torch.from_numpy(values.transpose(0, 3, 1, 2).copy())
            with torch.inference_mode():
                probabilities = self.runtime(tensor).softmax(1)[0].numpy()
        if probabilities.size != 2 or not np.isfinite(probabilities).all():
            raise ValueError('Invalid age classifier output')
        index = int(probabilities.argmax())
        cls = self.metadata['classes'][index]
        return {'class_id': index, 'name': cls['name'], 'display': cls['display'],
                'mature': cls['mature'], 'confidence': float(probabilities[index]),
                'probabilities': [float(value) for value in probabilities]}


class TorchDetector:
    def __init__(self, model, conf=0.25, iou=0.45, threads=4):
        config = Path(__file__).resolve().parent / 'runtime_config'
        config.mkdir(exist_ok=True)
        os.environ.setdefault('YOLO_CONFIG_DIR', str(config))
        import torch
        from ultralytics import YOLO
        torch.set_num_threads(threads)
        self.model = YOLO(str(model), task='detect')
        self.conf, self.iou = conf, iou

    def predict(self, frame):
        height, width = frame.shape[:2]
        result = self.model.predict(cv2.resize(frame, (512, 512)), imgsz=512, conf=self.conf,
                                    iou=self.iou, device='cpu', verbose=False)[0]
        boxes = result.boxes.xyxy.cpu().numpy() * [width / 512, height / 512, width / 512, height / 512]
        return {'detections': [{'class_id': 0, 'label': 'tebu', 'xyxy': box.tolist(), 'confidence': float(score)}
                               for box, score in zip(boxes, result.boxes.conf.cpu().numpy())]}


class PresenceClassifier:
    """Image-level sugarcane guard; separate from the two age classes."""
    def __init__(self, model, metadata=None, threads=4, threshold=0.5):
        if not 0 <= threshold <= 1:
            raise ValueError('Invalid sugarcane presence threshold')
        self.classifier = AgeClassifier(model, metadata, threads)
        names = [c['name'] for c in self.classifier.metadata['classes']]
        if names != ['non_tebu', 'tebu']:
            raise ValueError('Expected presence classes [non_tebu, tebu]')
        self.threshold = threshold

    def predict(self, frame):
        value = self.classifier.predict(frame)
        probability = value['probabilities'][1]
        return {'tebu_probability': probability, 'accepted': probability >= self.threshold,
                'threshold': self.threshold, 'scope': 'image'}


def tile_regions(height, width):
    return [(round(xx * width), round(yy * height), min(width, round((xx + 0.55) * width)),
             min(height, round((yy + 0.5) * height))) for yy in (0, 0.25, 0.5) for xx in (0, 0.45)]


class Pipeline:
    def __init__(self, detector, age, tiles='auto', age_conf=0.6, nms_iou=0.45, presence=None):
        self.detector, self.age = detector, age
        self.tiles, self.age_conf, self.nms_iou = tiles, age_conf, nms_iou
        self.presence = presence

    def predict(self, frame):
        started = time.perf_counter()
        small_gray = cv2.cvtColor(cv2.resize(frame, (64, 64)), cv2.COLOR_BGR2GRAY)
        if float(small_gray.std()) < 2.0:
            return {'detections': [], 'count': 0, 'age': None, 'age_scope': 'image/plot',
                    'mixed_age_supported': False, 'tiled_detection_used': False,
                    'frame_status': 'insufficient_visual_detail',
                    'total_ms': (time.perf_counter() - started) * 1000}
        presence = self.presence.predict(frame) if self.presence else None
        if presence and not presence['accepted']:
            return {'detections': [], 'count': 0, 'age': None, 'age_scope': 'image/plot',
                    'mixed_age_supported': False, 'tiled_detection_used': False,
                    'frame_status': 'presence_rejected', 'presence': presence,
                    'total_ms': (time.perf_counter() - started) * 1000}
        detections = self.detector.predict(frame)['detections']
        height, width = frame.shape[:2]
        use_tiles = self.tiles == 'always' or (self.tiles == 'auto' and max(height, width) > 768 and len(detections) < 3)
        if use_tiles:
            for x1, y1, x2, y2 in tile_regions(height, width):
                for detection in self.detector.predict(frame[y1:y2, x1:x2])['detections']:
                    box = np.asarray(detection['xyxy']) + [x1, y1, x1, y1]
                    detections.append({**detection, 'xyxy': box.tolist()})
        if detections:
            boxes = np.asarray([d['xyxy'] for d in detections])
            scores = np.asarray([d['confidence'] for d in detections])
            detections = [detections[int(i)] for i in nms(boxes, scores, self.nms_iou)[:50]]
            age = self.age.predict(frame)
            age['accepted'] = age['confidence'] >= self.age_conf
            if not age['accepted']:
                age['display'] = 'Umur belum yakin'
                age['mature'] = None
        else:
            age = None
        return {'detections': detections, 'count': len(detections), 'age': age, 'presence': presence,
                'age_scope': 'image/plot', 'mixed_age_supported': False, 'tiled_detection_used': use_tiles,
                'total_ms': (time.perf_counter() - started) * 1000}


def draw(frame, result):
    output = frame.copy()
    age = result['age']
    if age is None:
        label = {'insufficient_visual_detail': 'Frame kosong / detail kurang',
                 'presence_rejected': 'Tebu tidak terkonfirmasi'}.get(result.get('frame_status'), 'Tebu tidak terdeteksi')
        color = (180, 180, 180)
    elif age['mature'] is None:
        label, color = 'Umur belum yakin', (180, 180, 180)
    else:
        label = 'Matang (>1 tahun)' if age['mature'] else 'Belum matang (<1 tahun)'
        color = (0, 165, 255) if age['mature'] else (60, 220, 60)
    for detection in result['detections']:
        x1, y1, x2, y2 = map(round, detection['xyxy'])
        cv2.rectangle(output, (x1, y1), (x2, y2), color, max(2, round(max(frame.shape[:2]) / 650)))
        cv2.putText(output, f"Tebu {detection['confidence']:.2f}", (x1, max(18, y1 - 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, max(0.4, max(frame.shape[:2]) / 2000), color,
                    max(2, round(max(frame.shape[:2]) / 1300)))
    scale = max(0.6, max(frame.shape[:2]) / 1800)
    cv2.rectangle(output, (0, 0), (frame.shape[1], round(80 * scale)), (20, 20, 20), -1)
    text = label + (f" | skor model {age['confidence']:.3f}" if age else '')
    cv2.putText(output, text, (12, round(30 * scale)), cv2.FONT_HERSHEY_SIMPLEX, scale, color, max(2, round(2 * scale)))
    cv2.putText(output, f"{result['count']} kotak | umur pada tingkat foto/petak", (12, round(65 * scale)),
                cv2.FONT_HERSHEY_SIMPLEX, scale * 0.7, (240, 240, 240), max(1, round(1.5 * scale)))
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--detector', required=True)
    parser.add_argument('--age', required=True)
    parser.add_argument('--age-metadata')
    parser.add_argument('--presence', help='Optional binary tebu/non-tebu guard')
    parser.add_argument('--presence-metadata')
    parser.add_argument('--presence-threshold', type=float, default=0.5)
    parser.add_argument('--source', required=True, help='Image, image directory, video, USB index, or picamera')
    parser.add_argument('--output', default='output_umur')
    parser.add_argument('--tiles', choices=['auto', 'always', 'off'], default='auto')
    parser.add_argument('--det-conf', type=float, default=0.25)
    parser.add_argument('--age-conf', type=float, default=0.6)
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--show', action='store_true')
    parser.add_argument('--max-frames', type=int, default=0)
    parser.add_argument('--max-images', type=int, default=0)
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    args = parser.parse_args()
    if args.threads < 1 or not 0 <= args.det_conf <= 1 or not 0 <= args.age_conf <= 1:
        parser.error('Invalid threads or confidence')
    cv2.setNumThreads(1)
    detector = (Detector(args.detector, threads=args.threads, conf=args.det_conf) if Path(args.detector).suffix == '.tflite'
                else TorchDetector(args.detector, conf=args.det_conf, threads=args.threads))
    age = AgeClassifier(args.age, args.age_metadata, args.threads)
    presence = PresenceClassifier(args.presence, args.presence_metadata, args.threads, args.presence_threshold) if args.presence else None
    pipeline = Pipeline(detector, age, args.tiles, args.age_conf, presence=presence)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    source = Path(args.source)
    image_extensions = {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}
    if source.is_dir() or (source.is_file() and source.suffix.lower() in image_extensions):
        files = sorted(p for p in source.rglob('*') if p.suffix.lower() in image_extensions) if source.is_dir() else [source]
        if args.max_images:
            files = files[:args.max_images]
        for path in files:
            frame = cv2.imread(str(path))
            if frame is None:
                raise ValueError(f'Cannot read {path}')
            result = pipeline.predict(frame)
            result['source'] = str(path)
            name = path.stem + '_' + hashlib.sha1(str(path).encode()).hexdigest()[:6]
            cv2.imwrite(str(output / (name + '.jpg')), draw(frame, result))
            (output / (name + '.json')).write_text(json.dumps(result, indent=2))
            print(json.dumps({k: v for k, v in result.items() if k != 'detections'}), flush=True)
        return
    camera = None
    capture = None
    if args.source == 'picamera':
        from picamera2 import Picamera2
        camera = Picamera2()
        camera.configure(camera.create_video_configuration(main={'size': (args.width, args.height), 'format': 'RGB888'}))
        camera.start()
    else:
        capture = cv2.VideoCapture(int(args.source) if args.source.isdecimal() else args.source)
        if not capture.isOpened():
            raise RuntimeError('Cannot open camera/video')
        if args.source.isdecimal():
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    index = 0
    try:
        with (output / 'camera.jsonl').open('w') as log:
            while True:
                if camera:
                    frame = camera.capture_array()
                else:
                    ok, frame = capture.read()
                    if not ok:
                        break
                result = pipeline.predict(frame)
                index += 1
                log.write(json.dumps({'frame': index, **result}) + '\n')
                log.flush()
                if args.show:
                    cv2.imshow('Deteksi dan umur tebu', draw(frame, result))
                    if cv2.waitKey(1) & 0xFF == ord('q'):
                        break
                if args.max_frames and index >= args.max_frames:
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
