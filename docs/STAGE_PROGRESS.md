# JobEntry Roadmap Progress

This tracker records implementation/testing state. Production database and
deployment operations remain approval-gated and were not executed. Git
publication was explicitly authorized and completed on 2026-12-27.

## Latest update — Stages 10–17 handover (2026-12-27)

This section supersedes older test counts and deployment snapshots below.
Historical sections are preserved for traceability. Code/config/docs were
committed and pushed to GitHub `django-backend` (publication commit
`d016313c7db9d41ab973f9d22510e16a07710cc5`); no production database
connection, TiDB migration, Render service creation, or live verification was
performed.

### Checkout and safety state

- Branch: `django-backend`; published code/config commit:
  `d016313c7db9d41ab973f9d22510e16a07710cc5` (verified on `origin` via
  `git ls-remote`). Local HEAD also contains this documentation-closeout
  follow-up commit.
- Published files: 30 files in the publication commit (18 modified tracked
  files plus 12 new files: runtime health, demo-upload helpers/tests,
  token-blacklist migration overlay, Render process config, free-demo
  `render.yaml`, and this tracker).
- Intentionally left untracked/uncommitted: Docker/Compose files (`.dockerignore`,
  `Dockerfile`, `backend/.dockerignore`, `backend/Dockerfile`, `compose.yaml`),
  `.vscode/settings.json`, and `isrgrootx1.pem.txt` (public ISRG root CA copy;
  not needed in Git). None contain credentials or are used by the free native
  Render demo.
- `git diff --check` clean (line-ending warnings only).
- No passwords, keys, tokens, `.env` contents, or real credentials were read,
  printed, changed, or committed. Only synthetic/test values were used for
  local checks.
