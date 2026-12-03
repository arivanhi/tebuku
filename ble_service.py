"""Standalone BLE GATT client owner for TEBUPI-NPK and TEBUPI-BRIX on loopback :8766."""
import asyncio
import atexit
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import math
import os
from pathlib import Path
import signal
import struct
import threading
from urllib.parse import parse_qs, urlsplit

try:
    from bleak import BleakClient, BleakScanner
except ImportError:  # pragma: no cover - unit tests run without BlueZ/bleak installed
    BleakClient = None
    BleakScanner = None

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = ROOT / 'var' / 'ble_config.json'
LOG = logging.getLogger('tebupi.ble')

ROLES = {
    'npk': {
        'default_name': 'TEBUPI-NPK',
        'service_uuid': '4fafc201-1fb5-459e-8fcc-c5c9c331914b',
        'json_uuid': 'beb5483e-36e1-4688-b7f5-ea07361b26a8',
        'raw_uuid': 'beb5483e-36e1-4688-b7f5-ea07361b26a9',
        'cmd_uuid': 'beb5483e-36e1-4688-b7f5-ea07361b26aa',
        'cfg_uuid': None,
    },
    'brix': {
        'default_name': 'TEBUPI-BRIX',
        'service_uuid': '6fafc201-1fb5-459e-8fcc-c5c9c331914b',
        'json_uuid': 'ceb5483e-36e1-4688-b7f5-ea07361b26a8',
        'raw_uuid': 'ceb5483e-36e1-4688-b7f5-ea07361b26a9',
        'cmd_uuid': 'ceb5483e-36e1-4688-b7f5-ea07361b26aa',
        'cfg_uuid': 'ceb5483e-36e1-4688-b7f5-ea07361b26ab',
    },
}


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _verify_xor_checksum(payload: bytes) -> None:
    if len(payload) < 2:
        raise ValueError('Paket biner BLE terlalu pendek')
    chk = 0
    for b in payload[:-1]:
        chk ^= b
    if chk != payload[-1]:
        raise ValueError('Checksum XOR paket BLE tidak cocok')


def _number_field(data: dict, key: str, optional: bool = False, integer: bool = False):
    value = data.get(key)
    if value is None and optional:
        return None
    if value is None or isinstance(value, bool):
        raise ValueError(f'Field BLE {key} tidak valid')
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f'Field BLE {key} tidak valid') from exc
    if not math.isfinite(number) or (integer and not number.is_integer()):
        raise ValueError(f'Field BLE {key} tidak valid')
    return int(number) if integer else number


def parse_npk_notification(data: bytes, is_raw: bool = False) -> dict:
    if not data:
        raise ValueError('Data BLE NPK kosong')
    if is_raw:
        if len(data) != 18:
            raise ValueError(f'Panjang paket biner NPK tidak valid: {len(data)}')
        _verify_xor_checksum(data)
        seq, hum_x10, temp_x10, ec, ph_x10, n, p, k, sensor_ok, _ = struct.unpack('<HHhHHHHHBB', data)
        if not sensor_ok:
            raise ValueError('Sensor RS485 NPK belum siap')
        return {
            'seq': int(seq),
            'n': int(n),
            'p': int(p),
            'k': int(k),
            'h': round(hum_x10 / 10.0, 1),
            't': round(temp_x10 / 10.0, 1),
            'ec': int(ec),
            'ph': round(ph_x10 / 10.0, 1),
        }
    try:
        parsed = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('JSON BLE NPK tidak valid') from exc
    if not isinstance(parsed, dict) or 'seq' not in parsed or 'n' not in parsed:
        # Ignore initial {"status":"ready"} placeholder value
        raise ValueError('Bukan paket pengukuran NPK')
    return {
        'seq': _number_field(parsed, 'seq', integer=True),
        'n': _number_field(parsed, 'n'),
        'p': _number_field(parsed, 'p'),
        'k': _number_field(parsed, 'k'),
        'h': round(_number_field(parsed, 'h'), 1),
        't': round(_number_field(parsed, 't'), 1),
        'ec': int(round(_number_field(parsed, 'ec'))),
        'ph': round(_number_field(parsed, 'ph'), 1),
    }


