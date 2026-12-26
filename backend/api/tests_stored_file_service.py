import hashlib
import logging
import re
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from . import stored_file_service as service
from .models import Company, JobSeeker, Resume, StoredFile
from .stored_file_service import (
    ALLOWED_TRANSITIONS,
    InvalidQuarantinePathError,
    InvalidStoredFileInputError,
    QuarantineStorageError,
    StoredFileNotFoundError,
    StoredFileOwnerError,
    StoredFilePromotionError,
    StoredFileRegistrationError,
    StoredFileRetryError,
    StoredFileStateError,
    _apply_transition,
    _complete_verified_clean_scan,
    generate_quarantine_name,
    get_quarantine_root,
    is_status_transition_allowed,
    mark_scan_failed,
    mark_scan_rejected,
    mark_scanning,
    register_pending_stored_file,
    resolve_quarantine_path,
    retry_failed_scan,
    validate_owner_category,
)


User = get_user_model()


ALL_STATUSES = (
    StoredFile.STATUS_PENDING,
    StoredFile.STATUS_SCANNING,
    StoredFile.STATUS_CLEAN,
    StoredFile.STATUS_REJECTED,
    StoredFile.STATUS_FAILED,
)


EXPECTED_ALLOWED_PAIRS = {
    (StoredFile.STATUS_PENDING, StoredFile.STATUS_SCANNING),
    (StoredFile.STATUS_PENDING, StoredFile.STATUS_FAILED),
    (StoredFile.STATUS_SCANNING, StoredFile.STATUS_CLEAN),
    (StoredFile.STATUS_SCANNING, StoredFile.STATUS_REJECTED),
    (StoredFile.STATUS_SCANNING, StoredFile.STATUS_FAILED),
    (StoredFile.STATUS_FAILED, StoredFile.STATUS_PENDING),
}


class StoredFileServiceTestBase(TestCase):

    def setUp(self):
        super().setUp()

        self._temp_dir = tempfile.TemporaryDirectory(
            prefix='jobentry-stored-file-service-test-'
        )
        self.addCleanup(self._temp_dir.cleanup)

        base = Path(self._temp_dir.name)
        self.quarantine_root = (base / 'private-quarantine').resolve()
        self.media_root = (base / 'private-media').resolve()
        self.quarantine_root.mkdir()
        self.media_root.mkdir()

        settings_override = override_settings(
            QUARANTINE_ROOT=str(self.quarantine_root),
            MEDIA_ROOT=str(self.media_root),
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)

        self.user = User.objects.create_user(
            email='stored-file-owner@example.test',
            password='synthetic-test-password',
        )
        self.company = Company.objects.create(company_name='Synthetic Company')
        self.seeker = JobSeeker.objects.create(
            user=self.user,
            full_name='Synthetic Seeker',
        )
        self.resume = Resume.objects.create(
            resume_title='Synthetic Resume',
            file_path='resumes/synthetic-resume.pdf',
            seeker=self.seeker,
        )

    def _quarantine_files(self):
        return [
            path
            for path in self.quarantine_root.rglob('*')
            if path.is_file()
        ]

    def _register_file(
        self,
        category=StoredFile.CATEGORY_PROFILE_IMAGE,
        data=b'synthetic-file-bytes',
        content_type='image/png',
        owner=None,
        **kwargs,
    ):
        if owner is None:
            owner = {
                StoredFile.CATEGORY_PROFILE_IMAGE: ('profile_owner', self.user),
                StoredFile.CATEGORY_COMPANY_LOGO: ('company_owner', self.company),
                StoredFile.CATEGORY_RESUME: ('resume_owner', self.resume),
            }[category]
        owner_kwargs = {owner[0]: owner[1]}
        return register_pending_stored_file(
            category,
            file_bytes=data,
            content_type=content_type,
            **owner_kwargs,
            **kwargs,
        )

    def _make_record(self, status, *, data=b'synthetic-file-bytes', failed_from_scanning=False):
        record = self._register_file(data=data)

        if status == StoredFile.STATUS_PENDING:
            return record

        if status == StoredFile.STATUS_SCANNING:
            return mark_scanning(record)

        if status == StoredFile.STATUS_FAILED:
            if failed_from_scanning:
                return mark_scan_failed(mark_scanning(record), 'scanner_unavailable')
            return mark_scan_failed(record, 'validation_failed')

        if status == StoredFile.STATUS_REJECTED:
            return mark_scan_rejected(mark_scanning(record), 'malware_detected')

        if status == StoredFile.STATUS_CLEAN:
            scanning = mark_scanning(record)
            path = resolve_quarantine_path(scanning.quarantine_name)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            return _complete_verified_clean_scan(
                scanning,
                verified_sha256=digest,
                scan_engine='synthetic-engine',
                signature_version='synthetic-signatures-1',
            )

        raise AssertionError(f'Unsupported test status: {status}')


