"""Read-only production verification: real demo inference and archive preservation."""
import os,json,base64,io,hashlib,calendar
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.request import Request,urlopen,build_opener,HTTPCookieProcessor
import http.cookiejar
os.environ.setdefault('DJANGO_SETTINGS_MODULE','tebupi_core.settings')
import django;django.setup()
from django.utils import timezone
from tebupi_web.models import CaptureHistory
from PIL import Image
base='http://127.0.0.1:3000';cookies=http.cookiejar.CookieJar();browser=build_opener(HTTPCookieProcessor(cookies))
response=browser.open(base+'/',timeout=15);html=response.read().decode()
assert response.url.endswith('/demo/') and 'MODE DEMO' in html
import re
token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',html).group(1)
before=CaptureHistory.objects.count();samples=[]
for sample in ('young','mature'):
    request=Request(base+'/api/demo/detect',data=('sample='+sample).encode(),headers={'X-CSRFToken':token,'Content-Type':'application/x-www-form-urlencoded'})
    data=json.load(browser.open(request,timeout=120));result=data['result'];age=result['age']
    assert result['count']>0 and age and age['accepted'] and age['class_id']==(0 if sample=='young' else 1)
    sizes={}
    for name in ('raw_jpeg','annotated_jpeg'):
        image=Image.open(io.BytesIO(base64.b64decode(data[name])));image.load();sizes[name]=list(image.size)
    assert sizes['raw_jpeg']==sizes['annotated_jpeg']
    samples.append({'sample':sample,'detections':result['count'],'age':age,'description':data['description'],'total_ms':result['total_ms'],'image_sizes':sizes})
assert CaptureHistory.objects.count()==before,'Demo was unexpectedly inserted into camera archive'
m=json.loads(Path('demo_retention_manifest.json').read_text())
for name,sha in m['files'].items():assert hashlib.sha256(Path(name).read_bytes()).hexdigest()==sha,name
old=json.loads(Path('/home/tebupi/tebu_backups/20261015_before_demo_retention/history_before.json').read_text())
for row in old:
    actual=CaptureHistory.objects.filter(pk=row['id']).values(*row.keys()).get()
    assert json.loads(json.dumps(actual,default=str))==row
now=timezone.now().astimezone(ZoneInfo('Asia/Bangkok'));year,month=(now.year-1,12) if now.month==1 else (now.year,now.month-1)
cutoff=now.replace(year=year,month=month,day=min(now.day,calendar.monthrange(year,month)[1]))
rows=list(CaptureHistory.objects.values('id','captured_at','created_at'))
expired=sum((r['captured_at'] or r['created_at'])<cutoff for r in rows)
report={'default_page':'demo','samples':samples,'demo_archive_count_before':before,'demo_archive_count_after':CaptureHistory.objects.count(),
        'previous_records_preserved':len(old),'source_hashes_verified':len(m['files']),
        'retention_cutoff_utc7':cutoff.isoformat(),'currently_expired_records':expired,
        'actual_user_photos_deleted_during_verification':0,'deletion_tests':'Temporary SQLite database only; web confirmations cancelled',
        'passed':True}
Path('verification_demo_retention.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
