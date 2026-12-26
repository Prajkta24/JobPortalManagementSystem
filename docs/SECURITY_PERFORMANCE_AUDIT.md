# Security and Performance Audit (Pre-Deployment)

Date: 2026-12-26
Scope: local repository and isolated test/e2e environments only. No production
database, real media, real credentials, DNS, or deployment systems were
accessed.

## Verification performed

- Full isolated backend suite: `manage.py test api --settings=jobentry_test_settings`
  (in-memory SQLite, temporary media/quarantine roots).
- Django system check: `manage.py check`.
- Production deployment check with synthetic environment values:
  `manage.py check --deploy` using `config.settings`.
- Python `py_compile` across changed/new modules and `node --check` for
  JavaScript assets and inline page scripts.
- Flask route smoke test: all 18 pages/routes returned HTTP 200.
- Local browser E2E against isolated Flask + Django servers (temporary SQLite
  and temporary storage) covering auth, role dashboards, uploads, pending scan
  gates, deterministic worker promotion, job application, notifications, and
  password-reset response.

## Security controls verified

- **Authentication and authorization**: JWT auth, role checks, and ownership
  permissions enforced server-side for job seeker, recruiter, and admin APIs.
- **Production configuration fails closed**:
  - Rejects missing/weak/placeholder `DJANGO_SECRET_KEY`, `DEBUG` not explicitly
    false, missing hosts/CORS/frontend origin, or insecure HTTP/localhost
    frontend URL.
  - Forces HTTPS redirect and secure session/CSRF cookies in production;
    HSTS remains opt-in until HTTPS is verified.
  - Rejects missing, relative, non-writable, or static-overlapping media roots
    and missing/overlapping quarantine roots; `MEDIA_URL` and `QUARANTINE_URL`
    are disabled in production.
  - Rejects disabled/unknown scanner backends and invalid ClamAV command or
    timeout; production requires `clamav`.
  - Rejects ephemeral email backends and undeliverable sender addresses;
    SMTP host must be explicit in production, with validated port, timeout,
    and mutually exclusive TLS/SSL.
- **Upload pipeline**: content-type/signature validation, size limits
  (2 MiB images, 5 MiB resumes), private quarantine storage, shell-free
  ClamAV invocation, quarantine path containment, fail-closed scan errors,
  redacted worker events, and serving only after exactly one clean + current +
  promoted stored-file record. Uploads remain unavailable while pending,
  rejected, failed, or legacy-unregistered.
- **Admin hardening**: stored-file add/change/delete is denied through Django
  admin even though owner deletion cascades still inspect related rows.
- **Logging hygiene**: password-reset delivery failures omit tokens, reset
  links, and recipient addresses; stored-file cleanup failures omit file names
  and paths; scanner/worker events expose error codes instead of raw engine
  output.
- **Serving safety**: uploaded files are streamed through authorized API
  endpoints, never directly from `MEDIA_ROOT` or quarantine paths; active PDF
  content and macro/embedded DOCX content are rejected.
- **Notifications**: users can only read/mark/delete their own notifications.

## Automated tests added/updated in this pass

- `api.tests_production_settings` (9 tests): production env/storage/scanner/
  email/frontend/security validation.
- `api.tests_file_cleanup` (3 tests): unreferenced deletion and redacted
  cleanup failure logs.
- Existing `api.tests_email_delivery` (3 tests): password-reset delivery and
  safe generic failure behavior.
- Existing upload, scanner, worker, serving-gate, admin-hardening, legacy-media,
  and API suites retained and passing.

## Deploy check result

`manage.py check --deploy` with synthetic production environment reports only
`security.W004` (HSTS seconds unset/0). This is intentional until HTTPS is
verified on the deployed hosts; set `DJANGO_SECURE_HSTS_SECONDS` and re-run the
check after cutover.

## Performance review

- List/detail endpoints reviewed for N+1 queries: job, company, recruiter,
  application, saved-job, interview, offer, admin, and notification querysets
  use `select_related` where serializers traverse relations.
- Dashboard statistics were consolidated into filtered aggregate queries:
  - job seeker dashboard: applications total/shortlisted in one aggregate
  - recruiter dashboard: applicant totals/status buckets in one aggregate
  - admin dashboard: user and job buckets in one aggregate each
- Measured query counts on the isolated fixture (constant relative to listed
  page size):
  - seeker dashboard 10, profile 4, resumes 3, applications 4, notifications 4,
    public jobs 4
  - recruiter dashboard 9, profile 4, jobs 5, applicants 4, companies 3
  - admin dashboard 11, users 3, jobs 4, reported jobs 2

## Residual pre-deployment controls and recommendations

These are deployment/environment responsibilities and remain pending approval or
infrastructure provisioning:

1. Install/verify ClamAV and updated definitions on the production host; run
   `freshclam` and schedule `process_stored_files --run` (serialized/single
   worker or external locking).
2. Configure real SMTP delivery (sender domain SPF/DKIM) and verify delivery to
   real mailboxes after deployment.
3. Place TLS termination and per-IP rate limiting/WAF rules in front of login,
   forgot/reset-password, upload, and admin routes; the app does not include a
   distributed in-process throttle.
4. Enable HSTS only after HTTPS is confirmed on all hosts.
5. Store `MEDIA_ROOT` and `QUARANTINE_ROOT` on persistent storage and back
   them up consistently with the database.
6. Keep secrets in host secret management, never in Git; restrict access to
   private media/quarantine directories at the OS/web-server layer.
7. Apply migrations and register legacy media only after approval and after
   taking backups. Re-run full browser/E2E and performance checks against the
   deployed environment.
