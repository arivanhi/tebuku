from io import StringIO
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.db import OperationalError
from django.test import TestCase

from .readiness import database_ready


class ReadinessTests(TestCase):
    def test_ready_with_empty_required_tables(self):
        self.assertTrue(database_ready())

    def test_database_error_is_not_ready(self):
        with patch('tebupi_web.readiness.connection.cursor', side_effect=OperationalError('unavailable')), \
                patch('tebupi_web.readiness.connection.close') as close:
            self.assertFalse(database_ready())
            close.assert_called_once()

    def test_missing_session_table_is_not_ready(self):
        with patch('tebupi_web.readiness.Session.objects.values_list', side_effect=OperationalError('missing table')), \
                patch('tebupi_web.readiness.connection.close'):
            self.assertFalse(database_ready())

    def test_missing_archive_table_is_not_ready(self):
        with patch('tebupi_web.readiness.CaptureHistory.objects.values', side_effect=OperationalError('missing table')), \
                patch('tebupi_web.readiness.connection.close'):
            self.assertFalse(database_ready())

    def test_health_returns_ready_without_changing_session(self):
        response = self.client.get('/api/health/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ready'})
        self.assertNotIn('sessionid', response.cookies)
        self.assertIn('no-store', response['Cache-Control'])

    def test_health_returns_retryable_unavailable_without_exception_details(self):
        with patch('tebupi_web.views.database_ready', return_value=False):
            response = self.client.get('/api/health/')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'starting'})
        self.assertEqual(response['Retry-After'], '2')

    def test_wait_retries_until_database_is_ready(self):
        with patch('tebupi_web.management.commands.wait_database.database_ready', side_effect=[False, False, True]), \
                patch('tebupi_web.management.commands.wait_database.time.sleep') as sleep:
            call_command('wait_database', timeout=5, stdout=StringIO())
        self.assertEqual(sleep.call_count, 2)

    def test_wait_times_out_instead_of_starting_web(self):
        with patch('tebupi_web.management.commands.wait_database.database_ready', return_value=False), \
                patch('tebupi_web.management.commands.wait_database.time.monotonic', side_effect=[0, 6]):
            with self.assertRaises(CommandError):
                call_command('wait_database', timeout=5, stdout=StringIO())
