"""Compatibility and the original room regression on the actual Pi; no training here."""
from pathlib import Path
import json,time,sys,subprocess
import cv2,numpy as np
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'inference'))
from pipeline import AgeClassifier,PresenceClassifier,Pipeline
from infer import Detector
cv2.setNumThreads(1)
models=ROOT/'inference/models'
policy=json.loads((models/'presence_policy.json').read_text())
runtime=Pipeline(Detector(models/'tebu_detector_float32.tflite',threads=3),
                 AgeClassifier(models/'age_classifier_float32.tflite',models/'age_metadata.json',3),
                 presence=PresenceClassifier(models/'presence_classifier_float32.tflite',models/'presence_metadata.json',3,policy['threshold']))
rows=[]
for name,mature in [('20260822_123942.jpg',False),('20260822_121737.jpg',True)]:
    frame=cv2.imread(str(ROOT/'inference/examples'/name));result=runtime.predict(frame)
    assert result['count']>0 and result['age']['mature']==mature
    preview=runtime.predict(cv2.resize(frame,(640,480)))
    assert preview.get('presence',{}).get('accepted')
    rows.append({'example':name,'count':result['count'],'mature':result['age']['mature'],'total_ms':result['total_ms'],
                 'preview_presence_accepted':True,'preview_boxes':preview['count']})
regression=[]
for name in ['capture_14222280043d45e2829a362a3cfc2e35.jpg','capture_4290ce1f51aa40168ce59892da36d644.jpg']:
    path=Path('/home/tebupi/programTebu/media/captures/raw')/name
    if not path.is_file():raise RuntimeError('Original room regression photograph is missing')
    frame=cv2.imread(str(path))
    for view,actual in [('capture',frame),('preview',cv2.resize(frame,(640,480)))]:
        result=runtime.predict(actual)
        assert result['count']==0 and result['age'] is None and result['frame_status']=='presence_rejected'
        regression.append({'file':name,'view':view,'count':result['count'],'age':None,'presence':result['presence'],'total_ms':result['total_ms']})
frame=cv2.imread(str(Path('/home/tebupi/programTebu/media/captures/raw')/'capture_14222280043d45e2829a362a3cfc2e35.jpg'))
frame=cv2.resize(frame,(640,480))
for _ in range(3):runtime.predict(frame)
times=[runtime.predict(frame)['total_ms'] for _ in range(20)]
assert 'torch' not in sys.modules and 'tensorflow' not in sys.modules
peak=next((int(line.split()[1])/1024 for line in Path('/proc/self/status').read_text().splitlines() if line.startswith('VmHWM:')),None)
report={'passed':True,'examples':rows,'room_regression':regression,
        'background_preview_median_ms':float(np.median(times)),'background_preview_p95_ms':float(np.percentile(times,95)),
        'peak_process_memory_mib':peak,'torch_imported':False,'tensorflow_imported':False,
        'power':subprocess.check_output(['vcgencmd','get_throttled'],text=True).strip(),
        'warning':'Two known room images are a regression scene, not an independent field accuracy benchmark.'}
(ROOT/'verification_negative_pi.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
