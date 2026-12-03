import base64
import json
import tempfile
from pathlib import Path
from unittest.mock import patch, Mock
from django.test import TestCase, override_settings
from . import backend, ble_client, views
from .models import CaptureHistory


class IntegrationTests(TestCase):
    def test_presence_rejected_capture_never_claims_age(self):
        result = {'detections': [], 'count': 0, 'age': None, 'frame_status': 'presence_rejected'}
        self.assertEqual(views.result_text(result), 'Tebu tidak terkonfirmasi')

    def test_rewritten_chromium_process_arguments(self):
        title = b'/usr/lib/chromium/chromium --kiosk --user-data-dir=/home/tebupi/.cache/tebupi-kiosk\0'
        normal = b'/usr/lib/chromium/chromium\0--kiosk\0--user-data-dir=/home/tebupi/.cache/tebupi-kiosk\0'
        self.assertEqual(views.process_arguments(title), views.process_arguments(normal))

    def test_capture_requires_post(self):
        self.assertEqual(self.client.get('/capture').status_code, 405)

    def test_control_remote_rejected_before_action(self):
        with patch('tebupi_web.views.close_kiosk') as close:
            response = self.client.post('/api/kiosk/exit', REMOTE_ADDR='192.168.7.109')
        self.assertEqual(response.status_code, 403)
        close.assert_not_called()

    def test_exit_requires_post(self):
        self.assertEqual(self.client.get('/api/kiosk/exit').status_code, 405)

    def test_exit_schedules_only_after_valid_kiosk(self):
        with patch('tebupi_web.views.kiosk_pid', return_value=1234), patch('tebupi_web.views.threading.Timer') as timer:
            response = self.client.post('/api/kiosk/exit')
        self.assertEqual(response.status_code, 200)
        timer.assert_called_once_with(0.7, views.close_kiosk)
        timer.return_value.start.assert_called_once()

    def test_missing_kiosk_returns_conflict(self):
        with patch('tebupi_web.views.kiosk_pid', return_value=None):
            self.assertEqual(self.client.post('/api/kiosk/exit').status_code, 409)

    def test_capture_error_never_saves_fake_image(self):
        with patch('tebupi_web.backend.call', side_effect=backend.BackendError('camera failed')):
            response = self.client.post('/capture', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(CaptureHistory.objects.count(), 0)

    def test_root_opens_live_preview_without_live_detection_or_simulation(self):
        with patch('tebupi_web.backend.call', return_value={'config': views.DEFAULT_CONFIG}):
            response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'src="/video_feed"')
        self.assertNotContains(response, 'Detection: ON')
        self.assertNotContains(response, 'Detection: OFF')
        self.assertNotContains(response, 'id="live-simulated-traits"')

    def test_capture_stores_raw_and_annotated_and_redirects_to_root(self):
        result = {'detections': [{'xyxy': [1, 2, 3, 4]}], 'count': 1,
                  'age': {'accepted': True, 'mature': True}}
        data = {'raw_jpeg': base64.b64encode(b'raw').decode(), 'annotated_jpeg': base64.b64encode(b'annotated').decode(),
                'result': result, 'config': views.DEFAULT_CONFIG, 'model_version': 'test'}
        with tempfile.TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder), \
             patch('tebupi_web.backend.call', return_value=data):
            response = self.client.post('/capture', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['redirect'], '/')
            capture = CaptureHistory.objects.get()
            self.assertEqual(capture.image.read(), b'annotated')
            self.assertEqual(capture.raw_image.read(), b'raw')
            self.assertEqual(len(list(Path(folder).rglob('*.jpg'))), 2)
            self.assertEqual(capture.inference_result['model_version'], 'test')

    def test_sample_save_accepts_zero_box_capture_and_marks_verified(self):
        capture = CaptureHistory.objects.create(
            raw_image='captures/raw.jpg',
            image='captures/boxes.jpg',
            detection_result='Tebu tidak terkonfirmasi',
            inference_result={'detections': [], 'count': 0, 'age': None, 'frame_status': 'presence_rejected'},
            config_snapshot={},
        )
        payload = {
            'varietas': 'PS 881',
            'lebar_tanah_m': 12.5,
            'catatan': 'Petak A1',
            'npk_samples': [
                {'seq': 1, 'n': 120, 'p': 60, 'k': 190, 'h': 62.0, 't': 28.0, 'ec': 800, 'ph': 6.6},
                {'seq': 2, 'n': 140, 'p': 80, 'k': 210, 'h': 64.0, 't': 29.0, 'ec': 840, 'ph': 6.8},
            ],
            'brix_samples': [
                {'seq': 4, 'brix': 19.6, 'conf': 91},
            ],
        }
        resp = self.client.post(
            f'/api/capture/{capture.id}/sample',
            data=json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        capture.refresh_from_db()
        self.assertEqual(capture.review_status, 'verified')
        self.assertEqual(capture.review_labels['varietas'], 'PS 881')
        self.assertEqual(capture.review_labels['lebar_tanah_m'], 12.5)
        self.assertTrue(capture.review_labels['npk']['is_averaged'])
        self.assertEqual(capture.review_labels['npk']['summary']['n'], 130.0)
        self.assertFalse(capture.review_labels['brix']['is_averaged'])
        self.assertEqual(capture.review_labels['brix']['summary']['brix'], 19.6)

        # GET returns the saved sample payload
        get_resp = self.client.get(f'/api/capture/{capture.id}/sample')
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.json()['sample']['varietas'], 'PS 881')

    def test_dataset_verified_filter_and_csv_json_export(self):
        verified = CaptureHistory.objects.create(
            raw_image='captures/v_raw.jpg',
            image='captures/v_boxes.jpg',
            detection_result='Matang (>1 tahun)',
            inference_result={'count': 3, 'age': {'accepted': True, 'mature': True}},
            config_snapshot={},
            review_status='verified',
            review_labels={
                'schema_version': 1,
                'varietas': 'Bululawang',
                'lebar_tanah_m': 9.5,
                'npk': {'sample_count': 1, 'is_averaged': False,
                        'summary': {'n': 150, 'p': 75, 'k': 210, 'humidity': 65.0, 'temperature': 28.1, 'ec': 850, 'ph': 6.8},
                        'samples': [{'seq': 1, 'n': 150, 'p': 75, 'k': 210, 'h': 65.0, 't': 28.1, 'ec': 850, 'ph': 6.8}]},
                'brix': {'sample_count': 1, 'is_averaged': False,
                         'summary': {'brix': 20.4, 'conf': 93},
                         'samples': [{'seq': 1, 'brix': 20.4, 'conf': 93}]},
            },
        )
        CaptureHistory.objects.create(
            raw_image='captures/p_raw.jpg',
            image='captures/p_boxes.jpg',
            config_snapshot={},
            review_status='pending',
        )
        page_resp = self.client.get('/dataset/?source=verified')
        self.assertEqual(page_resp.status_code, 200)
        self.assertEqual(page_resp.context['page'].paginator.count, 1)

        with tempfile.TemporaryDirectory() as exp_dir, patch('tebupi_web.views.EXPORTS_DIR', Path(exp_dir)):
            csv_resp = self.client.get('/dataset/export.csv?source=verified')
            self.assertEqual(csv_resp.status_code, 200)
            body = csv_resp.content.decode('utf-8')
            self.assertIn('Bululawang', body)
            self.assertIn('20.4', body)

            json_resp = self.client.get('/dataset/export.json?source=verified')
            self.assertEqual(json_resp.status_code, 200)
            items = json_resp.json()['records']
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]['id'], verified.id)

    def test_network_and_ble_proxy_endpoints(self):
        with patch('tebupi_web.views.get_network_status',
                   return_value={'connected': True, 'ip': '192.168.7.175', 'interface': 'wlan0', 'ssid': 'KebunWiFi', 'addresses': []}):
            net_resp = self.client.get('/api/network/status')
        self.assertEqual(net_resp.status_code, 200)
        self.assertEqual(net_resp.json()['ip'], '192.168.7.175')

        with patch('tebupi_web.ble_client.call', return_value={'adapter_ready': True, 'latest_event_id': 5, 'devices': {}}):
            ble_st = self.client.get('/api/ble/status')
        self.assertEqual(ble_st.status_code, 200)
        self.assertEqual(ble_st.json()['latest_event_id'], 5)

        with patch('tebupi_web.ble_client.call', side_effect=ble_client.BleBackendError('BLE sibuk', 503)):
            ble_err = self.client.post('/api/ble/command', data=json.dumps({'role': 'brix', 'command': 'AF'}), content_type='application/json')
        self.assertEqual(ble_err.status_code, 503)

    def test_ui_modal_and_removed_edition(self):
        with patch('tebupi_web.backend.call', return_value={'config': views.DEFAULT_CONFIG}):
            response = self.client.get('/')
            self.assertContains(response, 'id="exit-kiosk-modal"')
            self.assertContains(response, '>Tidak</button>')
            self.assertContains(response, '>Ya</button>')
            self.assertNotContains(response, 'Django Edition')

    def test_media_traversal_rejected(self):
        self.assertEqual(self.client.get('/media/../tebupi_core/settings.py').status_code, 404)

    def test_uncertain_age_is_not_mature(self):
        result = {'detections': [{}], 'count': 1, 'age': {'accepted': False, 'mature': None}}
        self.assertIn('belum yakin', views.result_text(result))

    def test_kiosk_ui_contains_network_ip_badge_ble_modals_and_virtual_keyboard(self):
        net = {'connected': True, 'ip': '192.168.7.175', 'interface': 'wlan0', 'ssid': 'KebunNet', 'addresses': []}
        with patch('tebupi_web.backend.call', return_value={'config': views.DEFAULT_CONFIG}), \
             patch('tebupi_web.views.get_network_status', return_value=net):
            response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        for token in (
            'id="network-status-badge"', '192.168.7.175', 'KebunNet',
            'id="ble-badge-npk"', 'id="ble-badge-brix"', 'id="addon-config-modal"',
            'AUTOCENTER', 'CAL0', 'CAL32', 'RESETCFG', 'virtual_keyboard.js', 'tebupi_addon.js',
        ):
            self.assertContains(response, token)

    def test_post_capture_modal_renders_sample_form_without_simulated_traits(self):
        cap = CaptureHistory.objects.create(
            raw_image='captures/raw.jpg',
            image='captures/boxes.jpg',
            detection_result='Tebu tidak terkonfirmasi',
            inference_result={'detections': [], 'count': 0, 'age': None},
            config_snapshot={},
        )
        session = self.client.session
        session['last_capture_id'] = cap.id
        session.save()
        with patch('tebupi_web.backend.call', return_value={'config': views.DEFAULT_CONFIG}):
            response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        for token in ('id="sample-data-form"', 'id="input-varietas"', 'id="input-lebar-tanah"',
                      'id="npk-readings-box"', 'id="brix-readings-box"', 'id="btn-save-sample"'):
            self.assertContains(response, token)
        self.assertNotContains(response, 'id="capture-simulated-traits"')

    def test_archive_page_renders_sample_summary_edit_modal_and_virtual_keyboard(self):
        CaptureHistory.objects.create(
            raw_image='captures/v_raw.jpg',
            image='captures/v_boxes.jpg',
            detection_result='Matang (>1 tahun)',
            inference_result={'count': 2, 'age': {'accepted': True, 'mature': True}},
            config_snapshot={},
            review_status='verified',
            review_labels={
                'schema_version': 1,
                'varietas': 'PS 881',
                'lebar_tanah_m': 11.5,
                'npk': {'sample_count': 2, 'is_averaged': True,
                        'summary': {'n': 135.0, 'p': 68.0, 'k': 195.0, 'humidity': 63.5, 'temperature': 28.4, 'ec': 820.0, 'ph': 6.7},
                        'samples': []},
                'brix': {'sample_count': 1, 'is_averaged': False,
                         'summary': {'brix': 19.8, 'conf': 92},
                         'samples': []},
            },
        )
        response = self.client.get('/dataset/')
        self.assertEqual(response.status_code, 200)
        for token in ('PS 881', '11.5', '19.8', '/dataset/export.csv', '/dataset/export.json',
                      '?source=verified', 'virtual_keyboard.js', 'id="archive-sample-modal"'):
            self.assertContains(response, token)
