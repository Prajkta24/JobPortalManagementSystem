
import hashlib
from pathlib import Path

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone

from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings as jwt_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

from .file_cleanup import schedule_stored_file_deletion
from .file_validation import (
    InvalidFileContent,
    validate_docx_content,
    validate_image_content,
    validate_pdf_content,
)
from .models import (
    Application,
    Assessment,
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
from .stored_file_service import (
    StoredFileServiceError,
    register_pending_stored_file,
)
from .upload_availability import require_uploads_enabled

from .permissions import is_admin_user


ALLOWED_IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}
ALLOWED_RESUME_EXTENSIONS = {'.pdf', '.docx'}
MAX_IMAGE_SIZE_BYTES = 2 * 1024 * 1024
MAX_RESUME_SIZE_BYTES = 5 * 1024 * 1024

CANONICAL_UPLOAD_CONTENT_TYPES = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.pdf': 'application/pdf',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}


class UploadQuarantineError(APIException):
    status_code = 503
    default_detail = 'Uploaded file could not be stored for security scanning.'
    default_code = 'upload_quarantine_failed'


def hash_password_reset_token(raw_token):
    """Store only a SHA-256 digest of a password-reset token."""
    return hashlib.sha256(raw_token.strip().encode('utf-8')).hexdigest()


def invalidate_user_sessions(user):
    """Blacklist every outstanding refresh token for this user."""
    outstanding_tokens = OutstandingToken.objects.filter(user=user)
    for outstanding in outstanding_tokens:
        BlacklistedToken.objects.get_or_create(token=outstanding)


# ================= FILE VALIDATION =================


def _read_upload_content(file_obj, max_bytes):
    try:
        file_obj.seek(0)
        data = file_obj.read(max_bytes + 1)
    except (AttributeError, OSError, ValueError):
        raise serializers.ValidationError('Uploaded file could not be read.')
    finally:
        try:
            file_obj.seek(0)
        except (AttributeError, OSError, ValueError):
            pass
    return data


def validate_image_upload(file_obj, max_bytes=MAX_IMAGE_SIZE_BYTES):
    """Validate image extension, size, and actual image content."""
    ext = Path(file_obj.name).suffix.lower()

    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise serializers.ValidationError(
            'Only PNG, JPG, JPEG, and WEBP images are allowed.'
        )

    file_size = getattr(file_obj, 'size', None)
    if file_size is not None and file_size > max_bytes:
        raise serializers.ValidationError(
            'Image file size must be 2 MB or less.'
        )

    data = _read_upload_content(file_obj, max_bytes)
    if len(data) > max_bytes:
        raise serializers.ValidationError(
            'Image file size must be 2 MB or less.'
        )

    try:
        validate_image_content(data, ext)
    except InvalidFileContent:
        raise serializers.ValidationError(
            'Uploaded file content does not match a valid image format.'
        )

    return file_obj


def queue_validated_upload(
    category,
    file_obj,
    *,
    max_bytes,
    profile_owner=None,
    company_owner=None,
    resume_owner=None,
):
    """Store validated upload bytes in private quarantine as pending."""
    ext = Path(getattr(file_obj, 'name', '')).suffix.lower()
    canonical_content_type = CANONICAL_UPLOAD_CONTENT_TYPES.get(ext)
    if not canonical_content_type:
        raise serializers.ValidationError('Unsupported uploaded file format.')

    data = _read_upload_content(file_obj, max_bytes)
    if not data or len(data) > max_bytes:
        raise serializers.ValidationError('Uploaded file size is invalid.')

    try:
        return register_pending_stored_file(
            category,
            file_bytes=data,
            content_type=canonical_content_type,
            profile_owner=profile_owner,
            company_owner=company_owner,
            resume_owner=resume_owner,
        )
    except StoredFileServiceError:
        raise UploadQuarantineError() from None


def validate_resume_upload(file_obj, max_bytes=MAX_RESUME_SIZE_BYTES):
    """Validate PDF/DOCX extension, size, and document structure."""
    ext = Path(file_obj.name).suffix.lower()

    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise serializers.ValidationError(
            'Only PDF and DOCX resume files are allowed.'
        )

    file_size = getattr(file_obj, 'size', None)
    if file_size is not None and file_size > max_bytes:
        raise serializers.ValidationError(
            'Resume file size must be 5 MB or less.'
        )

    data = _read_upload_content(file_obj, max_bytes)
    if len(data) > max_bytes:
        raise serializers.ValidationError(
            'Resume file size must be 5 MB or less.'
        )

    if ext == '.pdf':
        try:
            validate_pdf_content(data)
        except InvalidFileContent:
            raise serializers.ValidationError('Invalid PDF file content.')
    else:
        try:
            validate_docx_content(data)
        except InvalidFileContent:
            raise serializers.ValidationError('Invalid DOCX file content.')

    return file_obj


