import io
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .file_scanner import DeterministicTestScanner, scan_stored_file
from .models import Application, Category, Company, Job, JobSeeker, Recruiter, Resume, StoredFile
from .stored_file_service import (
    promote_clean_stored_file,
    register_pending_stored_file,
)
from .tests import PDF_CONTENT, PNG_CONTENT, make_docx_content


User = get_user_model()

PNG_BYTES = PNG_CONTENT
PDF_BYTES = PDF_CONTENT
DOCX_BYTES = make_docx_content()


class FileServingGateTests(APITestCase):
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
            email='gate_seeker@example.com',
            username='gate_seeker',
            password='StrongPassword123!',
            role=User.ROLE_JOB_SEEKER,
        )
        self.seeker = JobSeeker.objects.create(user=self.seeker_user)

        self.other_seeker_user = User.objects.create_user(
            email='gate_other_seeker@example.com',
            username='gate_other_seeker',
            password='StrongPassword123!',
            role=User.ROLE_JOB_SEEKER,
        )

        self.admin_user = User.objects.create_user(
            email='gate_admin@example.com',
            username='gate_admin',
            password='StrongPassword123!',
            role=User.ROLE_ADMIN,
            is_staff=True,
        )

        self.recruiter_user = User.objects.create_user(
            email='gate_recruiter@example.com',
            username='gate_recruiter',
            password='StrongPassword123!',
            role=User.ROLE_RECRUITER,
        )
        self.unrelated_recruiter_user = User.objects.create_user(
            email='gate_other_recruiter@example.com',
            username='gate_other_recruiter',
            password='StrongPassword123!',
            role=User.ROLE_RECRUITER,
        )

        self.company = Company.objects.create(company_name='Gate Corp')
        self.other_company = Company.objects.create(company_name='Other Gate Corp')
        self.recruiter = Recruiter.objects.create(
            user=self.recruiter_user,
            company=self.company,
        )
        self.other_recruiter = Recruiter.objects.create(
            user=self.unrelated_recruiter_user,
            company=self.other_company,
        )
        self.category = Category.objects.create(category_name='Gate Engineering')
        self.job = Job.objects.create(
            company=self.company,
            recruiter=self.recruiter,
            category=self.category,
            job_title='Security Engineer',
            job_description='Gate test job',
            approval_status=Job.APPROVAL_APPROVED,
        )
        self.resume = Resume.objects.create(
            seeker=self.seeker,
            resume_title='Gate Resume',
            file_path='',
        )
        Application.objects.create(
            job=self.job,
            seeker=self.seeker,
            resume=self.resume,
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

    def test_clean_current_promoted_files_are_served_across_all_categories(self):
        self._promote_file(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_BYTES,
            'image/png',
            profile_owner=self.seeker_user,
        )
        self._promote_file(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_BYTES,
            'image/png',
            company_owner=self.company,
        )
        self._promote_file(
            StoredFile.CATEGORY_RESUME,
            PDF_BYTES,
            'application/pdf',
            resume_owner=self.resume,
        )
        self.seeker_user.refresh_from_db()

        # Public company logo
        self.client.force_authenticate(user=None)
        logo_res = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(logo_res.status_code, status.HTTP_200_OK)
        self.assertEqual(b''.join(logo_res.streaming_content), PNG_BYTES)

        # Owner profile image & resume
        self.client.force_authenticate(user=self.seeker_user)
        img_res = self.client.get('/api/auth/profile-image/')
        self.assertEqual(img_res.status_code, status.HTTP_200_OK)
        self.assertEqual(b''.join(img_res.streaming_content), PNG_BYTES)

        resume_res = self.client.get(f'/api/resumes/{self.resume.resume_id}/download/')
        self.assertEqual(resume_res.status_code, status.HTTP_200_OK)
        self.assertEqual(b''.join(resume_res.streaming_content), PDF_BYTES)

    def test_non_clean_statuses_are_denied_with_404(self):
        for bad_status in (
            StoredFile.STATUS_PENDING,
            StoredFile.STATUS_SCANNING,
            StoredFile.STATUS_REJECTED,
            StoredFile.STATUS_FAILED,
        ):
            with self.subTest(status_value=bad_status):
                sf = self._promote_file(
                    StoredFile.CATEGORY_COMPANY_LOGO,
                    PNG_BYTES,
                    'image/png',
                    company_owner=self.company,
                )
                StoredFile.objects.filter(pk=sf.pk).update(status=bad_status)

                res = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
                self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)
                self.assertNotIn(bad_status, str(res.data))
                self.assertNotIn(sf.permanent_name, str(res.data))

    def test_legacy_and_missing_stored_file_records_are_denied(self):
        # Direct untracked FileField write (no StoredFile row)
        self.company.logo = SimpleUploadedFile(
            'legacy.png',
            PNG_BYTES,
            content_type='image/png',
        )
        self.company.save(update_fields=['logo'])
        res_untracked = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(res_untracked.status_code, status.HTTP_404_NOT_FOUND)

        # Legacy StoredFile row that has not been verified clean & promoted
        self.seeker_user.profile_image = SimpleUploadedFile(
            'legacy_avatar.png',
            PNG_BYTES,
            content_type='image/png',
        )
        self.seeker_user.save(update_fields=['profile_image'])
        StoredFile.objects.create(
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
            profile_owner=self.seeker_user,
            is_current=True,
            permanent_name=self.seeker_user.profile_image.name,
            status=StoredFile.STATUS_PENDING,
            is_legacy=True,
        )
        self.client.force_authenticate(user=self.seeker_user)
        res_legacy = self.client.get('/api/auth/profile-image/')
        self.assertEqual(res_legacy.status_code, status.HTTP_404_NOT_FOUND)

    def test_wrong_category_wrong_owner_and_ambiguous_records_are_denied(self):
        sf = self._promote_file(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_BYTES,
            'image/png',
            company_owner=self.company,
        )

        # Wrong category
        StoredFile.objects.filter(pk=sf.pk).update(
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
        )
        res_cat = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(res_cat.status_code, status.HTTP_404_NOT_FOUND)

        # Restore category, set wrong/extra owner
        StoredFile.objects.filter(pk=sf.pk).update(
            category=StoredFile.CATEGORY_COMPANY_LOGO,
            profile_owner=self.seeker_user,
        )
        res_owner = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(res_owner.status_code, status.HTTP_404_NOT_FOUND)

        # Restore single owner, create duplicate is_current=True record
        StoredFile.objects.filter(pk=sf.pk).update(profile_owner=None)
        StoredFile.objects.create(
            category=StoredFile.CATEGORY_COMPANY_LOGO,
            company_owner=self.company,
            is_current=True,
            status=StoredFile.STATUS_CLEAN,
            permanent_name=sf.permanent_name,
            promoted_at=sf.promoted_at,
        )
        res_dup = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(res_dup.status_code, status.HTTP_404_NOT_FOUND)

    def test_non_current_empty_or_mismatched_permanent_name_and_missing_promoted_at_denied(self):
        sf = self._promote_file(
            StoredFile.CATEGORY_RESUME,
            DOCX_BYTES,
            'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            resume_owner=self.resume,
        )
        self.client.force_authenticate(user=self.seeker_user)
        url = f'/api/resumes/{self.resume.resume_id}/download/'

        # is_current=False
        StoredFile.objects.filter(pk=sf.pk).update(is_current=False)
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

        # Empty permanent_name
        StoredFile.objects.filter(pk=sf.pk).update(is_current=True, permanent_name='')
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

        # Mismatched permanent_name
        StoredFile.objects.filter(pk=sf.pk).update(permanent_name='resumes/other.docx')
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

        # Missing promoted_at
        StoredFile.objects.filter(pk=sf.pk).update(
            permanent_name=self.resume.file_path.name,
            promoted_at=None,
        )
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

    def test_missing_permanent_file_and_content_validation_failure_denied(self):
        sf = self._promote_file(
            StoredFile.CATEGORY_COMPANY_LOGO,
            PNG_BYTES,
            'image/png',
            company_owner=self.company,
        )
        perm_path = self.media_root / sf.permanent_name

        # Corrupt content fails image validation
        perm_path.write_bytes(b'<svg><script>alert(1)</script></svg>')
        res_bad_content = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(res_bad_content.status_code, status.HTTP_404_NOT_FOUND)

        # Missing permanent file on disk
        perm_path.unlink()
        res_missing_file = self.client.get(f'/api/companies/{self.company.company_id}/logo/')
        self.assertEqual(res_missing_file.status_code, status.HTTP_404_NOT_FOUND)

    def test_profile_image_and_resume_authorization_preserved_and_no_unread_file_opened(self):
        self._promote_file(
            StoredFile.CATEGORY_PROFILE_IMAGE,
            PNG_BYTES,
            'image/png',
            profile_owner=self.seeker_user,
        )
        self._promote_file(
            StoredFile.CATEGORY_RESUME,
            PDF_BYTES,
            'application/pdf',
            resume_owner=self.resume,
        )
        self.seeker_user.refresh_from_db()

        # Profile image: unauthenticated -> 401; other seeker -> 403; admin -> 200
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self.client.get('/api/auth/profile-image/').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.client.force_authenticate(user=self.other_seeker_user)
        self.assertEqual(
            self.client.get(f'/api/auth/profile-image/{self.seeker_user.user_id}/').status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.client.force_authenticate(user=self.admin_user)
        self.assertEqual(
            self.client.get(f'/api/auth/profile-image/{self.seeker_user.user_id}/').status_code,
            status.HTTP_200_OK,
        )

        # Resume: hiring recruiter -> 200; admin -> 200; unrelated recruiter/seeker -> 403 without reading file
        resume_url = f'/api/resumes/{self.resume.resume_id}/download/'
        self.client.force_authenticate(user=self.recruiter_user)
        self.assertEqual(self.client.get(resume_url).status_code, status.HTTP_200_OK)

        self.client.force_authenticate(user=self.admin_user)
        self.assertEqual(self.client.get(resume_url).status_code, status.HTTP_200_OK)

        for unauthorized_user in (self.other_seeker_user, self.unrelated_recruiter_user):
            self.client.force_authenticate(user=unauthorized_user)
            with patch('api.file_serving._read_stored_file') as mock_read:
                res = self.client.get(resume_url)
                self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
                mock_read.assert_not_called()
