"""Real HTTP + camera + MySQL verification. Keeps the actual collected photos."""
import os
os.environ.setdefault('DJANGO_SETTINGS_MODULE','tebupi_core.settings')
import django
django.setup()
from tebupi_web.models import CaptureHistory
from django.conf import settings
from PIL import Image
from pathlib import Path
import hashlib,json,io,re,time,collections,http.cookiejar
from urllib.request import urlopen,build_opener,HTTPCookieProcessor,Request

BASE='http://127.0.0.1:3000'
def state():
    with urlopen(BASE+'/api/model/status',timeout=10) as response:return json.load(response)
def frame(stream):
    buf=b'';deadline=time.monotonic()+20
    while time.monotonic()<deadline:
        buf+=stream.read1(65536)
        a=buf.find(b'\xff\xd8');b=buf.find(b'\xff\xd9',max(0,a))
        if a>=0 and b>a:return buf[a:b+2]
    raise RuntimeError('Stream did not produce a JPEG')
def validate(row):
    metadata=row.inference_result['archive_metadata'];images={}
    for name,field,key in [('raw',row.raw_image,'raw_sha256'),('annotated',row.image,'annotated_sha256')]:
        body=Path(field.path).read_bytes();assert hashlib.sha256(body).hexdigest()==metadata[key]
        image=Image.open(io.BytesIO(body));image.load();images[name]={'bytes':len(body),'dimensions':list(image.size)}
    assert images['raw']['dimensions']==[metadata['width'],metadata['height']]
    assert row.review_status=='pending' and row.review_labels=={} and row.captured_at is not None
    assert row.inference_result['model_version']==metadata['model_version']
    if row.inference_result.get('frame_status')=='presence_rejected': assert row.inference_result['age'] is None
    return {'id':row.id,'event_id':row.event_id.hex,'source':row.source,'images':images,
            'captured_at':row.captured_at.isoformat(),'frame_id':metadata['frame_id'],
            'session_id':metadata['session_id'],'count':row.inference_result['count'],
            'frame_status':row.inference_result.get('frame_status'),'review_status':row.review_status}

initial_id=CaptureHistory.objects.order_by('-id').first().pk
initial_capture_count=CaptureHistory.objects.filter(source='capture').count()
cookies=http.cookiejar.CookieJar();browser=build_opener(HTTPCookieProcessor(cookies))
html=browser.open(BASE+'/?model=tebu_maturity',timeout=20).read().decode()
token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',html).group(1)
streams=[];report={'initial_id':initial_id,'archive_link_in_ui':'Arsip Dataset' in html,'old_edition_removed':'Django Edition' not in html}
try:
    streams=[urlopen(BASE+'/video_feed?model=tebu_maturity',timeout=25) for _ in range(2)]
    a=frame(streams[0]);b=frame(streams[1]);report['two_streams_bytes']=[len(a),len(b)]
    live_state=state();event_id=live_state['result']['archive_event_id'];assert event_id
    deadline=time.monotonic()+12
    while time.monotonic()<deadline:
        row=CaptureHistory.objects.filter(event_id=event_id).first()
        if row:break
        time.sleep(.2)
    assert row,'Live event missing from database'
    report['live_event']=validate(row)
    started=time.monotonic()
    request=Request(BASE+'/capture',data=b'',headers={'X-CSRFToken':token,'X-Requested-With':'XMLHttpRequest'})
    capture=json.load(browser.open(request,timeout=130));assert capture['status']=='ok'
    report['capture_seconds']=time.monotonic()-started
    assert CaptureHistory.objects.filter(source='capture').count()==initial_capture_count+1,'Duplicate capture row'
    cap=CaptureHistory.objects.filter(source='capture').latest('id');report['capture_event']=validate(cap)
    assert report['capture_event']['images']['raw']['dimensions']==[1920,1080]
    page=browser.open(BASE+capture['redirect'],timeout=20).read().decode()
    assert 'Captured Image' in page
    with browser.open(BASE+cap.raw_image.url,timeout=10) as response:
        assert response.status==200 and response.read()==Path(cap.raw_image.path).read_bytes()
    assert frame(streams[0]) and frame(streams[1]),'Streaming failed after capture'
    time.sleep(2)
    current=list(CaptureHistory.objects.filter(id__gt=initial_id,event_id__isnull=False).order_by('id'))
    report['new_records']=[validate(r) for r in current]
    counts=collections.Counter((r['session_id'],r['frame_id']) for r in report['new_records'] if r['source']=='live')
    assert all(n==1 for n in counts.values()),'Same inferred frame was archived multiple times'
    report['new_live_records']=sum(r.source=='live' for r in current)
    assert report['new_live_records']>=2
    gallery=browser.open(BASE+'/dataset/?source=live',timeout=20).read().decode()
    assert 'Foto asli' in gallery and 'Live' in gallery and 'Bounding box' in gallery
    report['gallery_http_ok']=True
    report['final_state']=state();assert report['final_state']['archive']['healthy'],report['final_state']['archive']
    assert not report['final_state']['archive_error']
    report['passed']=True
finally:
    for stream in streams:stream.close()
Path('verification_detection_archive.json').write_text(json.dumps(report,indent=2))
print(json.dumps({k:v for k,v in report.items() if k not in ['new_records','final_state']},indent=2))