def parse_brix_notification(data: bytes, is_raw: bool = False) -> dict:
    if not data:
        raise ValueError('Data BLE Brix kosong')
    if is_raw:
        if len(data) != 9:
            raise ValueError(f'Panjang paket biner Brix tidak valid: {len(data)}')
        _verify_xor_checksum(data)
        seq, brix_x100, edge_x10, conf, valid, _ = struct.unpack('<HHHBBB', data)
        if not valid:
            raise ValueError('Sinyal Brix belum valid')
        return {
            'seq': int(seq),
            'brix': round(brix_x100 / 100.0, 1),
            'conf': int(conf),
            'edge_y': round(edge_x10 / 10.0, 1),
            'lum': None,
        }
    try:
        parsed = json.loads(data.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('JSON BLE Brix tidak valid') from exc
    if not isinstance(parsed, dict) or 'seq' not in parsed or 'brix' not in parsed:
        raise ValueError('Bukan paket pengukuran Brix')
    conf = _number_field(parsed, 'conf', optional=True, integer=True)
    edge = _number_field(parsed, 'edge_y', optional=True)
    lum = _number_field(parsed, 'lum', optional=True, integer=True)
    return {
        'seq': _number_field(parsed, 'seq', integer=True),
        'brix': round(_number_field(parsed, 'brix'), 1),
        'conf': conf,
        'edge_y': round(edge, 1) if edge is not None else None,
        'lum': lum,
    }


def validate_ble_command(role: str, command: str) -> str:
    if role not in ROLES:
        raise ValueError(f'Role perangkat BLE tidak dikenal: {role}')
    if not isinstance(command, str):
        raise ValueError('Perintah BLE harus berupa teks')
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in command):
        raise ValueError('Perintah BLE hanya boleh berisi karakter ASCII standar')
    cleaned = command.strip()
    if not cleaned or len(cleaned) > 150:
        raise ValueError('Panjang perintah BLE harus 1..150 karakter')
    if any(ch in cleaned for ch in ('\n', '\r', '\x00')):
        raise ValueError('Perintah BLE tidak boleh mengandung karakter kontrol baris')
    if any(ord(ch) < 32 or ord(ch) > 126 for ch in cleaned):
        raise ValueError('Perintah BLE hanya boleh berisi karakter ASCII standar')
    return cleaned


