import io
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from . import legacy_media_service as legacy_service
from .file_serving import StoredFileUnavailable, verify_current_clean_stored_file
from .models import Company, JobSeeker, Resume, StoredFile
from .serializers import (
    CANONICAL_UPLOAD_CONTENT_TYPES,
    MAX_IMAGE_SIZE_BYTES,
)
from .stored_file_service import StoredFileServiceError, resolve_quarantine_path
from .tests import PDF_CONTENT, PNG_CONTENT, make_docx_content


User = get_user_model()


class LegacyMediaRegistrationTestBase(TestCase):
    def setUp(self):
        super().setUp()

        self._temp_dir = tempfile.TemporaryDirectory(
            prefix='jobentry-legacy-media-test-'
        )
        self.addCleanup(self._temp_dir.cleanup)

        base = Path(self._temp_dir.name)
        self.media_root = (base / 'media').resolve()
        self.quarantine_root = (base / 'quarantine').resolve()
        self.upload_temp = (base / 'uploads').resolve()
        self.media_root.mkdir()
        self.quarantine_root.mkdir()
        self.upload_temp.mkdir()

        settings_override = override_settings(
            MEDIA_ROOT=str(self.media_root),
            MEDIA_URL=None,
            QUARANTINE_ROOT=str(self.quarantine_root),
            FILE_UPLOAD_TEMP_DIR=str(self.upload_temp),
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)

    def _write_media(self, relative_name, content):
        path = self.media_root / relative_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return relative_name

    def _create_user(self, suffix='one', *, profile_image=None):
        user = User.objects.create_user(
            email=f'legacy-{suffix}@example.test',
            username=f'legacy_{suffix}',
            password='SyntheticLegacyPass123!',
            full_name=f'Legacy User {suffix}',
        )
        if profile_image is not None:
            user.profile_image = profile_image
            user.save(update_fields=['profile_image'])
        return user

    def _create_seeker(self, user, suffix='one'):
        return JobSeeker.objects.create(
            user=user,
            full_name=f'Legacy Seeker {suffix}',
        )

    def _create_company(self, name='Legacy Company', *, logo=None):
        company = Company.objects.create(company_name=name)
        if logo is not None:
            company.logo = logo
            company.save(update_fields=['logo'])
        return company

    def _create_resume(self, seeker, title='Legacy Resume', *, file_path):
        return Resume.objects.create(
            seeker=seeker,
            resume_title=title,
            file_path=file_path,
        )

    def _snapshot_tree(self, root):
        snapshot = []
        for path in sorted(root.rglob('*')):
            relative = path.relative_to(root).as_posix()
            if path.is_dir():
                snapshot.append(('dir', relative))
            else:
                stat_result = path.stat()
                snapshot.append(
                    (
                        'file',
                        relative,
                        stat_result.st_size,
                        stat_result.st_mtime_ns,
                    )
                )
        return snapshot

    def _quarantine_files(self):
        return sorted(
            path.relative_to(self.quarantine_root).as_posix()
            for path in self.quarantine_root.rglob('*')
            if path.is_file()
        )

    def _stored_file_snapshot(self, record):
        return (
            record.pk,
            record.category,
            record.profile_owner_id,
            record.company_owner_id,
            record.resume_owner_id,
            record.is_current,
            record.is_legacy,
            record.quarantine_name,
            record.permanent_name,
            record.status,
            record.sha256,
            record.size_bytes,
            record.content_type,
            record.scan_engine,
            record.signature_version,
            record.scan_attempted_at,
            record.scan_started_at,
            record.scanned_at,
            record.promoted_at,
            record.scan_error,
        )

    def _run_command(self, *args):
        output = io.StringIO()
        call_command(
            'register_legacy_media',
            *args,
            stdout=output,
        )
        return output.getvalue()


