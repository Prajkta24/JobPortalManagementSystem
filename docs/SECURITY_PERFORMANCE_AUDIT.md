# Security and Performance Audit (Pre-Deployment)

Date: 2026-12-27
Scope: local repository and isolated test/E2E environments only. No production
database, real media, real credentials, DNS, or deployment systems were
accessed or modified.

## Verification performed

- Full isolated backend suite: `manage.py test api` with temp
  `jobentry_test_settings.py` (in-memory SQLite, temporary media/quarantine
  roots) → **320 tests passed** in 13 modules.
- Focused recheck after the forgot-password/upload-settings fixes:
  `tests_email_delivery`, `tests_demo_uploads`, `tests_production_settings`,
  `tests_runtime_health` → **38/38 passed**.
- Django system check: `manage.py check` → no issues.
- Production deployment check with synthetic environment values (no DB
  connection): `manage.py check --deploy` → exit 0, only `security.W004`
  (HSTS unset/0), intentionally deferred until deployed HTTPS is verified.
- Production `collectstatic --noinput` into a temp `STATIC_ROOT` → exit 0,
  599 files including hashed/gzip assets.
- Python AST parse across 46 backend/frontend Python files → 0 errors;
  `node --check` for `static/js/api.js` and `static/js/script.js` → passed.
- Flask route smoke test on the isolated server → 18 pages + favicon
  endpoint (204) all OK.
- Local browser E2E with real headless Chrome via CDP against isolated Flask +
  Django (SQLite file DB under temp): **15/15 functional flows**,
  **72/72 responsive page/viewport checks** (18 pages × 4 viewports),
  **16/16 header-breakpoint widths** (320–1440 px), 0 JS exceptions,
  0 console errors, 0 network loading failures, 0 horizontal page overflow,
  78 screenshots saved outside the repository.
- API guard probes on the isolated E2E server: 6 cross-role requests → 403,
  3 own-role requests → 200, unauthenticated admin → 401, invalid login → 400
  generic error, allowed CORS origin echoed only for the configured frontend
  origin, unknown path → 404, `/api/ready/` → 503 `{"status":"not_ready"}`,
  `/api/health/` → 200 with DB connected.
- `pip check` in both local virtual environments → no broken requirements.
- `git diff --check` → clean (line-ending warnings only).

## Security controls verified

- **Authentication and authorization**: JWT auth, refresh/rotation, logout
  blacklist, role checks, and ownership permissions enforced server-side for
  job seeker, recruiter, and admin APIs.
- **Production configuration fails closed**:
  - Rejects missing/weak/placeholder `DJANGO_SECRET_KEY`, `DEBUG` not
    explicitly false, missing hosts/CORS/frontend origin, or insecure
    HTTP/localhost frontend URL.
  - Forces HTTPS redirect and secure session/CSRF cookies in production;
    proxy SSL header is trusted only when explicitly enabled; HSTS remains
    opt-in until live HTTPS is verified.
  - Rejects missing, relative, non-writable, or static-overlapping media roots
    and missing/overlapping quarantine roots; `MEDIA_URL` and `QUARANTINE_URL`
    are disabled in production.
  - Requires explicit `DB_SSL_CA` in production and enables PyMySQL CA
    verification and hostname/identity verification
    (`ssl_ca`, `ssl_verify_cert`, `ssl_verify_identity`).
  - Rejects disabled/unknown scanner backends and invalid ClamAV command or
    timeout; production requires `clamav`.
  - Rejects ephemeral email backends and undeliverable sender addresses;
    SMTP host must be explicit in production, with validated port, timeout,
    and mutually exclusive TLS/SSL.
- **Limited-demo safety flags**: production/default demo settings keep
  `JOBENTRY_UPLOADS_ENABLED=false` and
  `JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED=false`. Uploads, logo/profile image
  changes, and resume management are disabled; upload endpoints reject writes
  without storage access. Forgot-password returns 503 while reset email is
  disabled; when enabled with a working backend, it returns a generic 200
  even if delivery fails (failures logged redacted) to avoid account
  enumeration.
