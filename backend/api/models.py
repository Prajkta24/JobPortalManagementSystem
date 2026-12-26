
import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.contrib.auth.models import AbstractUser, BaseUserManager


# =====================================================
# USER MANAGER
# =====================================================

class UserManager(BaseUserManager):

    def _generate_unique_username(self, email):
        base_username = email.split('@')[0].lower()
        candidate = base_username
        counter = 1

        while self.model.objects.filter(username=candidate).exists():
            candidate = f"{base_username}{counter}"
            counter += 1

        return candidate

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError("Email address is required.")

        email = self.normalize_email(email)

        if not extra_fields.get('username'):
            extra_fields['username'] = self._generate_unique_username(email)

        user = self.model(email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)

        return user

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('status', 'Active')
        extra_fields.setdefault('role', 'admin')

        if extra_fields.get('is_staff') is not True:
            raise ValueError("Superuser must have is_staff=True.")

        if extra_fields.get('is_superuser') is not True:
            raise ValueError("Superuser must have is_superuser=True.")

        return self.create_user(email, password, **extra_fields)


# =====================================================
# USER
# =====================================================

class User(AbstractUser):

    ROLE_JOB_SEEKER = 'job_seeker'
    ROLE_RECRUITER = 'recruiter'
    ROLE_ADMIN = 'admin'

    ROLE_CHOICES = [
        (ROLE_JOB_SEEKER, 'Job Seeker'),
        (ROLE_RECRUITER, 'Recruiter'),
        (ROLE_ADMIN, 'Admin'),
    ]

    STATUS_ACTIVE = 'Active'
    STATUS_INACTIVE = 'Inactive'
    STATUS_PENDING = 'Pending'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active'),
        (STATUS_INACTIVE, 'Inactive'),
        (STATUS_PENDING, 'Pending'),
    ]

    user_id = models.AutoField(primary_key=True)
    username = models.CharField(max_length=50, unique=True)
    email = models.EmailField(max_length=100, unique=True)
    full_name = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=15, blank=True, null=True)
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default=ROLE_JOB_SEEKER
    )
    profile_image = models.FileField(
        upload_to='profile_images/',
        max_length=255,
        blank=True,
        null=True
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = []

    objects = UserManager()

    class Meta:
        db_table = 'users'
        indexes = [
            models.Index(fields=['email'], name='idx_users_email'),
            models.Index(fields=['role'], name='idx_users_role'),
            models.Index(fields=['status'], name='idx_users_status'),
        ]

    def save(self, *args, **kwargs):
        if self.full_name and not (self.first_name or self.last_name):
            parts = self.full_name.strip().split(None, 1)
            self.first_name = parts[0][:150]
            self.last_name = parts[1][:150] if len(parts) > 1 else ''

        elif not self.full_name and (self.first_name or self.last_name):
            self.full_name = f'{self.first_name} {self.last_name}'.strip()

        if self.status in (self.STATUS_INACTIVE, self.STATUS_PENDING):
            self.is_active = False
        elif self.status == self.STATUS_ACTIVE:
            self.is_active = True

        super().save(*args, **kwargs)

    def __str__(self):
        return self.email


# =====================================================
# CATEGORY
# =====================================================

class Category(models.Model):

    category_id = models.AutoField(primary_key=True)
    category_name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True, null=True)
    category_image = models.CharField(max_length=255, blank=True, null=True)
    status = models.CharField(max_length=20, default='Active')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        db_column='created_by',
        related_name='created_categories'
    )

    parent_category = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        db_column='parent_category_id',
        related_name='subcategories'
    )

    class Meta:
        db_table = 'categories'
        verbose_name_plural = 'Categories'
        indexes = [
            models.Index(fields=['status'], name='idx_category_status'),
        ]

    def __str__(self):
        return self.category_name


# =====================================================
# COMPANY
# =====================================================