- Isolated test databases only:
  - In-memory SQLite via temp `jobentry_test_settings.py` (outside repo) for
    the Django test suite.
  - File SQLite under `%TEMP%\opencode\e2e_browser3\` for local browser E2E.
  - Synthetic production settings with no database connection for
    `check --deploy`, `collectstatic`, and WSGI/Flask guard checks.
- TiDB test guard `jobentry_tidb_test_settings.py` (temp, outside repo) was
  validated fail-closed with synthetic environment values: it loads only when
  process env has `DB_NAME=jobentry_stage9m_verify`, a non-local `DB_HOST`,
  a `DB_SSL_CA` path, TLS verification enabled, and a single `default` DB
  alias; it pins `TEST.NAME=test_jobentry_stage9m_verify`. It has not been
  used with real credentials because none are available in the current
  process environment.
- Local E2E servers used for browser verification were stopped when finished.

### 17-stage roadmap status

| # | Stage | Status | Verified evidence and remaining work |
|---|---|---|---|
| 1 | Repository safety and inspection | Complete & verified | Repository, branch, worktree, frontend, backend, migrations, and docs inspected; existing modified/untracked work preserved. |
| 2 | Backend security and preparation | Complete & verified (isolated/offline) | Fail-closed production settings, TLS-required DB, uploads lock, security headers, CORS allowlist, auth guards covered by tests/checks. HSTS stays opt-in until HTTPS is verified live. |
| 3 | Authentication and authorization | Complete & verified | JWT register/login/logout/refresh, role and ownership permissions, generic login/forgot-password responses. API probes: 6 cross-role requests returned 403, 3 own-role requests returned 200, unauthenticated admin returned 401; browser E2E role guards/logout passed. |
| 4 | Backend API completion | Complete & verified for implemented routes; known gap | All routes in `backend/api/urls.py` exercised by the 320-test suite; browser E2E covers main user flows. The Assessments API remains an unimplemented proposal (`docs/API_DOCUMENTATION.md`); see limitations. |
| 5 | Frontend/backend integration | Complete & verified (isolated browser E2E) | 18/18 Flask pages plus `/favicon.ico` 204; 15/15 functional browser flows passed with 0 JS exceptions and 0 console errors; uploads disabled by demo policy. |
| 6 | Database and migrations | Blocked (TiDB verification) | 320/320 isolated SQLite tests pass. Historical TiDB baseline before fixes: 318 tests, 13 failures + 214 errors; compatibility fixes were applied but the required rerun on `test_jobentry_stage9m_verify` is blocked by missing TiDB env values. No production/TiDB migration was run in this pass. |
| 7 | Persistent storage and backups | Implemented but not verified (production) | Upload validation/quarantine/serving gates pass in isolated tests; production requires persistent private media/quarantine; free demo uses ephemeral `/tmp` with uploads disabled. Backup/restore procedure documented, not rehearsed on production data. |
| 8 | Email and notifications | Complete & verified (isolated); real SMTP pending | In-app notifications verified in tests/E2E. Reset-email tests (3) pass; forgot-password stays generic 200 when delivery fails and returns 503 when disabled. Real SMTP delivery is not configured or verified; reset email is disabled in free demo. |
| 9 | Infrastructure and Docker staging | Blocked / not executed for Docker | Docker/Compose files were statically reviewed only; Docker builds and runtime staging were not run. Isolated local Flask + Django servers were used for verification; native Render Free limited-demo Blueprint was prepared instead. |
| 10 | Production configuration | Complete & verified (offline synthetic) | `check --deploy` exit 0 with only `security.W004` HSTS warning; `collectstatic --noinput` exit 0, 599 static files; production WSGI flags verified; Flask production guards (5 cases) and security headers verified. Live env vars not provisioned. |
| 11 | Automated testing | In progress — isolated suite complete, TiDB run blocked | Isolated SQLite suite: **320 tests passed** (13 test modules). Targeted production/upload/email/runtime subset: 38/38 passed after the forgot-password fix. TiDB suite blocked by missing `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_SSL_CA`. |
| 12 | Browser and responsive testing | Complete & verified (isolated) | **15/15** functional flows, **72/72** responsive page/viewport checks (18 pages × 4 viewports), **16/16** header-breakpoint widths (320–1440 px), 0 horizontal page overflow, 0 JS exceptions/console errors, 78 screenshots; real browser = headless Chrome via CDP. Navbar CSS breakpoint fixed from 760 px to 960 px. Not yet run on a live deployment. |
| 13 | Performance and security audit | Complete & verified (isolated/offline) | Measured API query counts: 2–11 queries across 16 endpoints; security headers verified on Flask and Django; CORS allows only configured origin; role guards verified; `/api/ready/` failure returns generic `{"status":"not_ready"}`; `pip check` clean in both local venvs. Dependency CVE scan not run; HSTS/rate limiting remain deployment controls. |
| 14 | Final production readiness | In progress — full production readiness NOT claimed | Limited-demo release gate verified locally; blockers documented (TiDB suite credentials, no deployment/approval, no production migrations/backup, Render Free cannot run full ClamAV/worker/persistent storage/SMTP architecture, CA file path, HSTS after HTTPS check, readiness semantics). |
| 15 | Production deployment | Blocked (Git publication complete) | **GitHub publication complete:** commit `d016313c7db9d41ab973f9d22510e16a07710cc5` pushed to `django-backend` and verified on `origin`. `render.yaml` is published for a zero-cost limited demo. **Render deployment blocked:** no Render account/API token/session or TiDB credentials exist in this environment, and no `DB_SSL_CA` path has been confirmed on a Render host. No service, paid resource, or secret was created/changed. |
| 16 | Live verification | Pending | No live URL exists. Local isolated URLs `http://127.0.0.1:5000` and `http://127.0.0.1:8000/api` were used for testing and stopped. Proposed Render hostnames are not live; live verification requires Stage 15 deployment and credentials. |
| 17 | Final handover | Complete & verified | README, DEPLOYMENT, this tracker, and `SECURITY_PERFORMANCE_AUDIT.md` updated with architecture, setup, configuration, backup/restore, security, test evidence, publication record, costs, limitations, and approval gates. |

### Stage 10 — Production configuration details

- Added/protected demo-safe settings: `UPLOADS_ENABLED`, `PASSWORD_RESET_EMAIL_ENABLED`,
  private `MEDIA_ROOT`/`QUARANTINE_ROOT` validation, `MEDIA_URL = None`,
  `QUARANTINE_URL = None`, WhiteNoise manifest static storage, proxy TLS
  handling, and DB TLS verification (`ssl_ca`, `ssl_verify_cert`,
  `ssl_verify_identity`).
- Offline `manage.py check --deploy` with synthetic production env: exit 0;
  only `(security.W004)` HSTS unset/0 warning, intentional until deployed HTTPS
  is verified.
- `collectstatic --noinput`: exit 0; 599 files including hashed/gzip assets.
- Production WSGI import flags verified: `DEBUG=False`, uploads disabled,
  password-reset email disabled, media/quarantine URLs `None`, SSL redirect and
  secure cookies enabled, proxy SSL header trusted, single DB alias `default`.
