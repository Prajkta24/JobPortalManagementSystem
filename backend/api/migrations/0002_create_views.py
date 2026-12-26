from django.db import migrations


VW_JOB_LISTINGS_SQL = """
CREATE OR REPLACE VIEW vw_job_listings AS
SELECT
    j.job_id,
    j.job_title,
    j.job_description,
    j.requirements,
    j.required_skills,
    j.location,
    j.salary,
    j.min_salary,
    j.max_salary,
    j.salary_period,
    j.job_type,
    j.work_mode,
    j.experience_level,
    j.vacancies,
    j.deadline,
    j.application_email,
    j.status,
    j.approval_status,
    j.created_at,
    j.updated_at,
    c.company_id,
    c.company_name,
    c.industry,
    c.location AS company_location,
    c.logo AS company_logo,
    cat.category_id,
    cat.category_name,
    r.recruiter_id,
    r.full_name AS recruiter_name
FROM jobs j
LEFT JOIN companies c ON j.company_id = c.company_id
LEFT JOIN categories cat ON j.category_id = cat.category_id
LEFT JOIN recruiters r ON j.recruiter_id = r.recruiter_id;
"""

VW_CANDIDATE_APPLICATIONS_SQL = """
CREATE OR REPLACE VIEW vw_candidate_applications AS
SELECT
    a.application_id,
    a.application_status,
    a.cover_letter,
    a.recruiter_notes,
    a.applied_at,
    a.updated_at,
    j.job_id,
    j.job_title,
    j.location AS job_location,
    j.job_type,
    j.work_mode,
    j.min_salary,
    j.max_salary,
    j.salary_period,
    c.company_id,
    c.company_name,
    js.seeker_id,
    js.full_name AS candidate_name,
    js.location AS candidate_location,
    js.experience_level,
    js.qualification,
    u.user_id,
    u.email AS candidate_email,
    u.phone AS candidate_phone,
    res.resume_id,
    res.resume_title,
    res.file_path AS resume_file_path
FROM applications a
INNER JOIN jobs j ON a.job_id = j.job_id
LEFT JOIN companies c ON j.company_id = c.company_id
INNER JOIN job_seekers js ON a.seeker_id = js.seeker_id
INNER JOIN users u ON js.user_id = u.user_id
LEFT JOIN resumes res ON a.resume_id = res.resume_id;
"""

VW_RECRUITMENT_SUMMARY_SQL = """
CREATE OR REPLACE VIEW vw_recruitment_summary AS
SELECT
    j.job_id,
    j.job_title,
    j.status AS job_status,
    j.approval_status,
    c.company_id,
    c.company_name,
    r.recruiter_id,
    r.full_name AS recruiter_name,
    COUNT(DISTINCT a.application_id) AS total_applications,
    COALESCE(SUM(CASE WHEN a.application_status = 'pending' THEN 1 ELSE 0 END), 0) AS pending_count,
    COALESCE(SUM(CASE WHEN a.application_status = 'review' THEN 1 ELSE 0 END), 0) AS review_count,
    COALESCE(SUM(CASE WHEN a.application_status = 'shortlisted' THEN 1 ELSE 0 END), 0) AS shortlisted_count,
    COALESCE(SUM(CASE WHEN a.application_status = 'rejected' THEN 1 ELSE 0 END), 0) AS rejected_count,
    COUNT(DISTINCT i.interview_id) AS total_interviews,
    COUNT(DISTINCT o.offer_id) AS total_offers
FROM jobs j
LEFT JOIN companies c ON j.company_id = c.company_id
LEFT JOIN recruiters r ON j.recruiter_id = r.recruiter_id
LEFT JOIN applications a ON j.job_id = a.job_id
LEFT JOIN interviews i ON a.application_id = i.application_id
LEFT JOIN job_offers o ON a.application_id = o.application_id
GROUP BY
    j.job_id,
    j.job_title,
    j.status,
    j.approval_status,
    c.company_id,
    c.company_name,
    r.recruiter_id,
    r.full_name;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0001_initial'),
    ]

    operations = [
        migrations.RunSQL(
            sql=VW_JOB_LISTINGS_SQL,
            reverse_sql='DROP VIEW IF EXISTS vw_job_listings;',
        ),
        migrations.RunSQL(
            sql=VW_CANDIDATE_APPLICATIONS_SQL,
            reverse_sql='DROP VIEW IF EXISTS vw_candidate_applications;',
        ),
        migrations.RunSQL(
            sql=VW_RECRUITMENT_SUMMARY_SQL,
            reverse_sql='DROP VIEW IF EXISTS vw_recruitment_summary;',
        ),
    ]
