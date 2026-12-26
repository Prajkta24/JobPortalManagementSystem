from rest_framework.permissions import SAFE_METHODS, BasePermission

from .models import User


def is_admin_user(user):
    return bool(user and user.is_authenticated and (user.role == User.ROLE_ADMIN or user.is_superuser))


class IsJobSeeker(BasePermission):
    """Allow access only to authenticated users with the job_seeker role."""

    message = 'Job seeker role is required for this action.'

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role == User.ROLE_JOB_SEEKER)


class IsRecruiter(BasePermission):
    """Allow access only to authenticated users with the recruiter role."""

    message = 'Recruiter role is required for this action.'

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.role == User.ROLE_RECRUITER)


class IsAdminRole(BasePermission):
    """Allow access only to authenticated platform administrators."""

    message = 'Administrator privileges are required for this action.'

    def has_permission(self, request, view):
        return is_admin_user(request.user)


class IsRecruiterOrAdmin(BasePermission):
    """Allow access only to recruiters or platform administrators."""

    message = 'Only recruiters or administrators can create company profiles.'

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False
        return (
            request.user.role == User.ROLE_RECRUITER
            or is_admin_user(request.user)
        )


class IsSeekerOwner(BasePermission):
    """Object-level permission restricting access to the owning job seeker or admin."""

    def has_object_permission(self, request, view, obj):
        if is_admin_user(request.user):
            return True
        if hasattr(obj, 'seeker') and obj.seeker:
            return obj.seeker.user_id == request.user.user_id
        if hasattr(obj, 'user_id'):
            return obj.user_id == request.user.user_id
        return False


class IsJobOwnerOrAdmin(BasePermission):
    """Allow modifying a job only to the owning recruiter or an administrator."""

    def has_object_permission(self, request, view, obj):
        if is_admin_user(request.user):
            return True
        return bool(
            request.user.role == User.ROLE_RECRUITER
            and obj.recruiter
            and obj.recruiter.user_id == request.user.user_id
        )


class IsCompanyRecruiterOrAdmin(BasePermission):
    """Allow updating a company only to a recruiter linked to it or an administrator."""

    def has_object_permission(self, request, view, obj):
        if is_admin_user(request.user):
            return True
        if request.user.role != User.ROLE_RECRUITER:
            return False
        return obj.recruiters.filter(user_id=request.user.user_id).exists()


class IsApplicationParticipant(BasePermission):
    """Allow access to an application only to the applicant, job's recruiter, or admin."""

    def has_object_permission(self, request, view, obj):
        if is_admin_user(request.user):
            return True
        if request.user.role == User.ROLE_JOB_SEEKER:
            return obj.seeker.user_id == request.user.user_id
        if request.user.role == User.ROLE_RECRUITER:
            return obj.job.recruiter.user_id == request.user.user_id
        return False


class IsJobOfferParticipant(BasePermission):
    """Scope job offers to the applicant, the hiring recruiter, or an admin."""

    message = 'You do not have permission to access this job offer.'

    def has_permission(self, request, view):
        user = request.user

        if not (user and user.is_authenticated):
            return False

        if request.method in SAFE_METHODS:
            return True

        if is_admin_user(user) or user.role == User.ROLE_RECRUITER:
            return True

        # Job seekers may accept or reject their own offer (object-level check
        # below), but cannot create or delete offers.
        return user.role == User.ROLE_JOB_SEEKER and request.method in ('PATCH', 'PUT')

    def has_object_permission(self, request, view, obj):
        user = request.user

        if is_admin_user(user):
            return True

        if user.role == User.ROLE_JOB_SEEKER:
            if request.method == 'DELETE':
                return False
            return obj.application.seeker.user_id == user.user_id

        return obj.application.job.recruiter.user_id == user.user_id

        return False


class IsNotificationOwner(BasePermission):
    """Allow access to a notification only to its recipient."""

    def has_object_permission(self, request, view, obj):
        return obj.user_id == request.user.user_id
