from pathlib import Path
import argparse
import json
import platform
import cv2
import numpy as np
from pipeline import Pipeline, AgeClassifier
from infer import Detector


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--detector', required=True)
    parser.add_argument('--age', required=True)
    parser.add_argument('--age-metadata', required=True)
    parser.add_argument('--image', required=True)
    parser.add_argument('--tiles', choices=['auto', 'off', 'always'], default='auto')
    parser.add_argument('--threads', type=int, default=4)
    parser.add_argument('--runs', type=int, default=30)
    parser.add_argument('--output', default='benchmark_pipeline.json')
    args = parser.parse_args()
    if args.runs < 1:
        parser.error('runs must be positive')
    frame = cv2.imread(args.image)
    if frame is None:
        raise ValueError(args.image)
    cv2.setNumThreads(1)
    runtime = Pipeline(Detector(args.detector, threads=args.threads),
                       AgeClassifier(args.age, args.age_metadata, args.threads), args.tiles)
    for _ in range(3):
        runtime.predict(frame)
    times = [runtime.predict(frame)['total_ms'] for _ in range(args.runs)]
    memory = None
    status = Path('/proc/self/status')
    if status.exists():
        memory = next((int(line.split()[1]) / 1024 for line in status.read_text().splitlines() if line.startswith('VmHWM:')), None)
    else:
        try:
            import psutil
            info = psutil.Process().memory_info()
            memory = getattr(info, 'peak_wset', info.rss) / 2**20
        except ImportError:
            pass
    report = {'platform': platform.platform(), 'architecture': platform.machine(),
              'input_image_size': list(frame.shape[:2]), 'threads': args.threads, 'tiles': args.tiles,
              'runs': args.runs, 'median_ms': float(np.median(times)),
              'p95_ms': float(np.percentile(times, 95)), 'processing_fps': float(1000 / np.mean(times)),
              'peak_process_memory_mib': memory,
              'includes': 'Detection, optional tile passes, preprocessing and age classification; excludes camera capture/display'}
    Path(args.output).write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
