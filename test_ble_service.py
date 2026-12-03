import json
import struct
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import ble_service


class BleServiceTests(unittest.TestCase):
    def test_partial_null_and_nonfinite_npk_packets_are_value_errors(self):
        full = {'seq': 1, 'n': 1, 'p': 2, 'k': 3, 't': 25, 'h': 60, 'ec': 800, 'ph': 6.5}
        for payload in ({'seq': 1, 'n': 1}, {**full, 't': None}, {**full, 'p': float('nan')}, {**full, 'seq': None}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                ble_service.parse_npk_notification(json.dumps(payload).encode())

    def test_optional_brix_fields_are_null_not_invented_zero(self):
        result = ble_service.parse_brix_notification(b'{"seq":1,"brix":18.5}')
        self.assertIsNone(result['conf'])
        self.assertIsNone(result['edge_y'])
        self.assertIsNone(result['lum'])

    def test_command_rejects_control_characters_before_trimming(self):
        for command in ('SEND\n', '\nSEND', '\tSEND', 'SEND\r'):
            with self.subTest(command=command), self.assertRaises(ValueError):
                ble_service.validate_ble_command('brix', command)

    def test_parse_npk_json_and_binary_fallback(self):
        js = ble_service.parse_npk_notification(
            b'{"seq":7,"n":145,"p":72,"k":210,"t":28.4,"h":64.5,"ec":840,"ph":6.8}'
        )
        self.assertEqual((js['seq'], js['n'], js['p'], js['k'], js['h'], js['t'], js['ec'], js['ph']),
                         (7, 145, 72, 210, 64.5, 28.4, 840, 6.8))

        pkt = bytearray(struct.pack('<HHhHHHHB', 8, 645, 284, 840, 68, 145, 72, 210)[:0])
        # Exact 18-byte struct from tebupi_npk_addon.ino:
        # uint16 seq, uint16 hum_x10, int16 temp_x10, uint16 ec, uint16 ph_x10, uint16 n, uint16 p, uint16 k, uint8 sensorOk, uint8 checksum
        pkt = bytearray(struct.pack('<HHhHHHHHB', 8, 645, 284, 840, 68, 145, 72, 210, 1))
        chk = 0
        for b in pkt:
            chk ^= b
        pkt.append(chk)
        self.assertEqual(len(pkt), 18)
        raw = ble_service.parse_npk_notification(bytes(pkt), is_raw=True)
        self.assertEqual((raw['seq'], raw['n'], raw['p'], raw['k'], raw['h'], raw['t'], raw['ec'], raw['ph']),
                         (8, 145, 72, 210, 64.5, 28.4, 840, 6.8))

        # Bad checksum rejected
        pkt[-1] ^= 0xFF
        with self.assertRaises(ValueError):
            ble_service.parse_npk_notification(bytes(pkt), is_raw=True)

    def test_parse_brix_json_binary_and_corrupt_payload_rejected(self):
        bx = ble_service.parse_brix_notification(
            b'{"seq":3,"brix":19.2,"conf":91,"edge_y":114.5,"lum":208}'
        )
        self.assertEqual((bx['seq'], bx['brix'], bx['conf'], bx['edge_y'], bx['lum']),
                         (3, 19.2, 91, 114.5, 208))

        # Exact 9-byte struct from tebupi_brix_addon.ino:
        # uint16 seq, uint16 brix_x100, uint16 edgeY_x10, uint8 confidence, uint8 valid, uint8 checksum
        bpkt = bytearray(struct.pack('<HHHBB', 4, 1840, 1162, 88, 1))
        chk = 0
        for b in bpkt:
            chk ^= b
        bpkt.append(chk)
        self.assertEqual(len(bpkt), 9)
        braw = ble_service.parse_brix_notification(bytes(bpkt), is_raw=True)
        self.assertEqual((braw['seq'], braw['brix'], braw['conf'], braw['edge_y']),
                         (4, 18.4, 88, 116.2))

        with self.assertRaises(ValueError):
            ble_service.parse_brix_notification(b'{"seq":3,"brix":')

    def test_dedup_within_same_epoch_and_accept_reset_seq_after_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = ble_service.BleHubState(Path(tmp) / 'ble_config.json')
            hub.on_connected('brix', 'AA:BB:CC:DD:EE:01', 'TEBUPI-BRIX')
            e1 = hub.record_reading('brix', {'seq': 1, 'brix': 18.0, 'conf': 88})
            dup = hub.record_reading('brix', {'seq': 1, 'brix': 18.0, 'conf': 88})
            self.assertIsNotNone(e1)
            self.assertIsNone(dup)

            # Simulate ESP32 reboot -> new connection epoch where seq starts at 1 again
            hub.on_connected('brix', 'AA:BB:CC:DD:EE:01', 'TEBUPI-BRIX')
            e2 = hub.record_reading('brix', {'seq': 1, 'brix': 18.6, 'conf': 90})
            self.assertIsNotNone(e2)
            self.assertEqual(len(hub.events_after(0)['events']), 2)
            after_first = hub.events_after(e1['event_id'])
            self.assertEqual(len(after_first['events']), 1)
            self.assertEqual(after_first['events'][0]['payload']['brix'], 18.6)

    def test_validate_command_blocks_newlines_and_unknown_roles(self):
        self.assertEqual(ble_service.validate_ble_command('brix', 'AE=-2;ZOOM=1.5'), 'AE=-2;ZOOM=1.5')
        for role, cmd in (('unknown', 'SEND'), ('brix', ''), ('brix', 'SEND\nRESETCFG'), ('npk', 'X' * 200)):
            with self.assertRaises(ValueError):
                ble_service.validate_ble_command(role, cmd)

    def test_http_handler_status_events_and_command_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            hub = ble_service.BleHubState(Path(tmp) / 'ble_config.json')
            hub.on_connected('npk', '11:22:33:44:55:66', 'TEBUPI-NPK')
            hub.record_reading('npk', {'seq': 1, 'n': 120, 'p': 60, 'k': 180, 'h': 61.0, 't': 28.0, 'ec': 790, 'ph': 6.6})
            sent_commands = []

            class FakeManager:
                def __init__(self, state):
                    self.state = state
                def scan(self, timeout=4.0):
                    return [{'address': '11:22:33:44:55:66', 'name': 'TEBUPI-NPK', 'rssi': -55, 'matched_role': 'npk'}]
                def request_connect(self, role, address=None, auto_connect=True):
                    return self.state.configure_target(role, address=address, auto_connect=auto_connect)
                def request_disconnect(self, role):
                    return self.state.configure_target(role, auto_connect=False)
                def send_command(self, role, command):
                    clean = ble_service.validate_ble_command(role, command)
                    sent_commands.append((role, clean))
                    return clean

            server = ThreadingHTTPServer(('127.0.0.1', 0), ble_service.BleHttpHandler)
            server.manager = FakeManager(hub)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                with urlopen(base + '/status', timeout=5) as resp:
                    st = json.load(resp)
                self.assertEqual(st['latest_event_id'], 1)
                self.assertTrue(st['devices']['npk']['connected'])

                with urlopen(base + '/events?after=0', timeout=5) as resp:
                    ev = json.load(resp)
                self.assertEqual(len(ev['events']), 1)

                req = Request(base + '/command', data=json.dumps({'role': 'brix', 'command': 'AUTOCENTER'}).encode(),
                              headers={'Content-Type': 'application/json'})
                with urlopen(req, timeout=5) as resp:
                    self.assertEqual(json.load(resp)['sent'], 'AUTOCENTER')
                self.assertEqual(sent_commands, [('brix', 'AUTOCENTER')])

                bad = Request(base + '/command', data=json.dumps({'role': 'brix', 'command': 'BAD\nCMD'}).encode(),
                              headers={'Content-Type': 'application/json'})
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(bad, timeout=5)
                self.assertEqual(ctx.exception.code, 400)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == '__main__':
    unittest.main()