class Company(models.Model):

    company_id = models.AutoField(primary_key=True)
    company_name = models.CharField(max_length=100)
    email = models.CharField(max_length=100, blank=True, null=True)
    phone = models.CharField(max_length=15, blank=True, null=True)
    website = models.CharField(max_length=150, blank=True, null=True)
    industry = models.CharField(max_length=100, blank=True, null=True)
    company_size = models.CharField(max_length=50, blank=True, null=True)
    location = models.CharField(max_length=100, blank=True, null=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    company_description = models.TextField(blank=True, null=True)
    logo = models.FileField(
        upload_to='company_logos/',
        max_length=255,
        blank=True,
        null=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'companies'
        verbose_name_plural = 'Companies'
        indexes = [
            models.Index(fields=['company_name'], name='idx_company_name'),
            models.Index(fields=['industry'], name='idx_company_industry'),
        ]

    def __str__(self):
        return self.company_name


# =====================================================
# JOB
# =====================================================

class Job(models.Model):

    STATUS_ACTIVE = 'Active'
    STATUS_CLOSED = 'Closed'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active'),
        (STATUS_CLOSED, 'Closed'),
    ]

    APPROVAL_PENDING = 'Pending'
    APPROVAL_APPROVED = 'Approved'
    APPROVAL_REJECTED = 'Rejected'

    APPROVAL_CHOICES = [
        (APPROVAL_PENDING, 'Pending'),
        (APPROVAL_APPROVED, 'Approved'),
        (APPROVAL_REJECTED, 'Rejected'),
    ]

    job_id = models.AutoField(primary_key=True)
    job_title = models.CharField(max_length=100)
    job_description = models.TextField()
    requirements = models.TextField(blank=True, null=True)
    required_skills = models.TextField(blank=True, null=True)
    location = models.CharField(max_length=100)
    salary = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    min_salary = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    max_salary = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    salary_period = models.CharField(max_length=30, blank=True, null=True)
    job_type = models.CharField(max_length=50)
    work_mode = models.CharField(max_length=30, default='On-site')
    experience_level = models.CharField(max_length=50, blank=True, null=True)
    vacancies = models.IntegerField(default=1)
    deadline = models.DateField(blank=True, null=True)
    application_email = models.CharField(max_length=100, blank=True, null=True)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE
    )

    approval_status = models.CharField(
        max_length=20,
        choices=APPROVAL_CHOICES,
        default=APPROVAL_PENDING
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        db_column='category_id',
        related_name='jobs'
    )

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        db_column='company_id',
        related_name='jobs'
    )

    recruiter = models.ForeignKey(
        'Recruiter',
        on_delete=models.CASCADE,
        db_column='recruiter_id',
        related_name='jobs'
    )

    class Meta:
        db_table = 'jobs'
        indexes = [
            models.Index(fields=['job_title'], name='idx_job_title'),
            models.Index(fields=['location'], name='idx_job_location'),
            models.Index(fields=['salary'], name='idx_job_salary'),
            models.Index(fields=['job_type'], name='idx_job_type'),
            models.Index(fields=['work_mode'], name='idx_job_work_mode'),
            models.Index(fields=['status'], name='idx_job_status'),
            models.Index(fields=['approval_status'], name='idx_job_approval'),
        ]

    def __str__(self):
        return self.job_title


# =====================================================
# ASSESSMENT
# =====================================================

class Assessment(models.Model):

    assessment_id = models.AutoField(primary_key=True)
    assessment_title = models.CharField(max_length=100)
    description = models.TextField(blank=True, null=True)
    assessment_type = models.CharField(max_length=50, blank=True, null=True)
    total_marks = models.IntegerField(blank=True, null=True)
    passing_marks = models.IntegerField(blank=True, null=True)
    duration_minutes = models.IntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        db_column='job_id',
        related_name='assessments'
    )

    class Meta:
        db_table = 'assessments'

    def __str__(self):
        return self.assessment_title


# =====================================================
# JOB SEEKER
# =====================================================

class JobSeeker(models.Model):

    seeker_id = models.AutoField(primary_key=True)
    first_name = models.CharField(max_length=50, blank=True, null=True)
    last_name = models.CharField(max_length=50, blank=True, null=True)
    full_name = models.CharField(max_length=120, blank=True, null=True)
    phone = models.CharField(max_length=15, blank=True, null=True)
    location = models.CharField(max_length=100, blank=True, null=True)
    date_of_birth = models.DateField(blank=True, null=True)
    gender = models.CharField(max_length=15, blank=True, null=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    experience_level = models.CharField(max_length=50, blank=True, null=True)
    experience_years = models.IntegerField(blank=True, null=True)
    qualification = models.CharField(max_length=100, blank=True, null=True)
    headline = models.CharField(max_length=150, blank=True, null=True)
    about = models.TextField(blank=True, null=True)
    skills_summary = models.TextField(blank=True, null=True)
    linkedin_url = models.CharField(max_length=255, blank=True, null=True)
    github_url = models.CharField(max_length=255, blank=True, null=True)
    profile_views = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        db_column='user_id',
        related_name='job_seeker_profile'
    )

    class Meta:
        db_table = 'job_seekers'
        indexes = [
            models.Index(fields=['location'], name='idx_seeker_location'),
        ]

    def __str__(self):
        return self.full_name or f'Seeker {self.seeker_id}'


