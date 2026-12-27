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
| Database | MySQL-compatible via Django ORM: local MySQL 8 for development; TiDB Cloud Starter (MySQL-compatible, TLS CA verification required) planned for the free limited demo |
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

## Free limited demo (prepared, not deployed)

The approved ₹0/month scope is a **limited public demo** on Render Free native
Python hosting with an external TiDB Cloud Starter database:

- Flask frontend (`jobentry-frontend-demo`) and Django REST API
  (`jobentry-api-demo`) as two Render Free web services, defined in
  `render.yaml` (not yet deployed; no live URL exists).
- Uploads disabled (`JOBENTRY_UPLOADS_ENABLED=false`) and password-reset email
  disabled (`JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED=false`) — profile photos,
  company logos, resumes, upload management, and reset-email delivery remain
  unavailable in the demo by policy.
- No ClamAV/FreshClam, StoredFile worker, or persistent private storage on
  Free. `/api/health/` (DB check) is the API health endpoint; `/api/ready/`
  intentionally returns 503 without worker/scanner runtime health.
- Production requires explicit `DB_SSL_CA` with certificate and hostname
  verification. On Render, set `DB_SSL_CA` to an existing CA file path on the
  host (a verified system CA bundle or a Render Secret File).
- This scope does not support the complete upload-security architecture; that
  requires a paid/self-hosted environment. See `DEPLOYMENT.md` for setup,
  environment variables, approval gates, and limitations.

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

Latest isolated results (2026-12-27):

- **320/320** Django tests pass on isolated in-memory SQLite with temporary
  media/quarantine roots (13 test modules). The TiDB/MySQL test run against
  `test_jobentry_stage9m_verify` is blocked pending TiDB env values in the
  process environment; `jobportal_local` is never used for tests.
- `manage.py check` clean; production `manage.py check --deploy` with synthetic
  env exits 0 with only the expected HSTS (`security.W004`) warning;
  `collectstatic --noinput` produces 599 static files.
- Browser E2E with real headless Chrome via CDP against isolated Flask +
  Django: **15/15** functional flows, **72/72** responsive checks across 18
  pages × 4 viewports (1440, 1024, 768, 390 px), **16/16** header-breakpoint
  widths, 0 JS exceptions, 0 console errors, 0 horizontal page overflow.
- API guard checks: role restrictions (403), unauthenticated access (401),
  generic invalid-login response (400), CORS allowlist, security headers on
  Flask and Django, `/api/health/` 200, `/api/ready/` fail-closed 503.
- Python AST parse (46 files) and `node --check` passed; `pip check` clean in
  both local virtual environments; `git diff --check` clean.

Test artifacts and verification scripts are kept outside the repository under
the temp directory for this session and are not committed.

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

- Frontend pages, navigation, and API integration: implemented; verified in
  isolated browser E2E (uploads intentionally locked in demo policy).
- Django REST API, authentication/authorization, notifications, and upload
  security pipeline: implemented; 320/320 isolated tests pass. The Assessments
  API remains an unimplemented proposal (`docs/API_DOCUMENTATION.md`).
- Production configuration validation: implemented and verified offline with
  synthetic values; Flask/Django security headers verified.
- Git publication: **complete** — commit
  `d016313c7db9d41ab973f9d22510e16a07710cc5` pushed to
  `origin/django-backend` on GitHub and verified.
- Free limited-demo deployment config (`render.yaml` + TiDB Cloud Starter):
  published but **not deployed** (no Render service or live URL). Blocked by
  absent Render account/API credentials/session and TiDB environment values;
  also needs a confirmed `DB_SSL_CA` path and approved migrations.
- TiDB full-suite verification: **blocked** — no TiDB credentials in the
  current process environment; temp fail-closed settings guard validated with
  synthetic values only. Missing process env names: `DB_HOST`, `DB_PORT`,
  `DB_USER`, `DB_PASSWORD`, `DB_NAME=jobentry_stage9m_verify`, `DB_SSL_CA`.
- Full production readiness (uploads/ClamAV/worker/persistent storage/SMTP,
  backup/restore rehearsal, live verification): **not claimed**; pending
  approvals, infrastructure, and live checks. See `DEPLOYMENT.md` and
  `docs/STAGE_PROGRESS.md` for the 17-stage status and blockers.

---

**JobEntry — Connecting Job Seekers and Recruiters.**
