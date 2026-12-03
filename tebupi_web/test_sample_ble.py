import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tebupi_web import sample_data, network_info


class SampleAndNetworkTests(unittest.TestCase):
    def test_network_badge_does_not_trigger_a_wifi_rescan(self):
        with patch('tebupi_web.network_info.subprocess.run', side_effect=[
            SimpleNamespace(returncode=0, stdout='[{"ifname":"wlan0","addr_info":[{"family":"inet","local":"192.168.7.175"}]}]'),
            SimpleNamespace(returncode=0, stdout='yes:Kebun:wlan0\n'),
        ]) as command:
            result = network_info.get_network_status()
        self.assertEqual(result['ssid'], 'Kebun')
        self.assertIn('--rescan', command.call_args_list[1].args[0])
        self.assertEqual(command.call_args_list[1].args[0][-2:], ['--rescan', 'no'])

    def test_missing_measurements_stay_null_and_mean_uses_measured_values(self):
        data = sample_data.normalize_sample_payload({'npk_samples': [
            {'n': 10, 'p': 20, 'k': 30},
            {'n': 20, 'p': 30, 'k': 40, 'h': 0, 't': 0, 'ec': 0, 'ph': 7},
        ]})
        self.assertIsNone(data['npk']['samples'][0]['t'])
        self.assertIsNone(data['npk']['samples'][0]['ph'])
        self.assertEqual(data['npk']['summary']['temperature'], 0)
        self.assertEqual(data['npk']['summary']['ph'], 7)

    def test_manual_brix_has_no_invented_optical_confidence(self):
        data = sample_data.normalize_sample_payload({'brix_samples': [
            {'brix': 18.5, 'conf': None, 'source': 'manual'},
            {'brix': 19.5, 'conf': 80, 'source': 'ble'},
        ]})
        self.assertIsNone(data['brix']['samples'][0]['conf'])
        self.assertEqual(data['brix']['samples'][0]['source'], 'manual')
        self.assertEqual(data['brix']['summary']['conf'], 80)

    def test_single_sample_is_not_averaged_and_multi_sample_computes_mean(self):
        one = sample_data.normalize_sample_payload({
            'varietas': 'PS 881',
            'lebar_tanah_m': '14.5',
            'catatan': 'Petak Timur',
            'npk_samples': [{'seq': 2, 'n': 140, 'p': 70, 'k': 200, 'h': 62.4, 't': 28.2, 'ec': 810, 'ph': 6.7}],
            'brix_samples': [{'seq': 5, 'brix': 19.4, 'conf': 92}],
        })
        self.assertEqual(one['varietas'], 'PS 881')
        self.assertEqual(one['lebar_tanah_m'], 14.5)
        self.assertFalse(one['npk']['is_averaged'])
        self.assertEqual(one['npk']['sample_count'], 1)
        self.assertEqual(one['npk']['summary']['n'], 140)
        self.assertEqual(one['npk']['summary']['humidity'], 62.4)
        self.assertEqual(one['npk']['summary']['temperature'], 28.2)
        self.assertFalse(one['brix']['is_averaged'])
        self.assertEqual(one['brix']['sample_count'], 1)
        self.assertEqual(one['brix']['summary']['brix'], 19.4)

        multi = sample_data.normalize_sample_payload({
            'varietas': 'BL',
            'lebar_tanah_m': 10,
            'npk_samples': [
                {'seq': 1, 'n': 100, 'p': 50, 'k': 150, 'h': 60.0, 't': 28.0, 'ec': 800, 'ph': 6.5},
                {'seq': 2, 'n': 130, 'p': 70, 'k': 210, 'h': 65.0, 't': 29.0, 'ec': 860, 'ph': 6.9},
            ],
            'brix_samples': [
                {'seq': 1, 'brix': 18.0, 'conf': 88},
                {'seq': 2, 'brix': 19.5, 'conf': 90},
                {'seq': 3, 'brix': 20.1, 'conf': 92},
            ],
        })
        self.assertTrue(multi['npk']['is_averaged'])
        self.assertEqual(multi['npk']['sample_count'], 2)
        self.assertEqual(
            (multi['npk']['summary']['n'], multi['npk']['summary']['humidity'], multi['npk']['summary']['ph']),
            (115.0, 62.5, 6.7),
        )
        self.assertTrue(multi['brix']['is_averaged'])
        self.assertEqual(multi['brix']['sample_count'], 3)
        self.assertEqual(multi['brix']['summary']['brix'], 19.2)

    def test_removing_down_to_one_or_zero_samples_never_leaves_fake_zero(self):
        empty = sample_data.normalize_sample_payload({
            'varietas': '',
            'lebar_tanah_m': '',
            'npk_samples': [],
            'brix_samples': [],
        })
        self.assertEqual(empty['varietas'], '')
        self.assertIsNone(empty['lebar_tanah_m'])
        self.assertIsNone(empty['npk'])
        self.assertIsNone(empty['brix'])
        for bad in ({'lebar_tanah_m': -3}, {'lebar_tanah_m': 'abc'}, {'npk_samples': 'not-a-list'}):
            with self.assertRaises(ValueError):
                sample_data.normalize_sample_payload(bad)

    def test_csv_export_serializes_summary_and_sample_counts(self):
        labels = sample_data.normalize_sample_payload({
            'varietas': 'PS 862',
            'lebar_tanah_m': 8.5,
            'npk_samples': [{'seq': 1, 'n': 120, 'p': 60, 'k': 180, 'h': 61.5, 't': 27.8, 'ec': 790, 'ph': 6.6}],
            'brix_samples': [{'seq': 1, 'brix': 18.0, 'conf': 90}, {'seq': 2, 'brix': 20.0, 'conf': 92}],
        })
        fake_row = SimpleNamespace(
            id=42,
            source='capture',
            captured_at=None,
            created_at=None,
            detection_result='Matang (>1 tahun) | 5 batang',
            inference_result={'count': 5, 'age': {'accepted': True, 'mature': True}},
            review_status='verified',
            review_labels=labels,
            raw_image=SimpleNamespace(name='captures/raw.jpg'),
            image=SimpleNamespace(name='captures/boxes.jpg'),
        )
        buf = io.StringIO()
        sample_data.write_samples_csv([fake_row], buf)
        text = buf.getvalue()
        self.assertIn('PS 862', text)
        self.assertIn('19.0', text)
        self.assertIn('8.5', text)

    def test_network_parser_ignores_docker_bridges_and_picks_wlan_ip_and_ssid(self):
        ip_json = json.dumps([
            {'ifname': 'lo', 'addr_info': [{'family': 'inet', 'local': '127.0.0.1'}]},
            {'ifname': 'br-09117b1f9583', 'addr_info': [{'family': 'inet', 'local': '172.18.0.1'}]},
            {'ifname': 'docker0', 'addr_info': [{'family': 'inet', 'local': '172.17.0.1'}]},
            {'ifname': 'wlan0', 'addr_info': [{'family': 'inet', 'local': '192.168.7.175'}]},
        ])
        wifi = 'no:OtherWiFi:wlan0\nyes:KebunTebu_AP:wlan0\n'
        net = network_info.parse_ip_addr_json(ip_json, wifi)
        self.assertTrue(net['connected'])
        self.assertEqual((net['ip'], net['interface'], net['ssid']), ('192.168.7.175', 'wlan0', 'KebunTebu_AP'))

        offline = network_info.parse_ip_addr_json(json.dumps([
            {'ifname': 'lo', 'addr_info': [{'family': 'inet', 'local': '127.0.0.1'}]},
            {'ifname': 'br-09117b1f9583', 'addr_info': [{'family': 'inet', 'local': '172.18.0.1'}]},
        ]), '')
        self.assertFalse(offline['connected'])
        self.assertIsNone(offline['ip'])


if __name__ == '__main__':
    unittest.main()