- Flask production guards verified for missing API base, `http://` API base,
  `localhost` API base, and invalid uploads flag (all raise `RuntimeError`);
  valid production env loads and serves pages with security headers.
- Flask security headers added in `app.py`: `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy: same-origin`,
  `Cross-Origin-Opener-Policy: same-origin`.
- Render Free limited-demo Blueprint prepared in `render.yaml` (two native
  Python Free web services in Singapore, auto-deploy off, no worker/ClamAV
  process, frontend health `/`, API health `/api/health/`). Not deployed.

### Stage 11 — Automated testing details

Final isolated run:

```powershell
$env:PYTHONPATH = "<temp-test-settings-dir>;<repo>\backend"
cd backend
.\venv\Scripts\python.exe -B manage.py test api --settings=jobentry_test_settings
# Ran 320 tests ... OK
```

Test counts by module: `tests.py` 163, `tests_stored_file_service.py` 42,
`tests_stored_file_worker.py` 20, `tests_file_scanner.py` 15,
`tests_demo_uploads.py` 15, `tests_legacy_media_registration.py` 12,
`tests_production_settings.py` 11, `tests_runtime_health.py` 9,
`tests_stored_file_promotion.py` 8, `tests_admin_upload_hardening.py` 7,
`tests_file_serving_gate.py` 7, `tests_quarantine_uploads.py` 5,
`tests_email_delivery.py` 3, `tests_file_cleanup.py` 3 (sum 320).

Fixes verified in this pass:

- `ForgotPasswordView` now keeps the generic 200 response when enabled email
  delivery fails (failure is logged redacted; token is not consumed as a
  delivered-success side effect); 3/3 `tests_email_delivery` pass and the
  disabled-demo behavior remains 503 (`tests_demo_uploads`).
- `static/css/style.css` navbar collapse breakpoint moved to 960 px, fixing
  tablet 768 px horizontal overflow.
- `app.py` Flask security headers added (see Stage 10).

TiDB rerun remains blocked: the isolated TiDB settings guard was tested with
synthetic env only; no real TiDB credentials exist in the current process
environment. `jobportal_local` was not used for tests.

### Stage 12 — Browser and responsive testing details

- Browser: real Chrome headless driven through Chrome DevTools Protocol by a
  temporary Node 24 harness outside the repo; no Playwright/Selenium/package
  installs. Isolated Flask + Django on SQLite file DB under temp.
- Functional flows (15/15 passed): public empty state, forgot-password generic
  200 (non-existent and existing email), recruiter registration + profile save
  with upload lock, job-seeker registration + profile/skills save with upload
  lock, recruiter login + post job pending approval, admin login + approve job
  + users view, public home approved job + search/filter + login guard, seeker
  save/apply/report, seeker applications/resume lock/notifications/dashboard,
  recruiter applicant shortlist + role guard, admin reports/users/approval +
  role guard + logout, invalid login generic 400 error.
- Responsive matrix: 18 pages × 4 viewports (1440×900, 1024×768, 768×1024,
  390×844) = 72/72 passed; mobile menu on home and sidebar on seeker dashboard
  open/close with `aria-expanded`; page `scrollWidth <= innerWidth + 1`.
- Header boundary sweep at 16 widths (1440 to 320 px): 16/16 passed, no
  overlaps, menu toggle works at ≤960 px, no horizontal overflow at any width.
- Console errors: 0; uncaught JS exceptions: 0; network loading failures: 0.
- Artifacts: `%TEMP%\opencode\e2e_browser3\artifacts\browser_e2e_report.json`,
  `header_boundary_report.json`, and 78 PNG screenshots. These are temp
  verification artifacts, not committed repository files.

### Stage 13 — Performance and security audit details

- Isolated query-count measurements on the E2E fixture: public jobs 3, seeker
  dashboard 9, seeker profile 4, resumes 3, applications 4, notifications 4,
  saved jobs 5, recruiter dashboard 8, recruiter profile 4, recruiter jobs 5,
  recruiter applicants 4, companies 2, admin dashboard 11, admin users 3,
  admin jobs 4, admin reported jobs 3. Counts remain bounded/constant per
  endpoint shape.
- API security checks: 6 cross-role requests → 403; 3 own-role requests → 200;
  unauthenticated admin dashboard → 401; invalid login → 400 generic error;
  allowed CORS origin echoed only for `http://127.0.0.1:5000`; unknown API
  path → 404; `/api/ready/` → 503 `{"status":"not_ready"}` with no internals;
  `/api/health/` → 200 connected (isolated SQLite).
