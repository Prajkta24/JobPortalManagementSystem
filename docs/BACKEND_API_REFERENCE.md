# JobEntry Backend API Reference

This is the current implemented Django REST API (base path `/api/`), matching
`backend/api/urls.py`. The older `docs/API_DOCUMENTATION.md` is the original
proposal document; where the two differ, this reference and the code are
authoritative.

## Authentication and roles

- JWT access/refresh tokens are issued by `POST /api/auth/login/` and refreshed
  with `POST /api/auth/token/refresh/`.
- Authenticated requests send `Authorization: Bearer <access-token>`.
- Roles: `job_seeker`, `recruiter`, `admin`. Endpoints enforce ownership and
  role permissions server-side.
- Registration is public: `POST /api/auth/register/`.
- Password reset request: `POST /api/auth/forgot-password/` (always returns a
  generic response to avoid account enumeration). Reset completion:
  `POST /api/auth/reset-password/`.
- Email delivery failures are logged without tokens, links, or recipient
  addresses.

## Uploads and malware scanning

Upload endpoints accept multipart form data and validate file type, content,
and size before storing bytes in private quarantine:

- `POST /api/auth/profile-image/` (`profile_image`), images only, 2 MiB limit
- `POST /api/companies/` and `PATCH /api/companies/{company_id}/` (`logo`),
  images only, 2 MiB limit
- `POST /api/resumes/` (`file_path`), PDF/DOCX only, 5 MiB limit
- `PUT/PATCH /api/resumes/{resume_id}/` (`file_path`)

New uploads are recorded as pending and return scan metadata:

- Profile image: `{"status": "pending", "scan_status": "pending", ...}`
- Company logo: `logo_scan_status: "pending"` (plus updated company data)
- Resume: `scan_status: "pending"`

Files are **not served** and owner profile/logo/resume fields are not switched
to the new file until the background worker scans them clean and promotes them
into `MEDIA_ROOT`:

```bash
python manage.py process_stored_files            # read-only preview
python manage.py process_stored_files --run
python manage.py process_stored_files --run --limit 100 --retry-failed
```

Serving endpoints require exactly one clean, current, promoted `StoredFile`
record matching the owner, category, and stored name:

- `GET /api/auth/profile-image/` (own profile image)
- `GET /api/auth/profile-image/{user_id}/`
- `GET /api/companies/{company_id}/logo/`
- `GET /api/resumes/{resume_id}/download/`

Pending, rejected, failed, quarantined, legacy-unregistered, or mismatched
files return a not-found-style response and are never streamed from public
media or quarantine paths.

## Endpoint summary

### System and authentication

| Method | Path |
|---|---|
| GET | `/api/health/` |
| POST | `/api/auth/register/` |
| POST | `/api/auth/login/` |
| POST | `/api/auth/token/refresh/` |
| POST | `/api/auth/logout/` |
| POST | `/api/auth/forgot-password/` |
| POST | `/api/auth/reset-password/` |
| GET, PATCH | `/api/auth/me/` |
| GET, POST, DELETE | `/api/auth/profile-image/` |
| GET | `/api/auth/profile-image/{user_id}/` |

### Job seeker profiles and skills

| Method | Path |
|---|---|
| GET | `/api/job-seeker/dashboard/` |
| GET, PATCH | `/api/job-seeker/profile/` |
| GET | `/api/job-seekers/` |
| GET | `/api/job-seekers/{seeker_id}/` |
| GET, POST | `/api/candidate-skills/` |
| GET, PATCH, DELETE | `/api/candidate-skills/{skill_id}/` |

### Recruiter and company profiles

| Method | Path |
|---|---|
| GET | `/api/recruiter/dashboard/` |
| GET, PATCH | `/api/recruiter/profile/` |
| GET | `/api/recruiter/jobs/` |
| GET | `/api/recruiter/applications/` |
| GET | `/api/recruiter/applicants/` |
| PATCH | `/api/recruiter/applications/{application_id}/status/` |
| POST | `/api/recruiter/applications/{application_id}/shortlist/` |
| POST | `/api/recruiter/applications/{application_id}/reject/` |
| GET | `/api/recruiters/` |
| GET | `/api/recruiters/{recruiter_id}/` |
| GET, POST | `/api/companies/` |
| GET, PUT, PATCH | `/api/companies/{company_id}/` |
| GET | `/api/companies/{company_id}/logo/` |

### Resumes, jobs, applications, and saved jobs

| Method | Path |
|---|---|
| GET, POST | `/api/resumes/` |
| GET, PUT, PATCH, DELETE | `/api/resumes/{resume_id}/` |
| POST | `/api/resumes/{resume_id}/set-default/` |
| GET | `/api/resumes/{resume_id}/download/` |
| GET | `/api/categories/` |
| GET, POST | `/api/jobs/` |
| GET, PUT, PATCH, DELETE | `/api/jobs/{job_id}/` |
| POST | `/api/jobs/{job_id}/report/` |
| GET, POST | `/api/applications/` |
| GET, DELETE | `/api/applications/{application_id}/` |
| GET, POST | `/api/saved-jobs/` |
| DELETE | `/api/saved-jobs/{saved_job_id}/` |
| DELETE | `/api/saved-jobs/by-job/{job_id}/` |

Job listings are public and expose only approved active jobs; filtering
supports `search`, `location`, `category`, `job_type`, `work_mode`, `company`,
`min_salary`, and `max_salary`. List endpoints use standard pagination
(`page`, `page_size` up to 100) unless noted.

### Notifications, interviews, and offers

| Method | Path |
|---|---|
| GET | `/api/notifications/` |
| POST | `/api/notifications/mark-all-read/` |
| PATCH | `/api/notifications/{notification_id}/read/` |
| DELETE | `/api/notifications/{notification_id}/` |
| GET | `/api/interviews/` (read-only, role-scoped) |
| GET, POST | `/api/job-offers/` |
| GET, PUT, PATCH, DELETE | `/api/job-offers/{offer_id}/` (role-scoped) |

Notifications are created on application submission and application status
changes. Users can list, mark read (single/all), and delete only their own
notifications.

### Administrator API

| Method | Path |
|---|---|
| GET | `/api/admin/dashboard/` |
| GET | `/api/admin/users/` |
| GET, PATCH | `/api/admin/users/{user_id}/` |
| GET | `/api/admin/jobs/` |
| PATCH | `/api/admin/jobs/{job_id}/status/` |
| DELETE | `/api/admin/jobs/{job_id}/` |
| GET | `/api/admin/reported-jobs/` |
| GET, PATCH, DELETE | `/api/admin/reported-jobs/{report_id}/` |

The Django admin is mounted at `/admin/`. Direct add/change/delete of
`StoredFile` rows is denied; scanning and promotion run only through the worker
services.

## Common responses

- `400 Bad Request`: validation errors (including invalid upload content and
  oversized files).
- `401 Unauthorized`: missing/invalid/expired JWT.
- `403 Forbidden`: authenticated but not allowed for the role or ownership.
- `404 Not Found`: missing resource, or an upload not yet clean/promoted.
- `201 Created` / `200 OK` / `204 No Content`: successful mutations.