- **Upload pipeline (full-architecture mode)**: content-type/signature
  validation, size limits (2 MiB images, 5 MiB resumes), private quarantine
  storage, shell-free ClamAV invocation, quarantine path containment,
  fail-closed scan errors, redacted worker events, and serving only after
  exactly one clean + current + promoted stored-file record. Uploads remain
  unavailable while pending, rejected, failed, or legacy-unregistered.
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
- **Security headers**:
  - Django responses: `X-Frame-Options: DENY`,
    `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
    `Cross-Origin-Opener-Policy: same-origin`; CORS origin echoed only for
    allowlisted origins.
  - Flask pages and static assets: the same four headers added in `app.py`
    via `@app.after_request` and verified on the isolated server.
- **Readiness/health**: `/api/health/` performs a `SELECT 1` DB check;
  `/api/ready/` checks pending migrations, the three required database views,
  and worker/scanner/supervisor runtime health, returning only generic
  `{"status":"not_ready"}` on any failure. In the upload-disabled free demo
  there is no worker/scanner heartbeat, so `/api/ready/` intentionally stays
  503; the Render health check uses `/api/health/`.

## Automated tests added/updated in this pass

- `api.tests_production_settings` (11 tests): production env/storage/scanner/
  email/frontend/security validation, including DB TLS CA requirement and
  limited-demo defaults.
- `api.tests_demo_uploads` (15 tests): upload/resume/logo/private-file write
  and serving locks in demo mode, serializer URL suppression, non-file profile
  updates still allowed, demo reset-email 503 when disabled.
- `api.tests_email_delivery` (3 tests): reset email delivery, redacted failure
  logging, generic 200 response when delivery fails.
- `api.tests_runtime_health` (9 tests): worker heartbeat readiness, stale/dead
  worker, scanner health, and generic readiness failure response.
- Existing API, scanner, worker, serving-gate, admin-hardening, legacy-media,
  cleanup, and promotion suites retained and passing (320 total).

## Performance review

- List/detail endpoints reviewed for N+1 queries: job, company, recruiter,
  application, saved-job, interview, offer, admin, and notification querysets
  use `select_related` where serializers traverse relations.
- Dashboard statistics were consolidated into filtered aggregate queries:
  - job seeker dashboard: applications total/shortlisted in one aggregate
  - recruiter dashboard: applicant totals/status buckets in one aggregate
  - admin dashboard: user and job buckets in one aggregate each
- Query counts measured with `CaptureQueriesContext` against the isolated E2E
  fixture (each response HTTP 200):

| Endpoint | Queries |
|---|---:|
| `GET /api/jobs/` | 3 |
| `GET /api/job-seeker/dashboard/` | 9 |
| `GET /api/job-seeker/profile/` | 4 |
| `GET /api/resumes/` | 3 |
| `GET /api/applications/` | 4 |
| `GET /api/notifications/` | 4 |
| `GET /api/saved-jobs/` | 5 |
| `GET /api/recruiter/dashboard/` | 8 |
| `GET /api/recruiter/profile/` | 4 |
| `GET /api/recruiter/jobs/` | 5 |
| `GET /api/recruiter/applications/` | 4 |
| `GET /api/companies/` | 2 |
| `GET /api/admin/dashboard/` | 11 |
| `GET /api/admin/users/` | 3 |
| `GET /api/admin/jobs/` | 4 |
| `GET /api/admin/reported-jobs/` | 3 |

Counts are bounded for the fixture size and reflect aggregate dashboard
queries; no performance regression was observed. Response times, memory/CPU
usage under load, and live database performance were not measured.

## Deploy check result

`manage.py check --deploy` with synthetic production environment reports only
`security.W004` (HSTS seconds unset/0). This is intentional until HTTPS is
verified on the deployed hosts; after live cutover, set
`DJANGO_SECURE_HSTS_SECONDS` (e.g. `31536000`) and re-run the check and live
verification. Subdomains/preload remain disabled.

## Residual pre-deployment controls and recommendations

These are deployment/environment responsibilities and remain pending approval
or infrastructure provisioning:

1. **TiDB verification is blocked**: current env has no TiDB `DB_HOST`,
   `DB_PORT`, `DB_USER`, `DB_PASSWORD`, or `DB_SSL_CA`. The fail-closed temp
   settings guard was validated with synthetic values only. Run the full suite
   against `test_jobentry_stage9m_verify` once credentials are set in process
   env; never test against `jobportal_local` or the primary.
2. **Render Free limited demo is not deployed**: code/config is now published
   on GitHub (`d016313c7db9d41ab973f9d22510e16a07710cc5`), but Render
   Blueprint creation is blocked by absent Render account/API credentials or
   logged-in session in this environment, plus missing TiDB env values and a
   valid `DB_SSL_CA` path on the Render host (e.g. a verified system CA bundle
   or a Render Secret File). Render Free spin-down/cold starts and ephemeral
   storage apply.
3. **Free-tier scope**: Render Free cannot run ClamAV, the FreshClam/worker
   supervisor, persistent private media/quarantine, or SMTP (ports 465/587
   blocked). The approved limited demo therefore keeps uploads and
   password-reset email disabled. Do not enable them on Free.
4. **Production migrations/backups**: applying migrations to
   `jobentry_stage9m_verify` requires a verified TiDB backup/snapshot and
   explicit approval. No production migration, legacy-media registration, or
   real backup/restore rehearsal has been performed.
5. **ClamAV/worker/email/storage (full architecture)**: install/verify ClamAV
   and definitions on a paid/self-hosted target, schedule the serialized
   `process_stored_files --run` worker, configure real transactional email
   (SPF/DKIM), and verify deliverability after deployment. These are not
   available on the free limited demo.
6. **Edge protections**: place TLS termination and per-IP rate limiting/WAF
   rules in front of login, forgot/reset-password, upload, and admin routes;
   the app does not include a distributed in-process throttle.
7. **HSTS**: enable only after deployed HTTPS is confirmed on all hosts.
8. **Secret hygiene**: keep secrets in host secret management, never in Git or
   logs; restrict private media/quarantine directory access at the OS layer.
9. **Dependency vulnerability scanning**: `pip check` is clean, but an external
   CVE/advisory scan was not run in this pass because it requires installing
   or using external tooling/network access. Recheck before production release.
10. **Live verification**: re-run full browser/E2E, security, and load checks
    against the deployed environment after approval; local isolated E2E is not
    live verification.
