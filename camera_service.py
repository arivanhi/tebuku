"""Single camera owner and serial LiteRT inference worker, bound to loopback."""
import atexit
import base64
import json
import logging
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from archive_spool import enqueue, spool_root, MODEL_VERSION
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'inference'))
from infer import Detector
from pipeline import AgeClassifier, PresenceClassifier, Pipeline, draw
cv2.setNumThreads(1)
LOG = logging.getLogger('tebupi.camera')


def validated_config(data):
    limits = {'contrast': (0, 2), 'brightness': (-1, 1), 'zoom': (1, 4), 'focus': (0, 10)}
    if not isinstance(data, dict):
        raise ValueError('Konfigurasi tidak valid')
    result = {}
    for key, (low, high) in limits.items():
        value = float(data.get(key, {'contrast': 1, 'brightness': 0, 'zoom': 1, 'focus': 0}[key]))
        if not np.isfinite(value) or not low <= value <= high:
            raise ValueError(f'Nilai {key} di luar batas')
        result[key] = value
    return result


def camera_options(config):
    size = 1 / config['zoom']
    offset = (1 - size) / 2
    options = ['--contrast', str(config['contrast']), '--brightness', str(config['brightness']),
               '--roi', f'{offset:.4f},{offset:.4f},{size:.4f},{size:.4f}', '--nopreview']
    if config['focus'] > 0:
        options += ['--autofocus-mode', 'manual', '--lens-position', str(config['focus'])]
    else:
        options += ['--autofocus-mode', 'continuous']
    return options


def encode(frame):
    ok, jpeg = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    if not ok:
        raise RuntimeError('Gagal menyusun JPEG')
    return jpeg.tobytes()


