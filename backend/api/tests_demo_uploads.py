from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from .models import Job, User
from .serializers import (
    ApplicationCreateSerializer,
    ApplicationSerializer,
    CompanySerializer,
    JobSeekerSerializer,
    ProfileImageUploadSerializer,
    ResumeSerializer,
    UserSerializer,
)
from .upload_availability import UploadsUnavailable
from .views import (
    CompanyListCreateView,
    ForgotPasswordView,
    JobSeekerOwnProfileView,
    ResumeDetailView,
    ResumeListCreateView,
    UserProfileImageDetailView,
    UserProfileImageView,
    company_logo_view,
    download_resume,
    set_default_resume,
)


class DemoUploadAvailabilityTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.seeker = SimpleNamespace(
            is_authenticated=True,
            role=User.ROLE_JOB_SEEKER,
            user_id=101,
            is_superuser=False,
        )
        self.recruiter = SimpleNamespace(
            is_authenticated=True,
            role=User.ROLE_RECRUITER,
            user_id=202,
            is_superuser=False,
        )

    def _authenticated(self, request, user=None):
        force_authenticate(request, user=user or self.seeker)
        return request

    @override_settings(UPLOADS_ENABLED=False)
    def test_resume_upload_is_rejected_before_stored_file_registration(self):
        request = self._authenticated(
            self.factory.post(
                '/api/resumes/',
                {'file_path': SimpleUploadedFile('resume.pdf', b'synthetic bytes')},
                format='multipart',
            )
        )
        with patch('api.views.queue_validated_upload') as queue_upload:
            response = ResumeListCreateView.as_view()(request)

        self.assertEqual(response.status_code, 503)
        queue_upload.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_resume_serializer_rejects_file_before_validation_or_registration(self):
        serializer = ResumeSerializer(
            data={
                'resume_title': 'Demo resume',
                'file_path': SimpleUploadedFile('resume.pdf', b'synthetic bytes'),
            }
        )
        with patch('api.serializers.queue_validated_upload') as queue_upload:
            with self.assertRaises(UploadsUnavailable):
                serializer.is_valid(raise_exception=True)

        queue_upload.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_profile_image_upload_is_rejected_without_storage_writes(self):
        request = self._authenticated(
            self.factory.post(
                '/api/auth/profile-image/',
                {'profile_image': SimpleUploadedFile('profile.png', b'synthetic bytes')},
                format='multipart',
            )
        )
        with patch('api.views.queue_validated_upload') as queue_upload, patch(
            'api.serializers.register_pending_stored_file'
        ) as register_file:
            response = UserProfileImageView.as_view()(request)

        self.assertEqual(response.status_code, 503)
        queue_upload.assert_not_called()
        register_file.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_profile_image_serializer_rejects_file_when_demo_uploads_are_disabled(self):
        serializer = ProfileImageUploadSerializer(
            data={'profile_image': SimpleUploadedFile('profile.png', b'synthetic bytes')}
        )
        with self.assertRaises(UploadsUnavailable):
            serializer.is_valid(raise_exception=True)

    @override_settings(UPLOADS_ENABLED=False)
    def test_company_logo_upload_is_rejected_by_serializer_before_save(self):
        uploaded_logo = SimpleUploadedFile('logo.png', b'synthetic bytes')
        serializer = CompanySerializer(
            data={'company_name': 'Demo Company', 'logo': uploaded_logo}
        )
        with patch('api.serializers.queue_validated_upload') as queue_upload:
            with self.assertRaises(UploadsUnavailable):
                serializer.is_valid(raise_exception=True)

        queue_upload.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_company_logo_endpoint_rejects_logo_write_without_creating_company(self):
        request = self._authenticated(
            self.factory.post(
                '/api/companies/',
                {'company_name': 'Demo Company', 'logo': SimpleUploadedFile('logo.png', b'bytes')},
                format='multipart',
            ),
            self.recruiter,
        )
        with patch('api.serializers.queue_validated_upload') as queue_upload:
            response = CompanyListCreateView.as_view()(request)

        self.assertEqual(response.status_code, 503)
        queue_upload.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_existing_company_logo_removal_or_replacement_is_rejected(self):
        for logo_value in (None, SimpleUploadedFile('replacement.png', b'bytes')):
            serializer = CompanySerializer(
                data={'logo': logo_value},
                partial=True,
            )
            with self.subTest(logo_is_none=logo_value is None):
                with self.assertRaises(UploadsUnavailable):
                    serializer.is_valid(raise_exception=True)

    @override_settings(UPLOADS_ENABLED=False)
    def test_profile_image_delete_is_rejected_before_model_or_storage_access(self):
        request = self._authenticated(
            self.factory.delete('/api/auth/profile-image/')
        )
        response = UserProfileImageView.as_view()(request)
        self.assertEqual(response.status_code, 503)

    @override_settings(UPLOADS_ENABLED=False)
    def test_resume_replace_delete_and_default_changes_are_rejected(self):
        requests = (
            (
                ResumeDetailView.as_view(),
                self._authenticated(
                    self.factory.patch('/api/resumes/404/', {'summary': 'updated'}, format='json')
                ),
                {'resume_id': 404},
            ),
            (
                ResumeDetailView.as_view(),
                self._authenticated(self.factory.delete('/api/resumes/404/')),
                {'resume_id': 404},
            ),
            (
                set_default_resume,
                self._authenticated(self.factory.post('/api/resumes/404/set-default/')),
                {'resume_id': 404},
            ),
        )
        with patch('api.views.get_object_or_404') as lookup:
            for view, request, kwargs in requests:
                with self.subTest(view=getattr(view, '__name__', 'resume view')):
                    response = view(request, **kwargs)
                    self.assertEqual(response.status_code, 503)
            lookup.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_private_profile_company_and_resume_files_are_not_served(self):
        cases = (
            (
                UserProfileImageView.as_view(),
                self._authenticated(self.factory.get('/api/auth/profile-image/')),
                {},
            ),
            (
                UserProfileImageDetailView.as_view(),
                self._authenticated(self.factory.get('/api/auth/profile-image/101/')),
                {'user_id': 101},
            ),
            (
                company_logo_view,
                self.factory.get('/api/companies/303/logo/'),
                {'company_id': 303},
            ),
            (
                download_resume,
                self._authenticated(self.factory.get('/api/resumes/404/download/')),
                {'resume_id': 404},
            ),
        )
        with patch('api.views.get_object_or_404') as lookup:
            for view, request, kwargs in cases:
                with self.subTest(view=getattr(view, '__name__', 'api view')):
                    response = view(request, **kwargs)
                    self.assertEqual(response.status_code, 503)
            lookup.assert_not_called()

    @override_settings(UPLOADS_ENABLED=False)
    def test_serializers_do_not_expose_private_file_urls(self):
        user = SimpleNamespace(profile_image=SimpleNamespace(name='private/profile.png'))
        company = SimpleNamespace(logo=SimpleNamespace(name='private/company.png'))
        resume = SimpleNamespace(file_path=SimpleNamespace(name='private/resume.pdf'))
        seeker = SimpleNamespace(
            user=SimpleNamespace(
                user_id=101,
                profile_image=SimpleNamespace(name='private/profile.png'),
            )
        )
        application = SimpleNamespace(
            resume_id=303,
            resume=SimpleNamespace(
                file_path=SimpleNamespace(name='private/resume.pdf')
            ),
        )

        self.assertIsNone(UserSerializer().get_profile_image_url(user))
        self.assertIsNone(JobSeekerSerializer().get_profile_image_url(seeker))
        self.assertIsNone(CompanySerializer().get_logo_url(company))
        self.assertIsNone(ResumeSerializer().get_download_url(resume))
        self.assertIsNone(ApplicationSerializer().get_resume_download_url(application))

    @override_settings(UPLOADS_ENABLED=False)
    def test_company_non_file_profile_updates_remain_valid(self):
        serializer = CompanySerializer(
            data={'company_description': 'Updated demo profile'},
            partial=True,
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    @override_settings(UPLOADS_ENABLED=False)
    def test_job_seeker_non_file_profile_update_still_succeeds(self):
        request = self._authenticated(
            self.factory.patch(
                '/api/job-seeker/profile/',
                {'full_name': 'Demo Seeker'},
                format='json',
            )
        )
        seeker_profile = SimpleNamespace()
        serializer = Mock()
        serializer.data = {'full_name': 'Demo Seeker'}
        with patch('api.views._get_or_create_seeker', return_value=seeker_profile), patch(
            'api.views.JobSeekerSerializer', return_value=serializer
        ):
            response = JobSeekerOwnProfileView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        serializer.is_valid.assert_called_once_with(raise_exception=True)
        serializer.save.assert_called_once_with()

    @override_settings(UPLOADS_ENABLED=False)
    def test_job_application_without_resume_remains_valid(self):
        seeker_profile = SimpleNamespace(seeker_id=1)
        job = SimpleNamespace(
            approval_status=Job.APPROVAL_APPROVED,
            status=Job.STATUS_ACTIVE,
            deadline=None,
        )
        request = SimpleNamespace(
            user=SimpleNamespace(job_seeker_profile=seeker_profile)
        )
        serializer = ApplicationCreateSerializer(context={'request': request})
        with patch('api.serializers.Application.objects.filter') as applications, patch(
            'api.serializers.Resume.objects.filter'
        ) as resumes:
            applications.return_value.exists.return_value = False
            resumes.return_value.first.return_value = None
            validated = serializer.validate({'job': job})

        self.assertIs(validated['job'], job)
        self.assertNotIn('resume', validated)

    @override_settings(PASSWORD_RESET_EMAIL_ENABLED=False)
    def test_password_reset_reports_email_unavailable_without_lookup_or_false_success(self):
        request = self.factory.post(
            '/api/auth/forgot-password/',
            {'email': 'synthetic@example.test'},
            format='json',
        )
        with patch('api.views.User.objects.filter') as lookup, patch(
            'api.views.send_password_reset_email'
        ) as send_email:
            response = ForgotPasswordView.as_view()(request)

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.data,
            {'detail': 'Password reset email is temporarily unavailable in this demo.'},
        )
        lookup.assert_not_called()
        send_email.assert_not_called()