class OwnerCategoryValidationTests(StoredFileServiceTestBase):

    def test_valid_owner_category_combinations(self):
        self.assertIs(
            validate_owner_category(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                profile_owner=self.user,
            ),
            self.user,
        )
        self.assertIs(
            validate_owner_category(
                StoredFile.CATEGORY_COMPANY_LOGO,
                company_owner=self.company,
            ),
            self.company,
        )
        self.assertIs(
            validate_owner_category(
                StoredFile.CATEGORY_RESUME,
                resume_owner=self.resume,
            ),
            self.resume,
        )

    def test_invalid_category_is_rejected(self):
        with self.assertRaises(InvalidStoredFileInputError):
            validate_owner_category('unknown', profile_owner=self.user)

    def test_missing_owner_is_rejected(self):
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(StoredFile.CATEGORY_PROFILE_IMAGE)

    def test_multiple_owners_are_rejected(self):
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                profile_owner=self.user,
                company_owner=self.company,
            )

    def test_category_owner_mismatch_is_rejected(self):
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                company_owner=self.company,
            )
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_COMPANY_LOGO,
                resume_owner=self.resume,
            )
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_RESUME,
                profile_owner=self.user,
            )

    def test_wrong_owner_instance_type_is_rejected(self):
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                profile_owner=self.company,
            )
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_COMPANY_LOGO,
                company_owner=self.user,
            )
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_RESUME,
                resume_owner=self.company,
            )

    def test_unsaved_owner_is_rejected(self):
        unsaved_user = User(email='unsaved@example.test')
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                profile_owner=unsaved_user,
            )

        pending_user = User(email='pending@example.test', pk=999999)
        with self.assertRaises(StoredFileOwnerError):
            validate_owner_category(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                profile_owner=pending_user,
            )