# =====================================================
# CANDIDATE SKILL
# =====================================================

class CandidateSkill(models.Model):

    skill_id = models.AutoField(primary_key=True)
    skill_name = models.CharField(max_length=100)
    proficiency_level = models.CharField(max_length=50, blank=True, null=True)
    years_experience = models.IntegerField(blank=True, null=True)
    certification = models.CharField(max_length=100, blank=True, null=True)
    last_used = models.DateField(blank=True, null=True)
    verified = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    seeker = models.ForeignKey(
        JobSeeker,
        on_delete=models.CASCADE,
        db_column='seeker_id',
        related_name='skills'
    )

    class Meta:
        db_table = 'candidate_skills'
        indexes = [
            models.Index(fields=['skill_name'], name='idx_skill_name'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['seeker', 'skill_name'],
                name='uq_seeker_skill'
            ),
        ]

    def __str__(self):
        return self.skill_name


# =====================================================
# RESUME
# =====================================================

class Resume(models.Model):

    resume_id = models.AutoField(primary_key=True)
    resume_title = models.CharField(max_length=100)
    file_path = models.FileField(upload_to='resumes/', max_length=255)
    file_size = models.IntegerField(blank=True, null=True)
    summary = models.TextField(blank=True, null=True)
    experience = models.TextField(blank=True, null=True)
    education = models.TextField(blank=True, null=True)
    is_default = models.BooleanField(default=False)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    seeker = models.ForeignKey(
        JobSeeker,
        on_delete=models.CASCADE,
        db_column='seeker_id',
        related_name='resumes'
    )

    class Meta:
        db_table = 'resumes'

    def __str__(self):
        return self.resume_title


# =====================================================
# APPLICATION
# =====================================================

class Application(models.Model):

    STATUS_PENDING = 'pending'
    STATUS_REVIEW = 'review'
    STATUS_SHORTLISTED = 'shortlisted'
    STATUS_REJECTED = 'rejected'
    STATUS_SELECTED = 'selected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_REVIEW, 'Under Review'),
        (STATUS_SHORTLISTED, 'Shortlisted'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_SELECTED, 'Selected'),
    ]

    application_id = models.AutoField(primary_key=True)
    cover_letter = models.TextField(blank=True, null=True)

    application_status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING
    )

    recruiter_notes = models.TextField(blank=True, null=True)
    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        db_column='job_id',
        related_name='applications'
    )

    seeker = models.ForeignKey(
        JobSeeker,
        on_delete=models.CASCADE,
        db_column='seeker_id',
        related_name='applications'
    )

    resume = models.ForeignKey(
        Resume,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        db_column='resume_id',
        related_name='applications'
    )

    class Meta:
        db_table = 'applications'
        indexes = [
            models.Index(fields=['application_status'], name='idx_application_status'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['job', 'seeker'],
                name='uq_job_seeker_app'
            ),
        ]

    def __str__(self):
        return f'Application {self.application_id}'


# =====================================================
# NOTIFICATION
# =====================================================

class Notification(models.Model):

    notification_id = models.AutoField(primary_key=True)
    title = models.CharField(max_length=150)
    message = models.TextField()
    notification_type = models.CharField(max_length=50, default='system')
    is_read = models.BooleanField(default=False)
    related_id = models.IntegerField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(blank=True, null=True)

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        db_column='user_id',
        related_name='notifications'
    )

    class Meta:
        db_table = 'notifications'
        indexes = [
            models.Index(
                fields=['user', 'is_read'],
                name='idx_notification_read'
            ),
        ]

    def __str__(self):
        return self.title


# =====================================================
# PASSWORD RESET TOKEN
# =====================================================

class PasswordResetToken(models.Model):

    id = models.AutoField(primary_key=True)
    token = models.CharField(max_length=128, unique=True)
    expires_at = models.DateTimeField()
    is_used = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        db_column='user_id',
        related_name='password_reset_tokens'
    )

    class Meta:
        db_table = 'password_reset_tokens'
        indexes = [
            models.Index(fields=['token'], name='idx_pwd_reset_token'),
            models.Index(fields=['expires_at'], name='idx_pwd_reset_expires'),
        ]

    def __str__(self):
        return self.token


