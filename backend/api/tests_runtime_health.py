import subprocess
import time
from unittest.mock import MagicMock, Mock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from .clamav_scanner import ClamAVScanner
from .file_scanner import ScanExecutionError
from .runtime_health import runtime_health_is_ready


class RuntimeHealthTests(SimpleTestCase):
    def _healthy_status(self, now=None):
        current = time.time() if now is None else now
        return {
            'worker_thread_alive': True,
            'worker_started_at': current - 20,
            'last_attempted_batch_at': current - 5,
            'last_completed_batch_at': current - 4,
            'last_successful_batch_at': current - 4,
            'batch_in_progress': False,
            'scanner_healthy': True,
            'freshclam_alive': True,
            'supervisor_heartbeat_at': current - 1,
        }

    def test_worker_alive_with_fresh_heartbeat_is_ready(self):
        now = time.time()
        self.assertTrue(
            runtime_health_is_ready(
                self._healthy_status(now),
                now=now,
                worker_max_age_seconds=300,
            )
        )

    def test_dead_worker_is_not_ready(self):
        now = time.time()
        status_snapshot = self._healthy_status(now)
        status_snapshot['worker_thread_alive'] = False
        self.assertFalse(
            runtime_health_is_ready(
                status_snapshot,
                now=now,
                worker_max_age_seconds=300,
            )
        )

    def test_worker_without_an_attempted_batch_is_not_ready(self):
        now = time.time()
        status_snapshot = self._healthy_status(now)
        status_snapshot['last_attempted_batch_at'] = None
        self.assertFalse(
            runtime_health_is_ready(
                status_snapshot,
                now=now,
                worker_max_age_seconds=300,
            )
        )

    def test_stale_worker_heartbeat_is_not_ready(self):
        now = time.time()
        status_snapshot = self._healthy_status(now)
        status_snapshot['last_attempted_batch_at'] = now - 301
        status_snapshot['last_completed_batch_at'] = now - 301
        self.assertFalse(
            runtime_health_is_ready(
                status_snapshot,
                now=now,
                worker_max_age_seconds=300,
            )
        )

    def test_unavailable_clamav_executable_fails_health_check(self):
        scanner = ClamAVScanner(command='clamscan')
        with patch('api.clamav_scanner.shutil.which', return_value=None):
            with self.assertRaises(ScanExecutionError):
                scanner.check_health()

    def test_missing_clamav_signature_database_fails_health_check(self):
        scanner = ClamAVScanner(command='clamscan')
        completed = subprocess.CompletedProcess(
            args=['clamscan', '--version'],
            returncode=0,
            stdout='ClamAV 1.5.4/0',
            stderr='',
        )
        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'), patch(
            'api.clamav_scanner.subprocess.run', return_value=completed
        ):
            with self.assertRaises(ScanExecutionError):
                scanner.check_health()

    def test_health_check_refreshes_a_previously_cached_signature_version(self):
        scanner = ClamAVScanner(command='clamscan')
        scanner._cached_version = ('clamav-1.5.4', '28168')
        completed = subprocess.CompletedProcess(
            args=['clamscan', '--version'],
            returncode=0,
            stdout='ClamAV 1.5.4/0',
            stderr='',
        )
        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'), patch(
            'api.clamav_scanner.subprocess.run', return_value=completed
        ) as run:
            with self.assertRaises(ScanExecutionError):
                scanner.check_health()

        run.assert_called_once()

    def test_unreadable_clamav_signature_database_fails_health_check(self):
        scanner = ClamAVScanner(command='clamscan')
        completed = subprocess.CompletedProcess(
            args=['clamscan', '--version'],
            returncode=2,
            stdout='',
            stderr='synthetic scanner error',
        )
        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'), patch(
            'api.clamav_scanner.subprocess.run', return_value=completed
        ):
            with self.assertRaises(ScanExecutionError):
                scanner.check_health()

    def test_readiness_failure_does_not_expose_internal_details(self):
        from .views import readiness_check

        executor = Mock()
        executor.loader.graph.leaf_nodes.return_value = [('api', '0003_latest')]
        executor.migration_plan.return_value = []
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = Mock()
        fake_connection = Mock()
        fake_connection.cursor.return_value = cursor_context
        request = APIRequestFactory().get('/api/ready/')

        with patch('api.views.MigrationExecutor', return_value=executor), patch(
            'api.views.connection', fake_connection
        ), patch(
            'api.views.read_runtime_health',
            side_effect=RuntimeError('synthetic private database detail'),
        ):
            response = readiness_check(request)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {'status': 'not_ready'})
        self.assertNotIn('private database detail', str(response.data))
