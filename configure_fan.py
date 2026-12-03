"""Configure the detected Raspberry Pi 5 fan only; requires sudo for boot/sysfs writes."""
from pathlib import Path
import datetime
import hashlib
import json
import os
import shutil
import subprocess
import time

if os.geteuid() != 0:
    raise SystemExit('This fan configuration requires root')
model = Path('/proc/device-tree/model').read_bytes().rstrip(b'\0').decode()
if 'Raspberry Pi 5' not in model:
    raise SystemExit('Expected Raspberry Pi 5; refusing to change boot configuration')
fans = [p for p in Path('/sys/class/hwmon').iterdir() if (p/'name').is_file() and (p/'name').read_text().strip()=='pwmfan']
if len(fans) != 1:
    raise SystemExit('Expected one detected onboard PWM fan')
fan = fans[0]
thermal = Path('/sys/class/thermal/thermal_zone0')
active = [p for p in thermal.glob('trip_point_*_type') if p.read_text().strip() == 'active']
if not active:
    raise SystemExit('No active cooling trip point detected')
first_type = min(active, key=lambda p: int(p.name.split('_')[2]))
first_temp = thermal / first_type.name.replace('_type', '_temp')

config = Path('/boot/firmware/config.txt')
original = config.read_text()
start, end = '# TEBUPI ALWAYS-ON FAN BEGIN', '# TEBUPI ALWAYS-ON FAN END'
stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
backup_dir = Path('/home/tebupi/tebu_backups') / ('fan_' + stamp)
backup_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
backup = backup_dir / 'config.txt.before'
shutil.copy2(config, backup)
backup.chmod(0o600)
before = {name:(fan/name).read_text().strip() for name in ['pwm1','pwm1_enable','fan1_input']}
before.update({'active_trip_path':str(first_temp),'active_trip_temp':first_temp.read_text().strip(),
               'temperature':thermal.joinpath('temp').read_text().strip()})
if start in original:
    a = original.index(start)
    b = original.index(end, a) + len(end)
    base = original[:a] + original[b:]
else:
    base = original
block = '''# TEBUPI ALWAYS-ON FAN BEGIN
[pi5]
# Always spin when powered; retain automatic higher-speed cooling.
dtparam=cooling_fan=on
dtparam=fan_temp0=0
dtparam=fan_temp0_hyst=0
dtparam=fan_temp0_speed=128
dtparam=fan_temp1=60000
dtparam=fan_temp1_hyst=5000
dtparam=fan_temp1_speed=160
dtparam=fan_temp2=67500
dtparam=fan_temp2_hyst=5000
dtparam=fan_temp2_speed=200
dtparam=fan_temp3=75000
dtparam=fan_temp3_hyst=5000
dtparam=fan_temp3_speed=255
[all]
# TEBUPI ALWAYS-ON FAN END
'''
updated = base.rstrip() + '\n\n' + block
# Preserve all pre-existing configuration and its permissions on the boot filesystem.
try:
    config.write_text(updated)
    if config.read_text() != updated:
        raise RuntimeError('Boot config verification failed')
except Exception:
    config.write_text(original)
    raise

# Apply an always-on active trip now. Never change the critical 110 C trip or disable the thermal governor.
first_temp.write_text('0\n')
(fan/'pwm1_enable').write_text('1\n')
(fan/'pwm1').write_text('128\n')
samples=[]
for _ in range(5):
    time.sleep(1)
    samples.append({name:int((fan/name).read_text().strip()) for name in ['pwm1','fan1_input']})
report={'model':model,'backup':str(backup),'before':before,'samples':samples,
        'boot_config_sha256':hashlib.sha256(config.read_bytes()).hexdigest(),
        'boot_minimum_pwm':128,'boot_maximum_pwm':255,
        'boot_thresholds_c':[0,60,67.5,75],
        'runtime_active_trip_c':int(first_temp.read_text())/1000,
        'fan_rotation_verified':any(row['fan1_input']>0 for row in samples),
        'runtime_note':'The current kernel retains its old speed table until reboot; only the minimum active trip is changed now.',
        'reboot_performed':False,
        'power':subprocess.check_output(['vcgencmd','get_throttled'],text=True).strip(),
        'temperature':subprocess.check_output(['vcgencmd','measure_temp'],text=True).strip()}
(backup_dir/'before.json').write_text(json.dumps(before,indent=2))
(backup_dir/'result.json').write_text(json.dumps(report,indent=2))
output=Path('/home/tebupi/programTebu/verification_fan.json')
output.write_text(json.dumps(report,indent=2))
subprocess.run(['chown','tebupi:tebupi',str(output)],check=True)
print(json.dumps(report,indent=2))
if not report['fan_rotation_verified']:
    raise SystemExit('Fan settings applied but tachometer still reads zero; inspect the physical fan')
