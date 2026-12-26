import hashlib
import io
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from rest_framework.test import APITestCase

from .clamav_scanner import ClamAVScanner
from .file_scanner import (
    DeterministicTestScanner,
    InvalidScannerInputError,
    OUTCOME_CLEAN,
    OUTCOME_FAILED,
    OUTCOME_REJECTED,
    ScanExecutionError,
    ScanTimeoutError,
)
from .models import Company, JobSeeker, Resume, StoredFile
from .stored_file_service import (
    StoredFilePromotionError,
    StoredFileServiceError,
    register_pending_stored_file,
    resolve_quarantine_path,
)
from .stored_file_worker import (
    OUTCOME_EVENT_PROMOTION_FAILED,
    OUTCOME_EVENT_PROMOTED,
    OUTCOME_EVENT_REJECTED,
    OUTCOME_EVENT_RETRY_FAILED,
    OUTCOME_EVENT_SCAN_FAILED,
    OUTCOME_EVENT_SKIPPED,
    ScannerConfigurationError,
    get_configured_scanner,
    process_stored_files,
)
from .tests import PDF_CONTENT, PNG_CONTENT, make_docx_content


User = get_user_model()


class WorkerTestBase(APITestCase):
    def setUp(self):
        super().setUp()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        base = Path(self.temp_dir.name)
        self.quarantine_root = (base / 'quarantine').resolve()
        self.media_root = (base / 'media').resolve()
        self.media_root.mkdir()
        self.override = override_settings(
            QUARANTINE_ROOT=str(self.quarantine_root),
            MEDIA_ROOT=str(self.media_root),
            MEDIA_URL=None,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.user = User.objects.create_user(
            email='worker-seeker@example.test',
            username='worker_seeker',
            password='WorkerPass123!',
            role=User.ROLE_JOB_SEEKER,
        )
        self.seeker = JobSeeker.objects.create(user=self.user, full_name='Worker Seeker')
        self.company = Company.objects.create(company_name='Worker Company')
        self.resume = Resume.objects.create(
            seeker=self.seeker,
            resume_title='Worker Resume',
            file_path='',
        )

    def _register(self, category, payload, content_type, **owner):
        return register_pending_stored_file(
            category,
            file_bytes=payload,
            content_type=content_type,
            **owner,
        )

    def _quarantine_files(self):
        return sorted(
            path.relative_to(self.quarantine_root).as_posix()
            for path in self.quarantine_root.rglob('*')
            if path.is_file()
        )


class ClamAVScannerTests(TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.quarantine_root = (Path(self.temp_dir.name) / 'quarantine').resolve()
        self.quarantine_root.mkdir()
        self.override = override_settings(QUARANTINE_ROOT=str(self.quarantine_root))
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.target = self.quarantine_root / 'profile_images' / 'safe-file'
        self.target.parent.mkdir(parents=True)
        self.payload = b'\x89PNG\r\n\x1a\nclean-payload'
        self.target.write_bytes(self.payload)
        self.expected_sha = hashlib.sha256(self.payload).hexdigest()

    def _scanner(self):
        return ClamAVScanner(
            command='clamscan',
            timeout_seconds=5,
            version_timeout_seconds=2,
        )

    def _fake_run(self, *, scan_returncode=0, scan_stdout='', version_returncode=0, version_stdout='ClamAV 1.4.3/27400/Wed Dec 24 10:00:00 2026'):
        def fake(cmd, **kwargs):
            if cmd[-1] == '--version':
                return subprocess.CompletedProcess(
                    cmd,
                    version_returncode,
                    version_stdout,
                    '',
                )
            return subprocess.CompletedProcess(
                cmd,
                scan_returncode,
                scan_stdout,
                '',
            )

        return fake

    def test_invalid_constructor_arguments_are_rejected(self):
        for kwargs in (
            {'command': ''},
            {'command': ' clamscan '},
            {'command': 'clamscan\n'},
            {'command': 'clamscan', 'timeout_seconds': 0},
            {'command': 'clamscan', 'timeout_seconds': True},
            {'command': 'clamscan', 'version_timeout_seconds': -1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(InvalidScannerInputError):
                    ClamAVScanner(**kwargs)

    def test_clean_scan_returns_valid_metadata_and_digest(self):
        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'):
            with patch(
                'api.clamav_scanner.subprocess.run',
                side_effect=self._fake_run(scan_stdout=f'{self.target}: OK\n'),
            ):
                result = self._scanner().scan(
                    self.target,
                    category=StoredFile.CATEGORY_PROFILE_IMAGE,
                    content_type='image/png',
                )

        self.assertEqual(result.outcome, OUTCOME_CLEAN)
        self.assertEqual(result.scan_engine, 'clamav-1.4.3')
        self.assertEqual(result.signature_version, '27400')
        self.assertEqual(result.sha256, self.expected_sha)
        self.assertEqual(result.error_code, '')

    def test_detection_is_rejected_and_never_marked_clean(self):
        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'):
            with patch(
                'api.clamav_scanner.subprocess.run',
                side_effect=self._fake_run(
                    scan_returncode=1,
                    scan_stdout='Eicar-Test-Signature FOUND\n',
                ),
            ):
                result = self._scanner().scan(
                    self.target,
                    category=StoredFile.CATEGORY_PROFILE_IMAGE,
                    content_type='image/png',
                )

        self.assertEqual(result.outcome, OUTCOME_REJECTED)
        self.assertEqual(result.error_code, 'malware_detected')
        self.assertEqual(result.sha256, '')

    def test_engine_error_returns_failed_outcome(self):
        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'):
            with patch(
                'api.clamav_scanner.subprocess.run',
                side_effect=self._fake_run(scan_returncode=2, scan_stdout='ERROR\n'),
            ):
                result = self._scanner().scan(
                    self.target,
                    category=StoredFile.CATEGORY_PROFILE_IMAGE,
                    content_type='image/png',
                )

        self.assertEqual(result.outcome, OUTCOME_FAILED)
        self.assertEqual(result.error_code, 'scanner_engine_error')

    def test_timeout_missing_binary_and_bad_version_fail_closed(self):
        with patch('api.clamav_scanner.shutil.which', return_value=None):
            with self.assertRaises(ScanExecutionError):
                self._scanner().scan(
                    self.target,
                    category=StoredFile.CATEGORY_PROFILE_IMAGE,
                    content_type='image/png',
                )

        with patch('api.clamav_scanner.shutil.which', return_value='/usr/bin/clamscan'):
            with patch(
                'api.clamav_scanner.subprocess.run',
                side_effect=subprocess.TimeoutExpired(['clamscan'], 5),
            ):
                with self.assertRaises(ScanTimeoutError):
                    self._scanner().scan(
                        self.target,
                        category=StoredFile.CATEGORY_PROFILE_IMAGE,
                        content_type='image/png',
                    )

            with patch(
                'api.clamav_scanner.subprocess.run',
                side_effect=self._fake_run(version_stdout='not clamav output'),
            ):
                with self.assertRaises(ScanExecutionError):
                    self._scanner().scan(
                        self.target,
                        category=StoredFile.CATEGORY_PROFILE_IMAGE,
                        content_type='image/png',
                    )

    def test_target_outside_quarantine_is_rejected(self):
        outside = Path(self.temp_dir.name) / 'outside.bin'
        outside.write_bytes(b'data')
        with self.assertRaises(InvalidScannerInputError):
            self._scanner().scan(
                outside,
                category=StoredFile.CATEGORY_PROFILE_IMAGE,
                content_type='image/png',
            )

    def test_absolute_command_path_is_validated_without_shell(self):
        fake_binary = Path(self.temp_dir.name) / 'clamscan'
        fake_binary.write_bytes(b'not a real binary')
        scanner = ClamAVScanner(command=str(fake_binary), timeout_seconds=5)
        with patch(
            'api.clamav_scanner.subprocess.run',
            side_effect=self._fake_run(scan_stdout=f'{self.target}: OK\n'),
        ) as mock_run:
            result = scanner.scan(
                self.target,
                category=StoredFile.CATEGORY_PROFILE_IMAGE,
                content_type='image/png',
            )
        self.assertEqual(result.outcome, OUTCOME_CLEAN)
        self.assertTrue(
            all(
                call.kwargs.get('shell') is not True
                for call in mock_run.call_args_list
            )
        )


class StoredFileWorkerTests(WorkerTestBase):
    def test_worker_scans_promotes_and_serves_all_categories(self):
        profile = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_CONTENT,
            'image/png',
            profile_owner=self.user,
        )
        logo = self._register(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_CONTENT,
            'image/png',
            company_owner=self.company,
        )
        resume = self._register(
            StoredFile.CATEGORY_RESUME,
            PDF_CONTENT,
            'application/pdf',
            resume_owner=self.resume,
        )

        with self.captureOnCommitCallbacks(execute=True):
            result = process_stored_files(scanner=DeterministicTestScanner())

        self.assertEqual(len(result.events), 3)
        self.assertEqual(result.promoted, 3)
        self.assertEqual(result.failures, 0)
        self.assertEqual(self._quarantine_files(), [])

        for record in (profile, logo, resume):
            record.refresh_from_db()
            self.assertEqual(record.status, StoredFile.STATUS_CLEAN)
            self.assertTrue(record.is_current)
            self.assertIsNotNone(record.promoted_at)
            self.assertTrue((self.media_root / record.permanent_name).is_file())

        self.user.refresh_from_db()
        self.company.refresh_from_db()
        self.resume.refresh_from_db()
        self.user.refresh_from_db()
        self.assertTrue(self.user.profile_image.name)
        self.assertTrue(self.company.logo.name)
        self.assertTrue(self.resume.file_path.name)

        self.client.force_authenticate(user=self.user)
        response = self.client.get('/api/auth/profile-image/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), PNG_CONTENT)

        self.client.force_authenticate(user=None)
        response = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), PNG_CONTENT)

        self.client.force_authenticate(user=self.user)
        response = self.client.get(f'/api/resumes/{self.resume.resume_id}/download/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), PDF_CONTENT)

    def test_rejected_and_failed_scans_are_not_promoted_and_failures_are_isolated(self):
        rejected = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            b'bad-image',
            'image/png',
            profile_owner=self.user,
        )
        failed = self._register(
            StoredFile.CATEGORY_COMPANY_LOGO,
            b'bad-logo',
            'image/png',
            company_owner=self.company,
        )
        clean = self._register(
            StoredFile.CATEGORY_RESUME,
            PDF_CONTENT,
            'application/pdf',
            resume_owner=self.resume,
        )

        # Deterministic sequence using a real scanner instance per call.
        scan_outcomes = [
            DeterministicTestScanner(
                outcome=OUTCOME_REJECTED,
                error_code='malware_detected',
            ),
            DeterministicTestScanner(
                outcome=OUTCOME_FAILED,
                error_code='engine_unavailable',
            ),
            DeterministicTestScanner(outcome=OUTCOME_CLEAN),
        ]
        call_index = {'value': 0}
        original_scan = __import__(
            'api.file_scanner',
            fromlist=['scan_stored_file'],
        ).scan_stored_file

        def sequence_scan(record, scanner, **kwargs):
            current = scan_outcomes[call_index['value']]
            call_index['value'] += 1
            return original_scan(record, current, **kwargs)

        with patch('api.stored_file_worker.scan_stored_file', side_effect=sequence_scan):
            with self.captureOnCommitCallbacks(execute=True):
                result = process_stored_files(scanner=DeterministicTestScanner())

        outcomes_by_id = {event.file_id: event for event in result.events}
        self.assertEqual(outcomes_by_id[str(rejected.pk)].outcome, OUTCOME_EVENT_REJECTED)
        self.assertEqual(outcomes_by_id[str(failed.pk)].outcome, OUTCOME_EVENT_SCAN_FAILED)
        self.assertEqual(outcomes_by_id[str(clean.pk)].outcome, OUTCOME_EVENT_PROMOTED)

        rejected.refresh_from_db()
        failed.refresh_from_db()
        clean.refresh_from_db()
        self.resume.refresh_from_db()
        self.assertEqual(rejected.status, StoredFile.STATUS_REJECTED)
        self.assertEqual(failed.status, StoredFile.STATUS_FAILED)
        self.assertEqual(clean.status, StoredFile.STATUS_CLEAN)
        self.assertFalse(self.user.profile_image)
        self.assertFalse(self.company.logo)
        self.assertTrue(self.resume.file_path.name)
        self.assertEqual(len(self._quarantine_files()), 2)

    def test_promotion_failure_is_isolated_and_clean_file_can_be_retried(self):
        first = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_CONTENT,
            'image/png',
            profile_owner=self.user,
        )
        second = self._register(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_CONTENT,
            'image/png',
            company_owner=self.company,
        )

        original_promote = __import__(
            'api.stored_file_service',
            fromlist=['promote_clean_stored_file'],
        ).promote_clean_stored_file
        calls = {'value': 0}

        def promote_fails_once(record):
            calls['value'] += 1
            if calls['value'] == 1:
                raise StoredFilePromotionError('simulated failure')
            return original_promote(record)

        with patch(
            'api.stored_file_worker.promote_clean_stored_file',
            side_effect=promote_fails_once,
        ):
            with self.captureOnCommitCallbacks(execute=True):
                first_run = process_stored_files(
                    scanner=DeterministicTestScanner(),
                )

        by_id = {event.file_id: event for event in first_run.events}
        self.assertEqual(by_id[str(first.pk)].outcome, OUTCOME_EVENT_PROMOTION_FAILED)
        self.assertEqual(by_id[str(second.pk)].outcome, OUTCOME_EVENT_PROMOTED)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, StoredFile.STATUS_CLEAN)
        self.assertFalse(first.is_current)
        self.assertEqual(first.permanent_name, '')
        self.assertTrue(second.is_current)

        with self.captureOnCommitCallbacks(execute=True):
            second_run = process_stored_files(
                scanner=DeterministicTestScanner(),
            )

        self.assertEqual(len(second_run.events), 1)
        self.assertEqual(second_run.events[0].file_id, str(first.pk))
        self.assertEqual(second_run.events[0].outcome, OUTCOME_EVENT_PROMOTED)
        first.refresh_from_db()
        self.assertTrue(first.is_current)
        self.user.refresh_from_db()
        self.assertTrue(self.user.profile_image.name)

    def test_retry_failed_option_recovers_file_and_default_skips_it(self):
        failed = self._register(
            StoredFile.CATEGORY_RESUME,
            PDF_CONTENT,
            'application/pdf',
            resume_owner=self.resume,
        )

        with self.captureOnCommitCallbacks(execute=True):
            process_stored_files(
                scanner=DeterministicTestScanner(
                    outcome=OUTCOME_FAILED,
                    error_code='engine_unavailable',
                ),
            )
        failed.refresh_from_db()
        self.assertEqual(failed.status, StoredFile.STATUS_FAILED)
        self.assertTrue(resolve_quarantine_path(failed.quarantine_name).is_file())

        skipped = process_stored_files(scanner=DeterministicTestScanner())
        self.assertEqual(skipped.events, ())

        skipped_specific = process_stored_files(
            scanner=DeterministicTestScanner(),
            file_id=failed.pk,
        )
        self.assertEqual(skipped_specific.events[0].outcome, OUTCOME_EVENT_SKIPPED)

        with self.captureOnCommitCallbacks(execute=True):
            recovered = process_stored_files(
                scanner=DeterministicTestScanner(),
                retry_failed=True,
            )
        self.assertEqual(recovered.events[0].outcome, OUTCOME_EVENT_PROMOTED)
        failed.refresh_from_db()
        self.assertEqual(failed.status, StoredFile.STATUS_CLEAN)
        self.assertTrue(failed.is_current)

    def test_retry_failure_is_reported_and_does_not_stop_processing(self):
        failed = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_CONTENT,
            'image/png',
            profile_owner=self.user,
        )
        failed.status = StoredFile.STATUS_FAILED
        failed.quarantine_name = ''
        failed.save(update_fields=['status', 'quarantine_name'])

        pending = self._register(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_CONTENT,
            'image/png',
            company_owner=self.company,
        )

        with self.captureOnCommitCallbacks(execute=True):
            result = process_stored_files(
                scanner=DeterministicTestScanner(),
                retry_failed=True,
            )

        by_id = {event.file_id: event for event in result.events}
        self.assertEqual(by_id[str(failed.pk)].outcome, OUTCOME_EVENT_RETRY_FAILED)
        self.assertEqual(by_id[str(pending.pk)].outcome, OUTCOME_EVENT_PROMOTED)
        self.assertEqual(result.failures, 1)

    def test_no_promote_and_limits_are_respected(self):
        first = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_CONTENT,
            'image/png',
            profile_owner=self.user,
        )
        self._register(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_CONTENT,
            'image/png',
            company_owner=self.company,
        )

        result = process_stored_files(
            scanner=DeterministicTestScanner(),
            promote=False,
        )
        self.assertEqual(len(result.events), 2)
        self.assertEqual(result.promoted, 0)
        self.assertTrue(all(event.outcome == OUTCOME_EVENT_SKIPPED for event in result.events))
        first.refresh_from_db()
        self.assertEqual(first.status, StoredFile.STATUS_CLEAN)
        self.assertFalse(first.is_current)

        limited = process_stored_files(
            scanner=DeterministicTestScanner(),
            limit=1,
        )
        self.assertEqual(len(limited.events), 1)
        self.assertEqual(limited.events[0].outcome, OUTCOME_EVENT_PROMOTED)
        self.assertEqual(StoredFile.objects.filter(is_current=True).count(), 1)

    def test_invalid_worker_arguments_fail_before_changes(self):
        with self.assertRaises(ScannerConfigurationError):
            process_stored_files(scanner='not-a-scanner')
        for kwargs in (
            {'limit': 0},
            {'limit': True},
            {'file_id': -1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ScannerConfigurationError):
                    process_stored_files(
                        scanner=DeterministicTestScanner(),
                        **kwargs,
                    )

    def test_configured_scanner_selection_fails_closed(self):
        with override_settings(FILE_SCANNER_BACKEND='disabled'):
            with self.assertRaises(ScannerConfigurationError):
                get_configured_scanner()

        with override_settings(FILE_SCANNER_BACKEND='unknown'):
            with self.assertRaises(ScannerConfigurationError):
                get_configured_scanner()

        with override_settings(
            FILE_SCANNER_BACKEND='clamav',
            CLAMAV_SCAN_COMMAND='clamscan',
            CLAMAV_SCAN_TIMEOUT_SECONDS=12,
        ):
            scanner = get_configured_scanner()
            self.assertIsInstance(scanner, ClamAVScanner)
            self.assertEqual(scanner.timeout_seconds, 12)


class ProcessStoredFilesCommandTests(WorkerTestBase):
    def test_preview_is_read_only_and_redacted(self):
        pending = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_CONTENT,
            'image/png',
            profile_owner=self.user,
        )
        output = io.StringIO()

        call_command('process_stored_files', stdout=output)

        report = output.getvalue()
        self.assertIn('preview only', report)
        self.assertIn('Pending files: 1', report)
        self.assertIn('Use --run to process files.', report)
        pending.refresh_from_db()
        self.assertEqual(pending.status, StoredFile.STATUS_PENDING)
        self.assertTrue(resolve_quarantine_path(pending.quarantine_name).is_file())
        self.assertNotIn(pending.quarantine_name, report)
        self.assertNotIn(str(self.media_root), report)
        self.assertNotIn(str(self.quarantine_root), report)

    def test_run_requires_configured_scanner_and_makes_no_changes_when_disabled(self):
        pending = self._register(
            StoredFile.CATEGORY_RESUME,
            PDF_CONTENT,
            'application/pdf',
            resume_owner=self.resume,
        )
        with override_settings(FILE_SCANNER_BACKEND='disabled'):
            with self.assertRaises(CommandError) as context:
                call_command('process_stored_files', '--run', stdout=io.StringIO())

        self.assertNotIn(str(self.quarantine_root), str(context.exception))
        pending.refresh_from_db()
        self.assertEqual(pending.status, StoredFile.STATUS_PENDING)
        self.assertFalse(self.resume.file_path)

    def test_invalid_limit_and_file_id_are_rejected(self):
        for args in (('--run', '--limit', '0'), ('--run', '--file-id', '-5')):
            with self.subTest(args=args):
                with self.assertRaises(CommandError):
                    call_command('process_stored_files', *args, stdout=io.StringIO())

    def test_run_reports_redacted_events_and_failure_status(self):
        promoted = self._register(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_CONTENT,
            'image/png',
            profile_owner=self.user,
        )
        rejected = self._register(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_CONTENT,
            'image/png',
            company_owner=self.company,
        )

        scanners = [
            DeterministicTestScanner(outcome=OUTCOME_CLEAN),
            DeterministicTestScanner(
                outcome=OUTCOME_REJECTED,
                error_code='malware_detected',
            ),
        ]
        index = {'value': 0}
        original_scan = __import__(
            'api.file_scanner',
            fromlist=['scan_stored_file'],
        ).scan_stored_file

        def sequence_scan(record, scanner, **kwargs):
            scanner = scanners[index['value']]
            index['value'] += 1
            return original_scan(record, scanner, **kwargs)

        output = io.StringIO()
        with patch(
            'api.stored_file_worker.scan_stored_file',
            side_effect=sequence_scan,
        ):
            with patch(
                'api.management.commands.process_stored_files.get_configured_scanner',
                return_value=DeterministicTestScanner(),
            ):
                with self.captureOnCommitCallbacks(execute=True):
                    call_command('process_stored_files', '--run', stdout=output)

        report = output.getvalue()
        self.assertIn(f'file_id={promoted.pk}', report)
        self.assertIn('outcome=promoted', report)
        self.assertIn(f'file_id={rejected.pk}', report)
        self.assertIn('outcome=rejected error=malware_detected', report)
        self.assertIn('promoted: 1', report)
        self.assertIn('rejected: 1', report)
        for secret in (
            promoted.quarantine_name,
            rejected.quarantine_name,
            str(self.media_root),
            str(self.quarantine_root),
        ):
            self.assertNotIn(secret, report)

    def test_run_raises_after_processing_when_a_candidate_fails(self):
        failed = self._register(
            StoredFile.CATEGORY_RESUME,
            PDF_CONTENT,
            'application/pdf',
            resume_owner=self.resume,
        )
        output = io.StringIO()
        with patch(
            'api.management.commands.process_stored_files.get_configured_scanner',
            return_value=DeterministicTestScanner(
                outcome=OUTCOME_FAILED,
                error_code='engine_unavailable',
            ),
        ):
            with self.assertRaises(CommandError):
                call_command('process_stored_files', '--run', stdout=output)

        report = output.getvalue()
        self.assertIn('outcome=scan_failed error=engine_unavailable', report)
        self.assertIn('failures: 1', report)
        failed.refresh_from_db()
        self.assertEqual(failed.status, StoredFile.STATUS_FAILED)
        self.assertNotIn(str(self.quarantine_root), report)
        self.assertNotIn(failed.quarantine_name, report)