class LegacyMediaDryRunAndConfirmationTests(LegacyMediaRegistrationTestBase):
    def _create_valid_legacy_media(self):
        profile_name = self._write_media(
            'profile_images/legacy-profile.png',
            PNG_CONTENT,
        )
        user = self._create_user('dry', profile_image=profile_name)
        seeker = self._create_seeker(user, 'dry')

        logo_name = self._write_media(
            'company_logos/legacy-logo.png',
            PNG_CONTENT,
        )
        company = self._create_company('Dry Company', logo=logo_name)

        resume_name = self._write_media(
            'resumes/legacy-resume.pdf',
            PDF_CONTENT,
        )
        resume = self._create_resume(seeker, 'Dry Resume', file_path=resume_name)
        return user, company, resume, seeker

    def test_dry_run_is_strictly_read_only_and_redacts_paths(self):
        user, company, resume, seeker = self._create_valid_legacy_media()

        media_before = self._snapshot_tree(self.media_root)
        quarantine_before = self._snapshot_tree(self.quarantine_root)
        owner_fields_before = (
            user.profile_image.name,
            company.logo.name,
            resume.file_path.name,
        )

        output = self._run_command('--dry-run')

        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._snapshot_tree(self.media_root), media_before)
        self.assertEqual(
            self._snapshot_tree(self.quarantine_root),
            quarantine_before,
        )
        self.assertEqual(self._quarantine_files(), [])

        user.refresh_from_db()
        company.refresh_from_db()
        resume.refresh_from_db()
        self.assertEqual(
            (
                user.profile_image.name,
                company.logo.name,
                resume.file_path.name,
            ),
            owner_fields_before,
        )

        self.assertIn('Mode: --dry-run', output)
        self.assertIn('outcome=would_register', output)
        self.assertIn('would_register: 3', output)
        self.assertIn('dry-run only', output)

        for secret in (
            'legacy-profile.png',
            'legacy-logo.png',
            'legacy-resume.pdf',
            str(self.media_root),
            str(self.quarantine_root),
        ):
            self.assertNotIn(secret, output)

    def test_apply_requires_apply_confirm_and_rejects_invalid_flag_combinations(self):
        profile_name = self._write_media(
            'profile_images/confirmation.png',
            PNG_CONTENT,
        )
        self._create_user('confirm', profile_image=profile_name)

        media_before = self._snapshot_tree(self.media_root)
        quarantine_before = self._snapshot_tree(self.quarantine_root)

        invalid_arguments = (
            (),
            ('--apply',),
            ('--dry-run', '--apply'),
            ('--dry-run', '--confirm'),
        )

        for arguments in invalid_arguments:
            with self.subTest(arguments=arguments):
                with self.assertRaises(CommandError):
                    self._run_command(*arguments)

        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._snapshot_tree(self.media_root), media_before)
        self.assertEqual(
            self._snapshot_tree(self.quarantine_root),
            quarantine_before,
        )
        self.assertEqual(self._quarantine_files(), [])