class QuarantinePathTests(StoredFileServiceTestBase):

    def test_generated_names_are_uuid_based_and_unique(self):
        for category in (
            StoredFile.CATEGORY_PROFILE_IMAGE,
            StoredFile.CATEGORY_COMPANY_LOGO,
            StoredFile.CATEGORY_RESUME,
        ):
            names = {generate_quarantine_name(category) for _ in range(20)}
            self.assertEqual(len(names), 20)
            for name in names:
                prefix, token = name.split('/')
                self.assertEqual(prefix, category)
                self.assertRegex(token, r'^[0-9a-f]{32}$')
                uuid.UUID(hex=token)
                self.assertNotIn('\\', name)

    def test_generate_name_rejects_unknown_category(self):
        with self.assertRaises(InvalidStoredFileInputError):
            generate_quarantine_name('unknown')

    def test_original_filenames_are_not_used_in_generated_names(self):
        name = generate_quarantine_name(StoredFile.CATEGORY_RESUME)
        for marker in (
            'synthetic-resume.pdf',
            'resume.pdf',
            'original',
            'secret',
        ):
            self.assertNotIn(marker, name)

    def test_valid_names_resolve_inside_quarantine_root(self):
        for name in (
            'profile_image/abc123',
            'company_logo/a.b-c_D123',
            'resume/0123456789abcdef0123456789abcdef',
        ):
            resolved = resolve_quarantine_path(name)
            self.assertTrue(resolved.is_absolute())
            self.assertIn(self.quarantine_root, resolved.parents)
            self.assertNotEqual(resolved, self.quarantine_root)

    def test_path_traversal_and_injection_names_are_rejected(self):
        invalid_names = [
            None,
            '',
            ' ',
            ' profile_image/abc',
            'profile_image/abc ',
            '../outside',
            'profile_image/../../outside',
            'profile_image/../other',
            '..',
            'profile_image/..',
            '.',
            './profile_image',
            'profile_image/./abc',
            '/etc/passwd',
            '/',
            'C:/windows/win.ini',
            'C:\\windows\\win.ini',
            'C:relative',
            '\\\\server\\share\\file',
            'profile_image\\abc',
            'profile_image/abc\\def',
            'profile_image//abc',
            'profile_image/',
            'profile_image/abc/',
            'profile_image/abc\nname',
            'profile_image/abc\x00name',
            'profile_image/abc\x1fname',
            'profile_image/abc\x7fname',
            '~/.ssh/id_rsa',
            'profile_image/bad:name',
            'profile_image/abc  123',
            '../../../private',
        ]

        for name in invalid_names:
            with self.subTest(name=name):
                with self.assertRaises(InvalidQuarantinePathError):
                    resolve_quarantine_path(name)

    def test_invalid_path_error_is_controlled_storage_error(self):
        self.assertTrue(issubclass(InvalidQuarantinePathError, QuarantineStorageError))
        with self.assertRaises(QuarantineStorageError) as context:
            resolve_quarantine_path('../outside')
        self.assertNotIn(str(self.quarantine_root), str(context.exception))
        self.assertNotIn('outside', str(context.exception))

    def test_missing_or_relative_quarantine_root_is_rejected(self):
        for bad_root in (None, '', '   ', 'relative/quarantine', 'C:relative-quarantine'):
            with self.subTest(bad_root=bad_root):
                with override_settings(QUARANTINE_ROOT=bad_root):
                    with self.assertRaises(QuarantineStorageError):
                        get_quarantine_root()

    def test_malformed_quarantine_root_is_rejected(self):
        for bad_root in (123, object(), 'bad\x00root'):
            with self.subTest(bad_root=bad_root):
                with override_settings(QUARANTINE_ROOT=bad_root):
                    with self.assertRaises(QuarantineStorageError):
                        get_quarantine_root()

    def test_configured_root_is_resolved(self):
        self.assertEqual(get_quarantine_root(), self.quarantine_root)