class CameraService:
    def __init__(self):
        self.condition = threading.Condition()
        self.lifecycle = threading.RLock()
        self.capture_lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.stopped = threading.Event()
        self.process = None
        self.paused = False
        self.clients = self.model_clients = 0
        self.generation = self.sequence = 0
        self.config = validated_config({})
        self.latest = self.annotated = None
        self.last_result = None
        self.camera_error = self.model_error = None
        self.model = None
        self.threads = max(1, min(4, int(os.environ.get('TEBU_MODEL_THREADS', '3'))))
        self.interval = max(0.2, float(os.environ.get('TEBU_LIVE_INTERVAL', '1.0')))
        self.session_id = uuid.uuid4().hex
        self.archive_error = None
        self.archive_last_event = None
        self.worker_threads = []

    def archive(self, raw, annotated, result, config, source, frame, captured_at, **metadata):
        try:
            event_id = enqueue(raw, annotated, result, config, source, frame.shape[1], frame.shape[0],
                               captured_at, session_id=self.session_id, **metadata)
            with self.condition:
                self.archive_error = None
                self.archive_last_event = event_id
            return event_id
        except Exception as exc:
            LOG.exception('Detection archive write failed')
            with self.condition:
                self.archive_error = 'Arsip belum tersimpan; periksa ruang penyimpanan dan layanan arsip'
            raise RuntimeError(self.archive_error) from exc

    def load_model(self):
        # Call only while owning model_lock, including initialization.
        if self.model is None:
            models = ROOT / 'inference' / 'models'
            presence_path = models / 'presence_classifier_float32.tflite'
            presence = None
            if presence_path.is_file():
                policy = json.loads((models / 'presence_policy.json').read_text())
                presence = PresenceClassifier(presence_path, models / 'presence_metadata.json',
                                              self.threads, policy['threshold'])
            self.model = Pipeline(
                Detector(models / 'tebu_detector_float32.tflite', threads=self.threads),
                AgeClassifier(models / 'age_classifier_float32.tflite', models / 'age_metadata.json', self.threads),
                tiles='auto', age_conf=0.6, presence=presence)
        return self.model

    def predict(self, frame):
        with self.model_lock:
            return self.load_model().predict(frame)

    def start(self):
        # Capture-only mode: run only the preview camera owner; inference runs on /capture and /demo.
        self.worker_threads = [threading.Thread(target=self.camera_loop, daemon=True, name='camera-owner')]
        for worker in self.worker_threads: worker.start()

    def terminate_stream(self):
        # Only the child created by this service is terminated, never global pkill.
        with self.lifecycle:
            process = self.process
            if process is None:
                return
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=3)
            if process.stdout:
                process.stdout.close()
            if self.process is process:
                self.process = None

    def invalidate(self):
        # Caller owns condition.
        self.generation += 1
        self.latest = self.annotated = self.last_result = None
        self.condition.notify_all()

    def configure(self, data):
        config = validated_config(data)
        with self.lifecycle:
            with self.condition:
                if config == self.config:
                    return config
                self.config = config
                self.invalidate()
            self.terminate_stream()
        return config

    def subscribe(self, model):
        with self.condition:
            self.clients += 1
            self.model_clients += int(model)
            self.condition.notify_all()

    def unsubscribe(self, model):
        with self.condition:
            self.clients -= 1
            self.model_clients -= int(model)
            self.condition.notify_all()

    def camera_loop(self):
        command = shutil.which('rpicam-vid') or shutil.which('libcamera-vid')
        if not command:
            self.camera_error = 'Program kamera tidak tersedia'
            return
        while not self.stopped.is_set():
            with self.condition:
                self.condition.wait_for(lambda: self.stopped.is_set() or (self.clients and not self.paused), timeout=1)
                if self.stopped.is_set():
                    break
                if not self.clients or self.paused:
                    continue
            try:
                with self.lifecycle:
                    with self.condition:
                        if self.paused or not self.clients:
                            continue
                        generation, config = self.generation, self.config.copy()
                    cmd = [command, '-t', '0', '--codec', 'mjpeg', '--width', '640', '--height', '480',
                           '--framerate', '15', '--inline', *camera_options(config), '-o', '-']
                    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
                    self.process = process
                buffer = b''
                last_frame = time.monotonic()
                while not self.stopped.is_set():
                    with self.condition:
                        if self.paused or not self.clients or generation != self.generation:
                            break
                    if process.poll() is not None:
                        raise RuntimeError('Kamera berhenti; periksa sambungan kamera dan daya')
                    if time.monotonic() - last_frame > 8:
                        raise RuntimeError('Kamera tidak mengirim gambar')
                    if not select.select([process.stdout], [], [], 0.5)[0]:
                        continue
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        raise RuntimeError('Stream kamera terputus')
                    buffer += chunk
                    while True:
                        start = buffer.find(b'\xff\xd8')
                        end = buffer.find(b'\xff\xd9', max(0, start))
                        if start < 0 or end < 0:
                            if len(buffer) > 2_000_000:
                                buffer = b''
                            break
                        jpeg, buffer = buffer[start:end + 2], buffer[end + 2:]
                        with self.condition:
                            if generation == self.generation and not self.paused:
                                self.sequence += 1
                                self.latest = (self.sequence, generation, jpeg, time.monotonic())
                                self.camera_error = None
                                self.condition.notify_all()
                        last_frame = time.monotonic()
            except (OSError, RuntimeError, ValueError) as exc:
                with self.condition:
                    expected_stop = self.paused or not self.clients or generation != self.generation or self.stopped.is_set()
                    if not expected_stop:
                        self.camera_error = str(exc)
                        self.latest = self.annotated = self.last_result = None
                        self.condition.notify_all()
                if not expected_stop:
                    LOG.warning('Camera stream: %s', exc)
            finally:
                self.terminate_stream()
            self.stopped.wait(0.3)

    def inference_loop(self):
        processed = -1
        while not self.stopped.is_set():
            with self.condition:
                self.condition.wait_for(lambda: self.stopped.is_set() or
                    (self.model_clients and self.latest and self.latest[0] != processed and not self.paused), timeout=1)
                if self.stopped.is_set():
                    break
                if not self.model_clients or not self.latest or self.paused or self.latest[0] == processed:
                    continue
                sequence, generation, jpeg, captured_at = self.latest
                config = self.config.copy()
            processed = sequence
            try:
                frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                if frame is None:
                    raise RuntimeError('JPEG kamera tidak valid')
                result = self.predict(frame)
                annotated = encode(draw(frame, result))
                received_at = (datetime.now(timezone.utc) - timedelta(seconds=max(0, time.monotonic()-captured_at))).isoformat()
                event_id = None
                try:
                    event_id = self.archive(jpeg, annotated, result, config, 'live', frame, received_at,
                                            frame_id=sequence, generation=generation)
                except Exception:
                    pass  # Keep inference visible; archive failure is separately exposed in status/UI.
                with self.condition:
                    if generation == self.generation and not self.paused:
                        self.annotated = (sequence, generation, annotated, captured_at)
                        self.last_result = {**result, 'frame_id': sequence, 'archive_event_id': event_id}
                        self.model_error = None
                        self.condition.notify_all()
            except Exception:
                LOG.exception('Live inference failed')
                with self.condition:
                    self.model_error = 'Model gagal memproses gambar'
                    self.annotated = self.last_result = None
                    self.condition.notify_all()
                self.stopped.wait(2)
            self.stopped.wait(self.interval)

    def capture(self):
        if not self.capture_lock.acquire(blocking=False):
            raise BlockingIOError('Capture lain sedang berjalan')
        try:
            command = shutil.which('rpicam-jpeg') or shutil.which('libcamera-jpeg')
            if not command:
                raise RuntimeError('Program kamera foto tidak tersedia')
            with self.lifecycle:
                with self.condition:
                    self.paused = True
                    self.invalidate()
                    config = self.config.copy()
                try:
                    self.terminate_stream()
                    with tempfile.TemporaryDirectory(prefix='tebupi-capture-') as folder:
                        path = Path(folder) / 'photo.jpg'
                        cmd = [command, '-t', '1500', '--width', '1920', '--height', '1080',
                               *camera_options(config), '-o', str(path)]
                        completion = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
                        if completion.returncode or not path.is_file():
                            LOG.error('Capture failed: %s', completion.stderr.decode(errors='replace')[-1500:])
                            raise RuntimeError('Pengambilan foto gagal; periksa kamera dan daya')
                        raw = path.read_bytes()
                        captured_at = datetime.now(timezone.utc).isoformat()
                        frame = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                        if frame is None:
                            raise RuntimeError('Foto kamera tidak valid')
                finally:
                    with self.condition:
                        self.paused = False
                        self.invalidate()
            # Camera is released before serial model inference.
            result = self.predict(frame)
            annotated = encode(draw(frame, result))
            event_id = self.archive(raw, annotated, result, config, 'capture', frame, captured_at)
            return {'raw_jpeg': base64.b64encode(raw).decode(),
                    'annotated_jpeg': base64.b64encode(annotated).decode(),
                    'archive_event_id': event_id, 'captured_at':captured_at,
                    'result': result, 'config': config, 'model_version': MODEL_VERSION}
        finally:
            self.capture_lock.release()

    def status(self):
        with self.condition:
            result = self.last_result
            # Do not report an old age result as current when capture/config invalidates it.
            age_ms = (time.monotonic() - self.annotated[3]) * 1000 if self.annotated else None
            return {'config': self.config.copy(), 'camera_error': self.camera_error,
                    'model_error': self.model_error, 'capturing': self.paused,
                    'clients': self.clients, 'model_clients': self.model_clients,
                    'result': result if age_ms is not None and age_ms < 5000 else None,
                    'result_age_ms': age_ms, 'prototype': True,
                    'archive_error': self.archive_error,
                    'archive_last_event_id': self.archive_last_event,
                    'presence_enabled': self.model is not None and self.model.presence is not None}

    def demo(self, sample, config=None, detection=True):
        examples={'young':'20260822_123942.jpg','mature':'20260822_121737.jpg'}
        if sample not in examples:raise ValueError('Contoh demo tidak tersedia')
        path=ROOT/'inference/examples'/examples[sample]
        if not path.is_file():raise RuntimeError('Gambar demo belum tersedia')
        raw=path.read_bytes()
        frame=cv2.imdecode(np.frombuffer(raw,np.uint8),cv2.IMREAD_COLOR)
        if frame is None:raise RuntimeError('Gambar demo tidak valid')
        config=validated_config(config or {})
        config['focus']=0  # A stored photograph has no adjustable optical focus.
        if config['zoom']>1:
            h,w=frame.shape[:2];cw=max(1,round(w/config['zoom']));ch=max(1,round(h/config['zoom']))
            x,y=(w-cw)//2,(h-ch)//2
            frame=cv2.resize(frame[y:y+ch,x:x+cw],(w,h))
        frame=cv2.addWeighted(frame,config['contrast'],frame,0,config['brightness']*100)
        result=self.predict(frame) if detection else None
        # Real inference, deliberately excluded from the camera training archive.
        return {'sample':sample,'demo':True,'config':config,'detection_enabled':bool(detection),'model_version':MODEL_VERSION,
                'raw_jpeg':base64.b64encode(encode(frame)).decode(),
                'annotated_jpeg':base64.b64encode(encode(draw(frame,result) if result else frame)).decode(),
                'result':result}

    def close(self):
        self.stopped.set()
        with self.condition:
            self.condition.notify_all()
        self.terminate_stream()
        for worker in self.worker_threads:
            if worker is not threading.current_thread(): worker.join(timeout=5)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        LOG.debug(fmt, *args)

    def send_json(self, data, code=200):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlsplit(self.path)
        if route.path == '/status':
            return self.send_json(self.server.service.status())
        if route.path != '/stream':
            return self.send_json({'error': 'Tidak ditemukan'}, 404)
        model = False
        service = self.server.service
        service.subscribe(model)
        sequence = -1
        self.connection.settimeout(15)
        try:
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            while not service.stopped.is_set():
                with service.condition:
                    def ready():
                        frame = service.annotated if model else service.latest
                        return service.stopped.is_set() or (frame and frame[0] != sequence)
                    service.condition.wait_for(ready, timeout=2)
                    frame = service.annotated if model else service.latest
                    # Always stream the exact frame on which the boxes were computed.
                    if not frame or frame[0] == sequence:
                        # A heartbeat detects disconnected browsers even while camera/model fails.
                        self.wfile.write(b'\r\n'); self.wfile.flush()
                        continue
                    sequence, _, jpeg, _ = frame
                self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ' +
                                 str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            service.unsubscribe(model)

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 <= length <= 4096:
                return self.send_json({'error': 'Permintaan terlalu besar'}, 400)
            if self.path == '/config':
                data = json.loads(self.rfile.read(length) or b'{}')
                return self.send_json({'config': self.server.service.configure(data)})
            if self.path == '/capture':
                return self.send_json(self.server.service.capture())
            if self.path == '/demo':
                data=json.loads(self.rfile.read(length) or b'{}')
                return self.send_json(self.server.service.demo(data.get('sample'),data.get('config'),data.get('detection',True)))
            return self.send_json({'error': 'Tidak ditemukan'}, 404)
        except BlockingIOError as exc:
            self.send_json({'error': str(exc)}, 409)
        except (ValueError, TypeError) as exc:
            self.send_json({'error': str(exc)}, 400)
        except Exception as exc:
            LOG.exception('Request failed')
            error = str(exc) if isinstance(exc, (RuntimeError, subprocess.TimeoutExpired)) else 'Layanan kamera/model gagal'
            self.send_json({'error': error}, 503)


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    service = CameraService()
    server = ThreadingHTTPServer(('127.0.0.1', 8765), Handler)
    server.daemon_threads = True
    server.service = service
    def shutdown(signum, frame):
        service.close()
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    atexit.register(service.close)
    with service.model_lock:
        service.load_model()
    LOG.info('LiteRT models ready, threads=%d, live interval=%.2fs', service.threads, service.interval)
    service.start()
    try:
        server.serve_forever()
    finally:
        service.close()
        server.server_close()


if __name__ == '__main__':
    main()
