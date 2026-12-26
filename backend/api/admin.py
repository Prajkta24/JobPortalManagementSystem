from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.core.exceptions import PermissionDenied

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


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('user_id', 'email', 'username', 'full_name', 'role', 'status', 'is_staff', 'created_at')
    list_filter = ('role', 'status', 'is_staff', 'is_active')
    search_fields = ('email', 'username', 'full_name')
    ordering = ('-created_at',)

    readonly_fields = ('profile_image_present',)

    fieldsets = BaseUserAdmin.fieldsets + (
        (
            'JobEntry Profile',
            {
                'fields': (
                    'full_name',
                    'phone',
                    'role',
                    'status',
                    'profile_image_present',
                )
            },
        ),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'username', 'full_name', 'role', 'status', 'password1', 'password2'),
        }),
    )

    @admin.display(boolean=True, description='Profile image present')
    def profile_image_present(self, obj):
        return bool(obj and obj.profile_image and obj.profile_image.name)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    exclude = ('logo',)
    readonly_fields = ('logo_present',)

    @admin.display(boolean=True, description='Logo present')
    def logo_present(self, obj):
        return bool(obj and obj.logo and obj.logo.name)


@admin.register(Resume)
class ResumeAdmin(admin.ModelAdmin):
    exclude = ('file_path',)
    readonly_fields = ('file_present',)

    @admin.display(boolean=True, description='Resume file present')
    def file_present(self, obj):
        return bool(obj and obj.file_path and obj.file_path.name)


@admin.register(StoredFile)
class StoredFileAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'category',
        'owner_display',
        'status',
        'is_current',
        'is_legacy',
        'size_bytes',
        'scan_engine',
        'created_at',
    )
    list_filter = ('category', 'status', 'is_current', 'is_legacy')
    search_fields = ('sha256', 'scan_engine')
    ordering = ('-created_at',)
    list_select_related = (
        'profile_owner',
        'company_owner',
        'resume_owner',
    )
    actions = None
    save_as = False

    fields = (
        'id',
        'category',
        'owner_display',
        'status',
        'is_current',
        'is_legacy',
        'quarantine_file_present',
        'permanent_file_present',
        'sha256',
        'size_bytes',
        'content_type',
        'scan_engine',
        'signature_version',
        'scan_error',
        'scan_attempted_at',
        'scan_started_at',
        'scanned_at',
        'promoted_at',
        'created_at',
        'updated_at',
    )
    readonly_fields = (
        'id',
        'category',
        'profile_owner',
        'company_owner',
        'resume_owner',
        'owner_display',
        'is_current',
        'is_legacy',
        'quarantine_name',
        'permanent_name',
        'quarantine_file_present',
        'permanent_file_present',
        'status',
        'sha256',
        'size_bytes',
        'content_type',
        'scan_engine',
        'signature_version',
        'scan_attempted_at',
        'scan_started_at',
        'scanned_at',
        'promoted_at',
        'scan_error',
        'created_at',
        'updated_at',
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        # Delegated cascade deletions from owning admins must be allowed to
        # inspect related StoredFile rows. Direct deletion remains denied.
        return super().has_delete_permission(request, obj)

    def delete_view(self, request, object_id, extra_context=None):
        raise PermissionDenied(
            'Stored files can only be removed by the file cleanup services.'
        )

    def save_model(self, request, obj, form, change):
        raise PermissionDenied(
            'Stored files can only be changed by the scanning and promotion services.'
        )

    def delete_model(self, request, obj):
        raise PermissionDenied(
            'Stored files can only be removed by the file cleanup services.'
        )

    def delete_queryset(self, request, queryset):
        raise PermissionDenied(
            'Stored files can only be removed by the file cleanup services.'
        )

    @admin.display(description='Owner')
    def owner_display(self, obj):
        if obj is None:
            return '-'

        if obj.category == StoredFile.CATEGORY_PROFILE_IMAGE:
            owner = obj.profile_owner
        elif obj.category == StoredFile.CATEGORY_COMPANY_LOGO:
            owner = obj.company_owner
        elif obj.category == StoredFile.CATEGORY_RESUME:
            owner = obj.resume_owner
        else:
            owner = None

        return str(owner) if owner is not None else '-'

    @admin.display(boolean=True, description='Quarantine file present')
    def quarantine_file_present(self, obj):
        return bool(obj and obj.quarantine_name)

    @admin.display(boolean=True, description='Permanent file present')
    def permanent_file_present(self, obj):
        return bool(obj and obj.permanent_name)


admin.site.register(PasswordResetToken)
admin.site.register(JobSeeker)
admin.site.register(CandidateSkill)
admin.site.register(Recruiter)
admin.site.register(Category)
admin.site.register(Job)
admin.site.register(Application)
admin.site.register(SavedJob)
admin.site.register(Notification)
admin.site.register(ReportedJob)
admin.site.register(Assessment)
admin.site.register(Interview)
admin.site.register(JobOffer)
