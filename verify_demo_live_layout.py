import os,json,base64,io,re,http.cookiejar,hashlib
from urllib.request import Request,build_opener,HTTPCookieProcessor
from urllib.parse import urlencode
from pathlib import Path
os.environ.setdefault('DJANGO_SETTINGS_MODULE','tebupi_core.settings')
import django;django.setup()
from tebupi_web.models import CaptureHistory
from PIL import Image
base='http://127.0.0.1:3000';browser=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
html=browser.open(base+'/demo/',timeout=15).read().decode()
assert 'id="camera-view"' in html and 'id="capture-button"' in html and 'MODE DEMO' in html
token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',html).group(1)
def post(sample,detection,config):
    body=urlencode({'sample':sample,'detection':str(int(detection)),'config':json.dumps(config)}).encode()
    return json.load(browser.open(Request(base+'/api/demo/detect',data=body,headers={'X-CSRFToken':token,'Content-Type':'application/x-www-form-urlencoded'}),timeout=120))
config_before=json.load(browser.open(base+'/api/model/status',timeout=10))['config'];count_before=CaptureHistory.objects.count()
samples=[]
for sample in ('young','mature'):
    data=post(sample,True,{'contrast':1,'brightness':0,'zoom':1,'focus':0});r=data['result']
    assert r['count']>0 and r['age']['accepted'] and r['age']['class_id']==(0 if sample=='young' else 1)
    samples.append({'sample':sample,'count':r['count'],'age':r['age'],'total_ms':r['total_ms']})
preview=post('young',False,{'contrast':1,'brightness':.1,'zoom':1.2,'focus':0})
assert preview['result'] is None and not preview['detection_enabled']
assert Image.open(io.BytesIO(base64.b64decode(preview['raw_jpeg']))).size==(2252,4000)
state=json.load(browser.open(base+'/api/model/status',timeout=10));assert state['config']==config_before
assert CaptureHistory.objects.count()==count_before
m=json.loads(Path('demo_live_ui_manifest.json').read_text())
for name,sha in m['files'].items():assert hashlib.sha256(Path(name).read_bytes()).hexdigest()==sha,name
report={'samples':samples,'preview_off_has_no_age':True,'demo_adjustments_do_not_change_camera':True,
        'archive_count_unchanged':count_before,'shared_live_template':True,'source_files_verified':len(m['files']),'passed':True}
Path('verification_demo_live_layout.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