# ================= AUTH & USER SERIALIZERS =================


class UserSerializer(serializers.ModelSerializer):
    profile_image_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = (
            'user_id',
            'username',
            'email',
            'full_name',
            'first_name',
            'last_name',
            'phone',
            'role',
            'status',
            'profile_image_url',
            'created_at',
        )
        read_only_fields = fields

    def get_profile_image_url(self, obj):
        if not settings.UPLOADS_ENABLED or not obj.profile_image:
            return None

        request = self.context.get('request')
        url = f'/api/auth/profile-image/{obj.user_id}/'

        return request.build_absolute_uri(url) if request else url


class UserMeUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = User
        fields = (
            'username',
            'full_name',
            'first_name',
            'last_name',
            'phone',
        )

    def validate_username(self, value):
        value = value.strip()

        qs = User.objects.filter(
            username__iexact=value
        ).exclude(pk=self.instance.pk)

        if qs.exists():
            raise serializers.ValidationError(
                'This username is already taken.'
            )

        return value


class ProfileImageUploadSerializer(serializers.Serializer):
    profile_image = serializers.FileField()

    def validate_profile_image(self, value):
        require_uploads_enabled()
        return validate_image_upload(value)


class RegisterSerializer(serializers.Serializer):
    full_name = serializers.CharField(
        max_length=120,
        required=False,
        allow_blank=True
    )
    first_name = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True
    )
    last_name = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True
    )
    username = serializers.CharField(
        max_length=50,
        required=False,
        allow_blank=True
    )
    email = serializers.EmailField(max_length=100)
    phone = serializers.CharField(
        max_length=15,
        required=False,
        allow_blank=True,
        allow_null=True
    )
    password = serializers.CharField(write_only=True, min_length=8)
    confirm_password = serializers.CharField(
        write_only=True,
        required=False
    )
    role = serializers.ChoiceField(
        choices=[
            User.ROLE_JOB_SEEKER,
            User.ROLE_RECRUITER
        ],
        default=User.ROLE_JOB_SEEKER,
    )
    company_name = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True
    )

    def validate_email(self, value):
        email = value.strip().lower()

        if User.objects.filter(email__iexact=email).exists():
            raise serializers.ValidationError(
                'An account with this email already exists.'
            )

        return email

    def validate_username(self, value):
        username = value.strip()

        if username and User.objects.filter(
            username__iexact=username
        ).exists():
            raise serializers.ValidationError(
                'This username is already taken.'
            )

        return username

    def validate(self, attrs):
        password = attrs.get('password')
        confirm_password = attrs.get('confirm_password')

        if confirm_password is not None and password != confirm_password:
            raise serializers.ValidationError({
                'confirm_password': 'Passwords do not match.'
            })

        full_name = (attrs.get('full_name') or '').strip()
        first_name = (attrs.get('first_name') or '').strip()
        last_name = (attrs.get('last_name') or '').strip()

        if not full_name and not (first_name or last_name):
            raise serializers.ValidationError({
                'full_name': 'Full name is required.'
            })

        try:
            validate_password(password)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({
                'password': list(exc.messages)
            })

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        validated_data.pop('confirm_password', None)

        company_name = (
            validated_data.pop('company_name', '') or ''
        ).strip()

        password = validated_data.pop('password')
        role = validated_data.get(
            'role',
            User.ROLE_JOB_SEEKER
        )

        full_name = (
            validated_data.get('full_name') or ''
        ).strip()

        if not full_name:
            full_name = (
                f"{validated_data.get('first_name', '')} "
                f"{validated_data.get('last_name', '')}"
            ).strip()

        validated_data['full_name'] = full_name

        if not validated_data.get('username'):
            validated_data.pop('username', None)

        user = User.objects.create_user(
            password=password,
            **validated_data
        )

        if role == User.ROLE_JOB_SEEKER:
            JobSeeker.objects.create(
                user=user,
                first_name=user.first_name,
                last_name=user.last_name,
                full_name=user.full_name,
                phone=user.phone,
            )

        elif role == User.ROLE_RECRUITER:
            company = None

            if company_name:
                company = Company.objects.create(
                    company_name=company_name,
                    email=user.email
                )

            Recruiter.objects.create(
                user=user,
                company=company,
                first_name=user.first_name,
                last_name=user.last_name,
                full_name=user.full_name,
                email=user.email,
                phone=user.phone,
            )

        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        email = attrs.get('email', '').strip().lower()
        password = attrs.get('password', '')

        user = User.objects.filter(
            email__iexact=email
        ).first()

        if not user or not user.check_password(password):
            raise serializers.ValidationError(
                'Invalid email or password.'
            )

        if not user.is_active or user.status == User.STATUS_INACTIVE:
            raise serializers.ValidationError(
                'This account is inactive. Please contact an administrator.'
            )

        refresh = RefreshToken.for_user(user)
        refresh['role'] = user.role
        refresh['email'] = user.email

        attrs['user'] = user
        attrs['refresh'] = str(refresh)
        attrs['access'] = str(refresh.access_token)

        return attrs


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()

    def validate_refresh(self, value):
        try:
            self.token = RefreshToken(value)
        except TokenError:
            raise serializers.ValidationError(
                'Invalid or expired refresh token.'
            )

        return value

    def save(self, **kwargs):
        request = self.context.get('request')
        claim = jwt_settings.USER_ID_CLAIM
        token_user_id = self.token.get(claim)

        try:
            owns_token = (
                request is not None
                and token_user_id is not None
                and int(token_user_id) == int(request.user.pk)
            )
        except (TypeError, ValueError):
            owns_token = False

        if not owns_token:
            raise serializers.ValidationError({
                'refresh': 'This refresh token does not belong to the authenticated user.'
            })

        try:
            self.token.blacklist()
        except TokenError:
            raise serializers.ValidationError(
                'Refresh token is already blacklisted or invalid.'
            )


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=100)

    def validate_email(self, value):
        return value.strip().lower()


class ResetPasswordSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=128)
    new_password = serializers.CharField(write_only=True, min_length=8)
    confirm_password = serializers.CharField(write_only=True)

    def validate(self, attrs):
        token_value = (attrs.get('token') or '').strip()
        new_password = attrs.get('new_password')
        confirm_password = attrs.get('confirm_password')

        if new_password != confirm_password:
            raise serializers.ValidationError({
                'confirm_password': 'Passwords do not match.'
            })

        reset_token = PasswordResetToken.objects.select_related('user').filter(
            token=hash_password_reset_token(token_value),
            is_used=False,
        ).first()

        if not reset_token or reset_token.expires_at <= timezone.now():
            raise serializers.ValidationError({
                'token': 'This password reset token is invalid or has expired.'
            })

        try:
            validate_password(new_password, user=reset_token.user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({
                'new_password': list(exc.messages)
            })

        attrs['reset_token'] = reset_token
        return attrs

    @transaction.atomic
    def save(self, **kwargs):
        reset_token = self.validated_data['reset_token']
        user = reset_token.user
        user.set_password(self.validated_data['new_password'])
        user.save(update_fields=['password', 'updated_at'])

        PasswordResetToken.objects.filter(
            user=user,
            is_used=False,
        ).update(is_used=True)
        invalidate_user_sessions(user)
        return user


# ================= PROFILE & SKILLS SERIALIZERS =================


class CandidateSkillSerializer(serializers.ModelSerializer):

    class Meta:
        model = CandidateSkill
        fields = (
            'skill_id',
            'seeker',
            'skill_name',
            'proficiency_level',
            'years_experience',
            'certification',
            'last_used',
            'verified',
            'created_at',
        )
        read_only_fields = (
            'skill_id',
            'seeker',
            'verified',
            'created_at',
        )

    def validate_skill_name(self, value):
        cleaned = value.strip()

        if not cleaned:
            raise serializers.ValidationError(
                'Skill name cannot be empty.'
            )

        return cleaned

    def validate(self, attrs):
        request = self.context.get('request')
        skill_name = attrs.get('skill_name')

        if request:
            seeker = getattr(
                request.user,
                'job_seeker_profile',
                None
            )

            if seeker and skill_name:
                qs = CandidateSkill.objects.filter(
                    seeker=seeker,
                    skill_name__iexact=skill_name,
                )

                if self.instance:
                    qs = qs.exclude(pk=self.instance.pk)

                if qs.exists():
                    raise serializers.ValidationError({
                        'skill_name': 'You already added this skill.'
                    })

        return attrs


class JobSeekerSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(
        source='user.email',
        read_only=True
    )
    profile_image_url = serializers.SerializerMethodField()
    skills = CandidateSkillSerializer(
        many=True,
        read_only=True
    )

    class Meta:
        model = JobSeeker
        fields = (
            'seeker_id',
            'user',
            'email',
            'first_name',
            'last_name',
            'full_name',
            'phone',
            'location',
            'date_of_birth',
            'gender',
            'address',
            'experience_level',
            'experience_years',
            'qualification',
            'headline',
            'about',
            'skills_summary',
            'linkedin_url',
            'github_url',
            'profile_views',
            'profile_image_url',
            'skills',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'seeker_id',
            'user',
            'profile_views',
            'created_at',
            'updated_at',
        )

    def get_profile_image_url(self, obj):
        if (
            not settings.UPLOADS_ENABLED
            or not obj.user
            or not obj.user.profile_image
        ):
            return None

        request = self.context.get('request')
        url = f'/api/auth/profile-image/{obj.user.user_id}/'

        return request.build_absolute_uri(url) if request else url

    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)

        user = instance.user
        changed = False

        if instance.full_name and user.full_name != instance.full_name:
            user.full_name = instance.full_name

            parts = instance.full_name.split(None, 1)

            user.first_name = parts[0][:150]
            user.last_name = (
                parts[1][:150] if len(parts) > 1 else ''
            )

            changed = True

        if instance.phone is not None and user.phone != instance.phone:
            user.phone = instance.phone
            changed = True

        if changed:
            user.save()

        return instance


