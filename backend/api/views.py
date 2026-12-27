
from datetime import timedelta
import secrets

from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .email_delivery import send_password_reset_email
from .file_cleanup import schedule_stored_file_deletion
from .file_serving import (
    StoredFileUnavailable,
    build_image_file_response,
    build_resume_file_response,
)
from .models import (
    Application,
    CandidateSkill,
    Category,
    Company,
    Interview,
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
    User,
)
from .runtime_health import (
    read_runtime_health,
    runtime_health_is_ready,
    worker_stale_after_seconds,
)
from .upload_availability import require_uploads_enabled
from .permissions import (
    IsAdminRole,
    IsApplicationParticipant,
    IsCompanyRecruiterOrAdmin,
    IsJobOfferParticipant,
    IsJobOwnerOrAdmin,
    IsJobSeeker,
    IsNotificationOwner,
    IsRecruiter,
    IsRecruiterOrAdmin,
    IsSeekerOwner,
    is_admin_user,
)
from .serializers import (
    AdminJobApprovalSerializer,
    AdminUserSerializer,
    AdminUserStatusSerializer,
    ApplicationCreateSerializer,
    ApplicationSerializer,
    ApplicationStatusUpdateSerializer,
    CandidateSkillSerializer,
    CategorySerializer,
    CompanySerializer,
    ForgotPasswordSerializer,
    InterviewSerializer,
    JobSerializer,
    JobOfferSerializer,
    JobOfferWriteSerializer,
    JobSeekerSerializer,
    JobWriteSerializer,
    LoginSerializer,
    LogoutSerializer,
    MAX_IMAGE_SIZE_BYTES,
    NotificationSerializer,
    ProfileImageUploadSerializer,
    RecruiterSerializer,
    RegisterSerializer,
    ReportedJobModerationSerializer,
    ReportedJobSerializer,
    ResetPasswordSerializer,
    hash_password_reset_token,
    ResumeSerializer,
    SavedJobSerializer,
    UserMeUpdateSerializer,
    UserSerializer,
    queue_validated_upload,
)


class StandardPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100


def _create_notification(user, title, message, notification_type='system', related_id=None):
    Notification.objects.create(
        user=user,
        title=title[:150],
        message=message,
        notification_type=notification_type,
        related_id=related_id,
    )


def _get_or_create_seeker(user):
    seeker, _ = JobSeeker.objects.get_or_create(
        user=user,
        defaults={
            'first_name': user.first_name,
            'last_name': user.last_name,
            'full_name': user.full_name,
            'phone': user.phone,
        },
    )
    return seeker


def _get_or_create_recruiter(user):
    recruiter, _ = Recruiter.objects.get_or_create(
        user=user,
        defaults={
            'first_name': user.first_name,
            'last_name': user.last_name,
            'full_name': user.full_name,
            'email': user.email,
            'phone': user.phone,
        },
    )
    return recruiter


# ================= HEALTH CHECK =================


@api_view(['GET'])
@permission_classes([AllowAny])
def health_check(request):
    with connection.cursor() as cursor:
        cursor.execute('SELECT 1')
        cursor.fetchone()

    return Response({
        'status': 'success',
        'message': 'JobEntry Backend API is running!',
        'database': 'connected',
    })


REQUIRED_DATABASE_VIEWS = (
    'vw_job_listings',
    'vw_candidate_applications',
    'vw_recruitment_summary',
)