- Headers: Django responses include `X-Frame-Options: DENY`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
  `Cross-Origin-Opener-Policy: same-origin`; Flask pages/static responses
  include the same headers.
- `pip check`: no broken requirements in either local venv. External
  dependency CVE scanning was not run (would require adding tools/network
  access); see audit doc residual items.
- No production database, real media, credentials, DNS, or Render account was
  accessed.

### Stage 14 — Production readiness summary

Verified locally/offline:

- Isolated SQLite suite: 320/320 pass; `manage.py check` clean; `check --deploy`
  only expected HSTS warning; `collectstatic` 599 files; Python AST parse 46
  files, 0 errors; `node --check` passes for `static/js/api.js` and
  `static/js/script.js`; Flask 18 pages + favicon route smoke pass.
- Limited-demo readiness: Flask production guards, Django production WSGI
  flags, DB TLS option presence, uploads/password-reset disabled, security
  headers, and `/api/health/` semantics verified.

Not verified / blockers (no full production readiness claim):

1. TiDB full-suite run and real migration/reverification (missing env values
   for `jobentry_stage9m_verify` / `test_jobentry_stage9m_verify`).
2. Render Free limited-demo deployment and live URL verification (approval,
   Git push, Render/TiDB access, CA path, migrations not run).
3. Full architecture on free hosting: Render Free cannot run ClamAV + worker
   + persistent private storage + SMTP within Free constraints. Uploads and
   password-reset email stay disabled in the limited demo.
4. Production backup/restore, real SMTP delivery, ClamAV host installation,
   legacy media backfill, and HSTS enablement are unverified until deployed.
5. `/api/ready/` intentionally returns 503 without worker/scanner runtime
   heartbeat; the limited demo uses `/api/health/` for the Render health check.
6. Rate limiting/WAF, dependency CVE scanning, and live load/resource testing
   remain platform/operations responsibilities.

### Stage 15–16 — Deployment and live verification status

- Prepared: `render.yaml` limited-demo Blueprint; Flask/Django start commands
  use gunicorn with `$PORT`; API build runs `collectstatic`; API health check
  `/api/health/`; demo feature flags disable uploads and password-reset email.
- Git publication completed: commit
  `d016313c7db9d41ab973f9d22510e16a07710cc5` pushed to `origin/django-backend`
  and verified on the remote.
- Required before deployment: Render account/API access to create the
  Blueprint and service env values; TiDB `jobentry_stage9m_verify` backup +
  explicit migration approval; CA file path for `DB_SSL_CA` on the Render host
  (e.g. a verified system CA bundle or Render Secret File path); live
  verification after deployment.
- Not done: no Render service, no TiDB connection, no live URLs, no live
  verification. Do not treat any hostname as live until it is created and
  verified.

### Stage 17 — Handover

Updated documents: `README.md`, `DEPLOYMENT.md`, `docs/STAGE_PROGRESS.md`,
`docs/SECURITY_PERFORMANCE_AUDIT.md`. Known limitations and approval-gated
next steps are recorded there; `docs/BACKEND_API_REFERENCE.md` remains the
authoritative implemented API route reference.

---

## Historical sections (preserved; superseded by the 2026-12-27 update above)

## Completed and verified with isolated tests

- **Stage 2H-7E-1**: Admin upload hardening
  - Direct add/change/delete of `StoredFile` rows denied in Django admin
  - Owner cascade deletion compatibility preserved
- **Stage 2H-7E-2**: Legacy media registration/backfill
  - `legacy_media_service.py`, `register_legacy_media` command, tests
- **Stage 2H-8**: End-to-end upload security pipeline
  - Real ClamAV adapter (`backend/api/clamav_scanner.py`) with shell-free
    invocation, quarantine containment checks, fail-closed engine/timeout
    handling, and validated results
  - Background worker (`backend/api/stored_file_worker.py`) with isolated
    per-file processing, retry support, promotion, and redacted events
  - Management command (`/backend/api/management/commands/process_stored_files.py`)
    with read-only preview, `--run`, `--limit`, `--file-id`, `--retry-failed`,
    `--no-promote`, and non-zero exit on failures
  - Production scanner configuration validation in `backend/config/settings.py`
  - Legacy API tests aligned to pending → scan → promote → serve flow without
    weakening serving gates
  - Cleanup logging redacted in `backend/api/file_cleanup.py`
