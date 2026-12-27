from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    AdminJobListView,
    AdminReportedJobDetailView,
    AdminReportedJobListView,
    AdminUserDetailView,
    AdminUserListView,
    ApplicationDetailView,
    ApplicationListCreateView,
    AuthMeView,
    CandidateSkillDetailView,
    CandidateSkillListCreateView,
    CategoryListView,
    CompanyDetailView,
    CompanyListCreateView,
    ForgotPasswordView,
    InterviewListView,
    JobDetailView,
    JobOfferDetailView,
    JobOfferListCreateView,
    JobListCreateView,
    JobSeekerDetailView,
    JobSeekerListView,
    JobSeekerOwnProfileView,
    LoginView,
    LogoutView,
    NotificationDeleteView,
    NotificationListView,
    RecruiterApplicationListView,
    RecruiterDetailView,
    RecruiterListView,
    RecruiterOwnJobsView,
    RecruiterOwnProfileView,
    RegisterView,
    ResetPasswordView,
    ResumeDetailView,
    ResumeListCreateView,
    SavedJobDestroyView,
    SavedJobListCreateView,
    UserProfileImageDetailView,
    UserProfileImageView,
    admin_dashboard,
    admin_delete_job,
    admin_update_job_approval,
    company_logo_view,
    download_resume,
    health_check,
    readiness_check,
    job_seeker_dashboard,
    mark_all_notifications_read,
    mark_notification_read,
    recruiter_dashboard,
    recruiter_reject_application,
    recruiter_shortlist_application,
    recruiter_update_application_status,
    report_job_view,
    set_default_resume,
    unsave_by_job_view,
)

urlpatterns = [
    # Health
    path('health/', health_check, name='health_check'),
    path('ready/', readiness_check, name='readiness_check'),

    # Authentication
    path('auth/register/', RegisterView.as_view(), name='auth_register'),
    path('auth/login/', LoginView.as_view(), name='auth_login'),
    path('auth/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('auth/logout/', LogoutView.as_view(), name='auth_logout'),
    path('auth/forgot-password/', ForgotPasswordView.as_view(), name='auth_forgot_password'),
    path('auth/reset-password/', ResetPasswordView.as_view(), name='auth_reset_password'),
    path('auth/me/', AuthMeView.as_view(), name='auth_me'),
    path('auth/profile-image/', UserProfileImageView.as_view(), name='auth_profile_image'),
    path(
        'auth/profile-image/<int:user_id>/',
        UserProfileImageDetailView.as_view(),
        name='auth_profile_image_detail',
    ),

    # Job Seeker Profiles & Skills
    path('job-seeker/dashboard/', job_seeker_dashboard, name='job_seeker_dashboard'),
    path('job-seeker/profile/', JobSeekerOwnProfileView.as_view(), name='job_seeker_own_profile'),
    path('job-seekers/', JobSeekerListView.as_view(), name='job_seeker_list'),
    path('job-seekers/<int:seeker_id>/', JobSeekerDetailView.as_view(), name='job_seeker_detail'),
    path('candidate-skills/', CandidateSkillListCreateView.as_view(), name='candidate_skill_list'),
    path('candidate-skills/<int:skill_id>/', CandidateSkillDetailView.as_view(), name='candidate_skill_detail'),

    # Recruiter & Company Profiles
    path('recruiter/dashboard/', recruiter_dashboard, name='recruiter_dashboard'),
    path('recruiter/profile/', RecruiterOwnProfileView.as_view(), name='recruiter_own_profile'),
    path('recruiter/jobs/', RecruiterOwnJobsView.as_view(), name='recruiter_own_jobs'),
    path('recruiter/applications/', RecruiterApplicationListView.as_view(), name='recruiter_application_list'),
    path('recruiter/applicants/', RecruiterApplicationListView.as_view(), name='recruiter_applicant_list'),
    path(
        'recruiter/applications/<int:application_id>/status/',
        recruiter_update_application_status,
        name='recruiter_application_status',
    ),
    path(
        'recruiter/applications/<int:application_id>/shortlist/',
        recruiter_shortlist_application,
        name='recruiter_application_shortlist',
    ),
    path(
        'recruiter/applications/<int:application_id>/reject/',
        recruiter_reject_application,
        name='recruiter_application_reject',
    ),
    path('recruiters/', RecruiterListView.as_view(), name='recruiter_list'),
    path('recruiters/<int:recruiter_id>/', RecruiterDetailView.as_view(), name='recruiter_detail'),
    path('companies/', CompanyListCreateView.as_view(), name='company_list'),
    path('companies/<int:company_id>/', CompanyDetailView.as_view(), name='company_detail'),
    path('companies/<int:company_id>/logo/', company_logo_view, name='company_logo'),

    # Resumes
    path('resumes/', ResumeListCreateView.as_view(), name='resume_list'),
    path('resumes/<int:resume_id>/', ResumeDetailView.as_view(), name='resume_detail'),
    path('resumes/<int:resume_id>/set-default/', set_default_resume, name='resume_set_default'),
    path('resumes/<int:resume_id>/download/', download_resume, name='resume_download'),

    # Categories & Jobs
    path('categories/', CategoryListView.as_view(), name='category_list'),
    path('jobs/', JobListCreateView.as_view(), name='job_list'),
    path('jobs/<int:job_id>/', JobDetailView.as_view(), name='job_detail'),
    path('jobs/<int:job_id>/report/', report_job_view, name='job_report'),

    # Applications & Saved Jobs
    path('applications/', ApplicationListCreateView.as_view(), name='application_list'),
    path('applications/<int:application_id>/', ApplicationDetailView.as_view(), name='application_detail'),
    path('saved-jobs/', SavedJobListCreateView.as_view(), name='saved_job_list'),
    path('saved-jobs/<int:saved_job_id>/', SavedJobDestroyView.as_view(), name='saved_job_detail'),
    path('saved-jobs/by-job/<int:job_id>/', unsave_by_job_view, name='saved_job_by_job'),

    # Notifications
    path('notifications/', NotificationListView.as_view(), name='notification_list'),
    path('notifications/mark-all-read/', mark_all_notifications_read, name='notification_mark_all_read'),
    path('notifications/<int:notification_id>/read/', mark_notification_read, name='notification_mark_read'),
    path('notifications/<int:notification_id>/', NotificationDeleteView.as_view(), name='notification_delete'),

    # Interviews
    path('interviews/', InterviewListView.as_view(), name='interview_list'),

    # Job Offers
    path('job-offers/', JobOfferListCreateView.as_view(), name='job_offer_list'),
    path('job-offers/<int:offer_id>/', JobOfferDetailView.as_view(), name='job_offer_detail'),

    # Admin Management
    path('admin/dashboard/', admin_dashboard, name='admin_dashboard'),
    path('admin/users/', AdminUserListView.as_view(), name='admin_user_list'),
    path('admin/users/<int:user_id>/', AdminUserDetailView.as_view(), name='admin_user_detail'),
    path('admin/jobs/', AdminJobListView.as_view(), name='admin_job_list'),
    path('admin/jobs/<int:job_id>/status/', admin_update_job_approval, name='admin_job_approval'),
    path('admin/jobs/<int:job_id>/', admin_delete_job, name='admin_job_delete'),
    path('admin/reported-jobs/', AdminReportedJobListView.as_view(), name='admin_reported_job_list'),
    path('admin/reported-jobs/<int:report_id>/', AdminReportedJobDetailView.as_view(), name='admin_reported_job_detail'),
]
