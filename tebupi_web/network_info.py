"""Active IPv4 and Wi-Fi SSID reader ignoring loopback and Docker bridge interfaces."""
import json
import subprocess

IGNORED_IFACE_PREFIXES = ('lo', 'docker', 'br-', 'veth', 'virbr', 'tun', 'tap')


def _iface_priority(ifname: str) -> int:
    low = ifname.lower()
    if low.startswith(('wlan', 'wl')):
        return 0
    if low.startswith(('eth', 'end', 'en')):
        return 1
    if low.startswith('usb'):
        return 2
    return 3


def parse_ip_addr_json(ip_json: str, wifi_lines: str = '') -> dict:
    ssid_by_dev = {}
    fallback_ssid = None
    for raw_line in (wifi_lines or '').splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # Format from `nmcli -t --escape no -f ACTIVE,SSID,DEVICE dev wifi`: yes:MySSID:wlan0
        if line.startswith('yes:'):
            rest = line[4:]
            parts = rest.rsplit(':', 1)
            if len(parts) == 2 and parts[0]:
                ssid_by_dev[parts[1]] = parts[0]
                if fallback_ssid is None:
                    fallback_ssid = parts[0]

    try:
        entries = json.loads(ip_json or '[]')
    except json.JSONDecodeError:
        entries = []

    addresses = []
    for iface in entries:
        if not isinstance(iface, dict):
            continue
        ifname = str(iface.get('ifname', '')).strip()
        if not ifname or ifname.lower().startswith(IGNORED_IFACE_PREFIXES):
            continue
        for addr in iface.get('addr_info', []) or []:
            if addr.get('family') != 'inet':
                continue
            local_ip = str(addr.get('local', '')).strip()
            if not local_ip or local_ip.startswith(('127.', '169.254.')):
                continue
            addresses.append({
                'interface': ifname,
                'ip': local_ip,
                'ssid': ssid_by_dev.get(ifname) or (fallback_ssid if ifname.startswith(('wlan', 'wl')) else None),
            })

    addresses.sort(key=lambda item: _iface_priority(item['interface']))
    if not addresses:
        return {
            'connected': False,
            'ip': None,
            'interface': None,
            'ssid': None,
            'addresses': [],
        }

    primary = addresses[0]
    return {
        'connected': True,
        'ip': primary['ip'],
        'interface': primary['interface'],
        'ssid': primary['ssid'],
        'addresses': addresses,
    }


def get_network_status() -> dict:
    ip_out = '[]'
    wifi_out = ''
    try:
        res = subprocess.run(['ip', '-j', '-4', 'addr', 'show'],
                             capture_output=True, text=True, timeout=3, check=False)
        if res.returncode == 0 and res.stdout:
            ip_out = res.stdout
    except (OSError, subprocess.SubprocessError):
        pass

    try:
        wres = subprocess.run(
            ['nmcli', '-t', '--escape', 'no', '-f', 'ACTIVE,SSID,DEVICE', 'dev', 'wifi', 'list', '--rescan', 'no'],
            capture_output=True, text=True, timeout=4, check=False,
        )
        if wres.returncode == 0 and wres.stdout:
            wifi_out = wres.stdout
    except (OSError, subprocess.SubprocessError):
        pass

    return parse_ip_addr_json(ip_out, wifi_out)