class LegacyMediaApplyTests(LegacyMediaRegistrationTestBase):
    def test_apply_registers_pending_non_current_records_for_all_categories(self):
        profile_name = self._write_media(
            'profile_images/apply-profile.png',
            PNG_CONTENT,
        )
        user = self._create_user('apply', profile_image=profile_name)
        seeker = self._create_seeker(user, 'apply')

        logo_name = self._write_media(
            'company_logos/apply-logo.png',
            PNG_CONTENT,
        )
        company = self._create_company('Apply Company', logo=logo_name)

        resume_name = self._write_media(
            'resumes/apply-resume.pdf',
            PDF_CONTENT,
        )
        resume = self._create_resume(seeker, 'Apply Resume', file_path=resume_name)

        media_before = self._snapshot_tree(self.media_root)
        output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 3)
        expected = (
            (
                StoredFile.CATEGORY_PROFILE_IMAGE,
                'profile_owner',
                user,
                PNG_CONTENT,
                'profile_image/',
                '.png',
            ),
            (
                StoredFile.CATEGORY_COMPANY_LOGO,
                'company_owner',
                company,
                PNG_CONTENT,
                'company_logo/',
                '.png',
            ),
            (
                StoredFile.CATEGORY_RESUME,
                'resume_owner',
                resume,
                PDF_CONTENT,
                'resume/',
                '.pdf',
            ),
        )

        for category, owner_field, owner, content, prefix, extension in expected:
            with self.subTest(category=category):
                record = StoredFile.objects.get(
                    category=category,
                    **{owner_field: owner},
                )
                self.assertTrue(record.is_legacy)
                self.assertFalse(record.is_current)
                self.assertEqual(record.status, StoredFile.STATUS_PENDING)
                self.assertEqual(record.permanent_name, '')
                self.assertEqual(record.sha256, '')
                self.assertEqual(record.scan_engine, '')
                self.assertEqual(record.signature_version, '')
                self.assertIsNone(record.promoted_at)
                self.assertEqual(record.size_bytes, len(content))
                self.assertEqual(
                    record.content_type,
                    CANONICAL_UPLOAD_CONTENT_TYPES[extension],
                )
                self.assertIn(prefix, record.quarantine_name)
                self.assertNotIn('apply-profile', record.quarantine_name)
                self.assertNotIn('apply-logo', record.quarantine_name)
                self.assertNotIn('apply-resume', record.quarantine_name)

                quarantine_path = resolve_quarantine_path(
                    record.quarantine_name
                )
                self.assertTrue(quarantine_path.is_file())
                self.assertEqual(quarantine_path.read_bytes(), content)

        self.assertEqual(self._snapshot_tree(self.media_root), media_before)
        self.assertEqual(len(self._quarantine_files()), 3)

        for owner, category in (
            (user, StoredFile.CATEGORY_PROFILE_IMAGE),
            (company, StoredFile.CATEGORY_COMPANY_LOGO),
            (resume, StoredFile.CATEGORY_RESUME),
        ):
            with self.assertRaises(StoredFileUnavailable):
                verify_current_clean_stored_file(
                    owner,
                    category,
                    getattr(
                        owner,
                        {
                            StoredFile.CATEGORY_PROFILE_IMAGE: 'profile_image',
                            StoredFile.CATEGORY_COMPANY_LOGO: 'logo',
                            StoredFile.CATEGORY_RESUME: 'file_path',
                        }[category],
                    ),
                )

        logo_response = self.client.get(
            f'/api/companies/{company.company_id}/logo/'
        )
        self.assertEqual(logo_response.status_code, 404)

        self.assertIn('registered: 3', output)
        self.assertIn('pending only', output)
        for secret in (
            'apply-profile.png',
            'apply-logo.png',
            'apply-resume.pdf',
            str(self.media_root),
            str(self.quarantine_root),
        ):
            self.assertNotIn(secret, output)

    def test_apply_is_idempotent_and_does_not_create_duplicates(self):
        logo_name = self._write_media(
            'company_logos/idempotent-logo.png',
            PNG_CONTENT,
        )
        company = self._create_company('Idempotent Company', logo=logo_name)

        first_output = self._run_command('--apply', '--confirm')
        self.assertIn('registered: 1', first_output)
        self.assertEqual(StoredFile.objects.count(), 1)

        record = StoredFile.objects.get()
        snapshot = self._stored_file_snapshot(record)
        media_before = self._snapshot_tree(self.media_root)
        quarantine_files_before = self._quarantine_files()

        second_output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 1)
        record.refresh_from_db()
        self.assertEqual(self._stored_file_snapshot(record), snapshot)
        self.assertEqual(self._snapshot_tree(self.media_root), media_before)
        self.assertEqual(self._quarantine_files(), quarantine_files_before)
        self.assertIn('outcome=already_registered', second_output)
        self.assertIn('already_registered: 1', second_output)
        self.assertNotIn('  registered: 1', second_output)

    def test_existing_legacy_record_is_never_overwritten(self):
        profile_name = self._write_media(
            'profile_images/existing-legacy.png',
            PNG_CONTENT,
        )
        user = self._create_user('existing', profile_image=profile_name)
        existing = StoredFile.objects.create(
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
            profile_owner=user,
            status=StoredFile.STATUS_FAILED,
            is_legacy=True,
            is_current=False,
            scan_error='existing_error_code',
            size_bytes=123,
        )
        snapshot = self._stored_file_snapshot(existing)

        output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 1)
        existing.refresh_from_db()
        self.assertEqual(self._stored_file_snapshot(existing), snapshot)
        self.assertEqual(self._quarantine_files(), [])
        self.assertIn('outcome=already_registered', output)

    def test_existing_current_record_blocks_new_legacy_registration(self):
        profile_name = self._write_media(
            'profile_images/current-conflict.png',
            PNG_CONTENT,
        )
        user = self._create_user('conflict', profile_image=profile_name)
        existing = StoredFile.objects.create(
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
            profile_owner=user,
            status=StoredFile.STATUS_CLEAN,
            is_current=True,
            permanent_name='profile_images/already-managed.png',
        )
        snapshot = self._stored_file_snapshot(existing)

        output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 1)
        existing.refresh_from_db()
        self.assertEqual(self._stored_file_snapshot(existing), snapshot)
        self.assertEqual(self._quarantine_files(), [])
        self.assertIn('outcome=existing_conflict', output)

    def test_docx_legacy_resume_is_validated_and_registered_pending(self):
        docx_content = make_docx_content()
        profile_name = self._write_media(
            'profile_images/docx-owner.png',
            PNG_CONTENT,
        )
        user = self._create_user('docx', profile_image=profile_name)
        seeker = self._create_seeker(user, 'docx')
        resume_name = self._write_media(
            'resumes/legacy-resume.docx',
            docx_content,
        )
        resume = self._create_resume(seeker, 'DOCX Resume', file_path=resume_name)

        output = self._run_command('--apply', '--confirm')

        self.assertIn('registered: 2', output)
        record = StoredFile.objects.get(
            category=StoredFile.CATEGORY_RESUME,
            resume_owner=resume,
        )
        self.assertEqual(record.status, StoredFile.STATUS_PENDING)
        self.assertTrue(record.is_legacy)
        self.assertFalse(record.is_current)
        self.assertEqual(
            record.content_type,
            CANONICAL_UPLOAD_CONTENT_TYPES['.docx'],
        )
        self.assertEqual(
            resolve_quarantine_path(record.quarantine_name).read_bytes(),
            docx_content,
        )