@api_view(['GET'])
@permission_classes([AllowAny])
def readiness_check(request):
    """Return ready only when schema, worker, and scanner status are healthy."""
    try:
        executor = MigrationExecutor(connection)
        pending_migrations = executor.migration_plan(
            executor.loader.graph.leaf_nodes()
        )
        if pending_migrations:
            return Response(
                {'status': 'not_ready'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        with connection.cursor() as cursor:
            for view_name in REQUIRED_DATABASE_VIEWS:
                cursor.execute(f'SELECT 1 FROM `{view_name}` LIMIT 1')
                cursor.fetchone()
        runtime_status = read_runtime_health()
        if not runtime_health_is_ready(
            runtime_status,
            worker_max_age_seconds=worker_stale_after_seconds(
                settings.CLAMAV_SCAN_TIMEOUT_SECONDS
            ),
        ):
            return Response(
                {'status': 'not_ready'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
    except Exception:
        return Response(
            {'status': 'not_ready'},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    return Response({'status': 'ready'}, status=status.HTTP_200_OK)


# ================= AUTHENTICATION VIEWS =================


class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        refresh = RefreshToken.for_user(user)
        refresh['role'] = user.role
        refresh['email'] = user.email

        return Response(
            {
                'status': 'success',
                'message': 'Registration successful.',
                'access': str(refresh.access_token),
                'refresh': str(refresh),
                'user': UserSerializer(user, context={'request': request}).data,
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data['user']

        return Response(
            {
                'status': 'success',
                'message': 'Login successful.',
                'access': serializer.validated_data['access'],
                'refresh': serializer.validated_data['refresh'],
                'user': UserSerializer(user, context={'request': request}).data,
            },
            status=status.HTTP_200_OK,
        )


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {'status': 'success', 'message': 'Logged out successfully.'},
            status=status.HTTP_200_OK,
        )


class ForgotPasswordView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not settings.PASSWORD_RESET_EMAIL_ENABLED:
            return Response(
                {'detail': 'Password reset email is temporarily unavailable in this demo.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        serializer = ForgotPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email = serializer.validated_data['email']

        user = User.objects.filter(email__iexact=email, is_active=True).first()
        if user and user.status != User.STATUS_INACTIVE:
            PasswordResetToken.objects.filter(user=user, is_used=False).update(is_used=True)
            token_value = secrets.token_urlsafe(32)
            PasswordResetToken.objects.create(
                user=user,
                token=hash_password_reset_token(token_value),
                expires_at=timezone.now() + timedelta(hours=1),
            )
            frontend_origin = settings.FRONTEND_URL
            reset_link = f"{frontend_origin.rstrip('/')}/forgot-password?token={token_value}"
            # Delivery failures are logged redacted; the response stays generic
            # so the endpoint cannot be used to enumerate registered emails.
            send_password_reset_email(
                user=user,
                reset_link=reset_link,
                token_value=token_value,
            )

        return Response(
            {
                'status': 'success',
                'message': 'If an account with that email exists, password reset instructions have been sent.',
            },
            status=status.HTTP_200_OK,
        )


class ResetPasswordView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                'status': 'success',
                'message': 'Password has been reset successfully. You can now log in.',
            },
            status=status.HTTP_200_OK,
        )


class AuthMeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(
            {'status': 'success', 'user': UserSerializer(request.user, context={'request': request}).data}
        )

    def patch(self, request):
        serializer = UserMeUpdateSerializer(request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(
            {
                'status': 'success',
                'message': 'Account updated.',
                'user': UserSerializer(request.user, context={'request': request}).data,
            }
        )


def _profile_image_response(user):
    require_uploads_enabled()
    profile_image = user.profile_image

    if not profile_image or not profile_image.name:
        return Response(
            {'detail': 'No profile image uploaded.'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        return build_image_file_response(
            profile_image,
            'profile-image',
            owner=user,
            category=StoredFile.CATEGORY_PROFILE_IMAGE,
        )
    except StoredFileUnavailable:
        return Response(
            {'detail': 'Profile image not found on storage.'},
            status=status.HTTP_404_NOT_FOUND
        )


class UserProfileImageView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        return _profile_image_response(request.user)

    def post(self, request):
        require_uploads_enabled()
        serializer = ProfileImageUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            pending_file = queue_validated_upload(
                StoredFile.CATEGORY_PROFILE_IMAGE,
                serializer.validated_data['profile_image'],
                max_bytes=MAX_IMAGE_SIZE_BYTES,
                profile_owner=request.user,
            )

        return Response(
            {
                'status': 'pending',
                'scan_status': pending_file.status,
                'file_id': str(pending_file.id),
                'message': 'Profile image uploaded and queued for security scanning.',
                'user': UserSerializer(request.user, context={'request': request}).data,
            }
        )

    def delete(self, request):
        require_uploads_enabled()
        old_file = request.user.profile_image
        old_name = old_file.name if old_file else None
        old_storage = old_file.storage if old_file else None

        with transaction.atomic():
            if old_file:
                request.user.profile_image = None
                request.user.save(update_fields=['profile_image', 'updated_at'])

            StoredFile.objects.filter(
                profile_owner=request.user,
                category=StoredFile.CATEGORY_PROFILE_IMAGE,
                is_current=True,
            ).update(
                is_current=False,
                updated_at=timezone.now(),
            )

            if old_name:
                schedule_stored_file_deletion(old_storage, old_name)

        return Response({'status': 'success', 'message': 'Profile image removed.'})


class UserProfileImageDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, user_id):
        require_uploads_enabled()
        target_user = get_object_or_404(User, user_id=user_id)

        if target_user.user_id != request.user.user_id:
            if not (
                is_admin_user(request.user)
                and target_user.role == User.ROLE_JOB_SEEKER
            ):
                raise PermissionDenied(
                    'You do not have permission to view this profile image.'
                )

        return _profile_image_response(target_user)


# ================= PROFILE & SKILLS VIEWS =================


class JobSeekerOwnProfileView(APIView):
    permission_classes = [IsJobSeeker]

    def get(self, request):
        seeker = _get_or_create_seeker(request.user)
        return Response(JobSeekerSerializer(seeker, context={'request': request}).data)

    def post(self, request):
        return self._update(request, partial=False)

    def put(self, request):
        return self._update(request, partial=False)

    def patch(self, request):
        return self._update(request, partial=True)

    def _update(self, request, partial):
        seeker = _get_or_create_seeker(request.user)
        serializer = JobSeekerSerializer(
            seeker,
            data=request.data,
            partial=partial,
            context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(serializer.data)


class JobSeekerListView(generics.ListAPIView):
    permission_classes = [IsAdminRole]
    serializer_class = JobSeekerSerializer
    pagination_class = StandardPagination
    queryset = JobSeeker.objects.select_related('user').prefetch_related('skills').order_by('-seeker_id')


class JobSeekerDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAuthenticated, IsSeekerOwner]
    serializer_class = JobSeekerSerializer
    queryset = JobSeeker.objects.select_related('user').prefetch_related('skills')
    lookup_field = 'seeker_id'


class CandidateSkillListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsJobSeeker]
    serializer_class = CandidateSkillSerializer
    pagination_class = None

    def get_queryset(self):
        seeker = _get_or_create_seeker(self.request.user)
        return CandidateSkill.objects.filter(seeker=seeker).order_by('skill_name')

    def perform_create(self, serializer):
        seeker = _get_or_create_seeker(self.request.user)
        serializer.save(seeker=seeker)


class CandidateSkillDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsJobSeeker, IsSeekerOwner]
    serializer_class = CandidateSkillSerializer
    queryset = CandidateSkill.objects.select_related('seeker')
    lookup_field = 'skill_id'


class RecruiterOwnProfileView(APIView):
    permission_classes = [IsRecruiter]

    def get(self, request):
        recruiter = _get_or_create_recruiter(request.user)
        return Response(RecruiterSerializer(recruiter, context={'request': request}).data)

    def post(self, request):
        return self._update(request, partial=False)

    def put(self, request):
        return self._update(request, partial=False)

    def patch(self, request):
        return self._update(request, partial=True)

    def _update(self, request, partial):
        recruiter = _get_or_create_recruiter(request.user)
        serializer = RecruiterSerializer(
            recruiter,
            data=request.data,
            partial=partial,
            context={'request': request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(serializer.data)


class RecruiterListView(generics.ListAPIView):
    permission_classes = [IsAdminRole]
    serializer_class = RecruiterSerializer
    pagination_class = StandardPagination
    queryset = Recruiter.objects.select_related('user', 'company').order_by('-recruiter_id')


class RecruiterDetailView(generics.RetrieveAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = RecruiterSerializer
    queryset = Recruiter.objects.select_related('user', 'company')
    lookup_field = 'recruiter_id'

    def get_object(self):
        obj = super().get_object()

        if not is_admin_user(self.request.user) and obj.user_id != self.request.user.user_id:
            raise PermissionDenied('You do not have permission to view this recruiter profile.')

        return obj


class CompanyListCreateView(generics.ListCreateAPIView):
    serializer_class = CompanySerializer
    pagination_class = StandardPagination
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    queryset = Company.objects.all().order_by('company_name')

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]

        return [IsAuthenticated(), IsRecruiterOrAdmin()]

    def perform_create(self, serializer):
        if self.request.user.role != User.ROLE_RECRUITER and not is_admin_user(self.request.user):
            raise PermissionDenied('Only recruiters or administrators can create company profiles.')

        company = serializer.save()

        if self.request.user.role == User.ROLE_RECRUITER:
            recruiter = _get_or_create_recruiter(self.request.user)

            if not recruiter.company:
                recruiter.company = company
                recruiter.save(update_fields=['company', 'updated_at'])


class CompanyDetailView(generics.RetrieveUpdateAPIView):
    serializer_class = CompanySerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    queryset = Company.objects.all()
    lookup_field = 'company_id'

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]

        return [IsAuthenticated(), IsCompanyRecruiterOrAdmin()]


@api_view(['GET'])
@permission_classes([AllowAny])
def company_logo_view(request, company_id):
    require_uploads_enabled()
    company = get_object_or_404(Company, company_id=company_id)
    logo = company.logo

    if not logo or not logo.name:
        return Response(
            {'detail': 'No company logo uploaded.'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        return build_image_file_response(
            logo,
            'company-logo',
            owner=company,
            category=StoredFile.CATEGORY_COMPANY_LOGO,
        )
    except StoredFileUnavailable:
        return Response(
            {'detail': 'Company logo not found on storage.'},
            status=status.HTTP_404_NOT_FOUND
        )


# ================= RESUME MANAGEMENT VIEWS =================


class ResumeListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsJobSeeker]
    serializer_class = ResumeSerializer
    parser_classes = [MultiPartParser, FormParser]
    pagination_class = None

    def get_queryset(self):
        seeker = _get_or_create_seeker(self.request.user)
        return Resume.objects.filter(seeker=seeker).order_by('-is_default', '-uploaded_at')

    def create(self, request, *args, **kwargs):
        require_uploads_enabled()
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        seeker = _get_or_create_seeker(self.request.user)
        serializer.save(seeker=seeker)


class ResumeDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsJobSeeker, IsSeekerOwner]
    serializer_class = ResumeSerializer
    parser_classes = [JSONParser, MultiPartParser, FormParser]
    queryset = Resume.objects.select_related('seeker')
    lookup_field = 'resume_id'

    def update(self, request, *args, **kwargs):
        require_uploads_enabled()
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        require_uploads_enabled()
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        require_uploads_enabled()
        return super().destroy(request, *args, **kwargs)

    def perform_destroy(self, instance):
        seeker = instance.seeker
        was_default = instance.is_default

        with transaction.atomic():
            instance.delete()

            if was_default:
                next_resume = Resume.objects.filter(seeker=seeker).order_by('-uploaded_at').first()

                if next_resume:
                    next_resume.is_default = True
                    next_resume.save(update_fields=['is_default'])


@api_view(['POST'])
@permission_classes([IsJobSeeker])
def set_default_resume(request, resume_id):
    require_uploads_enabled()
    seeker = _get_or_create_seeker(request.user)
    resume = get_object_or_404(Resume, resume_id=resume_id)

    if resume.seeker_id != seeker.seeker_id:
        raise PermissionDenied('You can only modify your own resumes.')

    Resume.objects.filter(seeker=seeker, is_default=True).update(is_default=False)
    resume.is_default = True
    resume.save(update_fields=['is_default'])

    return Response(ResumeSerializer(resume, context={'request': request}).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def download_resume(request, resume_id):
    require_uploads_enabled()
    resume = get_object_or_404(
        Resume.objects.select_related('seeker__user'),
        resume_id=resume_id
    )

    user = request.user

    # Check whether the logged-in user owns this resume.
    is_owner = resume.seeker.user_id == user.user_id

    # Check whether the recruiter received this resume
    # through an application for one of their own jobs.
    is_hiring_recruiter = (
        user.role == User.ROLE_RECRUITER
        and Application.objects.filter(
            resume=resume,
            job__recruiter__user_id=user.user_id
        ).exists()
    )

    # Administrators can download resumes.
    is_admin = is_admin_user(user)

    # Deny access to everyone else.
    if not (is_owner or is_hiring_recruiter or is_admin):
        raise PermissionDenied(
            'You do not have permission to download this resume.'
        )

    # Check whether a file path is stored.
    if not resume.file_path or not resume.file_path.name:
        return Response(
            {'detail': 'Resume file not found.'},
            status=status.HTTP_404_NOT_FOUND
        )

    try:
        return build_resume_file_response(resume.file_path, owner=resume)
    except StoredFileUnavailable:
        return Response(
            {'detail': 'Resume file not found on storage.'},
            status=status.HTTP_404_NOT_FOUND
        )


# ================= CATEGORY & JOB VIEWS =================


class CategoryListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = CategorySerializer
    pagination_class = None
    queryset = Category.objects.filter(status='Active').order_by('category_name')


class JobListCreateView(generics.ListCreateAPIView):
    pagination_class = StandardPagination

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]

        return [IsRecruiter()]

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return JobWriteSerializer

        return JobSerializer

    def get_queryset(self):
        qs = (
            Job.objects.select_related('company', 'recruiter', 'category')
            .filter(
                approval_status=Job.APPROVAL_APPROVED,
                status=Job.STATUS_ACTIVE
            )
            .order_by('-created_at')
        )

        params = self.request.query_params

        search = params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(job_title__icontains=search)
                | Q(job_description__icontains=search)
                | Q(required_skills__icontains=search)
                | Q(requirements__icontains=search)
                | Q(company__company_name__icontains=search)
            )

        location = params.get('location', '').strip()
        if location:
            qs = qs.filter(location__icontains=location)

        category = params.get('category', '').strip()
        if category:
            if category.isdigit():
                qs = qs.filter(category_id=int(category))
            else:
                qs = qs.filter(category__category_name__icontains=category)

        job_type = params.get('job_type', '').strip()
        if job_type:
            types = [t.strip() for t in job_type.split(',') if t.strip()]
            q_type = Q()

            for t in types:
                q_type |= Q(job_type__iexact=t)

            qs = qs.filter(q_type)

        work_mode = params.get('work_mode', '').strip()
        if work_mode:
            modes = [m.strip() for m in work_mode.split(',') if m.strip()]
            q_mode = Q()

            for m in modes:
                q_mode |= Q(work_mode__iexact=m)

            qs = qs.filter(q_mode)

        company = params.get('company', '').strip()
        if company:
            if company.isdigit():
                qs = qs.filter(company_id=int(company))
            else:
                qs = qs.filter(company__company_name__icontains=company)

        min_salary = params.get('min_salary', '').strip()
        if min_salary:
            try:
                min_val = float(min_salary)
                qs = qs.filter(Q(max_salary__gte=min_val) | Q(salary__gte=min_val))
            except ValueError:
                pass

        max_salary = params.get('max_salary', '').strip()
        if max_salary:
            try:
                max_val = float(max_salary)
                qs = qs.filter(Q(min_salary__lte=max_val) | Q(salary__lte=max_val))
            except ValueError:
                pass

        return qs

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        job = serializer.save()

        return Response(
            JobSerializer(job, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class JobDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Job.objects.select_related('company', 'recruiter', 'category')
    lookup_field = 'job_id'

    def get_permissions(self):
        if self.request.method == 'GET':
            return [AllowAny()]

        return [IsAuthenticated(), IsJobOwnerOrAdmin()]

    def get_serializer_class(self):
        if self.request.method in ('PUT', 'PATCH'):
            return JobWriteSerializer

        return JobSerializer

    def get_object(self):
        obj = super().get_object()

        if self.request.method == 'GET':
            is_public = (
                obj.approval_status == Job.APPROVAL_APPROVED
                and obj.status == Job.STATUS_ACTIVE
            )

            if not is_public:
                user = self.request.user
                is_owner = (
                    user.is_authenticated
                    and user.role == User.ROLE_RECRUITER
                    and obj.recruiter.user_id == user.user_id
                )

                if not (is_owner or is_admin_user(user)):
                    raise PermissionDenied('This job listing is not publicly available.')

        return obj

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        job = serializer.save()

        return Response(JobSerializer(job, context={'request': request}).data)

    def destroy(self, request, *args, **kwargs):
        job = self.get_object()

        if job.applications.exists() and not is_admin_user(request.user):
            return Response(
                {
                    'detail': 'Cannot delete a job that already has applications. Close the job instead.'
                },
                status=status.HTTP_409_CONFLICT,
            )

        job.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class RecruiterOwnJobsView(generics.ListAPIView):
    permission_classes = [IsRecruiter]
    serializer_class = JobSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        recruiter = _get_or_create_recruiter(self.request.user)

        qs = (
            Job.objects.select_related('company', 'recruiter', 'category')
            .filter(recruiter=recruiter)
            .order_by('-created_at')
        )

        search = self.request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(Q(job_title__icontains=search) | Q(location__icontains=search))

        job_status = self.request.query_params.get('status', '').strip()
        if job_status:
            qs = qs.filter(status__iexact=job_status)

        return qs


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def report_job_view(request, job_id):
    job = get_object_or_404(Job, job_id=job_id)
    serializer = ReportedJobSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    report = serializer.save(job=job, reported_by=request.user)

    return Response(ReportedJobSerializer(report).data, status=status.HTTP_201_CREATED)


# ================= APPLICATIONS & SAVED JOBS VIEWS =================


class ApplicationListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsJobSeeker]
    pagination_class = StandardPagination

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return ApplicationCreateSerializer

        return ApplicationSerializer

    def get_queryset(self):
        seeker = _get_or_create_seeker(self.request.user)

        qs = (
            Application.objects.select_related('job__company', 'seeker__user', 'resume')
            .filter(seeker=seeker)
            .order_by('-applied_at')
        )

        app_status = self.request.query_params.get('status', '').strip()
        if app_status and app_status != 'all':
            qs = qs.filter(application_status__iexact=app_status)

        return qs

    def create(self, request, *args, **kwargs):
        _get_or_create_seeker(request.user)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        application = serializer.save()

        _create_notification(
            user=request.user,
            title='Application submitted successfully',
            message=f'Your application for {application.job.job_title} at {application.job.company.company_name} has been submitted.',
            notification_type='application',
            related_id=application.application_id,
        )

        _create_notification(
            user=application.job.recruiter.user,
            title='New job application received',
            message=f'{application.seeker.full_name or request.user.email} applied for {application.job.job_title}.',
            notification_type='application',
            related_id=application.application_id,
        )

        return Response(
            ApplicationSerializer(application, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class ApplicationDetailView(generics.RetrieveDestroyAPIView):
    permission_classes = [IsAuthenticated, IsApplicationParticipant]
    serializer_class = ApplicationSerializer
    queryset = Application.objects.select_related(
        'job__company',
        'job__recruiter__user',
        'seeker__user',
        'resume'
    )
    lookup_field = 'application_id'

    def perform_destroy(self, instance):
        if (
            self.request.user.role != User.ROLE_JOB_SEEKER
            or instance.seeker.user_id != self.request.user.user_id
        ):
            raise PermissionDenied('Only the applicant can withdraw an application.')

        instance.delete()


class RecruiterApplicationListView(generics.ListAPIView):
    permission_classes = [IsRecruiter]
    serializer_class = ApplicationSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        recruiter = _get_or_create_recruiter(self.request.user)

        qs = (
            Application.objects.select_related('job__company', 'seeker__user', 'resume')
            .filter(job__recruiter=recruiter)
            .order_by('-applied_at')
        )

        params = self.request.query_params

        search = params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(seeker__full_name__icontains=search)
                | Q(seeker__user__email__icontains=search)
                | Q(job__job_title__icontains=search)
            )

        app_status = params.get('status', '').strip()
        if app_status and app_status != 'all':
            qs = qs.filter(application_status__iexact=app_status)

        job_id = params.get('job_id', '').strip()
        if job_id.isdigit():
            qs = qs.filter(job_id=int(job_id))

        return qs


def _update_recruiter_application_status(request, application_id, new_status=None):
    recruiter = _get_or_create_recruiter(request.user)

    application = get_object_or_404(
        Application.objects.select_related(
            'job__company',
            'job__recruiter',
            'seeker__user',
            'resume'
        ),
        application_id=application_id,
    )

    if application.job.recruiter_id != recruiter.recruiter_id:
        raise PermissionDenied('You can only manage applications for your own job listings.')

    payload = {'application_status': new_status} if new_status else request.data
    previous_status = application.application_status

    serializer = ApplicationStatusUpdateSerializer(
        application,
        data=payload,
        partial=True
    )
    serializer.is_valid(raise_exception=True)
    application = serializer.save()

    status_display = application.get_application_status_display()

    if application.application_status != previous_status:
        _create_notification(
            user=application.seeker.user,
            title=f'Application {status_display}',
            message=f'Your application for {application.job.job_title} at {application.job.company.company_name} is now {status_display}.',
            notification_type='application',
            related_id=application.application_id,
        )

    return Response(ApplicationSerializer(application, context={'request': request}).data)


@api_view(['PATCH'])
@permission_classes([IsRecruiter])
def recruiter_update_application_status(request, application_id):
    return _update_recruiter_application_status(request, application_id)


@api_view(['POST'])
@permission_classes([IsRecruiter])
def recruiter_shortlist_application(request, application_id):
    return _update_recruiter_application_status(
        request,
        application_id,
        Application.STATUS_SHORTLISTED
    )


@api_view(['POST'])
@permission_classes([IsRecruiter])
def recruiter_reject_application(request, application_id):
    return _update_recruiter_application_status(
        request,
        application_id,
        Application.STATUS_REJECTED
    )


class SavedJobListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsJobSeeker]
    serializer_class = SavedJobSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        seeker = _get_or_create_seeker(self.request.user)

        return (
            SavedJob.objects.select_related('job__company', 'job__category', 'job__recruiter')
            .filter(seeker=seeker)
            .order_by('-saved_at')
        )

    def perform_create(self, serializer):
        _get_or_create_seeker(self.request.user)
        serializer.save()


class SavedJobDestroyView(generics.DestroyAPIView):
    permission_classes = [IsJobSeeker, IsSeekerOwner]
    queryset = SavedJob.objects.select_related('seeker')
    lookup_field = 'saved_job_id'


@api_view(['DELETE'])
@permission_classes([IsJobSeeker])
def unsave_by_job_view(request, job_id):
    seeker = _get_or_create_seeker(request.user)
    saved = get_object_or_404(SavedJob, seeker=seeker, job_id=job_id)
    saved.delete()

    return Response(status=status.HTTP_204_NO_CONTENT)


# ================= NOTIFICATIONS VIEWS =================


class NotificationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user).order_by('is_read', '-created_at', '-notification_id')

    def list(self, request, *args, **kwargs):
        response = super().list(request, *args, **kwargs)
        unread_count = Notification.objects.filter(user=request.user, is_read=False).count()
        response.data['unread_count'] = unread_count

        return response


@api_view(['PATCH'])
@permission_classes([IsAuthenticated])
def mark_notification_read(request, notification_id):
    notification = get_object_or_404(Notification, notification_id=notification_id)

    if notification.user_id != request.user.user_id:
        raise PermissionDenied('You can only update your own notifications.')

    if not notification.is_read:
        notification.is_read = True
        notification.read_at = timezone.now()
        notification.save(update_fields=['is_read', 'read_at'])

    return Response(NotificationSerializer(notification).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def mark_all_notifications_read(request):
    updated = Notification.objects.filter(
        user=request.user,
        is_read=False
    ).update(
        is_read=True,
        read_at=timezone.now(),
    )

    return Response({'status': 'success', 'marked_read': updated})


class NotificationDeleteView(generics.DestroyAPIView):
    permission_classes = [IsAuthenticated, IsNotificationOwner]
    queryset = Notification.objects.all()
    lookup_field = 'notification_id'


# ================= DASHBOARD & ADMIN VIEWS =================


@api_view(['GET'])
@permission_classes([IsJobSeeker])
def job_seeker_dashboard(request):
    seeker = _get_or_create_seeker(request.user)

    apps = (
        Application.objects.filter(seeker=seeker)
        .select_related('job__company')
        .order_by('-applied_at')
    )

    app_stats = apps.aggregate(
        total=Count('application_id'),
        shortlisted=Count(
            'application_id',
            filter=Q(application_status=Application.STATUS_SHORTLISTED),
        ),
    )
    saved_count = SavedJob.objects.filter(seeker=seeker).count()

    profile_fields = [
        seeker.full_name,
        seeker.phone,
        seeker.location,
        seeker.experience_level,
        seeker.qualification,
        seeker.headline,
        seeker.about,
        seeker.skills_summary,
    ]

    filled = sum(1 for val in profile_fields if val)
    completion = int((filled / len(profile_fields)) * 100)

    recommended = (
        Job.objects.select_related('company', 'category', 'recruiter')
        .filter(
            approval_status=Job.APPROVAL_APPROVED,
            status=Job.STATUS_ACTIVE
        )
        .order_by('-created_at')[:5]
    )

    return Response(
        {
            'stats': {
                'total_applications': app_stats['total'],
                'saved_jobs': saved_count,
                'profile_views': seeker.profile_views,
                'shortlisted_jobs': app_stats['shortlisted'],
                'profile_completion': completion,
            },
            'recent_applications': ApplicationSerializer(
                apps[:5],
                many=True,
                context={'request': request}
            ).data,
            'recommended_jobs': JobSerializer(
                recommended,
                many=True,
                context={'request': request}
            ).data,
        }
    )


@api_view(['GET'])
@permission_classes([IsRecruiter])
def recruiter_dashboard(request):
    recruiter = _get_or_create_recruiter(request.user)

    jobs = (
        Job.objects.filter(recruiter=recruiter)
        .select_related('company', 'category')
        .order_by('-created_at')
    )

    apps = (
        Application.objects.filter(job__recruiter=recruiter)
        .select_related('job__company', 'seeker__user')
        .order_by('-applied_at')
    )

    app_stats = apps.aggregate(
        total=Count('application_id'),
        shortlisted=Count(
            'application_id',
            filter=Q(application_status=Application.STATUS_SHORTLISTED),
        ),
        pending_reviews=Count(
            'application_id',
            filter=Q(application_status__in=[
                Application.STATUS_PENDING,
                Application.STATUS_REVIEW,
            ]),
        ),
        rejected=Count(
            'application_id',
            filter=Q(application_status=Application.STATUS_REJECTED),
        ),
    )

    return Response(
        {
            'stats': {
                'total_jobs': jobs.count(),
                'total_applicants': app_stats['total'],
                'shortlisted': app_stats['shortlisted'],
                'pending_reviews': app_stats['pending_reviews'],
                'rejected': app_stats['rejected'],
            },
            'recent_jobs': JobSerializer(
                jobs[:5],
                many=True,
                context={'request': request}
            ).data,
            'recent_applicants': ApplicationSerializer(
                apps[:5],
                many=True,
                context={'request': request}
            ).data,
        }
    )


@api_view(['GET'])
@permission_classes([IsAdminRole])
def admin_dashboard(request):
    users = User.objects.all().order_by('-created_at')
    jobs = Job.objects.select_related(
        'company',
        'category',
        'recruiter'
    ).order_by('-created_at')
    companies = Company.objects.all().order_by('-created_at')
    applications = (
        Application.objects.select_related(
            'job__company',
            'seeker__user',
            'resume',
        )
        .order_by('-applied_at')
    )

    user_stats = users.aggregate(
        total=Count('user_id'),
        job_seekers=Count(
            'user_id', filter=Q(role=User.ROLE_JOB_SEEKER)
        ),
        recruiters=Count(
            'user_id', filter=Q(role=User.ROLE_RECRUITER)
        ),
    )
    job_stats = jobs.aggregate(
        total=Count('job_id'),
        active=Count(
            'job_id',
            filter=Q(
                status=Job.STATUS_ACTIVE,
                approval_status=Job.APPROVAL_APPROVED,
            ),
        ),
        pending_reviews=Count(
            'job_id',
            filter=Q(approval_status=Job.APPROVAL_PENDING),
        ),
    )

    return Response(
        {
            'stats': {
                'total_users': user_stats['total'],
                'job_seekers': user_stats['job_seekers'],
                'recruiters': user_stats['recruiters'],
                'total_jobs': job_stats['total'],
                'active_jobs': job_stats['active'],
                'pending_job_reviews': job_stats['pending_reviews'],
                'total_applications': applications.count(),
                'total_companies': companies.count(),
                'reported_jobs': ReportedJob.objects.filter(
                    status=ReportedJob.STATUS_PENDING
                ).count(),
            },
            'recent_users': AdminUserSerializer(users[:5], many=True).data,
            'recent_jobs': JobSerializer(
                jobs[:5],
                many=True,
                context={'request': request}
            ).data,
            'recent_companies': CompanySerializer(
                companies[:5],
                many=True,
                context={'request': request}
            ).data,
            'recent_applications': ApplicationSerializer(
                applications[:5],
                many=True,
                context={'request': request}
            ).data,
        }
    )


class AdminUserListView(generics.ListAPIView):
    permission_classes = [IsAdminRole]
    serializer_class = AdminUserSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        qs = User.objects.all().order_by('-created_at')
        params = self.request.query_params

        search = params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(full_name__icontains=search)
                | Q(email__icontains=search)
                | Q(username__icontains=search)
            )

        role = params.get('role', '').strip()
        if role and role != 'all':
            qs = qs.filter(role__iexact=role)

        user_status = params.get('status', '').strip()
        if user_status and user_status != 'all':
            qs = qs.filter(status__iexact=user_status)

        return qs


class AdminUserDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [IsAdminRole]
    queryset = User.objects.all()
    lookup_field = 'user_id'

    def get_serializer_class(self):
        if self.request.method in ('PUT', 'PATCH'):
            return AdminUserStatusSerializer

        return AdminUserSerializer

    def update(self, request, *args, **kwargs):
        user_obj = self.get_object()

        if user_obj.role == User.ROLE_ADMIN or user_obj.user_id == request.user.user_id:
            return Response(
                {'detail': 'Administrator accounts cannot be deactivated from this endpoint.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = self.get_serializer(user_obj, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()

        return Response(AdminUserSerializer(user_obj).data)


class AdminJobListView(generics.ListAPIView):
    permission_classes = [IsAdminRole]
    serializer_class = JobSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        qs = Job.objects.select_related(
            'company',
            'category',
            'recruiter'
        ).order_by('-created_at')

        params = self.request.query_params

        search = params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(job_title__icontains=search)
                | Q(company__company_name__icontains=search)
            )

        approval = (
            params.get('approval_status', '').strip()
            or params.get('status', '').strip()
        )

        if approval and approval != 'all':
            qs = qs.filter(approval_status__iexact=approval)

        return qs


@api_view(['PATCH'])
@permission_classes([IsAdminRole])
def admin_update_job_approval(request, job_id):
    job = get_object_or_404(
        Job.objects.select_related('company', 'recruiter__user'),
        job_id=job_id
    )

    serializer = AdminJobApprovalSerializer(job, data=request.data, partial=True)
    serializer.is_valid(raise_exception=True)
    job = serializer.save()

    _create_notification(
        user=job.recruiter.user,
        title=f'Job listing {job.approval_status}',
        message=f'Your job listing "{job.job_title}" has been marked as {job.approval_status} by an administrator.',
        notification_type='system',
        related_id=job.job_id,
    )

    return Response(JobSerializer(job, context={'request': request}).data)


@api_view(['DELETE'])
@permission_classes([IsAdminRole])
def admin_delete_job(request, job_id):
    job = get_object_or_404(Job, job_id=job_id)
    job.delete()

    return Response(status=status.HTTP_204_NO_CONTENT)


class AdminReportedJobListView(generics.ListAPIView):
    permission_classes = [IsAdminRole]
    serializer_class = ReportedJobSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        qs = (
            ReportedJob.objects.select_related('job__company', 'reported_by')
            .order_by('-created_at')
        )

        params = self.request.query_params

        search = params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(job__job_title__icontains=search)
                | Q(job__company__company_name__icontains=search)
                | Q(reported_by__full_name__icontains=search)
                | Q(reason__icontains=search)
            )

        report_status = params.get('status', '').strip()
        if report_status and report_status != 'all':
            qs = qs.filter(status__iexact=report_status)

        return qs


class AdminReportedJobDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAdminRole]
    queryset = ReportedJob.objects.select_related('job__company', 'reported_by')
    lookup_field = 'report_id'

    def get_serializer_class(self):
        if self.request.method in ('PUT', 'PATCH'):
            return ReportedJobModerationSerializer

        return ReportedJobSerializer

    def update(self, request, *args, **kwargs):
        report = self.get_object()
        serializer = self.get_serializer(report, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        report = serializer.save(reviewed_by=request.user)

        return Response(ReportedJobSerializer(report).data)


# ================= INTERVIEWS (SCOPED) =================


class InterviewListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = InterviewSerializer
    pagination_class = StandardPagination

    def get_queryset(self):
        user = self.request.user

        qs = Interview.objects.select_related(
            'application',
            'recruiter'
        ).order_by('-interview_date')

        if is_admin_user(user):
            return qs

        if user.role == User.ROLE_RECRUITER:
            return qs.filter(recruiter__user_id=user.user_id)

        if user.role == User.ROLE_JOB_SEEKER:
            return qs.filter(application__seeker__user_id=user.user_id)

        return qs.none()


# ================= JOB OFFERS (SCOPED) =================


class JobOfferListCreateView(generics.ListCreateAPIView):
    permission_classes = [IsAuthenticated, IsJobOfferParticipant]
    pagination_class = StandardPagination

    def get_serializer_class(self):
        if self.request.method == 'POST':
            return JobOfferWriteSerializer

        return JobOfferSerializer

    def get_queryset(self):
        user = self.request.user

        qs = (
            JobOffer.objects.select_related(
                'application__job__company',
                'application__job__recruiter__user',
                'application__seeker__user'
            )
            .order_by('-created_at')
        )

        if is_admin_user(user):
            return qs

        if user.role == User.ROLE_RECRUITER:
            return qs.filter(application__job__recruiter__user_id=user.user_id)

        if user.role == User.ROLE_JOB_SEEKER:
            return qs.filter(application__seeker__user_id=user.user_id)

        return qs.none()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        offer = serializer.save()

        return Response(
            JobOfferSerializer(offer, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class JobOfferDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [IsAuthenticated, IsJobOfferParticipant]
    lookup_field = 'offer_id'

    def get_serializer_class(self):
        if self.request.method in ('PUT', 'PATCH'):
            return JobOfferWriteSerializer

        return JobOfferSerializer

    def get_queryset(self):
        return JobOffer.objects.select_related(
            'application__job__company',
            'application__job__recruiter__user',
            'application__seeker__user'
        )

    def update(self, request, *args, **kwargs):
        offer = self.get_object()
        serializer = self.get_serializer(offer, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        offer = serializer.save()

        return Response(
            JobOfferSerializer(offer, context={'request': request}).data
        )