class CompanySerializer(serializers.ModelSerializer):
    logo_url = serializers.SerializerMethodField()
    logo = serializers.FileField(
        write_only=True,
        required=False,
        allow_null=True
    )

    class Meta:
        model = Company
        fields = (
            'company_id',
            'company_name',
            'email',
            'phone',
            'website',
            'industry',
            'company_size',
            'location',
            'address',
            'company_description',
            'logo',
            'logo_url',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'company_id',
            'created_at',
            'updated_at',
        )

    def validate_logo(self, value):
        require_uploads_enabled()
        if value is not None:
            validate_image_upload(value)

        return value

    def validate(self, attrs):
        if not settings.UPLOADS_ENABLED and 'logo' in self.initial_data:
            require_uploads_enabled()
        return attrs

    def get_logo_url(self, obj):
        if not settings.UPLOADS_ENABLED or not obj.logo:
            return None

        request = self.context.get('request')
        url = f'/api/companies/{obj.company_id}/logo/'

        return request.build_absolute_uri(url) if request else url

    @transaction.atomic
    def create(self, validated_data):
        uploaded_logo = validated_data.pop('logo', None)
        company = super().create(validated_data)

        if uploaded_logo is not None:
            company._pending_logo_file = queue_validated_upload(
                StoredFile.CATEGORY_COMPANY_LOGO,
                uploaded_logo,
                max_bytes=MAX_IMAGE_SIZE_BYTES,
                company_owner=company,
            )

        return company

    @transaction.atomic
    def update(self, instance, validated_data):
        has_logo_field = 'logo' in validated_data
        uploaded_logo = validated_data.pop('logo', None) if has_logo_field else None

        if has_logo_field and uploaded_logo is None:
            old_file = instance.logo
            old_name = old_file.name if old_file else None
            old_storage = old_file.storage if old_file else None

            validated_data['logo'] = None
            updated_instance = super().update(instance, validated_data)

            StoredFile.objects.filter(
                company_owner=updated_instance,
                category=StoredFile.CATEGORY_COMPANY_LOGO,
                is_current=True,
            ).update(is_current=False)

            if old_name:
                schedule_stored_file_deletion(old_storage, old_name)

            return updated_instance

        updated_instance = super().update(instance, validated_data)

        if uploaded_logo is not None:
            updated_instance._pending_logo_file = queue_validated_upload(
                StoredFile.CATEGORY_COMPANY_LOGO,
                uploaded_logo,
                max_bytes=MAX_IMAGE_SIZE_BYTES,
                company_owner=updated_instance,
            )

        return updated_instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        pending_file = getattr(instance, '_pending_logo_file', None)
        if pending_file is not None:
            data['logo_scan_status'] = pending_file.status
        return data


class RecruiterSerializer(serializers.ModelSerializer):
    company = serializers.PrimaryKeyRelatedField(read_only=True)

    company_details = CompanySerializer(
        source='company',
        read_only=True
    )

    user_email = serializers.EmailField(
        source='user.email',
        read_only=True
    )

    class Meta:
        model = Recruiter
        fields = (
            'recruiter_id',
            'user',
            'user_email',
            'company',
            'company_details',
            'first_name',
            'last_name',
            'full_name',
            'designation',
            'phone',
            'email',
            'experience_years',
            'linkedin_profile',
            'hiring_specialization',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'recruiter_id',
            'user',
            'company',
            'company_details',
            'created_at',
            'updated_at',
        )


# ================= RESUME SERIALIZERS =================


