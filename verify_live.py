"""Run on the Pi: exercise actual multi-client stream, capture, config and model."""
import concurrent.futures
import http.cookiejar
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.request import Request, build_opener, HTTPCookieProcessor, urlopen

BASE='http://127.0.0.1:3000'
def state():
    with urlopen(BASE+'/api/model/status',timeout=10) as response: return json.load(response)

def camera_processes():
    rows=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit(): continue
        try:
            args=proc.joinpath('cmdline').read_bytes().split(b'\0')
            if args and Path(args[0].decode()).name in {'rpicam-vid','libcamera-vid'}:
                rows.append(int(proc.name))
        except (OSError,UnicodeError): pass
    return rows

def read_frame(stream):
    deadline=time.monotonic()+25; buffer=b''
    while time.monotonic()<deadline:
        buffer+=stream.read1(65536)
        start=buffer.find(b'\xff\xd8'); end=buffer.find(b'\xff\xd9',max(0,start))
        if start>=0 and end>start:return buffer[start:end+2]
    raise RuntimeError('No camera frame')

cookies=http.cookiejar.CookieJar()
browser=build_opener(HTTPCookieProcessor(cookies))
html=browser.open(BASE+'/?model=tebu_maturity',timeout=20).read().decode()
token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',html).group(1)
report={'edition_removed':'Django Edition' not in html,'exit_modal':'id="exit-kiosk-modal"' in html,
        'capture_post_form':'method="post"' in html,'power_before':subprocess.check_output(['vcgencmd','get_throttled'],text=True).strip()}
def post(path,data=b''):
    return browser.open(Request(BASE+path,data=data,headers={'X-CSRFToken':token,'X-Requested-With':'XMLHttpRequest','Content-Type':'application/x-www-form-urlencoded'}),timeout=130)

streams=[]
try:
    streams=[urlopen(BASE+'/video_feed',timeout=25),urlopen(BASE+'/video_feed?model=tebu_maturity',timeout=25)]
    raw=read_frame(streams[0]); annotated=read_frame(streams[1])
    report['raw_frame_bytes']=len(raw); report['annotated_frame_bytes']=len(annotated)
    report['camera_processes_multiclient']=camera_processes()
    assert len(report['camera_processes_multiclient'])==1
    report['live_state_before_capture']=state()
    started=time.monotonic()
    with post('/capture') as response: capture=json.load(response)
    report['capture_seconds']=time.monotonic()-started
    report['capture_response']=capture
    assert capture['status']=='ok' and capture['redirect']=='/?model=tebu_maturity'
    # Inspect the image saved by the real request, without opening another capture.
    html=browser.open(BASE+capture['redirect'],timeout=20).read().decode()
    image=re.search(r'<img src="([^"]+)" alt="Captured Image">',html).group(1)
    with browser.open(BASE+image,timeout=15) as response:
        report['saved_image_http_status']=response.status
        report['saved_image_bytes']=len(response.read())
    assert read_frame(streams[0]) and read_frame(streams[1])
    config=state()['config']; zoom=1.2 if config['zoom']==1 else 1
    from urllib.parse import urlencode
    with post('/update_config',urlencode({**config,'zoom':zoom}).encode()) as response:
        report['config_http_status']=response.status
    assert read_frame(streams[0]) and read_frame(streams[1])
    report['camera_processes_after_config']=camera_processes()
    assert len(report['camera_processes_after_config'])==1
    with post('/update_config',urlencode(config).encode()) as response: pass
    report['config_restored']=True
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        stable=state()
        if stable.get('result') and stable['config']==config and not stable.get('camera_error'):
            break
        time.sleep(0.3)
    assert stable.get('result') and not stable.get('camera_error'),stable
finally:
    for stream in streams: stream.close()

report['state_final']=state()
report['power_after']=subprocess.check_output(['vcgencmd','get_throttled'],text=True).strip()
report['temperature']=subprocess.check_output(['vcgencmd','measure_temp'],text=True).strip()
report['passed']=True
Path('verification_live.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