class PendingRegistrationTests(StoredFileServiceTestBase):

    def test_register_creates_pending_record_and_quarantine_file_only(self):
        data = b'synthetic-upload-bytes'
        with self.assertNoLogs('api.stored_file_service', level='DEBUG'):
            record = register_pending_stored_file(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                file_bytes=data,
                content_type=' IMAGE/PNG ',
                profile_owner=self.user,
                is_legacy=False,
            )

        self.assertIsInstance(record.id, uuid.UUID)
        self.assertEqual(record.category, StoredFile.CATEGORY_PROFILE_IMAGE)
        self.assertEqual(record.status, StoredFile.STATUS_PENDING)
        self.assertFalse(record.is_current)
        self.assertEqual(record.permanent_name, '')
        self.assertEqual(record.sha256, '')
        self.assertEqual(record.size_bytes, len(data))
        self.assertEqual(record.content_type, 'image/png')
        self.assertEqual(record.scan_engine, '')
        self.assertEqual(record.signature_version, '')
        self.assertIsNone(record.scan_attempted_at)
        self.assertIsNone(record.scan_started_at)
        self.assertIsNone(record.scanned_at)
        self.assertIsNone(record.promoted_at)
        self.assertEqual(record.scan_error, '')
        self.assertFalse(record.is_legacy)
        self.assertEqual(record.profile_owner_id, self.user.pk)
        self.assertIsNone(record.company_owner_id)
        self.assertIsNone(record.resume_owner_id)
        self.assertIsNotNone(record.created_at)
        self.assertIsNotNone(record.updated_at)

        prefix, token = record.quarantine_name.split('/')
        self.assertEqual(prefix, StoredFile.CATEGORY_PROFILE_IMAGE)
        self.assertRegex(token, r'^[0-9a-f]{32}$')
        quarantine_path = resolve_quarantine_path(record.quarantine_name)
        self.assertTrue(quarantine_path.is_file())
        self.assertEqual(quarantine_path.read_bytes(), data)
        self.assertIn(self.quarantine_root, quarantine_path.parents)

        # Nothing is written to permanent media storage during registration.
        self.assertEqual(list(self.media_root.rglob('*')), [])

    def test_register_supports_all_categories_and_owners(self):
        cases = (
            (
                StoredFile.CATEGORY_PROFILE_IMAGE,
                {'profile_owner': self.user},
                'profile_owner',
                self.user.pk,
            ),
            (
                StoredFile.CATEGORY_COMPANY_LOGO,
                {'company_owner': self.company},
                'company_owner',
                self.company.pk,
            ),
            (
                StoredFile.CATEGORY_RESUME,
                {'resume_owner': self.resume},
                'resume_owner',
                self.resume.pk,
            ),
        )

        for category, owner_kwargs, owner_field, owner_pk in cases:
            with self.subTest(category=category):
                record = register_pending_stored_file(
                    category,
                    file_bytes=b'bytes-for-' + category.encode('ascii'),
                    content_type='application/octet-stream',
                    is_legacy=True,
                    **owner_kwargs,
                )
                self.assertEqual(record.status, StoredFile.STATUS_PENDING)
                self.assertEqual(record.category, category)
                self.assertEqual(getattr(record, f'{owner_field}_id'), owner_pk)
                self.assertTrue(record.is_legacy)
                self.assertTrue(
                    resolve_quarantine_path(record.quarantine_name).is_file()
                )
                for other_field in (
                    'profile_owner',
                    'company_owner',
                    'resume_owner',
                ):
                    if other_field != owner_field:
                        self.assertIsNone(getattr(record, f'{other_field}_id'))

    def test_identical_content_gets_distinct_quarantine_names(self):
        data = b'identical-content'
        first = self._register_file(data=data)
        second = self._register_file(data=data)
        self.assertNotEqual(first.quarantine_name, second.quarantine_name)
        self.assertNotEqual(
            resolve_quarantine_path(first.quarantine_name),
            resolve_quarantine_path(second.quarantine_name),
        )

    def test_client_supplied_lifecycle_metadata_is_rejected(self):
        forbidden_metadata = (
            {'status': StoredFile.STATUS_CLEAN},
            {'status': StoredFile.STATUS_PENDING},
            {'sha256': 'a' * 64},
            {'scan_engine': 'fake-engine'},
            {'signature_version': 'fake-signatures'},
            {'permanent_name': 'profile_images/fake.png'},
            {'is_current': True},
            {'promoted_at': timezone.now()},
            {'scan_attempted_at': timezone.now()},
            {'scan_started_at': timezone.now()},
            {'scanned_at': timezone.now()},
            {'scan_error': 'fake_error'},
            {'id': uuid.uuid4()},
        )

        for metadata in forbidden_metadata:
            with self.subTest(metadata=metadata):
                with self.assertRaises(InvalidStoredFileInputError):
                    register_pending_stored_file(
                        StoredFile.CATEGORY_PROFILE_IMAGE,
                        file_bytes=b'synthetic-data',
                        content_type='image/png',
                        profile_owner=self.user,
                        **metadata,
                    )

        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._quarantine_files(), [])

    def test_invalid_registration_inputs_are_rejected_before_writing(self):
        invalid_cases = (
            {'category': 'unknown', 'file_bytes': b'data', 'profile_owner': self.user},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'', 'profile_owner': self.user},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': None, 'profile_owner': self.user},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': 'not-bytes', 'profile_owner': self.user},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': 123},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': 'text'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': 'a/b/c'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': '/type'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': 'type/'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': 'text/pl\nein'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'content_type': 'x' * 101},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'is_legacy': 'yes'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'is_legacy': 1},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data'},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'company_owner': self.company},
            {'category': StoredFile.CATEGORY_PROFILE_IMAGE, 'file_bytes': b'data', 'profile_owner': self.user, 'company_owner': self.company},
        )

        expected_exceptions = (
            InvalidStoredFileInputError,
            StoredFileOwnerError,
        )

        for case in invalid_cases:
            with self.subTest(case=case):
                kwargs = dict(case)
                category = kwargs.pop('category')
                with self.assertRaises(expected_exceptions):
                    register_pending_stored_file(category, **kwargs)

        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._quarantine_files(), [])

    def test_database_failure_cleans_up_quarantine_file(self):
        with patch.object(
            StoredFile.objects,
            'create',
            side_effect=RuntimeError('synthetic-database-detail'),
        ):
            with self.assertRaises(StoredFileRegistrationError) as context:
                self._register_file()

        self.assertNotIn('synthetic-database-detail', str(context.exception))
        self.assertNotIn(str(self.quarantine_root), str(context.exception))
        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._quarantine_files(), [])

    def test_partial_write_failure_cleans_up_quarantine_file(self):
        original_open = Path.open

        def broken_open(path_self, mode='r', *args, **kwargs):
            if mode == 'xb':
                handle = original_open(path_self, 'xb')

                class BrokenHandle:
                    def __enter__(self_inner):
                        return self_inner

                    def write(self_inner, data):
                        handle.write(data[:1])
                        handle.flush()
                        raise OSError('synthetic-partial-write-detail')

                    def __exit__(self_inner, exc_type, exc, tb):
                        handle.close()
                        return False

                return BrokenHandle()
            return original_open(path_self, mode, *args, **kwargs)

        with patch.object(Path, 'open', broken_open):
            with self.assertRaises(QuarantineStorageError) as context:
                self._register_file(data=b'full-content')

        self.assertNotIn('synthetic-partial-write-detail', str(context.exception))
        self.assertNotIn(str(self.quarantine_root), str(context.exception))
        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._quarantine_files(), [])

    def test_cleanup_failure_log_is_redacted(self):
        sentinel_name = 'profile_image/secret-token-123'

        with patch.object(
            service,
            'generate_quarantine_name',
            return_value=sentinel_name,
        ), patch.object(
            StoredFile.objects,
            'create',
            side_effect=RuntimeError('synthetic-database-detail'),
        ), patch.object(
            Path,
            'unlink',
            side_effect=OSError('synthetic-filesystem-detail'),
        ):
            with self.assertLogs('api.stored_file_service', level='WARNING') as captured:
                with self.assertRaises(StoredFileRegistrationError) as context:
                    self._register_file()

        logged_output = '\n'.join(captured.output)
        self.assertIn('<quarantine-file>', logged_output)
        self.assertNotIn(sentinel_name, logged_output)
        self.assertNotIn('secret-token-123', logged_output)
        self.assertNotIn(str(self.quarantine_root), logged_output)
        self.assertNotIn('synthetic-database-detail', logged_output)
        self.assertNotIn('synthetic-filesystem-detail', logged_output)
        self.assertNotIn('synthetic-database-detail', str(context.exception))
        self.assertNotIn('synthetic-filesystem-detail', str(context.exception))


