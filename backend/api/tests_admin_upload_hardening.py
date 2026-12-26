import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .file_scanner import DeterministicTestScanner, scan_stored_file
from .models import Company, JobSeeker, Resume, StoredFile
from .stored_file_service import (
    mark_scan_failed,
    mark_scan_rejected,
    mark_scanning,
    promote_clean_stored_file,
    register_pending_stored_file,
    resolve_quarantine_path,
)
from .tests import PNG_CONTENT


User = get_user_model()


class AdminHardeningTestBase(TestCase):
    def setUp(self):
        super().setUp()

        self._temp_dir = tempfile.TemporaryDirectory(
            prefix='jobentry-admin-hardening-test-'
        )
        self.addCleanup(self._temp_dir.cleanup)

        base = Path(self._temp_dir.name)
        self.media_root = (base / 'media').resolve()
        self.quarantine_root = (base / 'quarantine').resolve()
        self.upload_temp = (base / 'uploads').resolve()
        self.media_root.mkdir()
        self.quarantine_root.mkdir()
        self.upload_temp.mkdir()

        self.settings_override = override_settings(
            MEDIA_ROOT=str(self.media_root),
            QUARANTINE_ROOT=str(self.quarantine_root),
            FILE_UPLOAD_TEMP_DIR=str(self.upload_temp),
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.admin_user = User.objects.create_superuser(
            email='admin-hardening@example.test',
            username='admin_hardening',
            password='SyntheticAdminPass123!',
        )
        self.target_user = User.objects.create_user(
            email='admin-target@example.test',
            username='admin_target',
            password='SyntheticUserPass123!',
            full_name='Original Name',
            role=User.ROLE_JOB_SEEKER,
            status=User.STATUS_ACTIVE,
        )
        self.seeker = JobSeeker.objects.create(
            user=self.target_user,
            full_name='Original Name',
        )
        self.company = Company.objects.create(
            company_name='Original Company',
        )
        self.resume = Resume.objects.create(
            seeker=self.seeker,
            resume_title='Original Resume',
            file_path='',
        )

        self.client.force_login(self.admin_user)

    def _media_files(self):
        return [
            path
            for path in self.media_root.rglob('*')
            if path.is_file()
        ]

    def _valid_image_upload(self, name='admin-upload.png'):
        return SimpleUploadedFile(
            name,
            PNG_CONTENT,
            content_type='image/png',
        )


class AdminUploadFieldLockdownTests(AdminHardeningTestBase):
    def test_admin_forms_do_not_expose_file_upload_fields(self):
        cases = (
            (
                reverse('admin:api_user_change', args=[self.target_user.pk]),
                'profile_image',
            ),
            (
                reverse('admin:api_user_add'),
                'profile_image',
            ),
            (
                reverse('admin:api_company_change', args=[self.company.pk]),
                'logo',
            ),
            (
                reverse('admin:api_company_add'),
                'logo',
            ),
            (
                reverse('admin:api_resume_change', args=[self.resume.pk]),
                'file_path',
            ),
            (
                reverse('admin:api_resume_add'),
                'file_path',
            ),
        )

        for url, field_name in cases:
            with self.subTest(url=url, field_name=field_name):
                response = self.client.get(url)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertNotIn(
                    f'name="{field_name}"'.encode(),
                    response.content,
                )

    def test_non_file_fields_remain_editable_through_admin(self):
        user_response = self.client.post(
            reverse('admin:api_user_change', args=[self.target_user.pk]),
            {
                'username': self.target_user.username,
                'email': self.target_user.email,
                'first_name': 'Updated',
                'last_name': 'Person',
                'full_name': 'Updated Person',
                'phone': '1234567890',
                'role': User.ROLE_JOB_SEEKER,
                'status': User.STATUS_ACTIVE,
                'is_active': 'on',
                'date_joined_0': '2026-01-01',
                'date_joined_1': '00:00:00',
            },
        )
        self.assertEqual(user_response.status_code, status.HTTP_302_FOUND)
        self.target_user.refresh_from_db()
        self.assertEqual(self.target_user.full_name, 'Updated Person')
        self.assertEqual(self.target_user.phone, '1234567890')

        company_response = self.client.post(
            reverse('admin:api_company_change', args=[self.company.pk]),
            {
                'company_name': 'Updated Company',
                'industry': 'Technology',
                'location': 'Pune',
            },
        )
        self.assertEqual(company_response.status_code, status.HTTP_302_FOUND)
        self.company.refresh_from_db()
        self.assertEqual(self.company.company_name, 'Updated Company')
        self.assertEqual(self.company.industry, 'Technology')
        self.assertEqual(self.company.location, 'Pune')

        resume_response = self.client.post(
            reverse('admin:api_resume_change', args=[self.resume.pk]),
            {
                'resume_title': 'Updated Resume',
                'seeker': str(self.seeker.pk),
                'summary': 'Updated summary',
            },
        )
        self.assertEqual(resume_response.status_code, status.HTTP_302_FOUND)
        self.resume.refresh_from_db()
        self.assertEqual(self.resume.resume_title, 'Updated Resume')
        self.assertEqual(self.resume.summary, 'Updated summary')

    def test_valid_admin_uploads_cannot_set_or_replace_file_fields(self):
        self.target_user.profile_image = 'profile_images/existing.png'
        self.target_user.save(update_fields=['profile_image'])
        self.company.logo = 'company_logos/existing.png'
        self.company.save(update_fields=['logo'])
        self.resume.file_path = 'resumes/existing.pdf'
        self.resume.save(update_fields=['file_path'])

        user_response = self.client.post(
            reverse('admin:api_user_change', args=[self.target_user.pk]),
            {
                'username': self.target_user.username,
                'email': self.target_user.email,
                'first_name': 'Existing',
                'last_name': 'User',
                'full_name': 'Existing User',
                'phone': '1234567890',
                'role': User.ROLE_JOB_SEEKER,
                'status': User.STATUS_ACTIVE,
                'is_active': 'on',
                'date_joined_0': '2026-01-01',
                'date_joined_1': '00:00:00',
                'profile_image': self._valid_image_upload('profile.png'),
            },
        )
        self.assertEqual(user_response.status_code, status.HTTP_302_FOUND)
        self.target_user.refresh_from_db()
        self.assertEqual(
            self.target_user.profile_image.name,
            'profile_images/existing.png',
        )

        company_response = self.client.post(
            reverse('admin:api_company_change', args=[self.company.pk]),
            {
                'company_name': 'Existing Company',
                'logo': self._valid_image_upload('logo.png'),
            },
        )
        self.assertEqual(company_response.status_code, status.HTTP_302_FOUND)
        self.company.refresh_from_db()
        self.assertEqual(
            self.company.logo.name,
            'company_logos/existing.png',
        )

        resume_response = self.client.post(
            reverse('admin:api_resume_change', args=[self.resume.pk]),
            {
                'resume_title': 'Existing Resume',
                'seeker': str(self.seeker.pk),
                'file_path': self._valid_image_upload('resume.png'),
            },
        )
        self.assertEqual(resume_response.status_code, status.HTTP_302_FOUND)
        self.resume.refresh_from_db()
        self.assertEqual(
            self.resume.file_path.name,
            'resumes/existing.pdf',
        )

        add_company_response = self.client.post(
            reverse('admin:api_company_add'),
            {
                'company_name': 'New Company Through Admin',
                'logo': self._valid_image_upload('new-logo.png'),
            },
        )
        self.assertEqual(add_company_response.status_code, status.HTTP_302_FOUND)
        new_company = Company.objects.get(
            company_name='New Company Through Admin'
        )
        self.assertFalse(new_company.logo)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(StoredFile.objects.count(), 0)


class StoredFileAdminSecurityTests(AdminHardeningTestBase):
    def _register_record(self, status_value=StoredFile.STATUS_PENDING):
        record = register_pending_stored_file(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            file_bytes=b'pending-admin-test-bytes',
            content_type='image/png',
            profile_owner=self.target_user,
        )

        if status_value == StoredFile.STATUS_PENDING:
            return record
        if status_value == StoredFile.STATUS_SCANNING:
            return mark_scanning(record)
        if status_value == StoredFile.STATUS_FAILED:
            return mark_scan_failed(record, 'scanner_unavailable')
        if status_value == StoredFile.STATUS_REJECTED:
            return mark_scan_rejected(
                mark_scanning(record),
                'malware_detected',
            )

        raise AssertionError(f'Unsupported test status: {status_value}')

    def test_storedfile_admin_is_read_only_and_hides_internal_paths(self):
        record = self._register_record()
        change_url = reverse('admin:api_storedfile_change', args=[record.pk])

        changelist_response = self.client.get(
            reverse('admin:api_storedfile_changelist')
        )
        self.assertEqual(changelist_response.status_code, status.HTTP_200_OK)
        self.assertIn(str(record.id).encode(), changelist_response.content)
        self.assertNotIn(b'delete_selected', changelist_response.content)

        detail_response = self.client.get(change_url)
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)

        for field_name in (
            'status',
            'sha256',
            'size_bytes',
            'content_type',
            'is_current',
            'is_legacy',
            'profile_owner',
            'company_owner',
            'resume_owner',
            'quarantine_name',
            'permanent_name',
            'scan_engine',
            'signature_version',
            'promoted_at',
            'scan_error',
        ):
            with self.subTest(field_name=field_name):
                self.assertNotIn(
                    f'name="{field_name}"'.encode(),
                    detail_response.content,
                )

        self.assertNotIn(b'name="_save"', detail_response.content)
        self.assertNotIn(
            record.quarantine_name.encode(),
            detail_response.content,
        )
        self.assertNotIn(
            str(self.quarantine_root).encode(),
            detail_response.content,
        )
        self.assertIn(b'Quarantine file present', detail_response.content)
        self.assertIn(b'Permanent file present', detail_response.content)

    def test_storedfile_cannot_be_added_or_deleted_through_admin(self):
        record = self._register_record()
        initial_count = StoredFile.objects.count()
        add_url = reverse('admin:api_storedfile_add')

        self.assertEqual(
            self.client.get(add_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        add_response = self.client.post(
            add_url,
            {
                'category': StoredFile.CATEGORY_PROFILE_IMAGE,
                'profile_owner': str(self.target_user.pk),
                'status': StoredFile.STATUS_CLEAN,
                'is_current': 'on',
                'sha256': 'a' * 64,
                'size_bytes': '1',
                'content_type': 'image/png',
                'scan_engine': 'forged-admin-engine',
            },
        )
        self.assertEqual(add_response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(StoredFile.objects.count(), initial_count)

        delete_url = reverse('admin:api_storedfile_delete', args=[record.pk])
        self.assertEqual(
            self.client.get(delete_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        delete_response = self.client.post(delete_url, {'post': 'yes'})
        self.assertEqual(
            delete_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        action_response = self.client.post(
            reverse('admin:api_storedfile_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [str(record.pk)],
                'post': 'yes',
            },
        )
        self.assertIn(
            action_response.status_code,
            (
                status.HTTP_200_OK,
                status.HTTP_400_BAD_REQUEST,
                status.HTTP_403_FORBIDDEN,
            ),
        )

        self.assertTrue(StoredFile.objects.filter(pk=record.pk).exists())
        self.assertTrue(
            resolve_quarantine_path(record.quarantine_name).is_file()
        )

    def test_storedfile_status_and_metadata_cannot_be_changed_through_admin(self):
        for status_value in (
            StoredFile.STATUS_PENDING,
            StoredFile.STATUS_SCANNING,
            StoredFile.STATUS_FAILED,
            StoredFile.STATUS_REJECTED,
        ):
            with self.subTest(status=status_value):
                record = self._register_record(status_value)
                snapshot = {
                    'category': record.category,
                    'profile_owner_id': record.profile_owner_id,
                    'company_owner_id': record.company_owner_id,
                    'resume_owner_id': record.resume_owner_id,
                    'is_current': record.is_current,
                    'is_legacy': record.is_legacy,
                    'quarantine_name': record.quarantine_name,
                    'permanent_name': record.permanent_name,
                    'status': record.status,
                    'sha256': record.sha256,
                    'size_bytes': record.size_bytes,
                    'content_type': record.content_type,
                    'scan_engine': record.scan_engine,
                    'signature_version': record.signature_version,
                    'scan_attempted_at': record.scan_attempted_at,
                    'scan_started_at': record.scan_started_at,
                    'scanned_at': record.scanned_at,
                    'promoted_at': record.promoted_at,
                    'scan_error': record.scan_error,
                }

                response = self.client.post(
                    reverse(
                        'admin:api_storedfile_change',
                        args=[record.pk],
                    ),
                    {
                        'category': StoredFile.CATEGORY_RESUME,
                        'profile_owner': str(self.target_user.pk),
                        'company_owner': str(self.company.pk),
                        'resume_owner': str(self.resume.pk),
                        'is_current': 'on',
                        'is_legacy': 'on',
                        'quarantine_name': 'forged/path',
                        'permanent_name': 'forged/permanent',
                        'status': StoredFile.STATUS_CLEAN,
                        'sha256': 'f' * 64,
                        'size_bytes': '999',
                        'content_type': 'application/pdf',
                        'scan_engine': 'forged-admin-engine',
                        'signature_version': 'forged-signatures',
                        'promoted_at_0': '2026-01-01',
                        'promoted_at_1': '00:00:00',
                        'scan_error': '',
                    },
                )
                self.assertEqual(
                    response.status_code,
                    status.HTTP_403_FORBIDDEN,
                )

                record.refresh_from_db()
                for field_name, expected_value in snapshot.items():
                    self.assertEqual(
                        getattr(record, field_name),
                        expected_value,
                        msg=f'{field_name} changed through admin',
                    )


class ProfileImageDeleteStateTests(APITestCase):
    def setUp(self):
        super().setUp()

        self._temp_dir = tempfile.TemporaryDirectory(
            prefix='jobentry-profile-delete-test-'
        )
        self.addCleanup(self._temp_dir.cleanup)

        base = Path(self._temp_dir.name)
        self.media_root = (base / 'media').resolve()
        self.quarantine_root = (base / 'quarantine').resolve()
        self.media_root.mkdir()
        self.quarantine_root.mkdir()

        self.settings_override = override_settings(
            MEDIA_ROOT=str(self.media_root),
            QUARANTINE_ROOT=str(self.quarantine_root),
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)

        self.user = User.objects.create_user(
            email='profile-delete@example.test',
            username='profile_delete',
            password='SyntheticUserPass123!',
            role=User.ROLE_JOB_SEEKER,
        )
        self.seeker = JobSeeker.objects.create(user=self.user)
        self.client.force_authenticate(user=self.user)

    def _promote_profile_image(self):
        pending = register_pending_stored_file(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            file_bytes=PNG_CONTENT,
            content_type='image/png',
            profile_owner=self.user,
        )
        clean = scan_stored_file(pending, DeterministicTestScanner())
        with self.captureOnCommitCallbacks(execute=True):
            return promote_clean_stored_file(clean)

    def test_delete_marks_current_profile_file_non_current_and_cleans_up(self):
        promoted = self._promote_profile_image()
        self.user.refresh_from_db()
        self.assertTrue(promoted.is_current)
        self.assertTrue(self.user.profile_image.name)
        self.assertTrue(
            (self.media_root / promoted.permanent_name).is_file()
        )

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete('/api/auth/profile-image/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        promoted.refresh_from_db()
        self.assertFalse(self.user.profile_image)
        self.assertFalse(promoted.is_current)
        self.assertEqual(promoted.status, StoredFile.STATUS_CLEAN)
        self.assertFalse(
            (self.media_root / promoted.permanent_name).exists()
        )
        self.assertEqual(
            self.client.get('/api/auth/profile-image/').status_code,
            status.HTTP_404_NOT_FOUND,
        )