class LegacyMediaSafetyTests(LegacyMediaRegistrationTestBase):
    def test_invalid_candidates_are_reported_redacted_and_valid_candidate_continues(self):
        valid_logo_name = self._write_media(
            'company_logos/valid-continue.png',
            PNG_CONTENT,
        )
        valid_company = self._create_company(
            'Valid Continue Company',
            logo=valid_logo_name,
        )

        self._create_user(
            'missing',
            profile_image='profile_images/missing-file.png',
        )

        unreadable_name = self._write_media(
            'company_logos/unreadable-file.png',
            PNG_CONTENT,
        )
        unreadable_company = self._create_company(
            'Unreadable Company',
            logo=unreadable_name,
        )

        invalid_resume_name = self._write_media(
            'resumes/invalid-content.pdf',
            b'not a valid pdf',
        )
        invalid_user = self._create_user('invalidresume')
        invalid_seeker = self._create_seeker(invalid_user, 'invalid')
        invalid_resume = self._create_resume(
            invalid_seeker,
            'Invalid Resume',
            file_path=invalid_resume_name,
        )

        oversized_name = self._write_media(
            'company_logos/oversized-file.png',
            PNG_CONTENT + (b'\x00' * MAX_IMAGE_SIZE_BYTES),
        )
        oversized_company = self._create_company(
            'Oversized Company',
            logo=oversized_name,
        )

        unsupported_name = self._write_media(
            'profile_images/unsupported-file.txt',
            b'plain text',
        )
        unsupported_user = self._create_user(
            'unsupported',
            profile_image=unsupported_name,
        )

        unsafe_user = self._create_user(
            'unsafe',
            profile_image='../outside-media.png',
        )

        original_read = legacy_service._read_source_bytes

        def fake_read(source_name, max_bytes):
            if source_name == unreadable_name:
                raise legacy_service._UnreadableLegacyFile()
            return original_read(source_name, max_bytes)

        with patch(
            'api.legacy_media_service._read_source_bytes',
            side_effect=fake_read,
        ):
            output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 1)
        registered = StoredFile.objects.get()
        self.assertEqual(registered.company_owner, valid_company)

        for owner_field, owner in (
            ('company_owner', unreadable_company),
            ('resume_owner', invalid_resume),
            ('company_owner', oversized_company),
        ):
            self.assertFalse(
                StoredFile.objects.filter(
                    **{owner_field: owner},
                ).exists()
            )

        for user in (invalid_user, unsupported_user, unsafe_user):
            self.assertFalse(
                StoredFile.objects.filter(profile_owner=user).exists()
            )

        for expected_outcome in (
            'missing_file',
            'unreadable_file',
            'invalid_content',
            'oversized',
            'unsupported_format',
            'unsafe_reference',
        ):
            self.assertIn(f'outcome={expected_outcome}', output)

        self.assertIn('registered: 1', output)
        self.assertIn('Duplicate content candidates: 0', output)

        for secret in (
            'valid-continue.png',
            'missing-file.png',
            'unreadable-file.png',
            'invalid-content.pdf',
            'oversized-file.png',
            'unsupported-file.txt',
            '../outside-media.png',
            str(self.media_root),
            str(self.quarantine_root),
        ):
            self.assertNotIn(secret, output)

    def test_ambiguous_shared_reference_is_skipped(self):
        shared_name = self._write_media(
            'resumes/shared-legacy-resume.pdf',
            PDF_CONTENT,
        )
        user = self._create_user('shared')
        seeker = self._create_seeker(user, 'shared')
        first = self._create_resume(
            seeker,
            'Shared Resume One',
            file_path=shared_name,
        )
        second = self._create_resume(
            seeker,
            'Shared Resume Two',
            file_path=shared_name,
        )

        media_before = self._snapshot_tree(self.media_root)
        output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 0)
        self.assertEqual(self._quarantine_files(), [])
        self.assertEqual(self._snapshot_tree(self.media_root), media_before)
        self.assertEqual(output.count('outcome=ambiguous_reference'), 2)
        self.assertIn('ambiguous_reference: 2', output)
        self.assertNotIn('shared-legacy-resume.pdf', output)

    def test_duplicate_content_is_detected_but_owners_get_separate_copies(self):
        first_name = self._write_media(
            'profile_images/duplicate-first.png',
            PNG_CONTENT,
        )
        second_name = self._write_media(
            'profile_images/duplicate-second.png',
            PNG_CONTENT,
        )
        first_user = self._create_user('dupfirst', profile_image=first_name)
        second_user = self._create_user('dupsecond', profile_image=second_name)

        output = self._run_command('--apply', '--confirm')

        self.assertEqual(StoredFile.objects.count(), 2)
        first_record = StoredFile.objects.get(profile_owner=first_user)
        second_record = StoredFile.objects.get(profile_owner=second_user)

        self.assertNotEqual(
            first_record.quarantine_name,
            second_record.quarantine_name,
        )
        self.assertNotEqual(first_record.pk, second_record.pk)
        self.assertTrue(first_record.is_legacy)
        self.assertTrue(second_record.is_legacy)
        self.assertFalse(first_record.is_current)
        self.assertFalse(second_record.is_current)
        self.assertEqual(first_record.status, StoredFile.STATUS_PENDING)
        self.assertEqual(second_record.status, StoredFile.STATUS_PENDING)

        first_copy = resolve_quarantine_path(first_record.quarantine_name)
        second_copy = resolve_quarantine_path(second_record.quarantine_name)
        self.assertNotEqual(first_copy, second_copy)
        self.assertEqual(first_copy.read_bytes(), PNG_CONTENT)
        self.assertEqual(second_copy.read_bytes(), PNG_CONTENT)

        self.assertEqual(output.count('duplicate_content=yes'), 2)
        self.assertIn('Duplicate content candidates: 2', output)
        self.assertNotIn('duplicate-first.png', output)
        self.assertNotIn('duplicate-second.png', output)

    def test_post_registration_integrity_failure_cleans_only_new_record_and_copy(self):
        first_name = self._write_media(
            'profile_images/integrity-first.png',
            PNG_CONTENT,
        )
        second_name = self._write_media(
            'profile_images/integrity-second.png',
            PNG_CONTENT,
        )
        first_user = self._create_user('integrityfirst', profile_image=first_name)
        second_user = self._create_user('integritysecond', profile_image=second_name)

        original_verify = legacy_service._verify_quarantine_copy
        calls = {'count': 0}

        def fake_verify(quarantine_name, *, expected_sha256, expected_size):
            calls['count'] += 1
            if calls['count'] == 1:
                raise legacy_service.LegacyMediaRegistrationError()
            return original_verify(
                quarantine_name,
                expected_sha256=expected_sha256,
                expected_size=expected_size,
            )

        media_before = self._snapshot_tree(self.media_root)
        output = io.StringIO()

        with patch(
            'api.legacy_media_service._verify_quarantine_copy',
            side_effect=fake_verify,
        ):
            with self.assertLogs('api.legacy_media_service', level='WARNING') as logs:
                with self.assertRaises(CommandError):
                    call_command(
                        'register_legacy_media',
                        '--apply',
                        '--confirm',
                        stdout=output,
                    )

        self.assertEqual(StoredFile.objects.count(), 1)
        remaining = StoredFile.objects.get()
        self.assertEqual(remaining.profile_owner, second_user)
        self.assertFalse(
            StoredFile.objects.filter(profile_owner=first_user).exists()
        )

        self.assertEqual(len(self._quarantine_files()), 1)
        remaining_path = resolve_quarantine_path(remaining.quarantine_name)
        self.assertEqual(remaining_path.read_bytes(), PNG_CONTENT)
        self.assertEqual(self._snapshot_tree(self.media_root), media_before)

        report = output.getvalue()
        self.assertIn('registration_failed: 1', report)
        self.assertIn('registered: 1', report)

        combined_output = report + '\n'.join(logs.output)
        for secret in (
            'integrity-first.png',
            'integrity-second.png',
            str(self.media_root),
            str(self.quarantine_root),
            remaining.quarantine_name,
        ):
            self.assertNotIn(secret, combined_output)

    def test_registration_failure_continues_to_next_candidate(self):
        first_name = self._write_media(
            'profile_images/registration-failure-first.png',
            PNG_CONTENT,
        )
        second_name = self._write_media(
            'profile_images/registration-failure-second.png',
            PNG_CONTENT,
        )
        first_user = self._create_user(
            'regfailfirst',
            profile_image=first_name,
        )
        second_user = self._create_user(
            'regfailsecond',
            profile_image=second_name,
        )

        original_register = legacy_service.register_pending_stored_file
        calls = {'count': 0}

        def fake_register(*args, **kwargs):
            calls['count'] += 1
            if calls['count'] == 1:
                raise StoredFileServiceError('synthetic registration failure')
            return original_register(*args, **kwargs)

        output = io.StringIO()

        with patch(
            'api.legacy_media_service.register_pending_stored_file',
            side_effect=fake_register,
        ):
            with self.assertLogs(
                'api.legacy_media_service',
                level='WARNING',
            ) as logs:
                with self.assertRaises(CommandError):
                    call_command(
                        'register_legacy_media',
                        '--apply',
                        '--confirm',
                        stdout=output,
                    )

        self.assertEqual(StoredFile.objects.count(), 1)
        self.assertEqual(StoredFile.objects.get().profile_owner, second_user)
        self.assertFalse(
            StoredFile.objects.filter(profile_owner=first_user).exists()
        )
        self.assertEqual(len(self._quarantine_files()), 1)
        combined_output = output.getvalue() + '\n'.join(logs.output)
        self.assertIn('registration_failed: 1', output.getvalue())
        self.assertNotIn('synthetic registration failure', combined_output)
        self.assertNotIn(
            'registration-failure-first.png',
            combined_output,
        )
        self.assertNotIn(
            'registration-failure-second.png',
            combined_output,
        )
        self.assertNotIn(str(self.media_root), combined_output)
        self.assertNotIn(str(self.quarantine_root), combined_output)