# =====================================================
# RECRUITER
# =====================================================

class Recruiter(models.Model):

    recruiter_id = models.AutoField(primary_key=True)
    first_name = models.CharField(max_length=50, blank=True, null=True)
    last_name = models.CharField(max_length=50, blank=True, null=True)
    full_name = models.CharField(max_length=120, blank=True, null=True)
    designation = models.CharField(max_length=100, blank=True, null=True)
    phone = models.CharField(max_length=15, blank=True, null=True)
    email = models.CharField(max_length=100, blank=True, null=True)
    experience_years = models.IntegerField(blank=True, null=True)
    linkedin_profile = models.CharField(max_length=255, blank=True, null=True)
    hiring_specialization = models.CharField(max_length=100, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    company = models.ForeignKey(
        Company,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        db_column='company_id',
        related_name='recruiters'
    )

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        db_column='user_id',
        related_name='recruiter_profile'
    )

    class Meta:
        db_table = 'recruiters'

    def __str__(self):
        return self.full_name or f'Recruiter {self.recruiter_id}'


# =====================================================
# JOB OFFER
# =====================================================

class JobOffer(models.Model):

    offer_id = models.AutoField(primary_key=True)
    offered_salary = models.DecimalField(max_digits=10, decimal_places=2)
    joining_date = models.DateField(blank=True, null=True)
    offer_expiry_date = models.DateField(blank=True, null=True)
    offer_status = models.CharField(max_length=30, default='Pending')
    created_at = models.DateTimeField(auto_now_add=True)

    application = models.ForeignKey(
        Application,
        on_delete=models.CASCADE,
        db_column='application_id',
        related_name='job_offers'
    )

    company = models.ForeignKey(
        Company,
        on_delete=models.CASCADE,
        db_column='company_id',
        related_name='job_offers'
    )

    recruiter = models.ForeignKey(
        Recruiter,
        on_delete=models.CASCADE,
        db_column='recruiter_id',
        related_name='job_offers'
    )

    class Meta:
        db_table = 'job_offers'
        indexes = [
            models.Index(fields=['offer_status'], name='idx_offer_status'),
        ]

    def __str__(self):
        return f'Offer {self.offer_id}'


# =====================================================
# INTERVIEW
# =====================================================

class Interview(models.Model):

    interview_id = models.AutoField(primary_key=True)
    interview_date = models.DateTimeField()
    interview_type = models.CharField(max_length=50, blank=True, null=True)
    interview_mode = models.CharField(max_length=30, blank=True, null=True)
    meeting_link = models.CharField(max_length=255, blank=True, null=True)
    interview_status = models.CharField(max_length=30, default='Scheduled')
    feedback = models.TextField(blank=True, null=True)

    application = models.ForeignKey(
        Application,
        on_delete=models.CASCADE,
        db_column='application_id',
        related_name='interviews'
    )

    recruiter = models.ForeignKey(
        Recruiter,
        on_delete=models.CASCADE,
        db_column='recruiter_id',
        related_name='interviews'
    )

    class Meta:
        db_table = 'interviews'
        indexes = [
            models.Index(fields=['interview_date'], name='idx_interview_date'),
            models.Index(fields=['interview_status'], name='idx_interview_status'),
        ]

    def __str__(self):
        return f'Interview {self.interview_id}'


# =====================================================
# REPORTED JOB
# =====================================================

class ReportedJob(models.Model):

    STATUS_PENDING = 'pending'
    STATUS_RESOLVED = 'resolved'
    STATUS_REJECTED = 'rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_RESOLVED, 'Resolved'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    report_id = models.AutoField(primary_key=True)
    reason = models.CharField(max_length=255)
    details = models.TextField(blank=True, null=True)

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        db_column='job_id',
        related_name='reports'
    )

    reported_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        db_column='reported_by',
        related_name='job_reports'
    )

    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        db_column='reviewed_by',
        related_name='reviewed_job_reports'
    )

    class Meta:
        db_table = 'reported_jobs'
        indexes = [
            models.Index(fields=['status'], name='idx_reported_job_status'),
        ]

    def __str__(self):
        return f'Report {self.report_id}'


