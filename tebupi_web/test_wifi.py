import subprocess
from unittest.mock import patch

from django.test import SimpleTestCase


class WifiConnectTests(SimpleTestCase):
    @patch('tebupi_web.views.subprocess.run')
    @patch('tebupi_web.views.get_network_status', return_value={'ssid': ' Hotspot '})
    def test_selected_ssid_and_password_reach_networkmanager_unchanged(self, status, run):
        result = self.client.post('/api/wifi/connect', {'ssid': ' Hotspot ', 'password': 'pass & 123'})

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['network'], {'ssid': ' Hotspot '})
        command = run.call_args.args[0]
        self.assertEqual(command[-3:], [' Hotspot ', 'password', 'pass & 123'])
        self.assertGreater(run.call_args.kwargs['timeout'], int(command[2]))

    @patch('tebupi_web.views.subprocess.run')
    @patch('tebupi_web.views.get_network_status', return_value={'ssid': 'Hotspot'})
    def test_wifi_missing_from_cache_is_rescanned_then_retried(self, status, run):
        not_found = subprocess.CalledProcessError(10, 'nmcli', stderr='Error: No network with SSID found.')
        run.side_effect = [not_found, subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0)]

        result = self.client.post('/api/wifi/connect', {'ssid': 'Hotspot'})

        self.assertEqual(result.status_code, 200)
        first, refresh, retry = [call.args[0] for call in run.call_args_list]
        self.assertIn('--rescan', refresh)
        self.assertEqual(retry, first)

    @patch('tebupi_web.views.subprocess.run')
    def test_activation_failure_is_reported_without_echoing_secrets(self, run):
        run.side_effect = subprocess.CalledProcessError(4, ['nmcli', 'password', 'private-value'],
            stderr='Error: Connection activation failed: Secrets were required, but not provided.')

        result = self.client.post('/api/wifi/connect', {'ssid': 'Hotspot', 'password': 'private-value'})

        self.assertEqual(result.status_code, 400)
        self.assertIn('kata sandi', result.json()['error'])
        self.assertNotIn('private-value', result.content.decode())
        run.assert_called_once()

    @patch('tebupi_web.views.subprocess.run')
    @patch('tebupi_web.views.get_network_status', return_value={'ssid': 'Hotspot'})
    def test_key_management_failure_updates_the_matching_personal_profile(self, status, run):
        wrong_profile = '11111111-1111-4111-8111-111111111111'
        saved_profile = '22222222-2222-4222-8222-222222222222'
        run.side_effect = [
            subprocess.CalledProcessError(1, 'nmcli', stderr='Error: 802-11-wireless-security.key-mgmt: property is missing.'),
            subprocess.CompletedProcess([], 0, stdout=f'{wrong_profile}:802-11-wireless\n{saved_profile}:802-11-wireless\n'),
            subprocess.CompletedProcess([], 0, stdout='Other Hotspot\ninfrastructure\nwpa-psk\n'),
            subprocess.CompletedProcess([], 0, stdout='Hotspot\ninfrastructure\nwpa-psk\n'),
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0),
        ]

        result = self.client.post('/api/wifi/connect', {'ssid': 'Hotspot', 'password': 'new & pass'})

        self.assertEqual(result.status_code, 200)
        modify, activate = [call.args[0] for call in run.call_args_list[-2:]]
        self.assertEqual(modify[3:], ['connection', 'modify', 'uuid', saved_profile,
                                     'wifi-sec.key-mgmt', 'wpa-psk', 'wifi-sec.psk', 'new & pass'])
        self.assertEqual(activate[3:], ['connection', 'up', 'uuid', saved_profile])

    @patch('tebupi_web.views.subprocess.run')
    def test_connect_requires_pi_kiosk(self, run):
        result = self.client.post('/api/wifi/connect', {'ssid': 'Hotspot'}, REMOTE_ADDR='192.168.7.99')

        self.assertEqual(result.status_code, 403)
        run.assert_not_called()