class BleHubState:
    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH, max_events: int = 200):
        self.lock = threading.RLock()
        self.config_path = Path(config_path)
        self.events = deque(maxlen=max_events)
        self.latest_event_id = 0
        self.adapter_ready = BleakScanner is not None
        self.adapter_error = None if BleakScanner is not None else 'Pustaka bleak belum tersedia'
        self.brix_config = None
        self.devices = {}
        for role, meta in ROLES.items():
            self.devices[role] = {
                'role': role,
                'target_name': meta['default_name'],
                'target_address': None,
                'auto_connect': True,
                'connected': False,
                'connecting': False,
                'connected_address': None,
                'connected_name': None,
                'rssi': None,
                'conn_epoch': 0,
                'seen_seqs': set(),
                'last_seen': None,
                'last_error': None,
                'last_reading': None,
            }
        self._load_config()

    def _load_config(self) -> None:
        if not self.config_path.is_file():
            return
        try:
            saved = json.loads(self.config_path.read_text(encoding='utf-8'))
            for role in ROLES:
                cfg = saved.get(role)
                if isinstance(cfg, dict):
                    addr = cfg.get('target_address')
                    self.devices[role]['target_address'] = str(addr).strip().upper() if addr else None
                    if 'auto_connect' in cfg:
                        self.devices[role]['auto_connect'] = bool(cfg['auto_connect'])
                    if cfg.get('target_name'):
                        self.devices[role]['target_name'] = str(cfg['target_name']).strip()
        except (OSError, ValueError, TypeError) as exc:
            LOG.warning('Failed to read ble_config.json: %s', exc)

    def _save_config(self) -> None:
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            data = {
                role: {
                    'target_name': d['target_name'],
                    'target_address': d['target_address'],
                    'auto_connect': d['auto_connect'],
                }
                for role, d in self.devices.items()
            }
            tmp = self.config_path.with_suffix('.tmp')
            tmp.write_text(json.dumps(data, indent=2), encoding='utf-8')
            os.replace(tmp, self.config_path)
        except OSError as exc:
            LOG.warning('Failed to save ble_config.json: %s', exc)

    def _public_device(self, role: str) -> dict:
        d = self.devices[role]
        return {k: v for k, v in d.items() if k != 'seen_seqs'}

    def configure_target(self, role: str, address: str | None = None,
                         auto_connect: bool | None = None, clear_address: bool = False) -> dict:
        if role not in ROLES:
            raise ValueError(f'Role perangkat BLE tidak dikenal: {role}')
        with self.lock:
            d = self.devices[role]
            if clear_address:
                d['target_address'] = None
            elif address is not None:
                clean_addr = str(address).strip().upper()
                d['target_address'] = clean_addr or None
            if auto_connect is not None:
                d['auto_connect'] = bool(auto_connect)
            d['last_error'] = None
            self._save_config()
            return self._public_device(role)

    def set_connecting(self, role: str, connecting: bool, error: str | None = None) -> None:
        with self.lock:
            d = self.devices[role]
            d['connecting'] = bool(connecting)
            if error is not None:
                d['last_error'] = error

    def on_connected(self, role: str, address: str, name: str | None, rssi: int | None = None) -> None:
        with self.lock:
            d = self.devices[role]
            d['connected'] = True
            d['connecting'] = False
            d['connected_address'] = address
            d['connected_name'] = name or d['target_name']
            if rssi is not None:
                d['rssi'] = rssi
            d['conn_epoch'] += 1
            d['seen_seqs'] = set()
            d['last_seen'] = utc_iso()
            d['last_error'] = None

    def on_disconnected(self, role: str, error: str | None = None) -> None:
        with self.lock:
            d = self.devices[role]
            d['connected'] = False
            d['connecting'] = False
            if error:
                d['last_error'] = error

    def update_brix_config(self, raw_bytes: bytes) -> dict | None:
        try:
            cfg = json.loads(raw_bytes.decode('utf-8'))
            if isinstance(cfg, dict):
                with self.lock:
                    self.brix_config = cfg
                    self.devices['brix']['last_seen'] = utc_iso()
                return cfg
        except (UnicodeDecodeError, json.JSONDecodeError):
            LOG.debug('Ignored malformed Brix config payload')
        return None

    def record_reading(self, role: str, payload: dict) -> dict | None:
        if role not in ROLES:
            raise ValueError(f'Role perangkat BLE tidak dikenal: {role}')
        seq = int(payload['seq'])
        with self.lock:
            d = self.devices[role]
            key = (d['conn_epoch'], seq)
            if key in d['seen_seqs']:
                return None
            d['seen_seqs'].add(key)
            if len(d['seen_seqs']) > 512:
                # Trim oldest half while keeping recent seqs
                d['seen_seqs'] = set(sorted(d['seen_seqs'])[-256:])
            now = utc_iso()
            d['last_seen'] = now
            d['last_reading'] = {**payload, 'received_at': now}
            self.latest_event_id += 1
            event = {
                'event_id': self.latest_event_id,
                'device': role,
                'conn_epoch': d['conn_epoch'],
                'seq': seq,
                'received_at': now,
                'payload': payload,
            }
            self.events.append(event)
            return event

    def status(self) -> dict:
        with self.lock:
            return {
                'adapter_ready': self.adapter_ready,
                'adapter_error': self.adapter_error,
                'latest_event_id': self.latest_event_id,
                'devices': {role: self._public_device(role) for role in ROLES},
                'brix_config': dict(self.brix_config) if isinstance(self.brix_config, dict) else None,
            }

    def events_after(self, after_id: int) -> dict:
        with self.lock:
            filtered = [ev for ev in self.events if ev['event_id'] > after_id]
            return {
                'latest_event_id': self.latest_event_id,
                'events': filtered,
            }