- **Stage 2H-9**: Pending-upload UX and email reliability
  - Profile photo, company logo, and resume flows show queued-for-scanning
    messaging and pending badges instead of falsely reporting availability
  - Safe password-reset delivery helper (`backend/api/email_delivery.py`) with
    redacted failure logging and generic API response preserved
  - Production settings reject ephemeral email backends and undeliverable
    sender addresses
- **Stage 2H-10**: Production readiness, audits, docs, and E2E verification
  - Added SMTP environment support/validation in `backend/config/settings.py`
    (`DJANGO_EMAIL_HOST`, `DJANGO_EMAIL_PORT`, credentials, TLS/SSL exclusivity,
    timeout)
  - Added production settings fail-closed tests:
    `backend/api/tests_production_settings.py` (9 tests)
  - Added cleanup logging/deletion tests: `backend/api/tests_file_cleanup.py`
    (3 tests)
  - Consolidated dashboard counts into filtered aggregate queries
    (`job_seeker_dashboard`, `recruiter_dashboard`, `admin_dashboard`)
  - Ran `manage.py check --deploy` with synthetic production environment;
    only expected `security.W004` HSTS warning while HSTS is disabled until
    HTTPS verification; documented
  - Local browser E2E (isolated Flask + Django on temporary SQLite/storage):
    login for seeker/recruiter/admin; role dashboards; profile photo upload
    pending state; resume PDF upload pending state and rejected invalid content;
    company logo pending state; deterministic worker promotion; promoted photo,
    logo, and resume download; job apply; my applications; notifications
    read/unread; forgot-password generic response; no console errors on tested
    flows; no horizontal overflow on all 18 Flask routes at 912px viewport;
    viewport meta and responsive media queries present across templates/CSS
  - Added `docs/BACKEND_API_REFERENCE.md` (authoritative implemented API)
  - Added `docs/SECURITY_PERFORMANCE_AUDIT.md`
  - Updated `README.md`, `DEPLOYMENT.md`, and `docs/API_DOCUMENTATION.md`
    implementation status note

## Test and check baseline

- Full isolated backend suite:
  `manage.py test api --settings=jobentry_test_settings`
  → **290 tests passed**
- `manage.py check` → no issues
- Production `manage.py check --deploy` (synthetic env, temp roots) → only
  expected HSTS warning (`W004`) while `DJANGO_SECURE_HSTS_SECONDS=0`
- `py_compile` on changed/new Python files → passed
- `node --check` on `static/js/api.js`, `static/js/script.js`, and inline
  scripts in changed templates → passed
- Flask route smoke check → 18/18 routes HTTP 200
- Dashboard aggregate stats verified against isolated E2E fixtures
- Measured endpoint query counts are constant/bounded (see audit doc)

## Approval-gated checkpoints (not executed)

Each item below requires explicit user approval before execution. Instructions
and pre-checks are prepared in `DEPLOYMENT.md`, `README.md`, and
`docs/SECURITY_PERFORMANCE_AUDIT.md`.

1. **ClamAV host installation and engine updates**
   - Install/verify `clamscan`/ClamAV on the production host, update signatures
     with `freshclam`, and schedule regular updates.
   - Required approval: installing/upgrading system packages on production and
     scheduling host jobs.
2. **Production environment and credentials**
   - Provision real env vars for Django/MySQL/media/quarantine/scanner/SMTP;
     configure sender DNS (SPF/DKIM), TLS proxy, HSTS after HTTPS verification,
     and reverse-proxy rate limits/WAF.
   - Required approval: access/change production credentials and infrastructure.
3. **Database migrations on populated databases**
   - Back up the database, then run `python manage.py migrate` (includes
     `0004_stored_file_schema`) only after approval.
   - Required approval: applying migrations to populated DBs.
4. **Legacy media backfill on real media**
   - Back up media/quarantine, run `register_legacy_media --dry-run`, inspect,
     then `--apply` with approval.
   - Required approval: accessing real media and importing/updating metadata.
5. **Background worker scheduling**
   - Schedule `process_stored_files --run` (single worker or external locking)
     and monitor non-zero exits.
   - Required approval: configuring production scheduler/cron.
6. **Git operations**
   - Stage/commit/push branch `django-backend` and reconcile tracked/untracked
     files (`backend/` remains untracked in working tree; not modified by this
     work).
   - Required approval: Git staging/commit/push/history changes.
7. **Deployment and live verification**
   - Deploy backend/frontend on the approved host (Render proposed), configure DNS/domain, verify live
     HTTPS, SMTP delivery, ClamAV scanning, legacy media, browser E2E, and
     performance.
   - Required approval: production deployment, DNS changes, accessing live
     production system.
