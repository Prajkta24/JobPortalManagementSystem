import tempfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .file_scanner import DeterministicTestScanner, scan_stored_file
from .models import Company, JobSeeker, Recruiter, Resume, StoredFile
from .stored_file_service import (
    QuarantineStorageError,
    promote_clean_stored_file,
    register_pending_stored_file,
    resolve_quarantine_path,
)
from .tests import PDF_CONTENT, PNG_CONTENT, make_docx_content


User = get_user_model()
DOCX_CONTENT = make_docx_content()


class QuarantineUploadRedirectionTests(APITestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.quarantine_root = Path(self.temp_dir.name) / 'quarantine'
        self.media_root = Path(self.temp_dir.name) / 'media'
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.override = override_settings(
            QUARANTINE_ROOT=self.quarantine_root,
            MEDIA_ROOT=self.media_root,
        )
        self.override.enable()
        self.addCleanup(self.override.disable)

        self.seeker_user = User.objects.create_user(
            email='qu_seeker@example.com',
            username='qu_seeker',
            password='StrongPassword123!',
            role=User.ROLE_JOB_SEEKER,
        )
        self.seeker = JobSeeker.objects.create(user=self.seeker_user)

        self.recruiter_user = User.objects.create_user(
            email='qu_recruiter@example.com',
            username='qu_recruiter',
            password='StrongPassword123!',
            role=User.ROLE_RECRUITER,
        )
        self.other_recruiter_user = User.objects.create_user(
            email='qu_other_recruiter@example.com',
            username='qu_other_recruiter',
            password='StrongPassword123!',
            role=User.ROLE_RECRUITER,
        )

    def _promote_file(self, category, payload, content_type, **owner_kwargs):
        pending = register_pending_stored_file(
            category,
            file_bytes=payload,
            content_type=content_type,
            **owner_kwargs,
        )
        clean = scan_stored_file(pending, DeterministicTestScanner())
        with self.captureOnCommitCallbacks(execute=True):
            return promote_clean_stored_file(clean)

    def _all_media_files(self):
        return [p for p in self.media_root.rglob('*') if p.is_file()]

    def test_profile_image_upload_goes_to_quarantine_only(self):
        self.client.force_authenticate(user=self.seeker_user)
        upload = SimpleUploadedFile(
            'my-secret-avatar.png',
            PNG_CONTENT,
            content_type='application/octet-stream',
        )

        res = self.client.post(
            '/api/auth/profile-image/',
            {'profile_image': upload},
            format='multipart',
        )

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['status'], 'pending')
        self.assertEqual(res.data['scan_status'], StoredFile.STATUS_PENDING)
        self.assertIsNone(res.data['user']['profile_image_url'])
        self.assertEqual(self._all_media_files(), [])

        sf = StoredFile.objects.get(profile_owner=self.seeker_user)
        self.assertEqual(sf.category, StoredFile.CATEGORY_PROFILE_IMAGE)
        self.assertEqual(sf.status, StoredFile.STATUS_PENDING)
        self.assertFalse(sf.is_current)
        self.assertEqual(sf.permanent_name, '')
        self.assertIsNone(sf.promoted_at)
        self.assertEqual(sf.content_type, 'image/png')
        self.assertTrue(resolve_quarantine_path(sf.quarantine_name).is_file())

        body_text = str(res.data)
        self.assertNotIn(sf.quarantine_name, body_text)
        self.assertNotIn(str(self.quarantine_root), body_text)
        self.assertNotIn('my-secret-avatar', body_text)

        # Serving gate denies pending upload
        self.assertEqual(
            self.client.get('/api/auth/profile-image/').status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_company_logo_creation_and_replacement_preserve_previous_clean_file(self):
        self.client.force_authenticate(user=self.recruiter_user)
        upload1 = SimpleUploadedFile('logo1.png', PNG_CONTENT, content_type='image/png')
        create_res = self.client.post(
            '/api/companies/',
            {'company_name': 'Quarantine Corp', 'logo': upload1},
            format='multipart',
        )

        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_res.data['logo_scan_status'], StoredFile.STATUS_PENDING)
        self.assertIsNone(create_res.data['logo_url'])
        self.assertEqual(self._all_media_files(), [])

        company = Company.objects.get(company_id=create_res.data['company_id'])
        sf1 = StoredFile.objects.get(company_owner=company)
        self.assertEqual(sf1.status, StoredFile.STATUS_PENDING)
        self.assertFalse(sf1.is_current)
        self.assertNotIn(sf1.quarantine_name, str(create_res.data))

        # Promote sf1 to clean & current
        clean1 = scan_stored_file(sf1, DeterministicTestScanner())
        with self.captureOnCommitCallbacks(execute=True):
            promoted1 = promote_clean_stored_file(clean1)
        company.refresh_from_db()
        media_files_before = self._all_media_files()
        self.assertEqual(len(media_files_before), 1)

        # Upload replacement logo while promoted1 is active
        upload2 = SimpleUploadedFile('logo2.png', PNG_CONTENT, content_type='image/png')
        patch_res = self.client.patch(
            f'/api/companies/{company.company_id}/',
            {'logo': upload2},
            format='multipart',
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_res.data['logo_scan_status'], StoredFile.STATUS_PENDING)
        self.assertEqual(self._all_media_files(), media_files_before)
        self.assertEqual(
            StoredFile.objects.filter(
                company_owner=company,
                category=StoredFile.CATEGORY_COMPANY_LOGO,
                is_current=True,
            ).count(),
            1,
        )

        # Previous clean logo remains accessible during replacement
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self.client.get(f'/api/companies/{company.company_id}/logo/').status_code,
            status.HTTP_200_OK,
        )
        promoted1.refresh_from_db()
        self.assertTrue(promoted1.is_current)

    def test_resume_creation_and_replacement_preserve_previous_clean_file(self):
        self.client.force_authenticate(user=self.seeker_user)
        upload1 = SimpleUploadedFile('cv1.pdf', PDF_CONTENT, content_type='application/pdf')
        create_res = self.client.post(
            '/api/resumes/',
            {'resume_title': 'My CV', 'file_path': upload1},
            format='multipart',
        )

        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(create_res.data['scan_status'], StoredFile.STATUS_PENDING)
        self.assertIsNone(create_res.data['download_url'])
        self.assertEqual(self._all_media_files(), [])

        resume = Resume.objects.get(resume_id=create_res.data['resume_id'])
        self.assertEqual(resume.file_path.name, '')
        sf1 = StoredFile.objects.get(resume_owner=resume)
        self.assertEqual(sf1.status, StoredFile.STATUS_PENDING)
        self.assertEqual(sf1.content_type, 'application/pdf')
        self.assertFalse(sf1.is_current)
        self.assertNotIn(sf1.quarantine_name, str(create_res.data))

        # Serving gate denies pending resume
        self.assertEqual(
            self.client.get(f'/api/resumes/{resume.resume_id}/download/').status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Promote sf1
        clean1 = scan_stored_file(sf1, DeterministicTestScanner())
        with self.captureOnCommitCallbacks(execute=True):
            promote_clean_stored_file(clean1)
        resume.refresh_from_db()
        media_files_before = self._all_media_files()
        self.assertEqual(len(media_files_before), 1)

        # Replace resume with DOCX
        upload2 = SimpleUploadedFile(
            'cv2.docx',
            DOCX_CONTENT,
            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        )
        put_res = self.client.patch(
            f'/api/resumes/{resume.resume_id}/',
            {'file_path': upload2},
            format='multipart',
        )
        self.assertEqual(put_res.status_code, status.HTTP_200_OK)
        self.assertEqual(put_res.data['scan_status'], StoredFile.STATUS_PENDING)
        self.assertEqual(self._all_media_files(), media_files_before)
        self.assertEqual(
            StoredFile.objects.filter(resume_owner=resume).count(),
            2,
        )
        self.assertEqual(
            StoredFile.objects.filter(resume_owner=resume, is_current=True).count(),
            1,
        )

        # Previous clean PDF resume remains downloadable
        dl_res = self.client.get(f'/api/resumes/{resume.resume_id}/download/')
        self.assertEqual(dl_res.status_code, status.HTTP_200_OK)
        self.assertEqual(b''.join(dl_res.streaming_content), PDF_CONTENT)

    def test_invalid_oversized_and_unauthorized_uploads_rejected_before_registration(self):
        # Unauthenticated profile image upload
        bad_img = SimpleUploadedFile('a.png', PNG_CONTENT, content_type='image/png')
        self.assertEqual(
            self.client.post('/api/auth/profile-image/', {'profile_image': bad_img}, format='multipart').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(StoredFile.objects.count(), 0)

        # Job seeker cannot create company
        self.client.force_authenticate(user=self.seeker_user)
        self.assertEqual(
            self.client.post(
                '/api/companies/',
                {'company_name': 'Forbidden', 'logo': SimpleUploadedFile('a.png', PNG_CONTENT, content_type='image/png')},
                format='multipart',
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(StoredFile.objects.count(), 0)

        # Invalid content rejected
        res_bad_content = self.client.post(
            '/api/auth/profile-image/',
            {'profile_image': SimpleUploadedFile('evil.png', b'not-a-png', content_type='image/png')},
            format='multipart',
        )
        self.assertEqual(res_bad_content.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(StoredFile.objects.count(), 0)

        # Oversized image rejected
        oversized = SimpleUploadedFile(
            'huge.png',
            PNG_CONTENT + (b'\x00' * (2 * 1024 * 1024 + 10)),
            content_type='image/png',
        )
        res_huge = self.client.post(
            '/api/auth/profile-image/',
            {'profile_image': oversized},
            format='multipart',
        )
        self.assertIn(
            res_huge.status_code,
            (status.HTTP_400_BAD_REQUEST, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE),
        )
        self.assertEqual(StoredFile.objects.count(), 0)

    def test_storage_and_database_failures_roll_back_and_preserve_previous_file(self):
        company = Company.objects.create(company_name='Rollback Corp')
        Recruiter.objects.create(user=self.recruiter_user, company=company)
        promoted = self._promote_file(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_CONTENT,
            'image/png',
            company_owner=company,
        )

        self.client.force_authenticate(user=self.recruiter_user)

        # Quarantine storage failure
        with patch(
            'api.serializers.register_pending_stored_file',
            side_effect=QuarantineStorageError('quarantine full'),
        ):
            res_storage = self.client.patch(
                f'/api/companies/{company.company_id}/',
                {
                    'company_name': 'Should Rollback',
                    'logo': SimpleUploadedFile('new.png', PNG_CONTENT, content_type='image/png'),
                },
                format='multipart',
            )
        self.assertEqual(res_storage.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertNotIn('quarantine full', str(res_storage.data))
        company.refresh_from_db()
        self.assertEqual(company.company_name, 'Rollback Corp')
        self.assertEqual(company.logo.name, promoted.permanent_name)

        # DB failure during StoredFile.objects.create cleans up quarantine and rolls back
        with patch.object(
            StoredFile.objects,
            'create',
            side_effect=DatabaseError('db error'),
        ):
            res_db = self.client.patch(
                f'/api/companies/{company.company_id}/',
                {
                    'company_name': 'Should Also Rollback',
                    'logo': SimpleUploadedFile('new2.png', PNG_CONTENT, content_type='image/png'),
                },
                format='multipart',
            )
        self.assertEqual(res_db.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        company.refresh_from_db()
        self.assertEqual(company.company_name, 'Rollback Corp')
        self.assertEqual(
            [p for p in self.quarantine_root.rglob('*') if p.is_file()],
            [],
        )
        # Previous working file still serves 200
        self.assertEqual(
            self.client.get(f'/api/companies/{company.company_id}/logo/').status_code,
            status.HTTP_200_OK,
        )