class ResumeSerializer(serializers.ModelSerializer):
    download_url = serializers.SerializerMethodField()
    file_path = serializers.FileField(write_only=True)

    class Meta:
        model = Resume
        fields = (
            'resume_id',
            'seeker',
            'resume_title',
            'file_path',
            'file_size',
            'summary',
            'experience',
            'education',
            'is_default',
            'uploaded_at',
            'download_url',
        )
        read_only_fields = (
            'resume_id',
            'seeker',
            'file_size',
            'uploaded_at',
            'download_url',
        )
        extra_kwargs = {
            'resume_title': {'required': False},
        }

    def validate_file_path(self, value):
        require_uploads_enabled()
        return validate_resume_upload(value)

    def get_download_url(self, obj):
        if not settings.UPLOADS_ENABLED or not obj.file_path or not obj.file_path.name:
            return None

        request = self.context.get('request')
        url = f'/api/resumes/{obj.resume_id}/download/'

        return request.build_absolute_uri(url) if request else url

    @transaction.atomic
    def create(self, validated_data):
        uploaded_file = validated_data.pop('file_path')
        seeker = validated_data['seeker']

        if not validated_data.get('resume_title'):
            validated_data['resume_title'] = (
                Path(uploaded_file.name).name[:100]
            )

        validated_data['file_path'] = ''
        validated_data['file_size'] = uploaded_file.size

        if not Resume.objects.filter(seeker=seeker).exists():
            validated_data['is_default'] = True

        elif validated_data.get('is_default'):
            Resume.objects.filter(
                seeker=seeker,
                is_default=True
            ).update(is_default=False)

        resume = super().create(validated_data)
        resume._pending_resume_file = queue_validated_upload(
            StoredFile.CATEGORY_RESUME,
            uploaded_file,
            max_bytes=MAX_RESUME_SIZE_BYTES,
            resume_owner=resume,
        )
        return resume

    @transaction.atomic
    def update(self, instance, validated_data):
        uploaded_file = validated_data.pop('file_path', None)

        if validated_data.get('is_default'):
            Resume.objects.filter(
                seeker=instance.seeker,
                is_default=True
            ).exclude(
                pk=instance.pk
            ).update(is_default=False)

        updated_instance = super().update(instance, validated_data)

        if uploaded_file is not None:
            updated_instance._pending_resume_file = queue_validated_upload(
                StoredFile.CATEGORY_RESUME,
                uploaded_file,
                max_bytes=MAX_RESUME_SIZE_BYTES,
                resume_owner=updated_instance,
            )

        return updated_instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        pending_file = getattr(instance, '_pending_resume_file', None)
        if pending_file is not None:
            data['scan_status'] = pending_file.status
        return data


# ================= CATEGORY & JOB SERIALIZERS =================


class CategorySerializer(serializers.ModelSerializer):

    class Meta:
        model = Category
        fields = (
            'category_id',
            'category_name',
            'description',
            'parent_category',
            'category_image',
            'status',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'category_id',
            'created_at',
            'updated_at',
        )


class JobSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(
        source='company.company_name',
        read_only=True
    )
    company_industry = serializers.CharField(
        source='company.industry',
        read_only=True
    )
    category_name = serializers.CharField(
        source='category.category_name',
        read_only=True,
        default=None
    )
    recruiter_name = serializers.CharField(
        source='recruiter.full_name',
        read_only=True
    )
    applications_count = serializers.IntegerField(
        source='applications.count',
        read_only=True
    )

    class Meta:
        model = Job
        fields = (
            'job_id',
            'company',
            'company_name',
            'company_industry',
            'recruiter',
            'recruiter_name',
            'category',
            'category_name',
            'job_title',
            'job_description',
            'requirements',
            'required_skills',
            'location',
            'salary',
            'min_salary',
            'max_salary',
            'salary_period',
            'job_type',
            'work_mode',
            'experience_level',
            'vacancies',
            'deadline',
            'application_email',
            'status',
            'approval_status',
            'applications_count',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'job_id',
            'recruiter',
            'approval_status',
            'created_at',
            'updated_at',
        )