# =====================================================
# SAVED JOB
# =====================================================

class SavedJob(models.Model):

    saved_job_id = models.AutoField(primary_key=True)
    saved_at = models.DateTimeField(auto_now_add=True)
    reminder_date = models.DateField(blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        db_column='job_id',
        related_name='saved_by'
    )

    seeker = models.ForeignKey(
        JobSeeker,
        on_delete=models.CASCADE,
        db_column='seeker_id',
        related_name='saved_jobs'
    )

    class Meta:
        db_table = 'saved_jobs'
        constraints = [
            models.UniqueConstraint(
                fields=['seeker', 'job'],
                name='uq_seeker_saved_job'
            ),
        ]

    def __str__(self):
        return f'Saved Job {self.saved_job_id}'


# =====================================================
# STORED FILE
# =====================================================

class StoredFile(models.Model):

    CATEGORY_PROFILE_IMAGE = 'profile_image'
    CATEGORY_COMPANY_LOGO = 'company_logo'
    CATEGORY_RESUME = 'resume'

    CATEGORY_CHOICES = [
        (CATEGORY_PROFILE_IMAGE, 'Profile Image'),
        (CATEGORY_COMPANY_LOGO, 'Company Logo'),
        (CATEGORY_RESUME, 'Resume'),
    ]

    STATUS_PENDING = 'pending'
    STATUS_SCANNING = 'scanning'
    STATUS_CLEAN = 'clean'
    STATUS_REJECTED = 'rejected'
    STATUS_FAILED = 'failed'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_SCANNING, 'Scanning'),
        (STATUS_CLEAN, 'Clean'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_FAILED, 'Failed'),
    ]

    id = models.UUIDField(
        primary_key=True,
        default=uuid.uuid4,
        editable=False,
    )

    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        db_index=True,
    )

    profile_owner = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='stored_profile_files',
    )
    company_owner = models.ForeignKey(
        Company,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='stored_company_logo_files',
    )
    resume_owner = models.ForeignKey(
        Resume,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='stored_resume_files',
    )

    is_current = models.BooleanField(default=False, db_index=True)

    quarantine_name = models.CharField(
        max_length=255,
        blank=True,
        default='',
    )
    permanent_name = models.CharField(
        max_length=255,
        blank=True,
        default='',
        db_index=True,
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )

    sha256 = models.CharField(
        max_length=64,
        blank=True,
        default='',
        db_index=True,
    )
    size_bytes = models.PositiveBigIntegerField(blank=True, null=True)
    content_type = models.CharField(
        max_length=100,
        blank=True,
        default='',
    )

    scan_engine = models.CharField(
        max_length=64,
        blank=True,
        default='',
    )
    signature_version = models.CharField(
        max_length=128,
        blank=True,
        default='',
    )
    scan_attempted_at = models.DateTimeField(blank=True, null=True)
    scan_started_at = models.DateTimeField(blank=True, null=True)
    scanned_at = models.DateTimeField(blank=True, null=True)
    promoted_at = models.DateTimeField(blank=True, null=True)

    scan_error = models.CharField(
        max_length=255,
        blank=True,
        default='',
    )

    is_legacy = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'stored_files'
        indexes = [
            models.Index(
                fields=['profile_owner', 'category', 'is_current'],
                name='idx_sf_profile_current',
            ),
            models.Index(
                fields=['company_owner', 'category', 'is_current'],
                name='idx_sf_company_current',
            ),
            models.Index(
                fields=['resume_owner', 'category', 'is_current'],
                name='idx_sf_resume_current',
            ),
        ]

    def clean(self):
        super().clean()

        owner_by_category = {
            self.CATEGORY_PROFILE_IMAGE: self.profile_owner_id,
            self.CATEGORY_COMPANY_LOGO: self.company_owner_id,
            self.CATEGORY_RESUME: self.resume_owner_id,
        }

        if self.category not in owner_by_category:
            raise ValidationError(
                {'category': 'Unsupported stored-file category.'}
            )

        assigned_owners = [
            category
            for category, owner_id in owner_by_category.items()
            if owner_id is not None
        ]

        if len(assigned_owners) != 1:
            raise ValidationError(
                'A stored file must reference exactly one owner.'
            )

        if assigned_owners[0] != self.category:
            raise ValidationError(
                {'category': 'Stored file category does not match its owner.'}
            )

    def __str__(self):
        return f'{self.category} ({self.id})'