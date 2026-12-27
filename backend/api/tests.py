
import base64
import io
import os
import struct
import tempfile
import zipfile
import zlib
from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from rest_framework import status
from rest_framework.parsers import MultiPartParser as DRFMultiPartParser
from rest_framework.request import Request as DRFRequest
from rest_framework.test import APIRequestFactory, APITestCase

from .file_cleanup import schedule_stored_file_deletion
from .serializers import CompanySerializer, hash_password_reset_token
from .models import (
    Application,
    Category,
    Company,
    Job,
    JobOffer,
    JobSeeker,
    Notification,
    PasswordResetToken,
    Recruiter,
    ReportedJob,
    Resume,
    SavedJob,
    StoredFile,
)

User = get_user_model()


class ReadinessCheckUnitTests(SimpleTestCase):
    def setUp(self):
        self.request = APIRequestFactory().get('/api/ready/')

    def _mock_ready_database(self, migration_plan=None):
        executor = Mock()
        executor.loader.graph.leaf_nodes.return_value = [('api', '0003_latest')]
        executor.migration_plan.return_value = migration_plan or []
        cursor_context = MagicMock()
        cursor = Mock()
        cursor_context.__enter__.return_value = cursor
        fake_connection = Mock()
        fake_connection.cursor.return_value = cursor_context
        return executor, fake_connection, cursor

    def test_readiness_succeeds_when_migrations_and_required_views_are_ready(self):
        executor, fake_connection, cursor = self._mock_ready_database()
        with patch('api.views.runtime_health_is_ready', return_value=True), patch(
            'api.views.MigrationExecutor', return_value=executor
        ), patch('api.views.connection', fake_connection):
            from .views import readiness_check

            response = readiness_check(self.request)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {'status': 'ready'})
        self.assertEqual(cursor.execute.call_count, 3)
        for view_name in (
            'vw_job_listings',
            'vw_candidate_applications',
            'vw_recruitment_summary',
        ):
            self.assertTrue(
                any(view_name in call.args[0] for call in cursor.execute.call_args_list)
            )

    def test_readiness_is_unavailable_when_migrations_are_pending(self):
        executor, fake_connection, cursor = self._mock_ready_database(
            migration_plan=[object()]
        )
        with patch('api.views.runtime_health_is_ready', return_value=True), patch(
            'api.views.MigrationExecutor', return_value=executor
        ), patch('api.views.connection', fake_connection):
            from .views import readiness_check

            response = readiness_check(self.request)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {'status': 'not_ready'})
        cursor.execute.assert_not_called()

    def test_readiness_is_unavailable_when_a_required_view_cannot_be_queried(self):
        executor, fake_connection, cursor = self._mock_ready_database()
        cursor.execute.side_effect = DatabaseError('synthetic database error')
        with patch('api.views.runtime_health_is_ready', return_value=True), patch(
            'api.views.MigrationExecutor', return_value=executor
        ), patch('api.views.connection', fake_connection):
            from .views import readiness_check

            response = readiness_check(self.request)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {'status': 'not_ready'})

    def test_readiness_is_unavailable_when_database_connectivity_fails(self):
        with patch('api.views.runtime_health_is_ready', return_value=True), patch(
            'api.views.MigrationExecutor', side_effect=DatabaseError('synthetic error')
        ), patch('api.views.connection', Mock()):
            from .views import readiness_check

            response = readiness_check(self.request)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(response.data, {'status': 'not_ready'})


def process_pending_uploads(test_case):
    """Run the deterministic scanner worker for queued uploads."""
    from .file_scanner import DeterministicTestScanner
    from .stored_file_worker import process_stored_files

    with test_case.captureOnCommitCallbacks(execute=True):
        return process_stored_files(scanner=DeterministicTestScanner())


def mark_existing_file_clean(owner, category, file_name):
    """Mark a directly-saved legacy test file as clean, current, and promoted."""
    owner_field = {
        StoredFile.CATEGORY_PROFILE_IMAGE: "profile_owner",
        StoredFile.CATEGORY_COMPANY_LOGO: "company_owner",
        StoredFile.CATEGORY_RESUME: "resume_owner",
    }[category]
    StoredFile.objects.filter(
        **{owner_field: owner},
        category=category,
        is_current=True,
    ).update(is_current=False)
    now = timezone.now()
    return StoredFile.objects.create(
        category=category,
        **{owner_field: owner},
        status=StoredFile.STATUS_CLEAN,
        is_current=True,
        permanent_name=file_name,
        promoted_at=now,
        scan_attempted_at=now,
        scanned_at=now,
        scan_engine="deterministic-test",
        signature_version="test-1.0",
    )

def _png_chunk(chunk_type, payload):
    crc = zlib.crc32(payload, zlib.crc32(chunk_type)) & 0xFFFFFFFF
    return (
        struct.pack(">I", len(payload))
        + chunk_type
        + payload
        + struct.pack(">I", crc)
    )


def make_png_content(
    width=1,
    height=1,
    color_type=6,
    bit_depth=8,
    interlace=0,
    raw_data=None,
):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    if raw_data is None:
        row_bytes = (width * channels * bit_depth + 7) // 8
        raw_data = b"".join(
            b"\x00" + b"\x00" * row_bytes for _ in range(height)
        )
    ihdr = struct.pack(
        ">IIBBBBB",
        width,
        height,
        bit_depth,
        color_type,
        0,
        0,
        interlace,
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw_data))
        + _png_chunk(b"IEND", b"")
    )


def make_jpeg_content(width=1, height=1):
    sof_payload = (
        b"\x08"
        + struct.pack(">HH", height, width)
        + b"\x01\x01\x11\x00"
    )
    sos_payload = b"\x01\x01\x00\x00\x3f\x00"
    return (
        b"\xff\xd8"
        + b"\xff\xc0"
        + struct.pack(">H", len(sof_payload) + 2)
        + sof_payload
        + b"\xff\xda"
        + struct.pack(">H", len(sos_payload) + 2)
        + sos_payload
        + b"\x00\x00"
        + b"\xff\xd9"
    )


def make_pdf_content():
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>",
    ]
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref_offset = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    output += b"0000000000 65535 f \n"
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode("ascii")
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    return bytes(output)


DOCX_CONTENT_TYPES_XML = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    b'<Default Extension="rels" '
    b'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    b'<Default Extension="xml" ContentType="application/xml"/>'
    b'<Override PartName="/word/document.xml" '
    b'ContentType="application/vnd.openxmlformats-officedocument.'
    b'wordprocessingml.document.main+xml"/>'
    b"</Types>"
)

DOCX_DOCUMENT_XML = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<w:document xmlns:w="http://schemas.openxmlformats.org/'
    b'wordprocessingml/2006/main">'
    b"<w:body><w:p><w:r><w:t>Resume</w:t></w:r></w:p></w:body>"
    b"</w:document>"
)


def make_docx_content(files=None, compression=zipfile.ZIP_DEFLATED):
    if files is None:
        files = {
            "[Content_Types].xml": DOCX_CONTENT_TYPES_XML,
            "word/document.xml": DOCX_DOCUMENT_XML,
        }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


PDF_CONTENT = make_pdf_content()
PNG_CONTENT = make_png_content(1, 1)
JPEG_CONTENT = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////"
    "//////////////////////////////////////////////////////////////"
    "//////////////////////////2wBDAf//////////////////////////////"
    "//////////////////////////////////////////////////////////////"
    "//////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQAB"
    "AQAAAAAAAAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oA"
    "DAMBAAIQAxAAAAH/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/9oACAEBAAEF"
    "Aqf/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oACAEDAQE/AX//xAAUEQEA"
    "AAAAAAAAAAAAAAAAAAAA/9oACAECAQE/AX//2gAIAQEABj8Cg//EABQQ"
    "AQAAAAAAAAAAAAAAAAAAACD/2gAIAQEAAT8hf//aAAwDAQACAAMA"
    "AAAQ/8QAFBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAwEBPxB//8QA"
    "FBEBAAAAAAAAAAAAAAAAAAAAAP/aAAgBAgEBPxB//8QAFBABAAAA"
    "AAAAAAAAAAAAAAAAAP/aAAgBAQABPxB//9k="
)
WEBP_CONTENT = base64.b64decode(
    "UklGRiIAAABXRUJQVlA4IBYAAAAwAQCdASoBAAEADsD+JaQAA3AAAAAA"
)