class StatusTransitionTableTests(TestCase):

    def test_transition_table_matches_allowed_transitions(self):
        for current_status in ALL_STATUSES:
            for new_status in ALL_STATUSES:
                pair = (current_status, new_status)
                with self.subTest(current=current_status, new=new_status):
                    expected = pair in EXPECTED_ALLOWED_PAIRS
                    self.assertEqual(
                        is_status_transition_allowed(current_status, new_status),
                        expected,
                    )
                    self.assertEqual(
                        new_status in ALLOWED_TRANSITIONS[current_status],
                        expected,
                    )

    def test_transition_table_is_complete(self):
        self.assertEqual(
            set(ALLOWED_TRANSITIONS.keys()),
            set(ALL_STATUSES),
        )
        self.assertEqual(is_status_transition_allowed('unknown', 'scanning'), False)
        self.assertEqual(is_status_transition_allowed('pending', 'unknown'), False)


class AllowedTransitionTests(StoredFileServiceTestBase):

    def test_pending_to_scanning(self):
        record = self._make_record(StoredFile.STATUS_PENDING)
        before = timezone.now()
        updated = mark_scanning(record)
        after = timezone.now()

        self.assertEqual(updated.status, StoredFile.STATUS_SCANNING)
        self.assertIsNotNone(updated.scan_attempted_at)
        self.assertIsNotNone(updated.scan_started_at)
        self.assertEqual(updated.scan_attempted_at, updated.scan_started_at)
        self.assertGreaterEqual(updated.scan_attempted_at, before)
        self.assertLessEqual(updated.scan_attempted_at, after)
        self.assertEqual(updated.scan_error, '')
        self.assertIsNone(updated.scanned_at)

        refreshed = StoredFile.objects.get(pk=record.pk)
        self.assertEqual(refreshed.status, StoredFile.STATUS_SCANNING)

    def test_pending_to_failed(self):
        record = self._make_record(StoredFile.STATUS_PENDING)
        updated = mark_scan_failed(record, 'quarantine_file_invalid')

        self.assertEqual(updated.status, StoredFile.STATUS_FAILED)
        self.assertEqual(updated.scan_error, 'quarantine_file_invalid')
        self.assertIsNone(updated.scan_attempted_at)
        self.assertIsNone(updated.scan_started_at)
        self.assertIsNone(updated.scanned_at)
        self.assertEqual(StoredFile.objects.get(pk=record.pk).status, StoredFile.STATUS_FAILED)

    def test_scanning_to_failed(self):
        record = self._make_record(StoredFile.STATUS_SCANNING)
        started_at = record.scan_started_at
        updated = mark_scan_failed(record, 'scanner_timeout')

        self.assertEqual(updated.status, StoredFile.STATUS_FAILED)
        self.assertEqual(updated.scan_error, 'scanner_timeout')
        self.assertEqual(updated.scan_started_at, started_at)
        self.assertEqual(updated.scan_attempted_at, started_at)
        self.assertIsNone(updated.scanned_at)

    def test_scanning_to_rejected(self):
        record = self._make_record(StoredFile.STATUS_SCANNING)
        before = timezone.now()
        updated = mark_scan_rejected(record, 'malware_signature_match')
        after = timezone.now()

        self.assertEqual(updated.status, StoredFile.STATUS_REJECTED)
        self.assertEqual(updated.scan_error, 'malware_signature_match')
        self.assertIsNotNone(updated.scanned_at)
        self.assertGreaterEqual(updated.scanned_at, before)
        self.assertLessEqual(updated.scanned_at, after)
        self.assertEqual(updated.scan_started_at, record.scan_started_at)

    def test_scanning_to_clean_requires_verified_hash_and_metadata(self):
        record = self._make_record(StoredFile.STATUS_SCANNING)
        path = resolve_quarantine_path(record.quarantine_name)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()

        before = timezone.now()
        updated = _complete_verified_clean_scan(
            record,
            verified_sha256=digest.upper(),
            scan_engine='synthetic-engine',
            signature_version='synthetic-signatures-1',
        )
        after = timezone.now()

        self.assertEqual(updated.status, StoredFile.STATUS_CLEAN)
        self.assertEqual(updated.sha256, digest)
        self.assertEqual(updated.scan_engine, 'synthetic-engine')
        self.assertEqual(updated.signature_version, 'synthetic-signatures-1')
        self.assertIsNotNone(updated.scanned_at)
        self.assertGreaterEqual(updated.scanned_at, before)
        self.assertLessEqual(updated.scanned_at, after)
        self.assertEqual(updated.scan_error, '')
        # Promotion to permanent media is not part of this stage.
        self.assertEqual(updated.permanent_name, '')
        self.assertFalse(updated.is_current)
        self.assertIsNone(updated.promoted_at)
        self.assertTrue(path.is_file())

    def test_failed_to_pending_retry_from_pending_failure(self):
        record = mark_scan_failed(
            self._make_record(StoredFile.STATUS_PENDING),
            'temporary_scanner_error',
        )
        retried = retry_failed_scan(record)

        self.assertEqual(retried.status, StoredFile.STATUS_PENDING)
        self.assertEqual(retried.scan_error, '')
        self.assertIsNone(retried.scan_attempted_at)
        self.assertIsNone(retried.scan_started_at)
        self.assertIsNone(retried.scanned_at)
        self.assertEqual(retried.sha256, '')
        self.assertEqual(retried.scan_engine, '')
        self.assertEqual(retried.signature_version, '')
        self.assertEqual(retried.permanent_name, '')
        self.assertFalse(retried.is_current)
        self.assertIsNone(retried.promoted_at)
        self.assertTrue(
            resolve_quarantine_path(retried.quarantine_name).is_file()
        )

    def test_failed_to_pending_retry_from_scanning_failure_resets_metadata(self):
        record = self._make_record(
            StoredFile.STATUS_FAILED,
            failed_from_scanning=True,
        )
        StoredFile.objects.filter(pk=record.pk).update(
            sha256='a' * 64,
            scan_engine='previous-engine',
            signature_version='previous-signatures',
            scanned_at=timezone.now(),
        )
        record.refresh_from_db()

        retried = retry_failed_scan(record)

        self.assertEqual(retried.status, StoredFile.STATUS_PENDING)
        self.assertEqual(retried.sha256, '')
        self.assertEqual(retried.scan_engine, '')
        self.assertEqual(retried.signature_version, '')
        self.assertIsNone(retried.scan_attempted_at)
        self.assertIsNone(retried.scan_started_at)
        self.assertIsNone(retried.scanned_at)
        self.assertEqual(retried.scan_error, '')
        self.assertEqual(retried.size_bytes, len(b'synthetic-file-bytes'))
        self.assertIsNone(retried.promoted_at)
        self.assertEqual(retried.permanent_name, '')
        self.assertFalse(retried.is_current)


