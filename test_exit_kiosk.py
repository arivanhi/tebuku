"""Real Exit Kiosk request, followed by reopening the UI for the user."""
import http.cookiejar
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.request import Request,build_opener,HTTPCookieProcessor

os.environ.setdefault('DJANGO_SETTINGS_MODULE','tebupi_core.settings')
import django
django.setup()
from tebupi_web.views import kiosk_pid

old=kiosk_pid()
assert old is not None,'Managed kiosk not running'
browser=build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
html=browser.open('http://127.0.0.1:3000/').read().decode()
token=re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"',html).group(1)
request=Request('http://127.0.0.1:3000/api/kiosk/exit',data=b'',headers={'X-CSRFToken':token})
with browser.open(request) as response:
    result=json.load(response)
assert result['status']=='ok'
deadline=time.monotonic()+12
while time.monotonic()<deadline and Path('/proc',str(old)).exists():time.sleep(.2)
assert not Path('/proc',str(old)).exists(),'Kiosk did not close'
time.sleep(2)
assert kiosk_pid() is None,'Kiosk unexpectedly restarted'
with browser.open('http://127.0.0.1:3000/api/model/status') as response:
    assert response.status==200
report={'old_pid':old,'actual_exit_success':True,'automatic_respawn':False,'web_service_stays_available':True}
env=os.environ.copy();env.update({'XDG_RUNTIME_DIR':'/run/user/'+str(os.getuid()),'WAYLAND_DISPLAY':'wayland-0','DISPLAY':':0'})
with open('kiosk.log','a') as log:
    subprocess.Popen(['/home/tebupi/programTebu/start_kiosk.sh'],env=env,stdout=log,stderr=log,start_new_session=True)
deadline=time.monotonic()+20
while time.monotonic()<deadline and kiosk_pid() is None:time.sleep(.3)
report['reopened_pid']=kiosk_pid()
assert report['reopened_pid'] is not None
Path('verification_kiosk_exit.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
