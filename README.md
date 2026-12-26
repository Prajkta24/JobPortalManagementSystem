# JobEntry — Job Portal Management System

JobEntry is a job portal with separate workflows for job seekers, recruiters,
and administrators. The frontend is a Flask-served Jinja/HTML/CSS/JavaScript
application and the backend is a Django REST API backed by MySQL in production.

## Features

### Public
- Home page with live job listings, search/filtering, categories, and companies
- Registration, login, logout, and forgot/reset password flows
- Report a job listing

### Job seeker
- Dashboard with application/profile stats and recommended jobs
- Profile management with image upload, skills, and profile completion
- Resume upload, default resume selection, download, and deletion
- Job applications, saved jobs, notifications

### Recruiter
- Dashboard with job and applicant stats
- Company/recruiter profile with company logo upload
- Post, edit, and manage jobs
- Review applicants and update application status (shortlist/reject)
- Interviews and job offers APIs

### Administrator
- Dashboard stats, user management, job moderation, reported-job handling
- Django admin at `/admin/` with hardened stored-file administration

## Technology stack

| Component | Technology |
|---|---|
| Frontend | Flask, Jinja templates, HTML5, CSS3, JavaScript |
| Backend API | Django, Django REST Framework, SimpleJWT |
| Database | MySQL (`jobportal`) via Django ORM |
| Upload security | Private quarantine, content validation, ClamAV scanner adapter, background worker, gated serving |
| Email | Django email backend; SMTP configured via environment variables |
| Tests | Django test suite on isolated in-memory SQLite with temporary storage |

## Project layout

```text
JobPortalWebsite/
  app.py                     Flask frontend routes
  templates/                 Jinja pages
  static/                    CSS and JavaScript
  backend/
    config/                  Django settings and URLs
    api/                     Models, serializers, views, permissions, services
      management/commands/   register_legacy_media, process_stored_files, audit_media
      tests*.py              Isolated regression test suites
  docs/                      API reference, roadmap progress, audits, database analysis
  DEPLOYMENT.md              Production deployment requirements and checklist
```

## Local development

### Frontend

```powershell
.\venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000/`. By default the frontend points at
`http://127.0.0.1:8000/api`. Configure `JOBENTRY_API_BASE` (and
`JOBENTRY_ENV=production` when applicable) for other environments.

### Backend

The backend has its own virtual environment under `backend/venv`.

```powershell
cd backend
.\venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

Development settings read `backend/.env` (never commit real credentials).
Production settings require explicit environment variables and fail closed when
security, storage, scanner, database, or email configuration is missing; see
`DEPLOYMENT.md`.

### Upload scanning worker

Uploaded profile images, company logos, and resumes are stored in quarantine
and are not served until scanned clean and promoted:

```powershell
cd backend
.\venv\Scripts\python.exe manage.py process_stored_files            # read-only preview
.\venv\Scripts\python.exe manage.py process_stored_files --run     # scan and promote
.\venv\Scripts\python.exe manage.py process_stored_files --run --retry-failed
```

Production requires the real ClamAV adapter (`JOBENTRY_FILE_SCANNER_BACKEND=clamav`)
and a working `clamscan` executable with updated virus definitions.

## Automated tests

From `backend/`, run the full isolated suite using the documented test settings
outside the repository (in-memory SQLite and temporary media/quarantine roots,
with no real `.env`, MySQL, or media access):

```powershell
$env:PYTHONPATH = "<temp-test-settings-dir>;<repo>\backend"
.\venv\Scripts\python.exe manage.py test api --settings=jobentry_test_settings
```

Additional verification performed without restricting production systems:

- Django `manage.py check`
- Production `manage.py check --deploy` with synthetic environment values
- Python `py_compile` and JavaScript `node --check`
- Flask page smoke checks
- Browser end-to-end checks with isolated local storage for auth, uploads,
  scanning/promotion states, job application, notifications, profile/logo
  display, and role dashboards

## Documentation

| Document | Description |
|---|---|
| `docs/BACKEND_API_REFERENCE.md` | Authoritative implemented API routes and upload behavior |
| `docs/API_DOCUMENTATION.md` | Original API proposal/requirements |
| `docs/STAGE_PROGRESS.md` | Roadmap progress, test baseline, and approval-gated items |
| `docs/SECURITY_PERFORMANCE_AUDIT.md` | Security/performance audit results and residual deployment controls |
| `docs/database_analysis.md` | Existing MySQL database analysis |
| `docs/frontend_pages.md` | Frontend page and navigation documentation |
| `DEPLOYMENT.md` | Production configuration, worker, storage, email, and release checklist |

## Current status

- Frontend pages, navigation, and API integration: implemented
- Django REST API, authentication/authorization, notifications, and upload
  security pipeline: implemented and covered by isolated automated tests
- Production configuration validation: implemented and tested
- Deployment, applying migrations to populated databases, real storage/media
  backfill, ClamAV host installation, Git push, and live verification: pending
  the required approvals and production credentials

---

**JobEntry — Connecting Job Seekers and Recruiters.**