class JobPortalPhase2APITests(APITestCase):
    """
    Reconstructed integration tests for the Job Portal Phase 2 API.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.media_temp = tempfile.TemporaryDirectory()
        cls.media_override = override_settings(
            MEDIA_ROOT=cls.media_temp.name
        )
        cls.media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.media_override.disable()
        cls.media_temp.cleanup()
        super().tearDownClass()

    def setUp(self):
        self.seeker = self._register_user(
            email="seeker@example.com",
            password="SeekerPass123!",
            full_name="Test Seeker",
            role=User.ROLE_JOB_SEEKER,
        )

        self.recruiter = self._register_user(
            email="recruiter@example.com",
            password="RecruiterPass123!",
            full_name="Test Recruiter",
            role=User.ROLE_RECRUITER,
            company_name="Test Company",
        )

        self.admin = User.objects.create_superuser(
            email="admin@example.com",
            username="testadmin",
            password="AdminPass123!",
            full_name="Test Administrator",
        )

        self.category = Category.objects.create(
            category_name="Information Technology",
            status="Active",
        )

        self.company = self.recruiter.recruiter_profile.company
        self.seeker_profile = self.seeker.job_seeker_profile

    # --------------------------------------------------
    # HELPERS
    # --------------------------------------------------

    def _register_user(
        self,
        email,
        password,
        full_name,
        role=User.ROLE_JOB_SEEKER,
        company_name="",
    ):
        payload = {
            "email": email,
            "password": password,
            "confirm_password": password,
            "full_name": full_name,
            "role": role,
        }

        if company_name:
            payload["company_name"] = company_name

        response = self.client.post(
            "/api/auth/register/",
            payload,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        return User.objects.get(email=email)

    def _login(self, email, password):
        response = self.client.post(
            "/api/auth/login/",
            {
                "email": email,
                "password": password,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        return response.data["access"]

    def _auth_header(self, user):
        token = self._login(user.email, self._password_for(user))
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def _password_for(self, user):
        passwords = {
            "seeker@example.com": "SeekerPass123!",
            "other-seeker@example.com": "OtherSeekerPass123!",
            "recruiter@example.com": "RecruiterPass123!",
            "other-recruiter@example.com": "OtherRecruiterPass123!",
            "admin@example.com": "AdminPass123!",
        }
        return passwords[user.email]

    def _authenticate(self, user):
        token = self._login(user.email, self._password_for(user))
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {token}"
        )

    def _create_job(self, title="Python Developer"):
        return Job.objects.create(
            company=self.company,
            recruiter=self.recruiter.recruiter_profile,
            category=self.category,
            job_title=title,
            job_description="A test job description.",
            requirements="Python and Django knowledge.",
            required_skills="Python, Django",
            location="Navi Mumbai",
            salary=35000,
            min_salary=30000,
            max_salary=40000,
            job_type="Full-time",
            work_mode="Remote",
            vacancies=2,
            status=Job.STATUS_ACTIVE,
            approval_status=Job.APPROVAL_APPROVED,
        )



    def _create_resume(self):
        resume_file = SimpleUploadedFile(
            "test_resume.pdf",
            PDF_CONTENT,
            content_type="application/pdf",
        )

        resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title="Test Resume",
            file_path=resume_file,
            file_size=len(PDF_CONTENT),
            is_default=True,
        )
        mark_existing_file_clean(
            resume,
            StoredFile.CATEGORY_RESUME,
            resume.file_path.name,
        )
        return resume


    def _upload_resume(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        uploaded_file = SimpleUploadedFile(
            "test_resume.pdf",
            PDF_CONTENT,
            content_type="application/pdf",
        )

        return self.client.post(
            "/api/resumes/",
            {
                "file_path": uploaded_file,
                "resume_title": "My Test Resume",
            },
            format="multipart",
        )

    def _create_application(self, job=None):
        return Application.objects.create(
            job=job or self._create_job(),
            seeker=self.seeker_profile,
        )

    def _create_offer(self, application=None, **kwargs):
        application = application or self._create_application()

        return JobOffer.objects.create(
            application=application,
            company=application.job.company,
            recruiter=application.job.recruiter,
            offered_salary=kwargs.pop("offered_salary", 50000),
            joining_date=kwargs.pop("joining_date", None),
            offer_expiry_date=kwargs.pop("offer_expiry_date", None),
            offer_status=kwargs.pop("offer_status", "Pending"),
        )

    # --------------------------------------------------
    # 1. HEALTH CHECK
    # --------------------------------------------------

    def test_health_check(self):
        response = self.client.get("/api/health/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "success")
        self.assertEqual(response.data["database"], "connected")

    # --------------------------------------------------
    # 2. AUTHENTICATION
    # --------------------------------------------------

    def test_registration_and_login(self):
        response = self.client.post(
            "/api/auth/login/",
            {
                "email": self.seeker.email,
                "password": "SeekerPass123!",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)
        self.assertEqual(
            response.data["user"]["role"],
            User.ROLE_JOB_SEEKER,
        )

    def test_duplicate_registration_is_rejected(self):
        response = self.client.post(
            "/api/auth/register/",
            {
                "email": self.seeker.email,
                "password": "AnotherPass123!",
                "confirm_password": "AnotherPass123!",
                "full_name": "Duplicate User",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_invalid_login_is_rejected(self):
        response = self.client.post(
            "/api/auth/login/",
            {
                "email": self.seeker.email,
                "password": "WrongPassword123!",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_auth_me_requires_authentication(self):
        response = self.client.get("/api/auth/me/")

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_auth_me_returns_current_user(self):
        self._authenticate(self.seeker)

        response = self.client.get("/api/auth/me/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["user"]["email"],
            self.seeker.email,
        )

    def test_token_refresh_and_logout_blacklists_refresh_token(self):
        login_res = self.client.post(
            "/api/auth/login/",
            {
                "email": self.seeker.email,
                "password": "SeekerPass123!",
            },
            format="json",
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)

        refresh_res = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": login_res.data["refresh"]},
            format="json",
        )
        self.assertEqual(refresh_res.status_code, status.HTTP_200_OK)
        self.assertIn("access", refresh_res.data)
        new_refresh = refresh_res.data.get("refresh", login_res.data["refresh"])

        logout_res = self.client.post(
            "/api/auth/logout/",
            {"refresh": new_refresh},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {refresh_res.data['access']}",
        )
        self.assertEqual(logout_res.status_code, status.HTTP_200_OK)

        reuse_res = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": new_refresh},
            format="json",
        )
        self.assertEqual(reuse_res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_rejects_another_users_refresh_token(self):
        seeker_login = self.client.post(
            "/api/auth/login/",
            {"email": self.seeker.email, "password": "SeekerPass123!"},
            format="json",
        )
        recruiter_login = self.client.post(
            "/api/auth/login/",
            {"email": self.recruiter.email, "password": "RecruiterPass123!"},
            format="json",
        )
        self.assertEqual(seeker_login.status_code, status.HTTP_200_OK)
        self.assertEqual(recruiter_login.status_code, status.HTTP_200_OK)

        logout_res = self.client.post(
            "/api/auth/logout/",
            {"refresh": recruiter_login.data["refresh"]},
            format="json",
            HTTP_AUTHORIZATION=f"Bearer {seeker_login.data['access']}",
        )
        self.assertEqual(logout_res.status_code, status.HTTP_400_BAD_REQUEST)

        refresh_res = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": recruiter_login.data["refresh"]},
            format="json",
        )
        self.assertEqual(refresh_res.status_code, status.HTTP_200_OK)

    def _request_reset_token(self, email):
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            response = self.client.post(
                "/api/auth/forgot-password/",
                {"email": email},
                format="json",
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertTrue(mail.outbox)
            token_line = [
                line for line in mail.outbox[-1].body.splitlines()
                if line.startswith("Token: ")
            ][-1]
            return token_line.split("Token: ", 1)[1].strip()

    def test_forgot_password_and_reset_password_flow(self):
        unknown_res = self.client.post(
            "/api/auth/forgot-password/",
            {"email": "nonexistent@example.com"},
            format="json",
        )
        self.assertEqual(unknown_res.status_code, status.HTTP_200_OK)
        self.assertFalse(PasswordResetToken.objects.exists())

        raw_token = self._request_reset_token(self.seeker.email)
        token_obj = PasswordResetToken.objects.get(user=self.seeker, is_used=False)
        self.assertNotEqual(token_obj.token, raw_token)
        self.assertEqual(token_obj.token, hash_password_reset_token(raw_token))

        mismatch_res = self.client.post(
            "/api/auth/reset-password/",
            {
                "token": raw_token,
                "new_password": "NewSeekerPass123!",
                "confirm_password": "DifferentPass123!",
            },
            format="json",
        )
        self.assertEqual(mismatch_res.status_code, status.HTTP_400_BAD_REQUEST)

        session_login = self.client.post(
            "/api/auth/login/",
            {"email": self.seeker.email, "password": "SeekerPass123!"},
            format="json",
        )
        self.assertEqual(session_login.status_code, status.HTTP_200_OK)
        old_refresh = session_login.data["refresh"]

        reset_res = self.client.post(
            "/api/auth/reset-password/",
            {
                "token": raw_token,
                "new_password": "NewSeekerPass123!",
                "confirm_password": "NewSeekerPass123!",
            },
            format="json",
        )
        self.assertEqual(reset_res.status_code, status.HTTP_200_OK)

        token_obj.refresh_from_db()
        self.assertTrue(token_obj.is_used)

        invalidated = self.client.post(
            "/api/auth/token/refresh/",
            {"refresh": old_refresh},
            format="json",
        )
        self.assertEqual(invalidated.status_code, status.HTTP_401_UNAUTHORIZED)

        # Old password fails, new password succeeds
        old_login = self.client.post(
            "/api/auth/login/",
            {"email": self.seeker.email, "password": "SeekerPass123!"},
            format="json",
        )
        self.assertEqual(old_login.status_code, status.HTTP_400_BAD_REQUEST)

        new_login = self.client.post(
            "/api/auth/login/",
            {"email": self.seeker.email, "password": "NewSeekerPass123!"},
            format="json",
        )
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)

        # Reused token is rejected
        reuse_res = self.client.post(
            "/api/auth/reset-password/",
            {
                "token": raw_token,
                "new_password": "AnotherPass123!",
                "confirm_password": "AnotherPass123!",
            },
            format="json",
        )
        self.assertEqual(reuse_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Expired token is rejected
        expired_raw = "expired-test-token"
        PasswordResetToken.objects.create(
            user=self.seeker,
            token=hash_password_reset_token(expired_raw),
            expires_at=timezone.now() - timedelta(minutes=5),
        )
        expired_res = self.client.post(
            "/api/auth/reset-password/",
            {
                "token": expired_raw,
                "new_password": "AnotherPass123!",
                "confirm_password": "AnotherPass123!",
            },
            format="json",
        )
        self.assertEqual(expired_res.status_code, status.HTTP_400_BAD_REQUEST)

    # --------------------------------------------------
    # 3. ROLE-BASED ACCESS
    # --------------------------------------------------

    def test_job_seeker_cannot_post_jobs(self):
        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/jobs/",
            {
                "job_title": "Test Job",
                "job_description": "Test description",
                "category": self.category.category_id,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_recruiter_can_access_own_profile(self):
        self._authenticate(self.recruiter)

        response = self.client.get("/api/recruiter/profile/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_recruiter_cannot_access_admin_dashboard(self):
        self._authenticate(self.recruiter)

        response = self.client.get("/api/admin/dashboard/")

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_admin_can_access_admin_dashboard(self):
        self._authenticate(self.admin)

        response = self.client.get("/api/admin/dashboard/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("stats", response.data)
        self.assertIn("recent_users", response.data)
        self.assertIn("recent_jobs", response.data)
        self.assertIn("recent_companies", response.data)
        self.assertIn("recent_applications", response.data)
        self.assertIn("total_companies", response.data["stats"])
        self.assertEqual(response.data["stats"]["total_companies"], 1)

    # --------------------------------------------------
    # 4. JOB SEEKER PROFILE
    # --------------------------------------------------

    def test_seeker_can_view_own_profile(self):
        self._authenticate(self.seeker)

        response = self.client.get("/api/job-seeker/profile/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data["seeker_id"],
            self.seeker_profile.seeker_id,
        )

    def test_seeker_can_update_own_profile(self):
        self._authenticate(self.seeker)

        response = self.client.patch(
            "/api/job-seeker/profile/",
            {
                "location": "Navi Mumbai",
                "headline": "Aspiring Full Stack Developer",
            },
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.seeker_profile.refresh_from_db()
        self.assertEqual(
            self.seeker_profile.location,
            "Navi Mumbai",
        )

    def test_seeker_can_add_candidate_skill(self):
        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/candidate-skills/",
            {
                "skill_name": "Python",
                "proficiency_level": "Intermediate",
                "years_experience": 1,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

    # --------------------------------------------------
    # 5. JOB LISTINGS
    # --------------------------------------------------

    def test_public_job_list_only_shows_approved_jobs(self):
        approved_job = self._create_job("Approved Developer")

        pending_job = self._create_job("Pending Developer")
        pending_job.approval_status = Job.APPROVAL_PENDING
        pending_job.save()

        response = self.client.get("/api/jobs/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        returned_ids = [
            item["job_id"]
            for item in response.data["results"]
        ]

        self.assertIn(approved_job.job_id, returned_ids)
        self.assertNotIn(pending_job.job_id, returned_ids)

    def test_admin_can_approve_pending_job(self):
        pending_job = self._create_job("Approval Test")
        pending_job.approval_status = Job.APPROVAL_PENDING
        pending_job.save()

        self._authenticate(self.admin)

        response = self.client.patch(
            f"/api/admin/jobs/{pending_job.job_id}/status/",
            {"approval_status": Job.APPROVAL_APPROVED},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        pending_job.refresh_from_db()
        self.assertEqual(
            pending_job.approval_status,
            Job.APPROVAL_APPROVED,
        )

    def test_recruiter_can_view_own_jobs(self):
        self._create_job()

        self._authenticate(self.recruiter)

        response = self.client.get("/api/recruiter/jobs/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data["count"], 1)

    # --------------------------------------------------
    # 6. RESUMES
    # --------------------------------------------------

    def test_seeker_can_upload_pdf_resume(self):
        self._authenticate(self.seeker)

        response = self._upload_resume()

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        self.assertEqual(
            Resume.objects.filter(seeker=self.seeker_profile).count(),
            1,
        )

    def test_invalid_resume_file_is_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self._authenticate(self.seeker)

        invalid_file = SimpleUploadedFile(
            "invalid.pdf",
            b"This is not a PDF file.",
            content_type="application/pdf",
        )

        response = self.client.post(
            "/api/resumes/",
            {"file_path": invalid_file},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_resume_list_is_private(self):
        self._authenticate(self.recruiter)

        response = self.client.get("/api/resumes/")

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_resume_download_requires_permission(self):
        resume = self._create_resume()

        self._authenticate(self.recruiter)

        response = self.client.get(
            f"/api/resumes/{resume.resume_id}/download/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_resume_owner_can_download_resume(self):
        resume = self._create_resume()

        self._authenticate(self.seeker)

        response = self.client.get(
            f"/api/resumes/{resume.resume_id}/download/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("application/pdf", response["Content-Type"])

    def test_seeker_can_list_set_default_and_delete_resumes(self):
        self._authenticate(self.seeker)
        first = self._upload_resume()
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)

        second_file = SimpleUploadedFile(
            "second_resume.pdf",
            PDF_CONTENT,
            content_type="application/pdf",
        )
        second = self.client.post(
            "/api/resumes/",
            {"file_path": second_file, "resume_title": "Second Resume"},
            format="multipart",
        )
        self.assertEqual(second.status_code, status.HTTP_201_CREATED, second.data)
        self.assertFalse(second.data["is_default"])

        default_res = self.client.post(
            f"/api/resumes/{second.data['resume_id']}/set-default/"
        )
        self.assertEqual(default_res.status_code, status.HTTP_200_OK)
        self.assertTrue(default_res.data["is_default"])

        listing = self.client.get("/api/resumes/")
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        resumes = listing.data if isinstance(listing.data, list) else listing.data["results"]
        self.assertEqual(len(resumes), 2)
        default_ids = [item["resume_id"] for item in resumes if item["is_default"]]
        self.assertEqual(default_ids, [second.data["resume_id"]])

        delete_res = self.client.delete(
            f"/api/resumes/{second.data['resume_id']}/"
        )
        self.assertEqual(delete_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(
            Resume.objects.filter(seeker=self.seeker_profile).count(),
            1,
        )
        self.assertTrue(
            Resume.objects.get(seeker=self.seeker_profile).is_default
        )

    # --------------------------------------------------
    # 7. APPLICATIONS
    # --------------------------------------------------

    def test_seeker_can_list_and_filter_own_applications(self):
        shortlisted_job = self._create_job("Shortlisted Role")
        pending_job = self._create_job("Pending Role")
        Application.objects.create(
            job=shortlisted_job,
            seeker=self.seeker_profile,
            application_status=Application.STATUS_SHORTLISTED,
        )
        Application.objects.create(
            job=pending_job,
            seeker=self.seeker_profile,
            application_status=Application.STATUS_SELECTED,
        )

        self._authenticate(self.seeker)
        listing = self.client.get("/api/applications/")
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(listing.data["count"], 2)
        first = listing.data["results"][0]
        self.assertIn("job_title", first)
        self.assertIn("company_name", first)
        self.assertIn("job_location", first)
        self.assertIn("applied_at", first)
        self.assertIn("application_status", first)

        selected = self.client.get("/api/applications/?status=selected")
        self.assertEqual(selected.status_code, status.HTTP_200_OK)
        self.assertEqual(selected.data["count"], 1)
        self.assertEqual(selected.data["results"][0]["application_status"], "selected")

        rejected = self.client.get("/api/applications/?status=rejected")
        self.assertEqual(rejected.data["count"], 0)

    def test_seeker_can_apply_for_approved_job(self):
        job = self._create_job()

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/applications/",
            {
                "job": job.job_id,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        self.assertTrue(
            Application.objects.filter(
                job=job,
                seeker=self.seeker_profile,
            ).exists()
        )

    def test_duplicate_application_is_rejected(self):
        job = self._create_job()

        Application.objects.create(
            job=job,
            seeker=self.seeker_profile,
        )

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/applications/",
            {"job": job.job_id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_seeker_cannot_apply_for_pending_job(self):
        job = self._create_job()
        job.approval_status = Job.APPROVAL_PENDING
        job.save()

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/applications/",
            {"job": job.job_id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_job_cannot_be_deleted_by_recruiter_after_application(self):
        job = self._create_job()

        Application.objects.create(
            job=job,
            seeker=self.seeker_profile,
        )

        self._authenticate(self.recruiter)

        response = self.client.delete(
            f"/api/jobs/{job.job_id}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_409_CONFLICT,
        )

        self.assertTrue(
            Job.objects.filter(job_id=job.job_id).exists()
        )

    def test_recruiter_can_view_own_applications(self):
        job = self._create_job()

        Application.objects.create(
            job=job,
            seeker=self.seeker_profile,
        )

        self._authenticate(self.recruiter)

        response = self.client.get("/api/recruiter/applications/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data["count"], 1)

    def test_recruiter_can_shortlist_applicant(self):
        job = self._create_job()

        application = Application.objects.create(
            job=job,
            seeker=self.seeker_profile,
        )

        self._authenticate(self.recruiter)

        response = self.client.post(
            f"/api/recruiter/applications/{application.application_id}/shortlist/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        application.refresh_from_db()
        self.assertEqual(
            application.application_status,
            Application.STATUS_SHORTLISTED,
        )

    def test_recruiter_notes_update_does_not_duplicate_status_notification(self):
        job = self._create_job()
        application = Application.objects.create(
            job=job,
            seeker=self.seeker_profile,
        )

        self._authenticate(self.recruiter)

        shortlist_response = self.client.patch(
            f"/api/recruiter/applications/{application.application_id}/status/",
            {"application_status": Application.STATUS_SHORTLISTED},
            format="json",
        )
        self.assertEqual(shortlist_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            Notification.objects.filter(
                user=self.seeker,
                title="Application Shortlisted",
            ).count(),
            1,
        )

        notes_response = self.client.patch(
            f"/api/recruiter/applications/{application.application_id}/status/",
            {"recruiter_notes": "Private note about the candidate."},
            format="json",
        )
        self.assertEqual(notes_response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            Notification.objects.filter(
                user=self.seeker,
                title="Application Shortlisted",
            ).count(),
            1,
        )

    # --------------------------------------------------
    # 8. SAVED JOBS
    # --------------------------------------------------

    def test_seeker_can_save_approved_job(self):
        job = self._create_job()

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/saved-jobs/",
            {"job": job.job_id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        self.assertTrue(
            SavedJob.objects.filter(
                seeker=self.seeker_profile,
                job=job,
            ).exists()
        )

    def test_duplicate_saved_job_is_rejected(self):
        job = self._create_job()

        SavedJob.objects.create(
            seeker=self.seeker_profile,
            job=job,
        )

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/saved-jobs/",
            {"job": job.job_id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_seeker_can_remove_saved_job(self):
        job = self._create_job()

        saved = SavedJob.objects.create(
            seeker=self.seeker_profile,
            job=job,
        )

        self._authenticate(self.seeker)

        response = self.client.delete(
            f"/api/saved-jobs/{saved.saved_job_id}/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        self.assertFalse(
            SavedJob.objects.filter(
                saved_job_id=saved.saved_job_id
            ).exists()
        )

    # --------------------------------------------------
    # 9. NOTIFICATIONS
    # --------------------------------------------------

    def test_application_creates_notifications(self):
        job = self._create_job()

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/applications/",
            {"job": job.job_id},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        self.assertTrue(
            Notification.objects.filter(user=self.seeker).exists()
        )

        self.assertTrue(
            Notification.objects.filter(user=self.recruiter).exists()
        )

    def test_user_can_mark_notification_as_read(self):
        notification = Notification.objects.create(
            user=self.seeker,
            title="Test Notification",
            message="Test notification message",
            notification_type="system",
        )

        self._authenticate(self.seeker)

        response = self.client.patch(
            f"/api/notifications/{notification.notification_id}/read/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        notification.refresh_from_db()
        self.assertTrue(notification.is_read)
        self.assertIsNotNone(notification.read_at)

    def test_user_cannot_mark_another_users_notification_read(self):
        notification = Notification.objects.create(
            user=self.recruiter,
            title="Private Notification",
            message="Private message",
            notification_type="system",
        )

        self._authenticate(self.seeker)

        response = self.client.patch(
            f"/api/notifications/{notification.notification_id}/read/"
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_mark_all_notifications_read(self):
        Notification.objects.create(
            user=self.seeker,
            title="Notification One",
            message="Message One",
            notification_type="system",
        )

        Notification.objects.create(
            user=self.seeker,
            title="Notification Two",
            message="Message Two",
            notification_type="system",
        )

        self._authenticate(self.seeker)

        response = self.client.post(
            "/api/notifications/mark-all-read/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["marked_read"], 2)

        self.assertFalse(
            Notification.objects.filter(
                user=self.seeker,
                is_read=False,
            ).exists()
        )

    def test_notification_list_includes_unread_count_and_delete(self):
        unread = Notification.objects.create(
            user=self.seeker,
            title="Unread Title",
            message="Unread message",
            notification_type="application",
        )
        Notification.objects.create(
            user=self.seeker,
            title="Read Title",
            message="Read message",
            notification_type="system",
            is_read=True,
        )

        self._authenticate(self.seeker)
        listing = self.client.get("/api/notifications/")
        self.assertEqual(listing.status_code, status.HTTP_200_OK)
        self.assertEqual(listing.data["count"], 2)
        self.assertEqual(listing.data["unread_count"], 1)
        self.assertEqual(listing.data["results"][0]["title"], "Unread Title")

        delete_res = self.client.delete(
            f"/api/notifications/{unread.notification_id}/"
        )
        self.assertEqual(delete_res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(
            Notification.objects.filter(notification_id=unread.notification_id).exists()
        )

    # --------------------------------------------------
    # 10. REPORTED JOBS
    # --------------------------------------------------

    def test_seeker_can_report_a_job(self):
        job = self._create_job()

        self._authenticate(self.seeker)

        response = self.client.post(
            f"/api/jobs/{job.job_id}/report/",
            {
                "reason": "Incorrect job information",
                "details": "The job information needs to be reviewed.",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        self.assertTrue(
            ReportedJob.objects.filter(
                job=job,
                reported_by=self.seeker,
            ).exists()
        )

    def test_admin_can_resolve_reported_job(self):
        job = self._create_job()

        report = ReportedJob.objects.create(
            job=job,
            reported_by=self.seeker,
            reason="Incorrect information",
            details="Please review this job.",
        )

        self._authenticate(self.admin)

        response = self.client.patch(
            f"/api/admin/reported-jobs/{report.report_id}/",
            {"status": ReportedJob.STATUS_RESOLVED},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        report.refresh_from_db()
        self.assertEqual(
            report.status,
            ReportedJob.STATUS_RESOLVED,
        )
        self.assertEqual(report.reviewed_by, self.admin)

    # --------------------------------------------------
    # 11. ADMIN USER MANAGEMENT
    # --------------------------------------------------

    def test_admin_can_deactivate_user(self):
        self._authenticate(self.admin)

        response = self.client.patch(
            f"/api/admin/users/{self.seeker.user_id}/",
            {"status": User.STATUS_INACTIVE},
            format="json",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.seeker.refresh_from_db()
        self.assertEqual(self.seeker.status, User.STATUS_INACTIVE)
        self.assertFalse(self.seeker.is_active)

    def test_admin_account_cannot_be_deactivated(self):
        self._authenticate(self.admin)

        response = self.client.patch(
            f"/api/admin/users/{self.admin.user_id}/",
            {"status": User.STATUS_INACTIVE},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_deactivated_user_cannot_login(self):
        self.seeker.status = User.STATUS_INACTIVE
        self.seeker.save()

        response = self.client.post(
            "/api/auth/login/",
            {
                "email": self.seeker.email,
                "password": "SeekerPass123!",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    # --------------------------------------------------
    # 12. PROFILE IMAGE FILE HANDLING
    # --------------------------------------------------

    def test_profile_image_missing_file_returns_404(self):
        self.seeker.profile_image = "profile_images/missing-test.png"
        self.seeker.save(update_fields=["profile_image"])

        self._authenticate(self.seeker)

        response = self.client.get("/api/auth/profile-image/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data["detail"],
            "Profile image not found on storage.",
        )

    def test_profile_image_valid_file_returns_200(self):
        self._authenticate(self.seeker)

        upload = SimpleUploadedFile(
            "test-profile.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        upload_response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": upload},
            format="multipart",
        )

        self.assertEqual(upload_response.status_code, status.HTTP_200_OK)
        self.assertEqual(upload_response.data.get("status"), "pending")

        process_pending_uploads(self)

        response = self.client.get("/api/auth/profile-image/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def _upload_profile_image(self, user, filename="test-profile.png"):
        self._authenticate(user)

        upload = SimpleUploadedFile(
            filename,
            PNG_CONTENT,
            content_type="image/png",
        )

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data.get("status"), "pending")
        process_pending_uploads(self)
        user.refresh_from_db()
        self.assertTrue(user.profile_image.name)
        return response

    def test_profile_image_target_endpoint_serves_own_image(self):
        self._upload_profile_image(self.seeker)

        response = self.client.get(
            f"/api/auth/profile-image/{self.seeker.user_id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response.close()

    def test_admin_can_access_job_seeker_profile_image_by_user_id(self):
        self._upload_profile_image(self.seeker)
        self._authenticate(self.admin)

        profile_response = self.client.get(
            f"/api/job-seekers/{self.seeker_profile.seeker_id}/"
        )

        self.assertEqual(profile_response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            profile_response.data["profile_image_url"].endswith(
                f"/api/auth/profile-image/{self.seeker.user_id}/"
            )
        )

        image_response = self.client.get(
            f"/api/auth/profile-image/{self.seeker.user_id}/"
        )

        self.assertEqual(image_response.status_code, status.HTTP_200_OK)
        image_response.close()

    def test_recruiter_cannot_access_job_seeker_profile_image_by_user_id(self):
        self._upload_profile_image(self.seeker)
        self._authenticate(self.recruiter)

        response = self.client.get(
            f"/api/auth/profile-image/{self.seeker.user_id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_other_job_seeker_cannot_access_profile_image_by_user_id(self):
        self._upload_profile_image(self.seeker)
        other_seeker = self._register_user(
            email="other-seeker@example.com",
            password="OtherSeekerPass123!",
            full_name="Other Seeker",
        )
        self._authenticate(other_seeker)

        response = self.client.get(
            f"/api/auth/profile-image/{self.seeker.user_id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_target_profile_image_returns_404_when_missing(self):
        self._authenticate(self.admin)

        response = self.client.get(
            f"/api/auth/profile-image/{self.seeker.user_id}/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data["detail"],
            "No profile image uploaded.",
        )

    def test_target_profile_image_returns_404_for_unknown_user(self):
        self._authenticate(self.admin)

        response = self.client.get("/api/auth/profile-image/999999/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_existing_self_service_profile_image_endpoint_remains_compatible(self):
        self._upload_profile_image(self.seeker)

        get_response = self.client.get("/api/auth/profile-image/")
        self.assertEqual(get_response.status_code, status.HTTP_200_OK)
        get_response.close()

        delete_response = self.client.delete("/api/auth/profile-image/")
        self.assertEqual(delete_response.status_code, status.HTTP_200_OK)

        missing_response = self.client.get("/api/auth/profile-image/")
        self.assertEqual(missing_response.status_code, status.HTTP_404_NOT_FOUND)

        target_response = self.client.get(
            f"/api/auth/profile-image/{self.seeker.user_id}/"
        )
        self.assertEqual(target_response.status_code, status.HTTP_404_NOT_FOUND)

    # --------------------------------------------------
    # 13. JOB OFFERS
    # --------------------------------------------------

    def test_job_offers_require_authentication(self):
        response = self.client.get("/api/job-offers/")

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_recruiter_can_create_and_list_own_job_offers(self):
        application = self._create_application()

        self._authenticate(self.recruiter)

        response = self.client.post(
            "/api/job-offers/",
            {
                "application": application.application_id,
                "offered_salary": "75000.00",
                "offer_status": "Pending",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        offer = JobOffer.objects.get(offer_id=response.data["offer_id"])

        self.assertEqual(offer.company_id, application.job.company_id)
        self.assertEqual(offer.recruiter_id, application.job.recruiter_id)

        list_response = self.client.get("/api/job-offers/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data["count"], 1)
        self.assertEqual(
            list_response.data["results"][0]["offer_id"],
            offer.offer_id,
        )

    def test_recruiter_cannot_create_offer_for_another_recruiters_application(self):
        other_recruiter = self._register_user(
            email="other-recruiter@example.com",
            password="OtherRecruiterPass123!",
            full_name="Other Recruiter",
            role=User.ROLE_RECRUITER,
            company_name="Other Company",
        )

        other_job = Job.objects.create(
            company=other_recruiter.recruiter_profile.company,
            recruiter=other_recruiter.recruiter_profile,
            category=self.category,
            job_title="Other Developer",
            job_description="Another test job description.",
            location="Pune",
            salary=40000,
            job_type="Full-time",
            work_mode="On-site",
            status=Job.STATUS_ACTIVE,
            approval_status=Job.APPROVAL_APPROVED,
        )
        application = self._create_application(job=other_job)

        self._authenticate(self.recruiter)

        response = self.client.post(
            "/api/job-offers/",
            {
                "application": application.application_id,
                "offered_salary": "75000.00",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
            response.data,
        )
        self.assertFalse(JobOffer.objects.exists())

    def test_job_seeker_can_accept_or_reject_own_offer_only(self):
        offer = self._create_offer()
        application = offer.application

        self._authenticate(self.seeker)

        list_response = self.client.get("/api/job-offers/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data["count"], 1)

        detail_response = self.client.get(
            f"/api/job-offers/{offer.offer_id}/"
        )

        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.data["offer_id"], offer.offer_id)
        self.assertEqual(
            detail_response.data["candidate_name"],
            self.seeker_profile.full_name,
        )

        self.assertNotIn("cover_letter", detail_response.data)
        self.assertNotIn("recruiter_notes", detail_response.data)
        self.assertNotIn("candidate_email", detail_response.data)
        self.assertNotIn("resume", detail_response.data)

        # Candidates can accept their own offer.
        accept_response = self.client.patch(
            f"/api/job-offers/{offer.offer_id}/",
            {"offer_status": "Accepted"},
            format="json",
        )
        self.assertEqual(accept_response.status_code, status.HTTP_200_OK)
        self.assertEqual(accept_response.data["offer_status"], "Accepted")

        offer.refresh_from_db()
        self.assertEqual(offer.offer_status, "Accepted")

        # Candidates can reject their own offer.
        reject_response = self.client.patch(
            f"/api/job-offers/{offer.offer_id}/",
            {"offer_status": "Rejected"},
            format="json",
        )
        self.assertEqual(reject_response.status_code, status.HTTP_200_OK)
        offer.refresh_from_db()
        self.assertEqual(offer.offer_status, "Rejected")

        # Other offer fields remain controlled by recruiter/admin.
        salary_response = self.client.patch(
            f"/api/job-offers/{offer.offer_id}/",
            {"offered_salary": "999999.00"},
            format="json",
        )
        self.assertEqual(salary_response.status_code, status.HTTP_400_BAD_REQUEST)
        offer.refresh_from_db()
        self.assertEqual(str(offer.offered_salary), "50000.00")

        # Candidates cannot set a non-decision status.
        pending_response = self.client.patch(
            f"/api/job-offers/{offer.offer_id}/",
            {"offer_status": "Pending"},
            format="json",
        )
        self.assertEqual(pending_response.status_code, status.HTTP_400_BAD_REQUEST)

        # Candidates cannot create offers.
        create_response = self.client.post(
            "/api/job-offers/",
            {
                "application": application.application_id,
                "offered_salary": "75000.00",
            },
            format="json",
        )

        self.assertEqual(
            create_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Candidates cannot delete offers.
        delete_response = self.client.delete(
            f"/api/job-offers/{offer.offer_id}/"
        )
        self.assertEqual(delete_response.status_code, status.HTTP_403_FORBIDDEN)

    def test_other_seeker_cannot_view_offer(self):
        offer = self._create_offer()

        other_seeker = self._register_user(
            email="other-seeker@example.com",
            password="OtherSeekerPass123!",
            full_name="Other Seeker",
            role=User.ROLE_JOB_SEEKER,
        )

        self._authenticate(other_seeker)

        detail_response = self.client.get(
            f"/api/job-offers/{offer.offer_id}/"
        )

        self.assertEqual(
            detail_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        list_response = self.client.get("/api/job-offers/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data["count"], 0)

    def test_other_recruiter_cannot_view_or_modify_offer(self):
        offer = self._create_offer()

        other_recruiter = self._register_user(
            email="other-recruiter@example.com",
            password="OtherRecruiterPass123!",
            full_name="Other Recruiter",
            role=User.ROLE_RECRUITER,
            company_name="Other Company",
        )

        self._authenticate(other_recruiter)

        detail_response = self.client.get(
            f"/api/job-offers/{offer.offer_id}/"
        )

        self.assertEqual(
            detail_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        patch_response = self.client.patch(
            f"/api/job-offers/{offer.offer_id}/",
            {"offer_status": "Accepted"},
            format="json",
        )

        self.assertEqual(
            patch_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        list_response = self.client.get("/api/job-offers/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data["count"], 0)

    def test_admin_can_list_update_and_delete_any_offer(self):
        offer = self._create_offer()

        self._authenticate(self.admin)

        list_response = self.client.get("/api/job-offers/")

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data["count"], 1)

        patch_response = self.client.patch(
            f"/api/job-offers/{offer.offer_id}/",
            {"offer_status": "Accepted"},
            format="json",
        )

        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_response.data["offer_status"], "Accepted")

        offer.refresh_from_db()
        self.assertEqual(offer.offer_status, "Accepted")

        delete_response = self.client.delete(
            f"/api/job-offers/{offer.offer_id}/"
        )

        self.assertEqual(
            delete_response.status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertFalse(JobOffer.objects.exists())

    # --------------------------------------------------
    # 14. SAFE FILE LIFECYCLE CLEANUP
    # --------------------------------------------------

    def test_profile_photo_replacement_and_deletion_cleanup_after_commit(self):
        self._upload_profile_image(self.seeker, filename="first-profile.png")
        self.seeker.refresh_from_db()
        first_name = self.seeker.profile_image.name
        self.assertTrue(default_storage.exists(first_name))

        replacement = SimpleUploadedFile(
            "second-profile.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        with self.captureOnCommitCallbacks(execute=True):
            replace_response = self.client.post(
                "/api/auth/profile-image/",
                {"profile_image": replacement},
                format="multipart",
            )

        self.assertEqual(replace_response.status_code, status.HTTP_200_OK)
        process_pending_uploads(self)
        self.seeker.refresh_from_db()
        second_name = self.seeker.profile_image.name
        self.assertNotEqual(first_name, second_name)
        self.assertFalse(default_storage.exists(first_name))
        self.assertTrue(default_storage.exists(second_name))

        with self.captureOnCommitCallbacks(execute=True):
            delete_response = self.client.delete("/api/auth/profile-image/")

        self.assertEqual(delete_response.status_code, status.HTTP_200_OK)
        self.seeker.refresh_from_db()
        self.assertFalse(self.seeker.profile_image)
        self.assertFalse(default_storage.exists(second_name))

    def test_failed_profile_photo_save_preserves_old_file(self):
        self._upload_profile_image(self.seeker, filename="preserve-profile.png")
        self.seeker.refresh_from_db()
        old_name = self.seeker.profile_image.name

        replacement = SimpleUploadedFile(
            "failed-profile.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        queued_response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": replacement},
            format="multipart",
        )
        self.assertEqual(queued_response.status_code, status.HTTP_200_OK)

        from .file_scanner import DeterministicTestScanner
        from .stored_file_worker import process_stored_files

        with patch.object(
            User,
            "save",
            side_effect=RuntimeError("simulated profile save failure"),
        ):
            result = process_stored_files(scanner=DeterministicTestScanner())

        self.assertEqual(result.failures, 1)
        self.assertTrue(default_storage.exists(old_name))
        self.seeker.refresh_from_db()
        self.assertEqual(self.seeker.profile_image.name, old_name)

    def test_invalid_profile_photo_upload_preserves_existing_file(self):
        self._upload_profile_image(self.seeker, filename="valid-profile.png")
        self.seeker.refresh_from_db()
        old_name = self.seeker.profile_image.name

        invalid = SimpleUploadedFile(
            "invalid-profile.png",
            b"not-a-png-image",
            content_type="image/png",
        )

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": invalid},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(default_storage.exists(old_name))
        self.seeker.refresh_from_db()
        self.assertEqual(self.seeker.profile_image.name, old_name)

    def test_resume_replacement_and_deletion_cleanup_after_commit(self):
        self._authenticate(self.seeker)
        resume = self._create_resume()
        old_name = resume.file_path.name
        self.assertTrue(default_storage.exists(old_name))

        replacement = SimpleUploadedFile(
            "replacement_resume.pdf",
            PDF_CONTENT,
            content_type="application/pdf",
        )

        with self.captureOnCommitCallbacks(execute=True):
            replace_response = self.client.patch(
                f"/api/resumes/{resume.resume_id}/",
                {
                    "file_path": replacement,
                    "resume_title": "Replaced Resume",
                },
                format="multipart",
            )

        self.assertEqual(replace_response.status_code, status.HTTP_200_OK)
        process_pending_uploads(self)
        resume.refresh_from_db()
        new_name = resume.file_path.name
        self.assertNotEqual(old_name, new_name)
        self.assertFalse(default_storage.exists(old_name))
        self.assertTrue(default_storage.exists(new_name))

        application = self._create_application()
        application.resume = resume
        application.save(update_fields=["resume"])

        with self.captureOnCommitCallbacks(execute=True):
            delete_response = self.client.delete(
                f"/api/resumes/{resume.resume_id}/"
            )

        self.assertEqual(
            delete_response.status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertFalse(Resume.objects.filter(pk=resume.pk).exists())
        self.assertFalse(default_storage.exists(new_name))

        application.refresh_from_db()
        self.assertIsNone(application.resume_id)

    def test_failed_resume_update_preserves_old_file(self):
        self._authenticate(self.seeker)
        resume = self._create_resume()
        old_name = resume.file_path.name

        replacement = SimpleUploadedFile(
            "failed_replacement.pdf",
            PDF_CONTENT,
            content_type="application/pdf",
        )

        with patch.object(
            Resume,
            "save",
            side_effect=RuntimeError("simulated resume save failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.patch(
                    f"/api/resumes/{resume.resume_id}/",
                    {
                        "file_path": replacement,
                        "resume_title": "Failed Resume Update",
                    },
                    format="multipart",
                )

        self.assertTrue(default_storage.exists(old_name))
        resume.refresh_from_db()
        self.assertEqual(resume.file_path.name, old_name)

    def test_company_logo_replacement_and_clearing_cleanup_after_commit(self):
        self._authenticate(self.recruiter)
        company = Company.objects.get(pk=self.company.company_id)

        first_logo = SimpleUploadedFile(
            "first-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        with self.captureOnCommitCallbacks(execute=True):
            first_response = self.client.patch(
                f"/api/companies/{company.company_id}/",
                {"logo": first_logo},
                format="multipart",
            )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        process_pending_uploads(self)
        company.refresh_from_db()
        first_name = company.logo.name
        self.assertTrue(default_storage.exists(first_name))

        second_logo = SimpleUploadedFile(
            "second-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        with self.captureOnCommitCallbacks(execute=True):
            replace_response = self.client.patch(
                f"/api/companies/{company.company_id}/",
                {"logo": second_logo},
                format="multipart",
            )

        self.assertEqual(replace_response.status_code, status.HTTP_200_OK)
        process_pending_uploads(self)
        company.refresh_from_db()
        second_name = company.logo.name
        self.assertNotEqual(first_name, second_name)
        self.assertFalse(default_storage.exists(first_name))
        self.assertTrue(default_storage.exists(second_name))

        with self.captureOnCommitCallbacks(execute=True):
            clear_response = self.client.patch(
                f"/api/companies/{company.company_id}/",
                {"logo": None},
                format="json",
            )

        self.assertEqual(clear_response.status_code, status.HTTP_200_OK)
        company.refresh_from_db()
        self.assertFalse(company.logo)
        self.assertFalse(default_storage.exists(second_name))

    def test_failed_company_logo_update_preserves_old_file(self):
        self._authenticate(self.recruiter)
        company = Company.objects.get(pk=self.company.company_id)

        first_logo = SimpleUploadedFile(
            "preserve-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        with self.captureOnCommitCallbacks(execute=True):
            first_response = self.client.patch(
                f"/api/companies/{company.company_id}/",
                {"logo": first_logo},
                format="multipart",
            )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)
        process_pending_uploads(self)
        company.refresh_from_db()
        old_name = company.logo.name
        self.assertTrue(default_storage.exists(old_name))

        replacement = SimpleUploadedFile(
            "failed-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        with patch.object(
            Company,
            "save",
            side_effect=RuntimeError("simulated company save failure"),
        ):
            with self.assertRaises(RuntimeError):
                self.client.patch(
                    f"/api/companies/{company.company_id}/",
                    {"logo": replacement},
                    format="multipart",
                )

        self.assertTrue(default_storage.exists(old_name))
        company.refresh_from_db()
        self.assertEqual(company.logo.name, old_name)

    def test_shared_stored_file_is_not_deleted_while_referenced(self):
        self._authenticate(self.seeker)
        first_resume = self._create_resume()
        shared_name = first_resume.file_path.name

        second_resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title="Shared Reference Resume",
            file_path=shared_name,
            file_size=len(PDF_CONTENT),
            is_default=False,
        )

        replacement = SimpleUploadedFile(
            "shared_replacement.pdf",
            PDF_CONTENT,
            content_type="application/pdf",
        )

        with self.captureOnCommitCallbacks(execute=True):
            replace_response = self.client.patch(
                f"/api/resumes/{first_resume.resume_id}/",
                {
                    "file_path": replacement,
                    "resume_title": "Replaced Shared Resume",
                },
                format="multipart",
            )

        self.assertEqual(replace_response.status_code, status.HTTP_200_OK)
        process_pending_uploads(self)
        first_resume.refresh_from_db()
        second_resume.refresh_from_db()
        self.assertNotEqual(first_resume.file_path.name, shared_name)
        self.assertEqual(second_resume.file_path.name, shared_name)
        self.assertTrue(default_storage.exists(shared_name))

        with self.captureOnCommitCallbacks(execute=True):
            delete_response = self.client.delete(
                f"/api/resumes/{second_resume.resume_id}/"
            )

        self.assertEqual(
            delete_response.status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertFalse(default_storage.exists(shared_name))

    def test_storage_delete_failure_keeps_committed_profile_clear(self):
        self._upload_profile_image(
            self.seeker,
            filename="delete-failure-profile.png",
        )
        self.seeker.refresh_from_db()
        old_name = self.seeker.profile_image.name

        with patch.object(
            default_storage,
            "delete",
            side_effect=OSError("simulated storage delete failure"),
        ):
            with self.captureOnCommitCallbacks(execute=True):
                delete_response = self.client.delete(
                    "/api/auth/profile-image/"
                )

        self.assertEqual(delete_response.status_code, status.HTTP_200_OK)
        self.seeker.refresh_from_db()
        self.assertFalse(self.seeker.profile_image)
        self.assertTrue(default_storage.exists(old_name))

    def test_duplicate_cleanup_schedule_deletes_once(self):
        self._upload_profile_image(
            self.seeker,
            filename="duplicate-cleanup-profile.png",
        )
        self.seeker.refresh_from_db()
        old_name = self.seeker.profile_image.name
        self.seeker.profile_image = None
        self.seeker.save(update_fields=["profile_image"])
        StoredFile.objects.filter(
            profile_owner=self.seeker,
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
            is_current=True,
        ).update(is_current=False)

        with patch.object(
            default_storage,
            "delete",
            wraps=default_storage.delete,
        ) as delete_mock:
            with self.captureOnCommitCallbacks(execute=True):
                with transaction.atomic():
                    schedule_stored_file_deletion(
                        default_storage,
                        old_name,
                    )
                    schedule_stored_file_deletion(
                        default_storage,
                        old_name,
                    )

            self.assertEqual(delete_mock.call_count, 1)
            self.assertFalse(default_storage.exists(old_name))

    # --------------------------------------------------
    # 15. CASCADE, ORM, AND ADMIN FILE CLEANUP
    # --------------------------------------------------

    def test_direct_user_deletion_cleans_up_profile_photo(self):
        self._upload_profile_image(
            self.seeker,
            filename="user-delete-profile.png",
        )
        self.seeker.refresh_from_db()
        old_name = self.seeker.profile_image.name
        user_id = self.seeker.user_id
        self.assertTrue(default_storage.exists(old_name))

        with self.captureOnCommitCallbacks(execute=True):
            self.seeker.delete()

        self.assertFalse(User.objects.filter(pk=user_id).exists())
        self.assertFalse(default_storage.exists(old_name))

    def test_user_cascade_deletion_cleans_up_related_resume_files(self):
        resume = self._create_resume()
        old_name = resume.file_path.name
        user_id = self.seeker.user_id
        resume_id = resume.resume_id
        self.assertTrue(default_storage.exists(old_name))

        with self.captureOnCommitCallbacks(execute=True):
            self.seeker.delete()

        self.assertFalse(User.objects.filter(pk=user_id).exists())
        self.assertFalse(Resume.objects.filter(pk=resume_id).exists())
        self.assertFalse(default_storage.exists(old_name))

    def test_direct_job_seeker_deletion_cleans_up_resume_files(self):
        resume = self._create_resume()
        old_name = resume.file_path.name
        resume_id = resume.resume_id
        user_id = self.seeker.user_id
        self.assertTrue(default_storage.exists(old_name))

        with self.captureOnCommitCallbacks(execute=True):
            self.seeker_profile.delete()

        self.assertTrue(User.objects.filter(pk=user_id).exists())
        self.assertFalse(Resume.objects.filter(pk=resume_id).exists())
        self.assertFalse(default_storage.exists(old_name))

    def test_company_deletion_cleans_up_logo(self):
        company = Company.objects.create(
            company_name="Delete Logo Company",
            logo=SimpleUploadedFile(
                "delete-company-logo.png",
                PNG_CONTENT,
                content_type="image/png",
            ),
        )
        old_name = company.logo.name
        company_id = company.company_id
        self.assertTrue(default_storage.exists(old_name))

        with self.captureOnCommitCallbacks(execute=True):
            company.delete()

        self.assertFalse(Company.objects.filter(pk=company_id).exists())
        self.assertFalse(default_storage.exists(old_name))

    def test_direct_resume_deletion_cleans_up_file(self):
        resume = self._create_resume()
        old_name = resume.file_path.name
        resume_id = resume.resume_id
        self.assertTrue(default_storage.exists(old_name))

        with self.captureOnCommitCallbacks(execute=True):
            resume.delete()

        self.assertFalse(Resume.objects.filter(pk=resume_id).exists())
        self.assertFalse(default_storage.exists(old_name))

    def test_admin_style_resume_deletion_cleans_up_file(self):
        resume = self._create_resume()
        old_name = resume.file_path.name
        resume_id = resume.resume_id
        self.client.force_login(self.admin)
        delete_url = reverse(
            "admin:api_resume_delete",
            args=[resume_id],
        )

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(delete_url, {"post": "yes"})

        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertFalse(Resume.objects.filter(pk=resume_id).exists())
        self.assertFalse(default_storage.exists(old_name))

    def test_transaction_rollback_preserves_profile_file(self):
        self._upload_profile_image(
            self.seeker,
            filename="rollback-profile.png",
        )
        self.seeker.refresh_from_db()
        old_name = self.seeker.profile_image.name
        user_id = self.seeker.user_id

        with self.captureOnCommitCallbacks(execute=True):
            with self.assertRaises(RuntimeError):
                with transaction.atomic():
                    self.seeker.delete()
                    raise RuntimeError("simulate rollback")

        self.assertTrue(User.objects.filter(pk=user_id).exists())
        self.assertTrue(default_storage.exists(old_name))

    def test_shared_file_reference_prevents_premature_deletion(self):
        resume = self._create_resume()
        shared_name = resume.file_path.name
        other_user = self._register_user(
            email="shared-file-user@example.com",
            password="SharedFilePass123!",
            full_name="Shared File User",
        )
        other_user.profile_image = shared_name
        other_user.save(update_fields=["profile_image"])
        other_user_id = other_user.user_id

        with self.captureOnCommitCallbacks(execute=True):
            self.seeker.delete()

        self.assertFalse(Resume.objects.filter(pk=resume.resume_id).exists())
        self.assertTrue(User.objects.filter(pk=other_user_id).exists())
        self.assertTrue(default_storage.exists(shared_name))

        with self.captureOnCommitCallbacks(execute=True):
            other_user.delete()

        self.assertFalse(User.objects.filter(pk=other_user_id).exists())
        self.assertFalse(default_storage.exists(shared_name))

    def test_duplicate_cascade_cleanup_does_not_fail(self):
        first_resume = self._create_resume()
        shared_name = first_resume.file_path.name
        second_resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title="Duplicate File Resume",
            file_path=shared_name,
            file_size=len(PDF_CONTENT),
            is_default=False,
        )
        self.assertTrue(default_storage.exists(shared_name))

        with self.captureOnCommitCallbacks(execute=True):
            self.seeker_profile.delete()

        self.assertFalse(
            Resume.objects.filter(
                pk__in=[
                    first_resume.resume_id,
                    second_resume.resume_id,
                ]
            ).exists()
        )
        self.assertFalse(default_storage.exists(shared_name))


class MediaAuditCommandTests(APITestCase):
    def setUp(self):
        self.media_temp = tempfile.TemporaryDirectory()
        self.media_override = override_settings(
            MEDIA_ROOT=self.media_temp.name
        )
        self.media_override.enable()
        self.addCleanup(self.media_temp.cleanup)
        self.addCleanup(self.media_override.disable)

    def _create_user(self, email="audit-user@example.com", username="audituser"):
        return User.objects.create_user(
            username=username,
            email=email,
            password="AuditPass123!",
            full_name="Audit User",
            role=User.ROLE_JOB_SEEKER,
        )

    def _create_seeker(self, user=None):
        user = user or self._create_user()
        return JobSeeker.objects.create(
            user=user,
            full_name="Audit Seeker",
        )

    def _write_media_file(self, relative_name, size=10):
        path = Path(self.media_temp.name) / relative_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return relative_name

    def _run_audit(self):
        output = io.StringIO()
        call_command(
            "audit_media",
            "--dry-run",
            stdout=output,
        )
        return output.getvalue()

    def _snapshot_media_tree(self):
        root = Path(self.media_temp.name)
        snapshot = []

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            filenames.sort()
            current = Path(dirpath)

            for dirname in dirnames:
                directory = current / dirname
                snapshot.append(
                    (
                        "dir",
                        directory.relative_to(root).as_posix(),
                    )
                )

            for filename in filenames:
                path = current / filename
                stat_result = path.stat()
                snapshot.append(
                    (
                        "file",
                        path.relative_to(root).as_posix(),
                        stat_result.st_size,
                        stat_result.st_mtime_ns,
                    )
                )

        return sorted(snapshot)

    def _database_snapshot(self):
        return (
            list(User.objects.values_list("user_id", "profile_image")),
            list(Company.objects.values_list("company_id", "logo")),
            list(Resume.objects.values_list("resume_id", "file_path")),
        )

    def test_audit_reports_referenced_files_and_redacts_names(self):
        user = self._create_user()
        user.profile_image = self._write_media_file(
            "profile_images/referenced-profile.png",
            size=11,
        )
        user.save(update_fields=["profile_image"])

        seeker = self._create_seeker(user)
        self._write_media_file("resumes/referenced-resume.pdf", size=22)
        Resume.objects.create(
            seeker=seeker,
            resume_title="Referenced Resume",
            file_path="resumes/referenced-resume.pdf",
            is_default=True,
        )

        self._write_media_file("company_logos/referenced-logo.png", size=33)
        Company.objects.create(
            company_name="Audit Referenced Company",
            logo="company_logos/referenced-logo.png",
        )

        output = self._run_audit()

        self.assertIn("Profile photos (User.profile_image):", output)
        self.assertIn("Company logos (Company.logo):", output)
        self.assertIn("Resumes (Resume.file_path):", output)
        self.assertEqual(output.count("Present: 1"), 3)
        self.assertEqual(output.count("Missing: 0"), 3)
        self.assertIn("Total files on disk: 3", output)
        self.assertIn("Total storage size: 66 bytes", output)
        self.assertIn("Total unreferenced files: 0", output)
        self.assertIn("Empty directories: 0", output)
        self.assertIn("Result: COMPLETE", output)
        self.assertNotIn("referenced-profile.png", output)
        self.assertNotIn("referenced-resume.pdf", output)
        self.assertNotIn("referenced-logo.png", output)

    def test_audit_reports_unreferenced_files_separately(self):
        self._write_media_file("profile_images/orphan-profile.png", size=5)
        self._write_media_file("company_logos/orphan-logo.png", size=7)
        self._write_media_file("resumes/orphan-resume.pdf", size=9)
        self._write_media_file("misc/orphan-other.bin", size=11)

        output = self._run_audit()

        self.assertIn("Total files on disk: 4", output)
        self.assertIn("Total storage size: 32 bytes", output)
        self.assertIn("Total unreferenced files: 4", output)
        self.assertIn("Other/unclassified:", output)
        self.assertEqual(output.count("Unreferenced files: 1"), 4)
        self.assertNotIn("orphan-profile.png", output)
        self.assertNotIn("orphan-logo.png", output)
        self.assertNotIn("orphan-resume.pdf", output)
        self.assertNotIn("orphan-other.bin", output)

    def test_audit_reports_missing_database_references(self):
        user = self._create_user()
        user.profile_image = "profile_images/missing-profile.png"
        user.save(update_fields=["profile_image"])

        seeker = self._create_seeker(user)
        Resume.objects.create(
            seeker=seeker,
            resume_title="Missing Resume",
            file_path="resumes/missing-resume.pdf",
            is_default=True,
        )

        Company.objects.create(
            company_name="Audit Missing Company",
            logo="company_logos/missing-logo.png",
        )

        output = self._run_audit()

        self.assertEqual(output.count("Missing: 1"), 3)
        self.assertEqual(output.count("Present: 0"), 3)
        self.assertEqual(output.count("Missing references:"), 3)
        self.assertIn("Total files on disk: 0", output)
        self.assertNotIn("missing-profile.png", output)
        self.assertNotIn("missing-resume.pdf", output)
        self.assertNotIn("missing-logo.png", output)

    def test_audit_reports_shared_storage_names(self):
        self._write_media_file("resumes/shared-resume.pdf", size=8)
        seeker = self._create_seeker()

        Resume.objects.create(
            seeker=seeker,
            resume_title="Shared Resume One",
            file_path="resumes/shared-resume.pdf",
            is_default=True,
        )
        Resume.objects.create(
            seeker=seeker,
            resume_title="Shared Resume Two",
            file_path="resumes/shared-resume.pdf",
            is_default=False,
        )

        output = self._run_audit()

        self.assertIn("  Database references: 2", output)
        self.assertIn("  Unique storage names: 1", output)
        self.assertIn("  Duplicate references: 1", output)
        self.assertIn(
            "  Duplicate storage names (all categories): 1",
            output,
        )
        self.assertIn("(2 references; resumes)", output)
        self.assertNotIn("shared-resume.pdf", output)

    def test_audit_reports_empty_directories(self):
        empty_nested = (
            Path(self.media_temp.name)
            / "profile_images"
            / "empty-parent"
            / "empty-leaf"
        )
        empty_nested.mkdir(parents=True)
        (Path(self.media_temp.name) / "company_logos" / "empty-logo-dir").mkdir(
            parents=True
        )
        self._write_media_file("resumes/present.pdf", size=4)

        output = self._run_audit()

        self.assertIn("Empty directories: 2", output)
        self.assertEqual(output.count("<dir:"), 2)
        self.assertNotIn("empty-leaf", output)
        self.assertNotIn("empty-logo-dir", output)

    def test_audit_handles_missing_and_inaccessible_storage_safely(self):
        missing_root = os.path.join(
            self.media_temp.name,
            "missing-media-root",
        )

        with override_settings(MEDIA_ROOT=missing_root):
            with self.assertRaises(CommandError):
                self._run_audit()

        file_root = Path(self.media_temp.name) / "media-root-is-a-file"
        file_root.write_bytes(b"x")

        with override_settings(MEDIA_ROOT=str(file_root)):
            with self.assertRaises(CommandError):
                self._run_audit()

        output = io.StringIO()
        with patch(
            "api.management.commands.audit_media.os.scandir",
            side_effect=PermissionError("simulated inaccessible storage"),
        ):
            with self.assertRaises(CommandError):
                call_command(
                    "audit_media",
                    "--dry-run",
                    stdout=output,
                )

        self.assertIn("Result: INCOMPLETE", output.getvalue())

    def test_audit_requires_dry_run_and_is_read_only(self):
        user = self._create_user()
        user.profile_image = self._write_media_file(
            "profile_images/readonly-profile.png",
            size=6,
        )
        user.save(update_fields=["profile_image"])
        self._write_media_file("resumes/readonly-orphan.pdf", size=10)
        (
            Path(self.media_temp.name)
            / "company_logos"
            / "readonly-empty"
        ).mkdir(parents=True)

        before_tree = self._snapshot_media_tree()
        before_database = self._database_snapshot()

        output = self._run_audit()

        self.assertIn("dry-run, read-only", output)
        self.assertEqual(self._snapshot_media_tree(), before_tree)
        self.assertEqual(self._database_snapshot(), before_database)

        refused_output = io.StringIO()
        with self.assertRaises(CommandError) as error_context:
            call_command("audit_media", stdout=refused_output)

        self.assertEqual(self._snapshot_media_tree(), before_tree)
        self.assertEqual(self._database_snapshot(), before_database)
        self.assertIn("dry-run only", str(error_context.exception))


class CompanyLogoApiTests(APITestCase):
    def setUp(self):
        self.media_temp = tempfile.TemporaryDirectory()
        self.media_override = override_settings(
            MEDIA_ROOT=self.media_temp.name
        )
        self.media_override.enable()
        self.addCleanup(self.media_temp.cleanup)
        self.addCleanup(self.media_override.disable)

    def _create_user(self, email, username, role):
        return User.objects.create_user(
            username=username,
            email=email,
            password="LogoPass123!",
            full_name="Logo Test User",
            role=role,
        )

    def _create_company_with_logo(self, company_name="Logo Test Company"):
        company = Company.objects.create(
            company_name=company_name,
            logo=SimpleUploadedFile(
                "company-logo.png",
                PNG_CONTENT,
                content_type="image/png",
            ),
        )
        mark_existing_file_clean(
            company,
            StoredFile.CATEGORY_COMPANY_LOGO,
            company.logo.name,
        )
        return company

    def test_existing_company_logo_returns_successfully(self):
        company = self._create_company_with_logo()
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/companies/{company.company_id}/logo/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            b"".join(response.streaming_content),
            PNG_CONTENT,
        )

    def test_company_without_logo_returns_controlled_404(self):
        company = Company.objects.create(
            company_name="No Logo Company",
        )
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/companies/{company.company_id}/logo/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "No company logo uploaded."},
        )

    def test_missing_company_logo_file_returns_controlled_404(self):
        company = Company.objects.create(
            company_name="Missing Logo Company",
            logo="company_logos/missing-logo.png",
        )

        response = self.client.get(
            f"/api/companies/{company.company_id}/logo/"
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Company logo not found on storage."},
        )
        company.refresh_from_db()
        self.assertEqual(
            company.logo.name,
            "company_logos/missing-logo.png",
        )
        self.assertNotIn("company_logos", str(response.data))
        self.assertNotIn("missing-logo", str(response.data))

    def test_storage_lookup_exception_returns_controlled_404(self):
        company = self._create_company_with_logo()

        with patch.object(
            default_storage,
            "exists",
            side_effect=RuntimeError("simulated storage lookup failure"),
        ):
            response = self.client.get(
                f"/api/companies/{company.company_id}/logo/"
            )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Company logo not found on storage."},
        )
        self.assertNotIn("simulated", str(response.data))
        company.refresh_from_db()
        self.assertTrue(company.logo.name)

    def test_unauthenticated_logo_access_remains_public(self):
        company = self._create_company_with_logo()
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f"/api/companies/{company.company_id}/logo/"
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        response.close()

    def test_company_logo_upload_permissions_remain_unchanged(self):
        company = self._create_company_with_logo()
        recruiter_user = self._create_user(
            "logo-recruiter@example.com",
            "logorecruiter",
            User.ROLE_RECRUITER,
        )
        Recruiter.objects.create(
            user=recruiter_user,
            company=company,
            full_name="Logo Recruiter",
        )
        other_recruiter_user = self._create_user(
            "other-logo-recruiter@example.com",
            "otherlogorecruiter",
            User.ROLE_RECRUITER,
        )
        seeker_user = self._create_user(
            "logo-seeker@example.com",
            "logoseeker",
            User.ROLE_JOB_SEEKER,
        )
        update_url = f"/api/companies/{company.company_id}/"
        upload = SimpleUploadedFile(
            "replacement-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )

        self.client.force_authenticate(user=None)
        unauth_response = self.client.patch(
            update_url,
            {"logo": upload},
            format="multipart",
        )
        self.assertEqual(
            unauth_response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        upload = SimpleUploadedFile(
            "replacement-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )
        self.client.force_authenticate(user=seeker_user)
        seeker_response = self.client.patch(
            update_url,
            {"logo": upload},
            format="multipart",
        )
        self.assertEqual(
            seeker_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        upload = SimpleUploadedFile(
            "replacement-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )
        self.client.force_authenticate(user=other_recruiter_user)
        other_recruiter_response = self.client.patch(
            update_url,
            {"logo": upload},
            format="multipart",
        )
        self.assertEqual(
            other_recruiter_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        upload = SimpleUploadedFile(
            "replacement-logo.png",
            PNG_CONTENT,
            content_type="image/png",
        )
        self.client.force_authenticate(user=recruiter_user)
        with self.captureOnCommitCallbacks(execute=True):
            owner_response = self.client.patch(
                update_url,
                {"logo": upload},
                format="multipart",
            )
        self.assertEqual(
            owner_response.status_code,
            status.HTTP_200_OK,
        )
        company.refresh_from_db()
        self.assertTrue(company.logo.name)


class UploadLimitTests(APITestCase):
    MIB = 1024 * 1024
    IMAGE_LIMIT = 2 * MIB
    RESUME_LIMIT = 5 * MIB

    def setUp(self):
        self.media_temp = tempfile.TemporaryDirectory()
        self.upload_temp = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            MEDIA_ROOT=self.media_temp.name,
            FILE_UPLOAD_TEMP_DIR=self.upload_temp.name,
        )
        self.settings_override.enable()
        self.addCleanup(self.media_temp.cleanup)
        self.addCleanup(self.upload_temp.cleanup)
        self.addCleanup(self.settings_override.disable)

    def _create_user(self, email, username, role):
        return User.objects.create_user(
            username=username,
            email=email,
            password="UploadPass123!",
            full_name="Upload Test User",
            role=role,
        )

    def _create_recruiter_and_company(self):
        recruiter_user = self._create_user(
            "upload-recruiter@example.com",
            "uploadrecruiter",
            User.ROLE_RECRUITER,
        )
        company = Company.objects.create(
            company_name="Upload Limits Company",
        )
        Recruiter.objects.create(
            user=recruiter_user,
            company=company,
            full_name="Upload Test Recruiter",
        )
        return recruiter_user, company

    def _media_files(self):
        root = Path(self.media_temp.name)
        return sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file()
        )

    def _temp_upload_files(self):
        root = Path(self.upload_temp.name)
        return sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file()
        )

    def _image_bytes(self, size):
        payload_length = size - len(PNG_CONTENT) - 12
        if payload_length < 8:
            return PNG_CONTENT
        payload = b"Comment\x00" + b"A" * (payload_length - 8)
        padding_chunk = _png_chunk(b"tEXt", payload)
        return PNG_CONTENT[:-12] + padding_chunk + PNG_CONTENT[-12:]

    def _pdf_bytes(self, size):
        if size < len(PDF_CONTENT):
            return PDF_CONTENT
        return PDF_CONTENT + b" " * (size - len(PDF_CONTENT))

    def _image_upload(self, size, filename="profile.png"):
        return SimpleUploadedFile(
            filename,
            self._image_bytes(size),
            content_type="image/png",
        )

    def _pdf_upload(self, size, filename="resume.pdf"):
        return SimpleUploadedFile(
            filename,
            self._pdf_bytes(size),
            content_type="application/pdf",
        )

    def test_profile_image_just_below_2_mib_is_accepted(self):
        seeker = self._create_user(
            "profile-below@example.com",
            "profilebelow",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": self._image_upload(self.IMAGE_LIMIT - 1)},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data.get("status"), "pending")
        process_pending_uploads(self)
        seeker.refresh_from_db()
        self.assertTrue(seeker.profile_image.name)

    def test_profile_image_at_2_mib_is_accepted(self):
        seeker = self._create_user(
            "profile-at@example.com",
            "profileat",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": self._image_upload(self.IMAGE_LIMIT)},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data.get("status"), "pending")
        process_pending_uploads(self)
        seeker.refresh_from_db()
        self.assertTrue(seeker.profile_image.name)

    def test_profile_image_above_2_mib_returns_413_without_storing(self):
        seeker = self._create_user(
            "profile-above@example.com",
            "profileabove",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": self._image_upload(self.IMAGE_LIMIT + 1)},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        self.assertIn("detail", response.data)
        self.assertNotIn("profile.png", str(response.data))
        seeker.refresh_from_db()
        self.assertFalse(seeker.profile_image)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_company_logo_above_2_mib_returns_413_without_storing(self):
        recruiter, company = self._create_recruiter_and_company()
        self.client.force_authenticate(user=recruiter)

        response = self.client.patch(
            f"/api/companies/{company.company_id}/",
            {"logo": self._image_upload(self.IMAGE_LIMIT + 1, "logo.png")},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        company.refresh_from_db()
        self.assertFalse(company.logo)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_company_logo_at_2_mib_is_accepted(self):
        recruiter, company = self._create_recruiter_and_company()
        self.client.force_authenticate(user=recruiter)

        response = self.client.patch(
            f"/api/companies/{company.company_id}/",
            {"logo": self._image_upload(self.IMAGE_LIMIT, "logo.png")},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        process_pending_uploads(self)
        company.refresh_from_db()
        self.assertTrue(company.logo.name)

    def test_resume_just_below_5_mib_is_accepted(self):
        seeker = self._create_user(
            "resume-below@example.com",
            "resumebelow",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/resumes/",
            {"file_path": self._pdf_upload(self.RESUME_LIMIT - 1)},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Resume.objects.count(), 1)

    def test_resume_at_5_mib_is_accepted(self):
        seeker = self._create_user(
            "resume-at@example.com",
            "resumeat",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/resumes/",
            {"file_path": self._pdf_upload(self.RESUME_LIMIT)},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(Resume.objects.count(), 1)

    def test_resume_above_5_mib_returns_413_without_storing(self):
        seeker = self._create_user(
            "resume-above@example.com",
            "resumeabove",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/resumes/",
            {"file_path": self._pdf_upload(self.RESUME_LIMIT + 1)},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        self.assertEqual(Resume.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        # The 5 MiB+ upload spools to a temporary file; the handler must remove
        # that temporary file when it rejects the stream.
        self.assertEqual(self._temp_upload_files(), [])

    def test_oversized_total_multipart_request_returns_413(self):
        seeker = self._create_user(
            "total-above@example.com",
            "totalabove",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/resumes/",
            {
                "file_path": self._pdf_upload(1024, "small-resume.pdf"),
                "padding": "x" * (6 * self.MIB),
            },
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        self.assertEqual(Resume.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_oversized_file_among_multiple_files_is_rejected_without_storing(self):
        seeker = self._create_user(
            "multiple-files@example.com",
            "multiplefiles",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/auth/profile-image/",
            {
                "profile_image": self._image_upload(1024, "first.png"),
                "logo": self._image_upload(self.IMAGE_LIMIT + 1, "second.png"),
            },
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        self.assertIn("detail", response.data)
        self.assertNotIn("second.png", str(response.data))
        seeker.refresh_from_db()
        self.assertFalse(seeker.profile_image)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_multiple_files_exceeding_total_limit_are_rejected_without_storing(self):
        seeker = self._create_user(
            "multiple-total@example.com",
            "multipletotal",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)

        response = self.client.post(
            "/api/resumes/",
            {
                "file_path": self._pdf_upload(self.RESUME_LIMIT - 1024, "first.pdf"),
                "logo": self._image_upload(self.IMAGE_LIMIT - 1024, "second.png"),
            },
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        self.assertEqual(Resume.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_invalid_file_type_still_returns_400_validation_response(self):
        seeker = self._create_user(
            "invalid-type@example.com",
            "invalidtype",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)
        invalid_upload = SimpleUploadedFile(
            "invalid.txt",
            self._image_bytes(1024),
            content_type="text/plain",
        )

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": invalid_upload},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
            response.data,
        )
        self.assertIn("profile_image", response.data)
        self.assertEqual(
            response.data["profile_image"][0],
            "Only PNG, JPG, JPEG, and WEBP images are allowed.",
        )
        self.assertEqual(self._media_files(), [])

    def test_oversized_unauthenticated_upload_returns_401_without_storing(self):
        self.client.force_authenticate(user=None)

        response = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": self._image_upload(self.IMAGE_LIMIT + 1)},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._media_files(), [])

    def test_oversized_admin_upload_returns_controlled_413_without_storing(self):
        admin_user = User.objects.create_superuser(
            username="upload-admin",
            email="upload-admin@example.com",
            password="UploadAdminPass123!",
        )
        company = Company.objects.create(
            company_name="Admin Upload Company",
        )
        self.client.force_login(admin_user)

        response = self.client.post(
            f"/admin/api/company/{company.company_id}/change/",
            {
                "company_name": "Admin Upload Company",
                "logo": self._image_upload(
                    self.IMAGE_LIMIT + 1,
                    "admin-logo.png",
                ),
            },
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.content,
        )
        self.assertNotIn(b"admin-logo.png", response.content)
        company.refresh_from_db()
        self.assertFalse(company.logo)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_upload_authentication_and_permissions_remain_unchanged(self):
        recruiter, company = self._create_recruiter_and_company()
        seeker = self._create_user(
            "permissions-seeker@example.com",
            "permissionsseeker",
            User.ROLE_JOB_SEEKER,
        )

        self.client.force_authenticate(user=None)
        unauth_profile = self.client.post(
            "/api/auth/profile-image/",
            {"profile_image": self._image_upload(1024)},
            format="multipart",
        )
        self.assertEqual(
            unauth_profile.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        self.client.force_authenticate(user=recruiter)
        recruiter_resume = self.client.post(
            "/api/resumes/",
            {"file_path": self._pdf_upload(1024)},
            format="multipart",
        )
        self.assertEqual(
            recruiter_resume.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.client.force_authenticate(user=seeker)
        seeker_logo = self.client.patch(
            f"/api/companies/{company.company_id}/",
            {"logo": self._image_upload(1024, "seeker-logo.png")},
            format="multipart",
        )
        self.assertEqual(
            seeker_logo.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(self._media_files(), [])


class CompanyCreationAuthorizationTests(APITestCase):
    MIB = 1024 * 1024
    IMAGE_LIMIT = 2 * MIB
    COMPANY_CREATE_URL = "/api/companies/"
    PERMISSION_DETAIL = (
        "Only recruiters or administrators can create company profiles."
    )

    def setUp(self):
        self.media_temp = tempfile.TemporaryDirectory()
        self.upload_temp = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            MEDIA_ROOT=self.media_temp.name,
            FILE_UPLOAD_TEMP_DIR=self.upload_temp.name,
        )
        self.settings_override.enable()
        self.addCleanup(self.media_temp.cleanup)
        self.addCleanup(self.upload_temp.cleanup)
        self.addCleanup(self.settings_override.disable)

    def _create_user(self, email, username, role):
        return User.objects.create_user(
            username=username,
            email=email,
            password="CompanyAuthPass123!",
            full_name="Company Auth User",
            role=role,
        )

    def _logo_bytes(self, size=None):
        if size is None:
            return PNG_CONTENT
        return PNG_CONTENT[:8] + b"\x00" * (size - 8)

    def _logo_upload(
        self,
        filename="company-logo.png",
        size=None,
        content_type="image/png",
    ):
        return SimpleUploadedFile(
            filename,
            self._logo_bytes(size),
            content_type=content_type,
        )

    def _media_files(self):
        root = Path(self.media_temp.name)
        return sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file()
        )

    def _temp_upload_files(self):
        root = Path(self.upload_temp.name)
        return sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file()
        )

    def test_unauthenticated_company_creation_returns_401_without_parsing(self):
        self.client.force_authenticate(user=None)
        upload = self._logo_upload("unauth-company.png")

        with (
            patch.object(
                DRFRequest,
                "_load_data_and_files",
                side_effect=AssertionError("request.data was accessed"),
            ) as load_mock,
            patch.object(
                DRFMultiPartParser,
                "parse",
                side_effect=AssertionError("multipart parser was executed"),
            ) as parse_mock,
            patch.object(
                CompanySerializer,
                "is_valid",
                side_effect=AssertionError("serializer validation was executed"),
            ) as is_valid_mock,
            patch.object(
                CompanySerializer,
                "validate_logo",
                side_effect=AssertionError("logo validation was executed"),
            ) as validate_logo_mock,
        ):
            response = self.client.post(
                self.COMPANY_CREATE_URL,
                {"company_name": "Unauthenticated Company", "logo": upload},
                format="multipart",
            )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
            response.data,
        )
        load_mock.assert_not_called()
        parse_mock.assert_not_called()
        is_valid_mock.assert_not_called()
        validate_logo_mock.assert_not_called()
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_job_seeker_company_creation_returns_403_before_parsing(self):
        seeker = self._create_user(
            "company-seeker@example.com",
            "companyseeker",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)
        upload = self._logo_upload("seeker-company.png")

        with (
            patch.object(
                DRFRequest,
                "_load_data_and_files",
                side_effect=AssertionError("request.data was accessed"),
            ) as load_mock,
            patch.object(
                DRFMultiPartParser,
                "parse",
                side_effect=AssertionError("multipart parser was executed"),
            ) as parse_mock,
            patch.object(
                CompanySerializer,
                "is_valid",
                side_effect=AssertionError("serializer validation was executed"),
            ) as is_valid_mock,
            patch.object(
                CompanySerializer,
                "validate_logo",
                side_effect=AssertionError("logo validation was executed"),
            ) as validate_logo_mock,
        ):
            response = self.client.post(
                self.COMPANY_CREATE_URL,
                {"company_name": "Seeker Company", "logo": upload},
                format="multipart",
            )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
            response.data,
        )
        self.assertEqual(response.data["detail"], self.PERMISSION_DETAIL)
        load_mock.assert_not_called()
        parse_mock.assert_not_called()
        is_valid_mock.assert_not_called()
        validate_logo_mock.assert_not_called()
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_unauthorized_invalid_logo_upload_does_not_reach_validation(self):
        seeker = self._create_user(
            "invalid-logo-seeker@example.com",
            "invalidlogoseeker",
            User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=seeker)
        upload = SimpleUploadedFile(
            "not-an-image.txt",
            b"plain text content",
            content_type="text/plain",
        )

        with (
            patch.object(
                DRFMultiPartParser,
                "parse",
                side_effect=AssertionError("multipart parser was executed"),
            ) as parse_mock,
            patch.object(
                CompanySerializer,
                "validate_logo",
                side_effect=AssertionError("logo validation was executed"),
            ) as validate_logo_mock,
        ):
            response = self.client.post(
                self.COMPANY_CREATE_URL,
                {"company_name": "Invalid Logo Company", "logo": upload},
                format="multipart",
            )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
            response.data,
        )
        self.assertEqual(response.data["detail"], self.PERMISSION_DETAIL)
        parse_mock.assert_not_called()
        validate_logo_mock.assert_not_called()
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_authorized_recruiter_can_create_company_with_valid_logo(self):
        recruiter = self._create_user(
            "company-recruiter@example.com",
            "companyrecruiter",
            User.ROLE_RECRUITER,
        )
        self.client.force_authenticate(user=recruiter)
        upload = self._logo_upload("recruiter-company.png")

        response = self.client.post(
            self.COMPANY_CREATE_URL,
            {
                "company_name": "Recruiter Created Company",
                "location": "Navi Mumbai",
                "logo": upload,
            },
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )
        process_pending_uploads(self)
        company = Company.objects.get(company_name="Recruiter Created Company")
        self.assertTrue(company.logo.name)
        self.assertIn("company_logos/", company.logo.name)
        self.assertEqual(
            Recruiter.objects.get(user=recruiter).company_id,
            company.company_id,
        )
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_authorized_admin_can_create_company_with_valid_logo(self):
        admin_user = User.objects.create_superuser(
            username="company-admin",
            email="company-admin@example.com",
            password="CompanyAdminPass123!",
        )
        self.client.force_authenticate(user=admin_user)
        upload = self._logo_upload("admin-company.png")

        response = self.client.post(
            self.COMPANY_CREATE_URL,
            {
                "company_name": "Admin Created Company",
                "logo": upload,
            },
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )
        process_pending_uploads(self)
        company = Company.objects.get(company_name="Admin Created Company")
        self.assertTrue(company.logo.name)
        self.assertIn("company_logos/", company.logo.name)
        self.assertEqual(Company.objects.count(), 1)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_authorized_company_creation_keeps_stage_2h1_413_limit(self):
        recruiter = self._create_user(
            "oversized-company-recruiter@example.com",
            "oversizedcompanyrecruiter",
            User.ROLE_RECRUITER,
        )
        self.client.force_authenticate(user=recruiter)
        upload = self._logo_upload(
            "oversized-company.png",
            size=self.IMAGE_LIMIT + 1,
        )

        response = self.client.post(
            self.COMPANY_CREATE_URL,
            {"company_name": "Oversized Logo Company", "logo": upload},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            response.data,
        )
        self.assertIn("detail", response.data)
        self.assertNotIn("oversized-company.png", str(response.data))
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(Recruiter.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])


class FileContentValidationTests(APITestCase):
    IMAGE_LIMIT = 2 * 1024 * 1024
    PROFILE_IMAGE_URL = "/api/auth/profile-image/"
    RESUME_URL = "/api/resumes/"

    def setUp(self):
        self.media_temp = tempfile.TemporaryDirectory()
        self.upload_temp = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            MEDIA_ROOT=self.media_temp.name,
            FILE_UPLOAD_TEMP_DIR=self.upload_temp.name,
        )
        self.settings_override.enable()
        self.addCleanup(self.media_temp.cleanup)
        self.addCleanup(self.upload_temp.cleanup)
        self.addCleanup(self.settings_override.disable)

        self.seeker = User.objects.create_user(
            username="content-seeker",
            email="content-seeker@example.com",
            password="ContentSeekerPass123!",
            full_name="Content Seeker",
            role=User.ROLE_JOB_SEEKER,
        )
        self.client.force_authenticate(user=self.seeker)

    def _media_files(self):
        root = Path(self.media_temp.name)
        return sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file()
        )

    def _temp_upload_files(self):
        root = Path(self.upload_temp.name)
        return sorted(
            str(path.relative_to(root))
            for path in root.rglob("*")
            if path.is_file()
        )

    def _post_profile_image(self, filename, content, content_type="image/png"):
        upload = SimpleUploadedFile(
            filename,
            content,
            content_type=content_type,
        )
        return self.client.post(
            self.PROFILE_IMAGE_URL,
            {"profile_image": upload},
            format="multipart",
        )

    def _post_resume(self, filename, content, content_type):
        upload = SimpleUploadedFile(
            filename,
            content,
            content_type=content_type,
        )
        return self.client.post(
            self.RESUME_URL,
            {"file_path": upload},
            format="multipart",
        )

    def _assert_image_rejected(self, filename, content, content_type="image/png"):
        response = self._post_profile_image(filename, content, content_type)
        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
            response.data,
        )
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])
        return response

    def _assert_resume_rejected(self, filename, content, content_type):
        response = self._post_resume(filename, content, content_type)
        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
            response.data,
        )
        self.assertEqual(Resume.objects.count(), 0)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])
        return response

    def _create_recruiter_and_company(self):
        company = Company.objects.create(company_name="Content Logo Company")
        recruiter = User.objects.create_user(
            username="content-recruiter",
            email="content-recruiter@example.com",
            password="ContentRecruiterPass123!",
            full_name="Content Recruiter",
            role=User.ROLE_RECRUITER,
        )
        Recruiter.objects.create(
            user=recruiter,
            company=company,
            full_name="Content Recruiter",
        )
        return recruiter, company

    # --------------------------------------------------
    # Valid content
    # --------------------------------------------------

    def test_valid_png_profile_image_is_accepted(self):
        response = self._post_profile_image("avatar.png", PNG_CONTENT)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data.get("status"), "pending")
        process_pending_uploads(self)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_valid_jpg_profile_image_is_accepted(self):
        response = self._post_profile_image(
            "avatar.jpg",
            JPEG_CONTENT,
            content_type="image/jpeg",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        process_pending_uploads(self)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_valid_jpeg_profile_image_is_accepted(self):
        response = self._post_profile_image(
            "avatar.jpeg",
            JPEG_CONTENT,
            content_type="image/jpeg",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        process_pending_uploads(self)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_valid_webp_profile_image_is_accepted(self):
        response = self._post_profile_image(
            "avatar.webp",
            WEBP_CONTENT,
            content_type="image/webp",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        process_pending_uploads(self)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_valid_webp_company_logo_is_accepted(self):
        recruiter, company = self._create_recruiter_and_company()
        self.client.force_authenticate(user=recruiter)
        upload = SimpleUploadedFile(
            "company.webp",
            WEBP_CONTENT,
            content_type="image/webp",
        )

        response = self.client.patch(
            f"/api/companies/{company.company_id}/",
            {"logo": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        process_pending_uploads(self)
        company.refresh_from_db()
        self.assertTrue(company.logo.name)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_invalid_company_logo_returns_400_without_storing(self):
        recruiter, company = self._create_recruiter_and_company()
        self.client.force_authenticate(user=recruiter)
        upload = SimpleUploadedFile(
            "company.png",
            b"<svg xmlns='http://www.w3.org/2000/svg'></svg>",
            content_type="image/png",
        )

        response = self.client.patch(
            f"/api/companies/{company.company_id}/",
            {"logo": upload},
            format="multipart",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
            response.data,
        )
        company.refresh_from_db()
        self.assertFalse(company.logo)
        self.assertEqual(self._media_files(), [])
        self.assertEqual(self._temp_upload_files(), [])

    def test_valid_pdf_resume_is_accepted(self):
        response = self._post_resume(
            "resume.pdf",
            PDF_CONTENT,
            "application/pdf",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        process_pending_uploads(self)
        self.assertEqual(Resume.objects.count(), 1)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    def test_valid_docx_resume_is_accepted(self):
        response = self._post_resume(
            "resume.docx",
            make_docx_content(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        process_pending_uploads(self)
        self.assertEqual(Resume.objects.count(), 1)
        self.assertEqual(len(self._media_files()), 1)
        self.assertEqual(self._temp_upload_files(), [])

    # --------------------------------------------------
    # Image extension mismatch, corruption and bombs
    # --------------------------------------------------

    def test_image_extension_content_mismatch_is_rejected(self):
        cases = (
            ("avatar.png", JPEG_CONTENT, "image/png"),
            ("avatar.jpg", PNG_CONTENT, "image/jpeg"),
            ("avatar.webp", PNG_CONTENT, "image/webp"),
            ("avatar.jpeg", WEBP_CONTENT, "image/jpeg"),
        )
        for filename, content, content_type in cases:
            with self.subTest(filename=filename):
                self._assert_image_rejected(
                    filename,
                    content,
                    content_type,
                )

    def test_corrupted_png_is_rejected(self):
        corrupted = bytearray(PNG_CONTENT)
        idat_start = corrupted.find(b"IDAT")
        self.assertGreater(idat_start, 0)
        corrupted[idat_start + 4] ^= 0xFF
        self._assert_image_rejected("corrupted.png", bytes(corrupted))

    def test_truncated_png_is_rejected(self):
        self._assert_image_rejected("truncated.png", PNG_CONTENT[:-6])

    def test_corrupted_jpeg_is_rejected(self):
        corrupted = JPEG_CONTENT[:2] + b"\xff\xe0\x00\x01" + JPEG_CONTENT[2:]
        self._assert_image_rejected(
            "corrupted.jpg",
            corrupted,
            "image/jpeg",
        )

    def test_truncated_jpeg_is_rejected(self):
        self._assert_image_rejected(
            "truncated.jpeg",
            JPEG_CONTENT[:-2],
            "image/jpeg",
        )

    def test_corrupted_webp_is_rejected(self):
        corrupted = bytearray(WEBP_CONTENT)
        corrupted[23] ^= 0xFF
        self._assert_image_rejected(
            "corrupted.webp",
            bytes(corrupted),
            "image/webp",
        )

    def test_truncated_webp_is_rejected(self):
        self._assert_image_rejected(
            "truncated.webp",
            WEBP_CONTENT[:-1],
            "image/webp",
        )

    def test_svg_and_html_disguised_as_images_are_rejected(self):
        svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg">'
            b"<script>alert(1)</script></svg>"
        )
        html = b"<!DOCTYPE html><html><body>not an image</body></html>"
        polyglot = PNG_CONTENT + b"<html><script>alert(1)</script></html>"
        cases = (
            ("svg.png", svg, "image/png"),
            ("page.jpg", html, "image/jpeg"),
            ("polyglot.png", polyglot, "image/png"),
        )
        for filename, content, content_type in cases:
            with self.subTest(filename=filename):
                self._assert_image_rejected(
                    filename,
                    content,
                    content_type,
                )

    def test_invalid_png_dimensions_and_pixel_count_are_rejected(self):
        cases = (
            ("zero-width.png", make_png_content(0, 1, raw_data=b"")),
            ("too-wide.png", make_png_content(8193, 1, raw_data=b"\x00")),
            (
                "too-many-pixels.png",
                make_png_content(5000, 5000, raw_data=b"\x00"),
            ),
        )
        for filename, content in cases:
            with self.subTest(filename=filename):
                self._assert_image_rejected(filename, content)

    def test_scaled_png_pixel_stream_beyond_header_is_rejected(self):
        expected = 10 * (1 + 10 * 4)
        oversized_stream = b"\x00" * (expected + 1)
        content = make_png_content(10, 10, raw_data=oversized_stream)
        self._assert_image_rejected("pixel-bomb.png", content)

    def test_invalid_jpeg_dimensions_are_rejected(self):
        self._assert_image_rejected(
            "too-tall.jpg",
            make_jpeg_content(1, 9000),
            "image/jpeg",
        )

    def test_invalid_webp_dimensions_are_rejected(self):
        corrupted = bytearray(WEBP_CONTENT)
        corrupted[26:28] = (5000).to_bytes(2, "little")
        corrupted[28:30] = (5000).to_bytes(2, "little")
        self._assert_image_rejected(
            "too-many-pixels.webp",
            bytes(corrupted),
            "image/webp",
        )

    # --------------------------------------------------
    # PDF validation
    # --------------------------------------------------

    def test_invalid_and_truncated_pdfs_are_rejected(self):
        old_minimal = b"%PDF-1.4\nTest resume content\n%%EOF"
        bad_xref = (
            PDF_CONTENT.rsplit(b"startxref\n", 1)[0]
            + b"startxref\n999999\n%%EOF\n"
        )
        cases = (
            ("plain.pdf", b"This is not a PDF file."),
            ("truncated.pdf", PDF_CONTENT[: len(PDF_CONTENT) // 2]),
            ("header-eof-only.pdf", old_minimal),
            ("bad-xref.pdf", bad_xref),
        )
        for filename, content in cases:
            with self.subTest(filename=filename):
                self._assert_resume_rejected(
                    filename,
                    content,
                    "application/pdf",
                )

    def test_pdf_with_active_content_is_rejected(self):
        content = PDF_CONTENT.replace(
            b"/MediaBox [0 0 100 100]",
            b"/JavaScript (alert(1)) /MediaBox [0 0 100 100]",
            1,
        )
        self._assert_resume_rejected(
            "active.pdf",
            content,
            "application/pdf",
        )

    # --------------------------------------------------
    # DOCX validation
    # --------------------------------------------------

    def test_docx_extension_content_mismatch_is_rejected(self):
        cases = (
            (
                "resume.docx",
                PDF_CONTENT,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            ("resume.pdf", make_docx_content(), "application/pdf"),
        )
        for filename, content, content_type in cases:
            with self.subTest(filename=filename):
                self._assert_resume_rejected(
                    filename,
                    content,
                    content_type,
                )

    def test_non_docx_zip_is_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("readme.txt", b"not a docx")
        self._assert_resume_rejected(
            "archive.docx",
            buffer.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_missing_required_parts_is_rejected(self):
        cases = (
            ("no-content-types.docx", {"word/document.xml": DOCX_DOCUMENT_XML}),
            (
                "no-document.docx",
                {"[Content_Types].xml": DOCX_CONTENT_TYPES_XML},
            ),
        )
        for filename, files in cases:
            with self.subTest(filename=filename):
                self._assert_resume_rejected(
                    filename,
                    make_docx_content(files=files),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )

    def test_malformed_docx_archive_is_rejected(self):
        content = b"PK\x03\x04" + b"not a real zip archive"
        self._assert_resume_rejected(
            "malformed.docx",
            content,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_encrypted_docx_is_rejected(self):
        encrypted = bytearray(make_docx_content())
        central_index = encrypted.find(b"PK\x01\x02")
        self.assertGreaterEqual(central_index, 0)
        flags = int.from_bytes(
            encrypted[central_index + 8:central_index + 10],
            "little",
        )
        encrypted[central_index + 8:central_index + 10] = (
            flags | 0x1
        ).to_bytes(2, "little")
        self._assert_resume_rejected(
            "encrypted.docx",
            bytes(encrypted),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_with_path_traversal_is_rejected(self):
        files = {
            "[Content_Types].xml": DOCX_CONTENT_TYPES_XML,
            "word/document.xml": DOCX_DOCUMENT_XML,
            "../evil.txt": b"escape",
        }
        self._assert_resume_rejected(
            "traversal.docx",
            make_docx_content(files=files),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_with_duplicate_entries_is_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", DOCX_CONTENT_TYPES_XML)
            archive.writestr("word/document.xml", DOCX_DOCUMENT_XML)
            archive.writestr("word/document.xml", DOCX_DOCUMENT_XML)
        self._assert_resume_rejected(
            "duplicate.docx",
            buffer.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_with_symlink_entry_is_rejected(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("[Content_Types].xml", DOCX_CONTENT_TYPES_XML)
            archive.writestr("word/document.xml", DOCX_DOCUMENT_XML)
            link = zipfile.ZipInfo("word/link.xml")
            link.external_attr = 0o120777 << 16
            archive.writestr(link, b"target")
        self._assert_resume_rejected(
            "symlink.docx",
            buffer.getvalue(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_with_macros_or_embedded_objects_is_rejected(self):
        files = {
            "[Content_Types].xml": DOCX_CONTENT_TYPES_XML,
            "word/document.xml": DOCX_DOCUMENT_XML,
            "word/vbaProject.bin": b"macro bytes",
        }
        self._assert_resume_rejected(
            "macro.docx",
            make_docx_content(files=files),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_with_dtd_or_entities_is_rejected(self):
        xml = (
            b'<?xml version="1.0" encoding="UTF-8"?>'
            b'<!DOCTYPE x [<!ENTITY a "b">]>'
            b'<w:document xmlns:w="http://schemas.openxmlformats.org/'
            b'wordprocessingml/2006/main"><w:body/></w:document>'
        )
        files = {
            "[Content_Types].xml": DOCX_CONTENT_TYPES_XML,
            "word/document.xml": xml,
        }
        self._assert_resume_rejected(
            "dtd.docx",
            make_docx_content(files=files),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_entry_count_limit_is_enforced(self):
        files = {
            "[Content_Types].xml": DOCX_CONTENT_TYPES_XML,
            "word/document.xml": DOCX_DOCUMENT_XML,
        }
        for index in range(511):
            files[f"word/media/entry-{index}.bin"] = b""
        self.assertGreater(len(files), 512)
        self._assert_resume_rejected(
            "too-many-entries.docx",
            make_docx_content(files=files),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def test_docx_uncompressed_size_limit_is_enforced(self):
        files = {
            "[Content_Types].xml": DOCX_CONTENT_TYPES_XML,
            "word/document.xml": DOCX_DOCUMENT_XML,
        }
        four_mib_zeros = b"\x00" * (4 * 1024 * 1024)
        for index in range(13):
            files[f"word/media/chunk-{index}.bin"] = four_mib_zeros
        self._assert_resume_rejected(
            "too-large-uncompressed.docx",
            make_docx_content(files=files),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )


class SafeUploadedFileServingTests(APITestCase):
    DOCX_MIME = (
        "application/vnd.openxmlformats-officedocument."
        "wordprocessingml.document"
    )

    def setUp(self):
        self.media_temp = tempfile.TemporaryDirectory()
        self.upload_temp = tempfile.TemporaryDirectory()
        self.settings_override = override_settings(
            MEDIA_ROOT=self.media_temp.name,
            FILE_UPLOAD_TEMP_DIR=self.upload_temp.name,
        )
        self.settings_override.enable()
        self.addCleanup(self.media_temp.cleanup)
        self.addCleanup(self.upload_temp.cleanup)
        self.addCleanup(self.settings_override.disable)

        self._user_counter = 0
        self.seeker_user = self._create_user("serving-seeker", User.ROLE_JOB_SEEKER)
        self.seeker_profile = JobSeeker.objects.create(
            user=self.seeker_user,
            full_name="Serving Seeker",
        )
        self.other_seeker_user = self._create_user(
            "serving-other-seeker",
            User.ROLE_JOB_SEEKER,
        )
        self.recruiter_user = self._create_user(
            "serving-recruiter",
            User.ROLE_RECRUITER,
        )
        self.company = Company.objects.create(
            company_name="Serving Test Company",
        )
        self.recruiter_profile = Recruiter.objects.create(
            user=self.recruiter_user,
            company=self.company,
            full_name="Serving Recruiter",
        )
        self.other_recruiter_user = self._create_user(
            "serving-other-recruiter",
            User.ROLE_RECRUITER,
        )
        self.admin_user = self._create_user("serving-admin", User.ROLE_ADMIN)

    def _create_user(self, prefix, role):
        self._user_counter += 1
        suffix = self._user_counter
        return User.objects.create_user(
            username=f"{prefix}-{suffix}",
            email=f"{prefix}-{suffix}@example.com",
            password="ServingPass123!",
            full_name="Serving User",
            role=role,
        )

    def _create_company_with_logo(self, filename, content):
        company = Company.objects.create(
            company_name=f"Serving Logo Company {Company.objects.count() + 1}",
        )
        company.logo = SimpleUploadedFile(
            filename,
            content,
            content_type="application/octet-stream",
        )
        company.save(update_fields=["logo"])
        mark_existing_file_clean(
            company,
            StoredFile.CATEGORY_COMPANY_LOGO,
            company.logo.name,
        )
        return company

    def _set_profile_image(self, user, filename, content):
        user.profile_image = SimpleUploadedFile(
            filename,
            content,
            content_type="application/octet-stream",
        )
        user.save(update_fields=["profile_image"])
        mark_existing_file_clean(
            user,
            StoredFile.CATEGORY_PROFILE_IMAGE,
            user.profile_image.name,
        )
        return user

    def _create_resume(self, filename, content, title="Serving Resume"):
        resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title=title,
            file_path=SimpleUploadedFile(
                filename,
                content,
                content_type="application/octet-stream",
            ),
            file_size=len(content),
            is_default=False,
        )
        mark_existing_file_clean(
            resume,
            StoredFile.CATEGORY_RESUME,
            resume.file_path.name,
        )
        return resume

    def _read_body(self, response):
        if getattr(response, "streaming", False):
            data = b"".join(response.streaming_content)
            response.close()
            return data
        return response.content

    def _assert_image_response(
        self,
        response,
        expected_content_type,
        expected_filename,
        expected_content,
    ):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], expected_content_type)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        disposition = response["Content-Disposition"]
        self.assertTrue(disposition.startswith("inline;"), disposition)
        self.assertIn(f'filename="{expected_filename}"', disposition)
        self.assertEqual(self._read_body(response), expected_content)

    def _assert_resume_response(
        self,
        response,
        expected_content_type,
        expected_filename,
        expected_content,
    ):
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], expected_content_type)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        disposition = response["Content-Disposition"]
        self.assertTrue(disposition.startswith("attachment;"), disposition)
        self.assertIn(f'filename="{expected_filename}"', disposition)
        self.assertEqual(self._read_body(response), expected_content)

    # --------------------------------------------------
    # Public and protected image serving
    # --------------------------------------------------

    def test_public_company_logo_access_for_supported_formats(self):
        cases = (
            ("logo.png", PNG_CONTENT, "image/png", "company-logo.png"),
            ("logo.jpg", JPEG_CONTENT, "image/jpeg", "company-logo.jpg"),
            ("logo.jpeg", JPEG_CONTENT, "image/jpeg", "company-logo.jpg"),
            ("logo.webp", WEBP_CONTENT, "image/webp", "company-logo.webp"),
        )
        for filename, content, mime, safe_name in cases:
            with self.subTest(filename=filename):
                company = self._create_company_with_logo(filename, content)
                self.client.force_authenticate(user=None)
                response = self.client.get(
                    f"/api/companies/{company.company_id}/logo/"
                )
                self._assert_image_response(
                    response,
                    mime,
                    safe_name,
                    content,
                )

    def test_profile_image_formats_return_safe_headers(self):
        cases = (
            ("avatar.png", PNG_CONTENT, "image/png", "profile-image.png"),
            ("avatar.jpg", JPEG_CONTENT, "image/jpeg", "profile-image.jpg"),
            ("avatar.jpeg", JPEG_CONTENT, "image/jpeg", "profile-image.jpg"),
            ("avatar.webp", WEBP_CONTENT, "image/webp", "profile-image.webp"),
        )
        for filename, content, mime, safe_name in cases:
            with self.subTest(filename=filename):
                user = self._create_user("profile-format", User.ROLE_JOB_SEEKER)
                self._set_profile_image(user, filename, content)
                self.client.force_authenticate(user=user)
                response = self.client.get("/api/auth/profile-image/")
                self._assert_image_response(
                    response,
                    mime,
                    safe_name,
                    content,
                )

    def test_profile_image_access_permissions_are_preserved(self):
        self._set_profile_image(
            self.seeker_user,
            "avatar.png",
            PNG_CONTENT,
        )
        target_url = (
            f"/api/auth/profile-image/{self.seeker_user.user_id}/"
        )

        self.client.force_authenticate(user=self.seeker_user)
        response = self.client.get("/api/auth/profile-image/")
        self._assert_image_response(
            response,
            "image/png",
            "profile-image.png",
            PNG_CONTENT,
        )

        response = self.client.get(target_url)
        self._assert_image_response(
            response,
            "image/png",
            "profile-image.png",
            PNG_CONTENT,
        )

        self.client.force_authenticate(user=self.admin_user)
        response = self.client.get(target_url)
        self._assert_image_response(
            response,
            "image/png",
            "profile-image.png",
            PNG_CONTENT,
        )

        for unauthorized_user in (
            self.recruiter_user,
            self.other_seeker_user,
        ):
            with self.subTest(user=unauthorized_user.username):
                self.client.force_authenticate(user=unauthorized_user)
                response = self.client.get(target_url)
                self.assertEqual(
                    response.status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                self.assertNotIn(b"\x89PNG", response.content)
                self.assertNotIn("Content-Disposition", response)

        self.client.force_authenticate(user=None)
        response = self.client.get(target_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertNotIn(b"\x89PNG", response.content)

    def test_unsafe_image_names_are_not_reflected_in_responses(self):
        malicious_name = 'company_logos/evil"\r\nX-Injected: yes.png'
        company = Company.objects.create(
            company_name="Header Injection Logo Company",
            logo=malicious_name,
        )
        mark_existing_file_clean(
            company,
            StoredFile.CATEGORY_COMPANY_LOGO,
            malicious_name,
        )
        open_mock = patch.object(
            default_storage,
            "open",
            side_effect=lambda *args, **kwargs: io.BytesIO(PNG_CONTENT),
        )

        with (
            patch.object(default_storage, "exists", return_value=True),
            open_mock,
        ):
            self.client.force_authenticate(user=None)
            response = self.client.get(
                f"/api/companies/{company.company_id}/logo/"
            )

        self._assert_image_response(
            response,
            "image/png",
            "company-logo.png",
            PNG_CONTENT,
        )
        disposition = response["Content-Disposition"]
        self.assertNotIn("evil", disposition)
        self.assertNotIn("Injected", disposition)
        self.assertFalse(
            any(key.lower() == "x-injected" for key in response.headers)
        )

    # --------------------------------------------------
    # Protected resume downloads
    # --------------------------------------------------

    def test_resume_downloads_for_pdf_and_docx_have_safe_headers(self):
        docx_content = make_docx_content()
        pdf_resume = self._create_resume(
            "original-name.pdf",
            PDF_CONTENT,
            title="PDF Resume",
        )
        docx_resume = self._create_resume(
            "original-name.docx",
            docx_content,
            title="DOCX Resume",
        )
        self.client.force_authenticate(user=self.seeker_user)

        response = self.client.get(
            f"/api/resumes/{pdf_resume.resume_id}/download/"
        )
        self._assert_resume_response(
            response,
            "application/pdf",
            "resume.pdf",
            PDF_CONTENT,
        )

        response = self.client.get(
            f"/api/resumes/{docx_resume.resume_id}/download/"
        )
        self._assert_resume_response(
            response,
            self.DOCX_MIME,
            "resume.docx",
            docx_content,
        )

    def test_resume_download_authorization_is_preserved(self):
        resume = self._create_resume(
            "secret-resume.pdf",
            PDF_CONTENT,
        )
        job = Job.objects.create(
            job_title="Serving Job",
            job_description="Serving job description",
            location="Navi Mumbai",
            job_type="Full-time",
            status=Job.STATUS_ACTIVE,
            approval_status=Job.APPROVAL_APPROVED,
            company=self.company,
            recruiter=self.recruiter_profile,
        )
        Application.objects.create(
            job=job,
            seeker=self.seeker_profile,
            resume=resume,
        )
        url = f"/api/resumes/{resume.resume_id}/download/"

        self.client.force_authenticate(user=self.seeker_user)
        response = self.client.get(url)
        self._assert_resume_response(
            response,
            "application/pdf",
            "resume.pdf",
            PDF_CONTENT,
        )

        self.client.force_authenticate(user=self.recruiter_user)
        response = self.client.get(url)
        self._assert_resume_response(
            response,
            "application/pdf",
            "resume.pdf",
            PDF_CONTENT,
        )

        self.client.force_authenticate(user=self.admin_user)
        response = self.client.get(url)
        self._assert_resume_response(
            response,
            "application/pdf",
            "resume.pdf",
            PDF_CONTENT,
        )

        for unauthorized_user in (
            self.other_recruiter_user,
            self.other_seeker_user,
        ):
            with self.subTest(user=unauthorized_user.username):
                self.client.force_authenticate(user=unauthorized_user)
                with patch(
                    "api.views.build_resume_file_response",
                    side_effect=AssertionError("resume file was read"),
                ) as build_mock:
                    response = self.client.get(url)

                self.assertEqual(
                    response.status_code,
                    status.HTTP_403_FORBIDDEN,
                )
                build_mock.assert_not_called()
                self.assertNotIn(b"%PDF", response.content)
                self.assertNotIn("secret-resume", str(response.data))
                self.assertNotIn("resumes/", str(response.data))
                self.assertNotIn("Content-Disposition", response)

        self.client.force_authenticate(user=None)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertNotIn(b"%PDF", response.content)
        self.assertNotIn("secret-resume", str(response.data))

    def test_unsafe_resume_filename_is_not_reflected_in_headers(self):
        resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title="Unsafe Name Resume",
            file_path='resumes/evil"\r\nX-Injected: yes.pdf',
            file_size=len(PDF_CONTENT),
        )
        mark_existing_file_clean(
            resume,
            StoredFile.CATEGORY_RESUME,
            resume.file_path.name,
        )
        self.client.force_authenticate(user=self.seeker_user)

        with (
            patch.object(default_storage, "exists", return_value=True),
            patch.object(
                default_storage,
                "open",
                side_effect=lambda *args, **kwargs: io.BytesIO(PDF_CONTENT),
            ),
        ):
            response = self.client.get(
                f"/api/resumes/{resume.resume_id}/download/"
            )

        self._assert_resume_response(
            response,
            "application/pdf",
            "resume.pdf",
            PDF_CONTENT,
        )
        disposition = response["Content-Disposition"]
        self.assertNotIn("evil", disposition)
        self.assertNotIn("Injected", disposition)
        self.assertFalse(
            any(key.lower() == "x-injected" for key in response.headers)
        )

    # --------------------------------------------------
    # Missing, unreadable, unsupported and mismatched files
    # --------------------------------------------------

    def test_missing_and_unreadable_files_return_controlled_404(self):
        self.client.force_authenticate(user=self.seeker_user)

        self.seeker_user.profile_image = "profile_images/missing.png"
        self.seeker_user.save(update_fields=["profile_image"])
        response = self.client.get("/api/auth/profile-image/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Profile image not found on storage."},
        )

        with patch.object(
            default_storage,
            "exists",
            side_effect=RuntimeError("C:\\private\\profile.png"),
        ):
            response = self.client.get("/api/auth/profile-image/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Profile image not found on storage."},
        )
        self.assertNotIn("private", str(response.data))

        with (
            patch.object(default_storage, "exists", return_value=True),
            patch.object(
                default_storage,
                "open",
                side_effect=PermissionError("C:\\private\\profile.png"),
            ),
        ):
            response = self.client.get("/api/auth/profile-image/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Profile image not found on storage."},
        )
        self.assertNotIn("private", str(response.data))

        missing_resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title="Missing Resume",
            file_path="resumes/missing.pdf",
            file_size=len(PDF_CONTENT),
        )
        response = self.client.get(
            f"/api/resumes/{missing_resume.resume_id}/download/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Resume file not found on storage."},
        )

        existing_resume = self._create_resume(
            "unreadable.pdf",
            PDF_CONTENT,
        )
        with patch.object(
            default_storage,
            "open",
            side_effect=PermissionError("C:\\private\\resume.pdf"),
        ):
            response = self.client.get(
                f"/api/resumes/{existing_resume.resume_id}/download/"
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Resume file not found on storage."},
        )
        self.assertNotIn("private", str(response.data))

        company = self._create_company_with_logo("logo.png", PNG_CONTENT)
        self.client.force_authenticate(user=None)
        with patch.object(
            default_storage,
            "open",
            side_effect=PermissionError("C:\\private\\logo.png"),
        ):
            response = self.client.get(
                f"/api/companies/{company.company_id}/logo/"
            )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Company logo not found on storage."},
        )
        self.assertNotIn("private", str(response.data))

    def test_unsupported_and_mismatched_stored_content_returns_404(self):
        image_cases = (
            ("logo.svg", PNG_CONTENT),
            ("logo.png", JPEG_CONTENT),
            ("logo.png", b"<html><script>alert(1)</script></html>"),
            ("logo.html", PNG_CONTENT),
        )
        for filename, content in image_cases:
            with self.subTest(company_logo=filename):
                company = self._create_company_with_logo(filename, content)
                self.client.force_authenticate(user=None)
                response = self.client.get(
                    f"/api/companies/{company.company_id}/logo/"
                )
                self.assertEqual(
                    response.status_code,
                    status.HTTP_404_NOT_FOUND,
                )
                self.assertEqual(
                    response.data,
                    {"detail": "Company logo not found on storage."},
                )

        for filename, content in (
            ("avatar.svg", PNG_CONTENT),
            ("avatar.png", JPEG_CONTENT),
            ("avatar.png", b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"),
        ):
            with self.subTest(profile_image=filename):
                user = self._create_user("bad-profile", User.ROLE_JOB_SEEKER)
                self._set_profile_image(user, filename, content)
                self.client.force_authenticate(user=user)
                response = self.client.get("/api/auth/profile-image/")
                self.assertEqual(
                    response.status_code,
                    status.HTTP_404_NOT_FOUND,
                )
                self.assertEqual(
                    response.data,
                    {"detail": "Profile image not found on storage."},
                )

        docx_content = make_docx_content()
        resume_cases = (
            ("resume.pdf", docx_content),
            ("resume.docx", PDF_CONTENT),
            ("resume.txt", PDF_CONTENT),
            ("resume.pdf", b"not a pdf"),
        )
        self.client.force_authenticate(user=self.seeker_user)
        for filename, content in resume_cases:
            with self.subTest(resume=filename):
                resume = self._create_resume(filename, content)
                response = self.client.get(
                    f"/api/resumes/{resume.resume_id}/download/"
                )
                self.assertEqual(
                    response.status_code,
                    status.HTTP_404_NOT_FOUND,
                )
                self.assertEqual(
                    response.data,
                    {"detail": "Resume file not found on storage."},
                )

    def test_path_traversal_stored_names_return_controlled_404(self):
        company = Company.objects.create(
            company_name="Traversal Logo Company",
            logo="company_logos/../secret-logo.png",
        )
        self.client.force_authenticate(user=None)
        response = self.client.get(
            f"/api/companies/{company.company_id}/logo/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Company logo not found on storage."},
        )
        self.assertNotIn("secret-logo", str(response.data))
        self.assertNotIn("..", str(response.data))

        resume = Resume.objects.create(
            seeker=self.seeker_profile,
            resume_title="Traversal Resume",
            file_path="resumes/../secret-resume.pdf",
            file_size=len(PDF_CONTENT),
        )
        self.client.force_authenticate(user=self.seeker_user)
        response = self.client.get(
            f"/api/resumes/{resume.resume_id}/download/"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            response.data,
            {"detail": "Resume file not found on storage."},
        )
        self.assertNotIn("secret-resume", str(response.data))
        self.assertNotIn("..", str(response.data))