class ForbiddenTransitionTests(StoredFileServiceTestBase):

    def test_mark_scanning_only_allows_pending(self):
        for status in ALL_STATUSES:
            if status == StoredFile.STATUS_PENDING:
                continue
            with self.subTest(status=status):
                record = self._make_record(status)
                with self.assertRaises(StoredFileStateError):
                    mark_scanning(record)
                self.assertEqual(
                    StoredFile.objects.get(pk=record.pk).status,
                    status,
                )

    def test_mark_scan_failed_only_allows_pending_and_scanning(self):
        for status in ALL_STATUSES:
            if status in (StoredFile.STATUS_PENDING, StoredFile.STATUS_SCANNING):
                continue
            with self.subTest(status=status):
                record = self._make_record(status)
                with self.assertRaises(StoredFileStateError):
                    mark_scan_failed(record, 'safe_error')
                self.assertEqual(
                    StoredFile.objects.get(pk=record.pk).status,
                    status,
                )

    def test_mark_scan_rejected_only_allows_scanning(self):
        for status in ALL_STATUSES:
            if status == StoredFile.STATUS_SCANNING:
                continue
            with self.subTest(status=status):
                record = self._make_record(status)
                with self.assertRaises(StoredFileStateError):
                    mark_scan_rejected(record, 'safe_error')
                self.assertEqual(
                    StoredFile.objects.get(pk=record.pk).status,
                    status,
                )

    def test_retry_failed_scan_only_allows_failed(self):
        for status in ALL_STATUSES:
            if status == StoredFile.STATUS_FAILED:
                continue
            with self.subTest(status=status):
                record = self._make_record(status)
                with self.assertRaises(StoredFileStateError):
                    retry_failed_scan(record)
                self.assertEqual(
                    StoredFile.objects.get(pk=record.pk).status,
                    status,
                )

    def test_verified_clean_hook_only_allows_scanning(self):
        for status in ALL_STATUSES:
            if status == StoredFile.STATUS_SCANNING:
                continue
            with self.subTest(status=status):
                record = self._make_record(status)
                path = resolve_quarantine_path(record.quarantine_name)
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                with self.assertRaises(StoredFileStateError):
                    _complete_verified_clean_scan(
                        record,
                        verified_sha256=digest,
                        scan_engine='synthetic-engine',
                        signature_version='synthetic-signatures-1',
                    )
                self.assertEqual(
                    StoredFile.objects.get(pk=record.pk).status,
                    status,
                )

    def test_clean_and_rejected_are_terminal(self):
        clean_record = self._make_record(StoredFile.STATUS_CLEAN)
        rejected_record = self._make_record(StoredFile.STATUS_REJECTED)

        for record in (clean_record, rejected_record):
            WithOperations = (
                ('scan', lambda: mark_scanning(record)),
                ('fail', lambda: mark_scan_failed(record, 'safe_error')),
                ('reject', lambda: mark_scan_rejected(record, 'safe_error')),
                ('retry', lambda: retry_failed_scan(record)),
            )
            for operation_name, operation in WithOperations:
                with self.subTest(status=record.status, operation=operation_name):
                    with self.assertRaises(StoredFileStateError):
                        operation()
                    self.assertEqual(
                        StoredFile.objects.get(pk=record.pk).status,
                        record.status,
                    )

    def test_unknown_or_missing_record_is_rejected(self):
        with self.assertRaises(InvalidStoredFileInputError):
            mark_scanning(None)

        unsaved = StoredFile(
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
            profile_owner=self.user,
            quarantine_name=generate_quarantine_name(StoredFile.CATEGORY_PROFILE_IMAGE),
            size_bytes=12,
            content_type="image/png",
        )
        with self.assertRaises(StoredFileNotFoundError):
            mark_scanning(unsaved)

        record = self._make_record(StoredFile.STATUS_PENDING)
        deleted_pk = record.pk
        record.delete()
        record.pk = deleted_pk
        with self.assertRaises(StoredFileNotFoundError):
            mark_scanning(record)

    def test_general_transition_cannot_mark_clean_without_trusted_promotion(self):
        record = self._make_record(StoredFile.STATUS_SCANNING)
        with self.assertRaises(StoredFilePromotionError):
            _apply_transition(record, StoredFile.STATUS_CLEAN)

        record.refresh_from_db()
        self.assertEqual(record.status, StoredFile.STATUS_SCANNING)

    def test_retry_failed_scan_rejects_missing_quarantine_file_or_promoted_record(self):
        record = self._make_record(StoredFile.STATUS_FAILED)
        quarantine_path = resolve_quarantine_path(record.quarantine_name)
        quarantine_path.unlink()
        with self.assertRaises(StoredFileRetryError):
            retry_failed_scan(record)

        promoted = self._make_record(StoredFile.STATUS_FAILED)
        StoredFile.objects.filter(pk=promoted.pk).update(
            is_current=True,
            permanent_name="profile_images/already-promoted.png",
        )
        promoted.refresh_from_db()
        with self.assertRaises(StoredFileRetryError):
            retry_failed_scan(promoted)
