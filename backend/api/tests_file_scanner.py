import hashlib
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from .file_scanner import (
    DeterministicTestScanner,
    FileScanner,
    InvalidScannerInputError,
    InvalidScanResultError,
    OUTCOME_CLEAN,
    OUTCOME_FAILED,
    OUTCOME_REJECTED,
    QuarantineIntegrityError,
    ScanExecutionError,
    ScanResult,
    ScanTimeoutError,
    scan_stored_file,
)
from .models import StoredFile
from .stored_file_service import (
    StoredFileNotFoundError,
    StoredFilePromotionError,
    StoredFileStateError,
    _apply_transition,
    mark_scanning,
    register_pending_stored_file,
    resolve_quarantine_path,
    retry_failed_scan,
)


User = get_user_model()


class ScanResultValidationTests(TestCase):
    VALID_SHA256 = 'a' * 64

    def test_valid_clean_rejected_and_failed_results(self):
        clean = ScanResult(
            outcome=OUTCOME_CLEAN,
            scan_engine='deterministic-test',
            signature_version='test-1.0',
            sha256=self.VALID_SHA256.upper(),
        )
        self.assertEqual(clean.sha256, self.VALID_SHA256)
        self.assertEqual(clean.error_code, '')

        rejected = ScanResult(
            outcome=OUTCOME_REJECTED,
            scan_engine='deterministic-test',
            signature_version='test-1.0',
            error_code='malware_detected',
        )
        self.assertEqual(rejected.outcome, OUTCOME_REJECTED)
        self.assertEqual(rejected.error_code, 'malware_detected')

        failed = ScanResult(
            outcome=OUTCOME_FAILED,
            scan_engine='deterministic-test',
            error_code='scanner_unavailable',
        )
        self.assertEqual(failed.outcome, OUTCOME_FAILED)

    def test_malformed_scan_results_are_rejected(self):
        bad_cases = [
            {'outcome': 'unknown', 'scan_engine': 'e', 'signature_version': '1', 'sha256': self.VALID_SHA256},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': '', 'signature_version': '1', 'sha256': self.VALID_SHA256},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': ' e ', 'signature_version': '1', 'sha256': self.VALID_SHA256},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': 'e' * 65, 'signature_version': '1', 'sha256': self.VALID_SHA256},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': 'e', 'signature_version': '', 'sha256': self.VALID_SHA256},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': 'e', 'signature_version': '1\n2', 'sha256': self.VALID_SHA256},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': 'e', 'signature_version': '1', 'sha256': 'not-a-hash'},
            {'outcome': OUTCOME_CLEAN, 'scan_engine': 'e', 'signature_version': '1', 'sha256': self.VALID_SHA256, 'error_code': 'err'},
            {'outcome': OUTCOME_REJECTED, 'scan_engine': 'e', 'signature_version': '1', 'error_code': ''},
            {'outcome': OUTCOME_REJECTED, 'scan_engine': 'e', 'signature_version': '1', 'error_code': '../bad'},
            {'outcome': OUTCOME_FAILED, 'scan_engine': 'e', 'error_code': ''},
            {'outcome': OUTCOME_FAILED, 'scan_engine': 'e', 'error_code': 'bad\nerr', 'sha256': 'short'},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InvalidScanResultError):
                    ScanResult(**kwargs)


class FileScannerOrchestratorTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.quarantine_root = Path(self.temp_dir.name) / 'quarantine'
        self.override = override_settings(QUARANTINE_ROOT=self.quarantine_root)
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.user = User.objects.create_user(
            email='scanner_user@example.com',
            username='scanner_user',
            password='StrongPassword123!',
            role=User.ROLE_JOB_SEEKER,
        )

    def _register_file(self, payload=b'%PDF-1.4\n%safe-resume\n'):
        return register_pending_stored_file(
            StoredFile.CATEGORY_RESUME,
            file_bytes=payload,
            content_type='application/pdf',
            profile_owner=None,
            company_owner=None,
            resume_owner=None,
        ) if False else register_pending_stored_file(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            file_bytes=payload,
            content_type='image/png',
            profile_owner=self.user,
        )

    def test_clean_scan_verifies_hash_and_marks_clean(self):
        payload = b'\x89PNG\r\n\x1a\nclean-image-bytes'
        expected_hash = hashlib.sha256(payload).hexdigest()
        record = self._register_file(payload)
        scanner = DeterministicTestScanner(
            outcome=OUTCOME_CLEAN,
            scan_engine='deterministic-test',
            signature_version='sig-2026.12',
        )

        scanned = scan_stored_file(record, scanner)

        self.assertEqual(scanned.status, StoredFile.STATUS_CLEAN)
        self.assertEqual(scanned.sha256, expected_hash)
        self.assertEqual(scanned.scan_engine, 'deterministic-test')
        self.assertEqual(scanned.signature_version, 'sig-2026.12')
        self.assertIsNotNone(scanned.scan_attempted_at)
        self.assertIsNotNone(scanned.scan_started_at)
        self.assertIsNotNone(scanned.scanned_at)
        self.assertFalse(scanned.is_current)
        self.assertEqual(scanned.permanent_name, '')

    def test_rejected_and_failed_scan_outcomes(self):
        rejected_record = self._register_file(b'bad-payload')
        rejected = scan_stored_file(
            rejected_record,
            DeterministicTestScanner(
                outcome=OUTCOME_REJECTED,
                error_code='eicar_signature',
            ),
        )
        self.assertEqual(rejected.status, StoredFile.STATUS_REJECTED)
        self.assertEqual(rejected.scan_error, 'eicar_signature')
        self.assertIsNotNone(rejected.scanned_at)

        failed_record = self._register_file(b'transient-payload')
        failed = scan_stored_file(
            failed_record,
            DeterministicTestScanner(
                outcome=OUTCOME_FAILED,
                error_code='engine_transient_error',
            ),
        )
        self.assertEqual(failed.status, StoredFile.STATUS_FAILED)
        self.assertEqual(failed.scan_error, 'engine_transient_error')
        self.assertIsNone(failed.scanned_at)

    def test_invalid_scanner_result_object_fails_closed(self):
        record = self._register_file(b'payload')
        scanner = DeterministicTestScanner(result_override={'outcome': 'clean'})

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(InvalidScanResultError):
                scan_stored_file(record, scanner)

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'invalid_scan_result')
        self.assertNotIn(record.quarantine_name, '\n'.join(logs.output))

    def test_invalid_scan_result_exception_from_scanner_fails_closed(self):
        record = self._register_file(b'payload')
        scanner = DeterministicTestScanner(
            exception_to_raise=InvalidScanResultError('malformed/secret/path'),
        )

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(InvalidScanResultError):
                scan_stored_file(record, scanner)

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'invalid_scan_result')
        joined_logs = '\n'.join(logs.output)
        self.assertNotIn('secret/path', joined_logs)

    def test_missing_quarantine_file_fails_closed(self):
        record = self._register_file(b'payload')
        quarantine_path = resolve_quarantine_path(record.quarantine_name)
        quarantine_path.unlink()

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(QuarantineIntegrityError):
                scan_stored_file(record, DeterministicTestScanner())

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'quarantine_file_missing')
        joined_logs = '\n'.join(logs.output)
        self.assertNotIn(record.quarantine_name, joined_logs)
        self.assertNotIn(str(self.quarantine_root), joined_logs)

    def test_changed_quarantine_file_during_scan_is_rejected(self):
        record = self._register_file(b'original-bytes')

        def tamper_file(path, _category, _content_type):
            path.write_bytes(b'tampered-bytes')

        scanner = DeterministicTestScanner(pre_scan_hook=tamper_file)

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(QuarantineIntegrityError):
                scan_stored_file(record, scanner)

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'quarantine_file_modified')
        self.assertEqual(record.sha256, '')
        self.assertNotIn(record.quarantine_name, '\n'.join(logs.output))

    def test_hash_substitution_is_rejected(self):
        record = self._register_file(b'authentic-bytes')
        scanner = DeterministicTestScanner(sha256_override='0' * 64)

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(QuarantineIntegrityError):
                scan_stored_file(record, scanner)

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'hash_verification_failed')
        self.assertEqual(record.sha256, '')
        self.assertNotIn(record.quarantine_name, '\n'.join(logs.output))

    def test_incorrect_registered_size_is_rejected(self):
        record = self._register_file(b'exact-bytes')
        StoredFile.objects.filter(pk=record.pk).update(size_bytes=9999)
        record.refresh_from_db()

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(QuarantineIntegrityError):
                scan_stored_file(record, DeterministicTestScanner())

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'quarantine_size_mismatch')
        self.assertNotIn(record.quarantine_name, '\n'.join(logs.output))

    def test_scanner_timeout_exception_and_deadline_fail_closed(self):
        record1 = self._register_file(b'timeout-exc')
        scanner1 = DeterministicTestScanner(
            exception_to_raise=TimeoutError('internal /secret/quarantine/file timed out'),
        )
        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(ScanTimeoutError):
                scan_stored_file(record1, scanner1)

        record1.refresh_from_db()
        self.assertEqual(record1.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record1.scan_error, 'scan_timeout')
        self.assertNotIn('/secret/quarantine/file', '\n'.join(logs.output))

        class SlowScanner(FileScanner):
            def scan(self, quarantine_path, *, category, content_type):
                time.sleep(0.25)
                return DeterministicTestScanner().scan(
                    quarantine_path,
                    category=category,
                    content_type=content_type,
                )

        record2 = self._register_file(b'slow-scan')
        with self.assertRaises(ScanTimeoutError):
            scan_stored_file(record2, SlowScanner(), timeout_seconds=0.05)

        record2.refresh_from_db()
        self.assertEqual(record2.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record2.scan_error, 'scan_timeout')

    def test_unexpected_scanner_exception_does_not_leak_raw_details(self):
        record = self._register_file(b'boom')
        secret_msg = 'raw-exception-with-sensitive-filename-resume_secret.pdf'
        scanner = DeterministicTestScanner(
            exception_to_raise=RuntimeError(secret_msg),
        )

        with self.assertLogs('api.file_scanner', level='WARNING') as logs:
            with self.assertRaises(ScanExecutionError) as ctx:
                scan_stored_file(record, scanner)

        self.assertNotIn(secret_msg, str(ctx.exception))
        self.assertNotIn(secret_msg, '\n'.join(logs.output))
        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'scanner_execution_failed')

    def test_concurrent_scan_attempt_is_rejected_while_scanning(self):
        record = self._register_file(b'concurrent-payload')
        concurrent_errors = []

        def simulate_concurrent_worker(_path, _category, _content_type):
            try:
                scan_stored_file(record, DeterministicTestScanner())
            except StoredFileStateError as exc:
                concurrent_errors.append(exc)

        primary = DeterministicTestScanner(pre_scan_hook=simulate_concurrent_worker)
        completed = scan_stored_file(record, primary)

        self.assertEqual(len(concurrent_errors), 1)
        self.assertEqual(completed.status, StoredFile.STATUS_CLEAN)

    def test_invalid_inputs_and_invalid_states_are_rejected(self):
        with self.assertRaises(InvalidScannerInputError):
            scan_stored_file(None, DeterministicTestScanner())

        with self.assertRaises(InvalidScannerInputError):
            scan_stored_file(self._register_file(b'x'), 'not-a-scanner')

        with self.assertRaises(InvalidScannerInputError):
            scan_stored_file(
                self._register_file(b'x'),
                DeterministicTestScanner(),
                timeout_seconds=0,
            )

        deleted = self._register_file(b'deleted')
        deleted_pk = deleted.pk
        deleted.delete()
        deleted.pk = deleted_pk
        with self.assertRaises(StoredFileNotFoundError):
            scan_stored_file(deleted, DeterministicTestScanner())

        clean_record = scan_stored_file(
            self._register_file(b'already-clean'),
            DeterministicTestScanner(),
        )
        with self.assertRaises(StoredFileStateError):
            scan_stored_file(clean_record, DeterministicTestScanner())

        failed_record = scan_stored_file(
            self._register_file(b'failed-once'),
            DeterministicTestScanner(outcome=OUTCOME_FAILED, error_code='err'),
        )
        with self.assertRaises(StoredFileStateError):
            scan_stored_file(failed_record, DeterministicTestScanner())

        retried = retry_failed_scan(failed_record)
        recovered = scan_stored_file(retried, DeterministicTestScanner())
        self.assertEqual(recovered.status, StoredFile.STATUS_CLEAN)

    def test_clean_transition_blocked_without_trusted_verification(self):
        scanning_record = mark_scanning(self._register_file(b'no-bypass-direct'))
        with self.assertRaises(StoredFilePromotionError):
            _apply_transition(scanning_record, StoredFile.STATUS_CLEAN)

        record = self._register_file(b'no-bypass')
        with patch('api.file_scanner._complete_verified_clean_scan') as mock_clean:
            mock_clean.side_effect = StoredFilePromotionError('verification failed')
            with self.assertRaises(QuarantineIntegrityError):
                scan_stored_file(record, DeterministicTestScanner())

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_FAILED)
        self.assertEqual(record.scan_error, 'hash_verification_failed')