def match_device_role(name: str | None, service_uuids: list[str] | None) -> str | None:
    upper_name = (name or '').strip().upper()
    uuids = {u.lower() for u in (service_uuids or [])}
    for role, meta in ROLES.items():
        if meta['service_uuid'].lower() in uuids or upper_name == meta['default_name']:
            return role
    if 'NPK' in upper_name and 'TEBUPI' in upper_name:
        return 'npk'
    if 'BRIX' in upper_name and 'TEBUPI' in upper_name:
        return 'brix'
    return None


class BleManager:
    """Owns the single asyncio event loop talking to BlueZ hci0 via bleak."""

    def __init__(self, state: BleHubState):
        self.state = state
        self.stopped = threading.Event()
        self.loop = asyncio.new_event_loop()
        self.ble_op_lock = None
        self.clients: dict[str, object] = {'npk': None, 'brix': None}
        self.wake_events: dict[str, asyncio.Event] = {}
        self.thread = threading.Thread(target=self._run_loop, daemon=True, name='ble-asyncio')

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.stopped.set()
        if self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self._shutdown_clients(), self.loop)
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(timeout=5)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.ble_op_lock = asyncio.Lock()
        for role in ROLES:
            self.wake_events[role] = asyncio.Event()
            if BleakClient is not None:
                self.loop.create_task(self._role_supervisor(role))
        self.loop.run_forever()

    async def _shutdown_clients(self) -> None:
        for role, client in list(self.clients.items()):
            self.clients[role] = None
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass

    async def _discover(self, timeout: float = 4.0) -> list[dict]:
        if BleakScanner is None:
            raise RuntimeError('Pustaka bleak belum terpasang')
        async with self.ble_op_lock:
            discovered = await BleakScanner.discover(timeout=timeout, return_adv=True)
        items = []
        for address, pair in discovered.items():
            dev, adv = pair
            name = (adv.local_name if adv and adv.local_name else dev.name) or ''
            rssi = getattr(adv, 'rssi', getattr(dev, 'rssi', None))
            uuids = list(getattr(adv, 'service_uuids', []) or [])
            matched = match_device_role(name, uuids)
            if name or matched:
                items.append({
                    'address': address.upper(),
                    'name': name or address.upper(),
                    'rssi': rssi,
                    'matched_role': matched,
                })
        # Also include currently connected devices so UI always sees them in scan list
        st = self.state.status()['devices']
        seen_addrs = {item['address'] for item in items}
        for role, d in st.items():
            caddr = d.get('connected_address')
            if d.get('connected') and caddr and caddr.upper() not in seen_addrs:
                items.append({
                    'address': caddr.upper(),
                    'name': d.get('connected_name') or ROLES[role]['default_name'],
                    'rssi': d.get('rssi'),
                    'matched_role': role,
                })
        items.sort(key=lambda x: (0 if x['matched_role'] else 1, -(x['rssi'] if x['rssi'] is not None else -999)))
        return items

    async def _find_candidate(self, role: str):
        d = self.state.status()['devices'][role]
        target_addr = d.get('target_address')
        target_name = d.get('target_name') or ROLES[role]['default_name']
        service_uuid = ROLES[role]['service_uuid'].lower()
        discovered = await BleakScanner.discover(timeout=3.5, return_adv=True)
        for address, (dev, adv) in discovered.items():
            addr_up = address.upper()
            name = (adv.local_name if adv and adv.local_name else dev.name) or ''
            uuids = {u.lower() for u in (getattr(adv, 'service_uuids', []) or [])}
            rssi = getattr(adv, 'rssi', None)
            if target_addr:
                if addr_up == target_addr.upper():
                    return dev, name or target_name, rssi
            else:
                if service_uuid in uuids or name.strip().upper() == target_name.upper():
                    return dev, name or target_name, rssi
        return None, None, None

    async def _role_supervisor(self, role: str) -> None:
        meta = ROLES[role]
        while not self.stopped.is_set():
            dev_state = self.state.status()['devices'][role]
            if not dev_state['auto_connect'] or self.clients.get(role) is not None:
                try:
                    await asyncio.wait_for(self.wake_events[role].wait(), timeout=2.5)
                except asyncio.TimeoutError:
                    pass
                self.wake_events[role].clear()
                continue

            disconnected_evt = asyncio.Event()

            def _on_disc(_client, r=role, ev=disconnected_evt):
                self.clients[r] = None
                self.state.on_disconnected(r)
                ev.set()

            client = None
            try:
                self.state.set_connecting(role, True)
                async with self.ble_op_lock:
                    cand, cand_name, rssi = await self._find_candidate(role)
                    if cand is None:
                        self.state.set_connecting(role, False)
                    else:
                        client = BleakClient(cand, disconnected_callback=_on_disc, timeout=12.0)
                        await client.connect()
                if client is None or not client.is_connected:
                    await asyncio.sleep(3.5)
                    continue

                self.state.adapter_ready = True
                self.state.adapter_error = None
                self.clients[role] = client
                addr = getattr(cand, 'address', str(cand)).upper()
                self.state.on_connected(role, addr, cand_name, rssi=rssi)
                LOG.info('Connected BLE %s at %s (%s)', role, addr, cand_name)

                def _json_cb(_sender, data: bytearray, r=role):
                    try:
                        parsed = (parse_npk_notification(bytes(data), False)
                                  if r == 'npk' else parse_brix_notification(bytes(data), False))
                        ev = self.state.record_reading(r, parsed)
                        if ev:
                            LOG.info('BLE %s reading #%d seq=%d', r, ev['event_id'], ev['seq'])
                    except ValueError:
                        pass

                def _raw_cb(_sender, data: bytearray, r=role):
                    try:
                        parsed = (parse_npk_notification(bytes(data), True)
                                  if r == 'npk' else parse_brix_notification(bytes(data), True))
                        self.state.record_reading(r, parsed)
                    except ValueError:
                        pass

                await client.start_notify(meta['json_uuid'], _json_cb)
                try:
                    await client.start_notify(meta['raw_uuid'], _raw_cb)
                except Exception:
                    pass

                if meta['cfg_uuid']:
                    def _cfg_cb(_sender, data: bytearray):
                        self.state.update_brix_config(bytes(data))
                    try:
                        await client.start_notify(meta['cfg_uuid'], _cfg_cb)
                        initial_cfg = await client.read_gatt_char(meta['cfg_uuid'])
                        self.state.update_brix_config(bytes(initial_cfg))
                    except Exception as exc:
                        LOG.warning('Brix cfg subscribe/read warning: %s', exc)

                while not self.stopped.is_set() and client.is_connected and not disconnected_evt.is_set():
                    if not self.state.status()['devices'][role]['auto_connect']:
                        await client.disconnect()
                        break
                    try:
                        await asyncio.wait_for(disconnected_evt.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
            except Exception as exc:
                self.clients[role] = None
                msg = str(exc) or 'Koneksi BLE gagal'
                self.state.on_disconnected(role, error=msg)
                LOG.debug('BLE supervisor %s retry: %s', role, msg)
                if client is not None:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                await asyncio.sleep(3.5)

    def scan(self, timeout: float = 4.0) -> list[dict]:
        fut = asyncio.run_coroutine_threadsafe(self._discover(timeout=timeout), self.loop)
        return fut.result(timeout=timeout + 8.0)

    def request_connect(self, role: str, address: str | None = None, auto_connect: bool = True) -> dict:
        clear_addr = (address == '')
        addr_arg = None if (address is None or address == '') else address
        dev = self.state.configure_target(role, address=addr_arg, auto_connect=auto_connect, clear_address=clear_addr)

        async def _kick():
            existing = self.clients.get(role)
            if existing is not None and addr_arg and dev.get('connected_address') != addr_arg.upper():
                try:
                    await existing.disconnect()
                except Exception:
                    pass
            if role in self.wake_events:
                self.wake_events[role].set()

        asyncio.run_coroutine_threadsafe(_kick(), self.loop).result(timeout=5.0)
        return self.state.status()['devices'][role]

    def request_disconnect(self, role: str) -> dict:
        self.state.configure_target(role, auto_connect=False)

        async def _disc():
            existing = self.clients.get(role)
            self.clients[role] = None
            if existing is not None:
                try:
                    await existing.disconnect()
                except Exception:
                    pass
            self.state.on_disconnected(role)
            if role in self.wake_events:
                self.wake_events[role].set()

        asyncio.run_coroutine_threadsafe(_disc(), self.loop).result(timeout=6.0)
        return self.state.status()['devices'][role]

    def send_command(self, role: str, command: str) -> str:
        clean = validate_ble_command(role, command)

        async def _write():
            client = self.clients.get(role)
            if client is None or not client.is_connected:
                raise RuntimeError(f'Perangkat BLE {ROLES[role]["default_name"]} belum terhubung')
            await client.write_gatt_char(ROLES[role]['cmd_uuid'], clean.encode('utf-8'), response=True)
            return clean

        return asyncio.run_coroutine_threadsafe(_write(), self.loop).result(timeout=6.0)


class BleHttpHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        LOG.debug(fmt, *args)

    def send_json(self, data: dict, code: int = 200) -> None:
        body = json.dumps(data).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        route = urlsplit(self.path)
        manager = self.server.manager
        if route.path == '/status':
            return self.send_json(manager.state.status())
        if route.path == '/events':
            try:
                after = int(parse_qs(route.query).get('after', ['0'])[0])
            except ValueError:
                return self.send_json({'error': 'Parameter after tidak valid'}, 400)
            return self.send_json(manager.state.events_after(max(0, after)))
        return self.send_json({'error': 'Tidak ditemukan'}, 404)

    def do_POST(self):
        manager = self.server.manager
        try:
            length = int(self.headers.get('Content-Length', 0))
            if not 0 <= length <= 4096:
                return self.send_json({'error': 'Permintaan terlalu besar'}, 400)
            body = json.loads(self.rfile.read(length) or b'{}')
            if not isinstance(body, dict):
                raise ValueError('Payload harus berupa objek JSON')

            if self.path == '/scan':
                timeout = min(8.0, max(1.5, float(body.get('timeout', 4.0))))
                return self.send_json({'devices': manager.scan(timeout=timeout)})
            if self.path == '/connect':
                role = str(body.get('role', '')).strip().lower()
                address = body.get('address')
                auto_connect = bool(body.get('auto_connect', True))
                dev = manager.request_connect(role, address=address, auto_connect=auto_connect)
                return self.send_json({'status': 'ok', 'device': dev})
            if self.path == '/disconnect':
                role = str(body.get('role', '')).strip().lower()
                dev = manager.request_disconnect(role)
                return self.send_json({'status': 'ok', 'device': dev})
            if self.path == '/command':
                role = str(body.get('role', '')).strip().lower()
                cmd = body.get('command', '')
                sent = manager.send_command(role, cmd)
                return self.send_json({'status': 'ok', 'sent': sent})
            return self.send_json({'error': 'Tidak ditemukan'}, 404)
        except (ValueError, TypeError) as exc:
            return self.send_json({'error': str(exc)}, 400)
        except Exception as exc:
            LOG.warning('BLE HTTP request error (%s): %s', self.path, exc)
            msg = str(exc) if isinstance(exc, RuntimeError) else 'Layanan BLE gagal memproses permintaan'
            return self.send_json({'error': msg}, 503)


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s [BLE] %(message)s')
    config_path = Path(os.environ.get('TEBU_BLE_CONFIG', str(DEFAULT_CONFIG_PATH)))
    state = BleHubState(config_path=config_path)
    manager = BleManager(state)
    port = int(os.environ.get('TEBU_BLE_PORT', '8766'))
    server = ThreadingHTTPServer(('127.0.0.1', port), BleHttpHandler)
    server.daemon_threads = True
    server.manager = manager

    def shutdown(signum, frame):
        manager.close()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    atexit.register(manager.close)
    manager.start()
    LOG.info('TebuPi BLE service listening on 127.0.0.1:%d', port)
    try:
        server.serve_forever()
    finally:
        manager.close()
        server.server_close()


if __name__ == '__main__':
    main()