class JobWriteSerializer(serializers.ModelSerializer):
    company = serializers.PrimaryKeyRelatedField(
        queryset=Company.objects.all(),
        required=False
    )

    class Meta:
        model = Job
        fields = (
            'job_id',
            'company',
            'category',
            'job_title',
            'job_description',
            'requirements',
            'required_skills',
            'location',
            'salary',
            'min_salary',
            'max_salary',
            'salary_period',
            'job_type',
            'work_mode',
            'experience_level',
            'vacancies',
            'deadline',
            'application_email',
            'status',
        )
        read_only_fields = ('job_id',)

    def validate_vacancies(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError(
                'Number of vacancies must be at least 1.'
            )

        return value

    def validate_deadline(self, value):
        if value and value < timezone.localdate():
            raise serializers.ValidationError(
                'Application deadline cannot be in the past.'
            )

        return value

    def validate(self, attrs):
        min_sal = attrs.get(
            'min_salary',
            getattr(self.instance, 'min_salary', None)
        )

        max_sal = attrs.get(
            'max_salary',
            getattr(self.instance, 'max_salary', None)
        )

        if (
            min_sal is not None
            and max_sal is not None
            and max_sal < min_sal
        ):
            raise serializers.ValidationError({
                'max_salary': (
                    'Maximum salary cannot be less than minimum salary.'
                )
            })

        if attrs.get('salary') is None:
            if max_sal is not None:
                attrs['salary'] = max_sal
            elif min_sal is not None:
                attrs['salary'] = min_sal

        request = self.context.get('request')

        if request is None:
            raise serializers.ValidationError(
                'Request context is required.'
            )

        user = request.user

        if user.role != User.ROLE_RECRUITER:
            raise serializers.ValidationError(
                'Only recruiters can create or update jobs.'
            )

        recruiter = getattr(user, 'recruiter_profile', None)

        if recruiter is None:
            raise serializers.ValidationError(
                'Recruiter profile not found.'
            )

        own_company = recruiter.company

        if own_company is None:
            raise serializers.ValidationError({
                'company': (
                    'Please create or link a company profile '
                    'before posting a job.'
                )
            })

        if self.instance:
            if self.instance.recruiter_id != recruiter.recruiter_id:
                raise serializers.ValidationError(
                    'You can only update your own jobs.'
                )

            if self.instance.company_id != own_company.company_id:
                raise serializers.ValidationError({
                    'company': (
                        'You can only update jobs belonging '
                        'to your own company.'
                    )
                })

        submitted_company = attrs.get('company')

        if (
            submitted_company is not None
            and submitted_company.company_id != own_company.company_id
        ):
            raise serializers.ValidationError({
                'company': (
                    'You can only post jobs for your own company.'
                )
            })

        attrs['company'] = own_company

        return attrs

    def create(self, validated_data):
        request = self.context['request']
        recruiter = request.user.recruiter_profile

        validated_data['recruiter'] = recruiter
        validated_data['approval_status'] = Job.APPROVAL_PENDING

        return super().create(validated_data)


# ================= APPLICATION & SAVED JOB SERIALIZERS =================


class ApplicationSerializer(serializers.ModelSerializer):
    job_title = serializers.CharField(
        source='job.job_title',
        read_only=True
    )
    company_name = serializers.CharField(
        source='job.company.company_name',
        read_only=True
    )
    job_location = serializers.CharField(
        source='job.location',
        read_only=True
    )
    job_type = serializers.CharField(
        source='job.job_type',
        read_only=True
    )
    work_mode = serializers.CharField(
        source='job.work_mode',
        read_only=True
    )
    min_salary = serializers.DecimalField(
        source='job.min_salary',
        max_digits=10,
        decimal_places=2,
        read_only=True
    )
    max_salary = serializers.DecimalField(
        source='job.max_salary',
        max_digits=10,
        decimal_places=2,
        read_only=True
    )
    salary_period = serializers.CharField(
        source='job.salary_period',
        read_only=True
    )
    candidate_name = serializers.CharField(
        source='seeker.full_name',
        read_only=True
    )
    candidate_email = serializers.EmailField(
        source='seeker.user.email',
        read_only=True
    )
    candidate_location = serializers.CharField(
        source='seeker.location',
        read_only=True
    )
    resume_title = serializers.CharField(
        source='resume.resume_title',
        read_only=True,
        default=None
    )
    resume_download_url = serializers.SerializerMethodField()

    class Meta:
        model = Application
        fields = (
            'application_id',
            'job',
            'job_title',
            'company_name',
            'job_location',
            'job_type',
            'work_mode',
            'min_salary',
            'max_salary',
            'salary_period',
            'seeker',
            'candidate_name',
            'candidate_email',
            'candidate_location',
            'resume',
            'resume_title',
            'resume_download_url',
            'cover_letter',
            'application_status',
            'recruiter_notes',
            'applied_at',
            'updated_at',
        )
        read_only_fields = fields

    def get_resume_download_url(self, obj):
        if (
            not settings.UPLOADS_ENABLED
            or not obj.resume_id
            or not obj.resume.file_path
            or not obj.resume.file_path.name
        ):
            return None

        request = self.context.get('request')
        url = f'/api/resumes/{obj.resume_id}/download/'

        return request.build_absolute_uri(url) if request else url


class ApplicationCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = Application
        fields = (
            'application_id',
            'job',
            'resume',
            'cover_letter',
        )
        read_only_fields = ('application_id',)

    def validate_job(self, job):
        if (
            job.approval_status != Job.APPROVAL_APPROVED
            or job.status != Job.STATUS_ACTIVE
        ):
            raise serializers.ValidationError(
                'This job is not currently accepting applications.'
            )

        if job.deadline and job.deadline < timezone.localdate():
            raise serializers.ValidationError(
                'The application deadline for this job has passed.'
            )

        return job

    def validate(self, attrs):
        seeker = self.context['request'].user.job_seeker_profile
        job = attrs['job']
        resume = attrs.get('resume')

        if Application.objects.filter(
            job=job,
            seeker=seeker
        ).exists():
            raise serializers.ValidationError(
                'You have already applied for this job.'
            )

        if resume is not None:
            if resume.seeker_id != seeker.seeker_id:
                raise serializers.ValidationError({
                    'resume': (
                        'You can only attach one of your own resumes.'
                    )
                })

        else:
            default_resume = Resume.objects.filter(
                seeker=seeker,
                is_default=True
            ).first()

            if default_resume:
                attrs['resume'] = default_resume

        return attrs

    def create(self, validated_data):
        validated_data['seeker'] = (
            self.context['request'].user.job_seeker_profile
        )

        return super().create(validated_data)


class ApplicationStatusUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = Application
        fields = (
            'application_status',
            'recruiter_notes',
        )

    def validate_application_status(self, value):
        allowed = {
            Application.STATUS_PENDING,
            Application.STATUS_REVIEW,
            Application.STATUS_SHORTLISTED,
            Application.STATUS_REJECTED,
        }

        if value not in allowed:
            raise serializers.ValidationError(
                f'Status must be one of: {", ".join(sorted(allowed))}.'
            )

        return value


class SavedJobSerializer(serializers.ModelSerializer):
    job_details = JobSerializer(
        source='job',
        read_only=True
    )

    class Meta:
        model = SavedJob
        fields = (
            'saved_job_id',
            'seeker',
            'job',
            'job_details',
            'saved_at',
            'reminder_date',
            'notes',
            'is_active',
        )
        read_only_fields = (
            'saved_job_id',
            'seeker',
            'saved_at',
            'job_details',
        )

    def validate_job(self, job):
        if job.approval_status != Job.APPROVAL_APPROVED:
            raise serializers.ValidationError(
                'Only approved jobs can be saved.'
            )

        return job

    def validate(self, attrs):
        request = self.context['request']
        seeker = request.user.job_seeker_profile
        job = attrs.get('job', getattr(self.instance, 'job', None))

        if job is not None:
            qs = SavedJob.objects.filter(
                seeker=seeker,
                job=job
            )

            if self.instance:
                qs = qs.exclude(pk=self.instance.pk)

            if qs.exists():
                raise serializers.ValidationError(
                    'This job is already in your saved jobs.'
                )

        return attrs

    def create(self, validated_data):
        validated_data['seeker'] = (
            self.context['request'].user.job_seeker_profile
        )

        return super().create(validated_data)


# ================= NOTIFICATION, REPORT & ADMIN SERIALIZERS =================


class NotificationSerializer(serializers.ModelSerializer):

    class Meta:
        model = Notification
        fields = (
            'notification_id',
            'title',
            'message',
            'notification_type',
            'is_read',
            'related_id',
            'created_at',
            'read_at',
        )
        read_only_fields = fields


class ReportedJobSerializer(serializers.ModelSerializer):
    job_title = serializers.CharField(
        source='job.job_title',
        read_only=True
    )
    company_name = serializers.CharField(
        source='job.company.company_name',
        read_only=True
    )
    reporter_name = serializers.CharField(
        source='reported_by.full_name',
        read_only=True
    )
    reporter_email = serializers.EmailField(
        source='reported_by.email',
        read_only=True
    )

    class Meta:
        model = ReportedJob
        fields = (
            'report_id',
            'job',
            'job_title',
            'company_name',
            'reported_by',
            'reporter_name',
            'reporter_email',
            'reason',
            'details',
            'status',
            'reviewed_by',
            'created_at',
            'updated_at',
        )
        read_only_fields = (
            'report_id',
            'job',
            'reported_by',
            'status',
            'reviewed_by',
            'created_at',
            'updated_at',
        )


class ReportedJobModerationSerializer(serializers.ModelSerializer):

    class Meta:
        model = ReportedJob
        fields = ('status',)

    def validate_status(self, value):
        allowed = {
            ReportedJob.STATUS_PENDING,
            ReportedJob.STATUS_RESOLVED,
            ReportedJob.STATUS_REJECTED,
        }

        if value not in allowed:
            raise serializers.ValidationError(
                'Invalid report status.'
            )

        return value


class AdminUserSerializer(serializers.ModelSerializer):

    class Meta:
        model = User
        fields = (
            'user_id',
            'username',
            'email',
            'full_name',
            'phone',
            'role',
            'status',
            'is_active',
            'created_at',
        )
        read_only_fields = fields


class AdminUserStatusSerializer(serializers.ModelSerializer):

    class Meta:
        model = User
        fields = ('status',)

    def validate_status(self, value):
        allowed = {
            User.STATUS_ACTIVE,
            User.STATUS_INACTIVE,
            User.STATUS_PENDING,
        }

        if value not in allowed:
            raise serializers.ValidationError(
                'Status must be Active, Inactive, or Pending.'
            )

        return value


class AdminJobApprovalSerializer(serializers.ModelSerializer):

    class Meta:
        model = Job
        fields = ('approval_status',)

    def validate_approval_status(self, value):
        allowed = {
            Job.APPROVAL_PENDING,
            Job.APPROVAL_APPROVED,
            Job.APPROVAL_REJECTED,
        }

        if value not in allowed:
            raise serializers.ValidationError(
                'Approval status must be Pending, Approved, or Rejected.'
            )

        return value


class InterviewSerializer(serializers.ModelSerializer):
    """
    Conservative read-only serializer.

    Interview create/update permissions and required writable fields
    must be reviewed in the corresponding API views before enabling writes.
    """

    class Meta:
        model = Interview
        fields = '__all__'

    def get_fields(self):
        fields = super().get_fields()

        for field in fields.values():
            field.read_only = True

        return fields


# ================= JOB OFFER SERIALIZERS =================


JOB_OFFER_STATUSES = {'Pending', 'Sent', 'Accepted', 'Rejected', 'Withdrawn'}


class JobOfferSerializer(serializers.ModelSerializer):
    """Conservative read-only serializer for role-scoped job offer retrieval."""

    job = serializers.IntegerField(
        source='application.job_id',
        read_only=True
    )
    job_title = serializers.CharField(
        source='application.job.job_title',
        read_only=True
    )
    company_name = serializers.CharField(
        source='application.job.company.company_name',
        read_only=True
    )
    candidate_name = serializers.CharField(
        source='application.seeker.full_name',
        read_only=True,
        default=None
    )

    class Meta:
        model = JobOffer
        fields = (
            'offer_id',
            'application',
            'job',
            'job_title',
            'company_name',
            'candidate_name',
            'offered_salary',
            'joining_date',
            'offer_expiry_date',
            'offer_status',
            'created_at',
        )

    def get_fields(self):
        fields = super().get_fields()

        for field in fields.values():
            field.read_only = True

        return fields


class JobOfferWriteSerializer(serializers.ModelSerializer):

    class Meta:
        model = JobOffer
        fields = (
            'offer_id',
            'application',
            'offered_salary',
            'joining_date',
            'offer_expiry_date',
            'offer_status',
        )
        read_only_fields = ('offer_id',)
        extra_kwargs = {
            'offered_salary': {'min_value': 0},
            'offer_expiry_date': {'required': False},
            'joining_date': {'required': False},
            'offer_status': {'required': False},
        }

    def get_fields(self):
        fields = super().get_fields()

        if self.instance is not None:
            fields['application'].read_only = True

        return fields

    def validate_offer_status(self, value):
        if value not in JOB_OFFER_STATUSES:
            raise serializers.ValidationError(
                'Offer status must be Pending, Sent, Accepted, Rejected, or Withdrawn.'
            )

        return value

    def validate(self, attrs):
        request = self.context.get('request')
        application = attrs.get('application', getattr(self.instance, 'application', None))

        if application is None:
            raise serializers.ValidationError({
                'application': 'An application is required.'
            })

        if request is not None and self.instance is None:
            user = request.user

            if not is_admin_user(user) and user.role != User.ROLE_RECRUITER:
                raise serializers.ValidationError(
                    'Only recruiters and administrators can create job offers.'
                )

            if (
                user.role == User.ROLE_RECRUITER
                and application.job.recruiter.user_id != user.user_id
            ):
                raise serializers.ValidationError(
                    'You can only create offers for applications to your own jobs.'
                )

        if (
            request is not None
            and self.instance is not None
            and request.user.role == User.ROLE_JOB_SEEKER
        ):
            # A candidate may only respond to an offer; all other fields stay
            # under recruiter/administrator control.
            submitted_fields = set(request.data.keys())
            if submitted_fields - {'offer_status'}:
                raise serializers.ValidationError(
                    'You can only accept or reject an offer.'
                )

            decision = attrs.get('offer_status')
            if decision not in ('Accepted', 'Rejected'):
                raise serializers.ValidationError({
                    'offer_status': 'Offer status must be Accepted or Rejected.'
                })

        joining_date = attrs.get(
            'joining_date',
            getattr(self.instance, 'joining_date', None)
        )
        expiry_date = attrs.get(
            'offer_expiry_date',
            getattr(self.instance, 'offer_expiry_date', None)
        )

        if joining_date and expiry_date and expiry_date < joining_date:
            raise serializers.ValidationError({
                'offer_expiry_date': 'Offer expiry cannot be before the joining date.'
            })

        return attrs

    def create(self, validated_data):
        application = validated_data['application']

        validated_data['company'] = application.job.company
        validated_data['recruiter'] = application.job.recruiter

        return super().create(validated_data)


# ================= BACKWARD-COMPATIBLE ALIASES =================


JobsSerializer = JobSerializer
CompaniesSerializer = CompanySerializer
CategoriesSerializer = CategorySerializer
ApplicationsSerializer = ApplicationSerializer
ResumesSerializer = ResumeSerializer
SavedJobsSerializer = SavedJobSerializer
NotificationsSerializer = NotificationSerializer
JobSeekersSerializer = JobSeekerSerializer
RecruitersSerializer = RecruiterSerializer
InterviewsSerializer = InterviewSerializer