8. **Package/Python environment changes**
   - No packages were installed or upgraded during this work. Any future
     dependency install/upgrade or Python/venv change requires approval.

## Production deployment audit snapshot (2026-12-26)

- This section records the production audit snapshot from that date. It is not a claim that production infrastructure exists or has been verified.
- Phase A was in progress: host, production credentials, private persistent media/quarantine, ClamAV, worker operation, SMTP, and production database state remained unconfigured or unverified.
- Phase B was pending: Render configuration was proposed but not applied. The branch and HEAD recorded at that snapshot were `django-backend` and `8a21da6428bec5db0012356b2518450ab11a09ef`; this is historical and is not the current checkout.
- Phase C was blocked until deployment URLs existed. No live verification was claimed.
- The historical recheck recorded an isolated SQLite suite of 290/290, Django checks, Flask route smoke checks, Python syntax checks, and Node syntax checks. Those checks do not verify MySQL migrations/views or Docker runtime behavior.
- The deployment documentation was updated at that point. Production database migration, real-media backfill, provider setup, and deployment remained approval-gated.
- The production `check --deploy` run used synthetic settings and temporary storage; no production database was contacted. It reported the expected HSTS warning while HSTS remained disabled pending HTTPS verification.

## Render hosting preparation (2026-12-26)

- Inspected Render files: no prior Blueprint, Dockerfile, or Procfile existed. Added `render.yaml`, `backend/Dockerfile`, `backend/render-entrypoint.sh`, `backend/render-clamscan`, `backend/freshclam.conf`, and `backend/render_start.py` as proposed configuration only.
- Proposed topology: Render Flask web + Render Django Docker web; external managed MySQL; one 10 GB Render disk attached to Django with separate private media/quarantine/ClamAV paths; one supervised StoredFile loop colocated with Django. No separate Render Worker or Cron is used because Render disks are single-service and Cron Jobs cannot access persistent disks.
- Planned Render region: Singapore for both web services. API health check: `/api/health/`; frontend: `/`.
- MySQL plan: external DigitalOcean Managed MySQL was an option; current Django DB settings have no explicit TLS CA configuration, so verify provider/driver TLS or review that code/config change before deployment. WhiteNoise and startup `collectstatic` are now configured for Django admin static assets; runtime serving remains unverified.
- The earlier $49.65/month Render estimate used an undersized Django plan and is superseded by the current cost assessment in `DEPLOYMENT.md`.
- No Render account/service was accessed or changed; no database, migration, legacy media, package install, environment secret, DNS, or Git operation was performed. Python supervisor syntax passed; shell/Docker execution and Render CLI/schema validation were not run because those tools are unavailable.

## Stage 9 — Local Docker staging status (2026-12-26)

- Stage 9E correction Batches 1–4 are implemented in the local working tree: SMTP forwarding and schema-aware readiness; WhiteNoise and `collectstatic`; StoredFile worker/ClamAV health monitoring; and bounded Compose restart policies with port metadata.
- Stage 9G removed Flask's Compose dependency on Django readiness. Flask serves Jinja pages and injects a browser-facing API base URL; the browser uses the host-published Django port. Django still depends on MySQL health, and its readiness check remains unchanged.
- Static verification recorded: the combined mocked readiness/runtime-health test run passed 13 tests; Compose configuration parsing passed; `git diff --check` passed. These checks do not establish Docker runtime behavior.
- Implemented but runtime-unverified: image builds, container startup, initial FreshClam download duration, scanner signature readability, worker/supervisor behavior, static admin delivery after an image update, database-view readiness against MySQL, browser CORS/CSRF flows, and persistent-volume permissions/recovery.
- Stage 9F warning disposition: the unnecessary Flask readiness dependency is resolved. The Django 15-minute health-check grace period remains unmeasured and must be checked during staging. The current local Render Blueprint still uses `/api/health/`; it was not changed in Stage 9G. Decide its readiness behavior before any Render deployment.
- Docker builds and local staging have not started. The earlier resource assessment reported critically low available Windows RAM; repeat that assessment before any build. No production database, migration, host service, or deployment was accessed or changed for Stage 9.
- Current checkout at this update: branch `django-backend`, HEAD `1e3a6b1e86f0b064aca941adbadd66b29f865939`. The working tree contains pre-existing modified tracked files and untracked project work; nothing was staged, committed, or pushed during Stage 9G.
