# JobEntry deployment guide

Last updated: 2026-12-27. Status: **no live deployment exists**. Git publication
is complete on `django-backend` (commit
`d016313c7db9d41ab973f9d22510e16a07710cc5`). Render deployment, production
database migrations, and live verification remain blocked/approval-gated and
were not executed.

## 1. Current application architecture

JobEntry is a server-rendered Flask frontend with a separate Django REST
Framework API. Django uses a MySQL-compatible database.

| Component | Responsibility |
| --- | --- |
| Flask/Jinja | Public pages, login and registration screens, seeker/recruiter/admin dashboards, browser assets, and API-base configuration |
| Django REST Framework | Authentication, authorization, dashboards, jobs, applications, profile APIs, notifications, uploads, and authorized file serving |
| Database | MySQL 8 local development; TiDB Cloud Starter (MySQL-compatible) planned for the free limited demo; TLS CA and hostname verification required in production |
| Private media storage | Clean, promoted profile images, company logos, and resumes (full-architecture mode only) |
| Private quarantine storage | Newly uploaded files held until validation and malware scanning complete (full-architecture mode only) |
| ClamAV | Scans validated uploads. Production configuration requires the ClamAV scanner and fails closed when scanning cannot run |
| StoredFile worker | Serialized worker loop that processes queued file states and promotes only clean files |
| Email | Django email backend supports SMTP configuration; a provider REST API needs a compatible backend or integration. Password-reset email is disabled in the free limited demo |

Files must never be served directly from media or quarantine directories.
Django checks the current clean StoredFile record and authorization before
returning an upload. In the free limited demo, uploads are disabled and no
uploaded files are accepted.

The Flask frontend calls the API through `JOBENTRY_API_BASE`. When frontend and
API use different hosts, set the API base to the API's HTTPS origin, add `/api`,
and configure CORS, CSRF trusted origins, allowed hosts, and `FRONTEND_URL`
consistently.

## 2. Current status and approved scope (2026-12-27)

- Branch `django-backend`; code/config/docs published to GitHub in commit
  `d016313c7db9d41ab973f9d22510e16a07710cc5` and verified against `origin`.
  This documentation-closeout update is a follow-up commit on the same branch.
- Intentionally left untracked/uncommitted (no effect on native Render demo):
  Docker/Compose files (`.dockerignore`, `Dockerfile`, `backend/.dockerignore`,
  `backend/Dockerfile`, `compose.yaml`), `.vscode/settings.json`, and
  `isrgrootx1.pem.txt` (public ISRG root CA copy). No secrets are committed.
- No Render service, production database, domain, SMTP provider, or live URL
  has been created or verified. No migration has been applied to TiDB or the
  local primary database in this pass.
- The earlier published commit `9ea0997a256b3be7b838d30611f76264354d2c21`
  contains outdated deployment instructions; this guide describes the current
  published code and supersedes those instructions.

Two deployment scopes are distinguished:

1. **Free limited demo (approved scope, prepared, zero cost):** Render Free
   native Python hosting for Flask + Django and external TiDB Cloud Starter.
   Uploads and password-reset email are disabled. No ClamAV, worker, persistent
   private storage, or email delivery runs in this scope.
2. **Full architecture (uploads, ClamAV/FreshClam, worker, persistent private
   storage, real transactional email):** not supported by Render Free without
   removing required security controls or using paid resources. Deploying the
   full architecture requires a paid or self-hosted target and separate
   approval.

Do not disable scanning, expose quarantine/media, store permanent user files on
temporary storage, or serve unscanned files to fit a free plan.

## 3. Approved free limited demo on Render + TiDB Cloud (prepared, not deployed)

### 3.1 Topology (`render.yaml`)

| Service | Runtime / plan | Build / start | Health check |
| --- | --- | --- | --- |
| `jobentry-frontend-demo` (repo root) | Python, Free, Singapore, `autoDeployTrigger: off` | `pip install -r requirements.txt`; `python -m gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 60` | `/` |
| `jobentry-api-demo` (`rootDir: backend`) | Python, Free, Singapore, `autoDeployTrigger: off` | `pip install -r requirements.txt && mkdir -p /tmp/jobentry-media && python manage.py collectstatic --noinput`; `mkdir -p /tmp/jobentry-media && exec python -m gunicorn config.wsgi:application --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 60` | `/api/health/` |
| Database (external) | TiDB Cloud Starter (MySQL-compatible) | TLS verified with `DB_SSL_CA`; primary `jobentry_stage9m_verify`; disposable tests `test_jobentry_stage9m_verify` | — |

### 3.2 What is enabled and what is intentionally unavailable

- Enabled: public pages, registration/login/logout, job seeker/recruiter/admin
  dashboards, profiles without file changes, job posting/moderation, search,
  saved jobs, applications without resumes, reports, notifications, and
  database-backed APIs.
- Disabled by policy in the demo:
  - Uploads (`JOBENTRY_UPLOADS_ENABLED=false`): profile images, company logos,
    resume upload/replace/delete/default/download, and stored-file access.
  - Password-reset email (`JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED=false`):
    forgot-password returns `503` temporarily unavailable.
- No ClamAV/FreshClam, StoredFile worker, or persistent private storage exists
  in this scope. `/tmp/jobentry-media` and `/tmp/jobentry-quarantine` are on
  Render's ephemeral filesystem and hold no user files because uploads are off.
- Never switch these demo flags on while using Render Free.

### 3.3 Environment values to provide in the Render dashboard

Secret and host-specific values are marked `sync: false` in `render.yaml` and
must be entered in Render, never committed. Names and required values:

| Variable | Where | Value / note |
| --- | --- | --- |
| `PYTHON_VERSION` | Both | `3.13.17` (set in Blueprint) |
| `JOBENTRY_ENV` | Frontend | `production` |
| `JOBENTRY_UPLOADS_ENABLED` | Frontend | `false` |
| `JOBENTRY_API_BASE` | Frontend | `https://<api-host>/api` (the actual Render API origin plus `/api`) |
| `DJANGO_ENV` | API | `production` |
| `DJANGO_DEBUG` | API | `False` |
| `DJANGO_SECRET_KEY` | API | Strong random secret unique to this deployment |
| `DJANGO_ALLOWED_HOSTS` | API | `<api-host>` (comma-separated if more than one) |
| `CORS_ALLOWED_ORIGINS` | API | `https://<frontend-host>` |
| `CSRF_TRUSTED_ORIGINS` | API | `https://<api-host>` |
| `FRONTEND_URL` | API | `https://<frontend-host>` |
| `JOBENTRY_UPLOADS_ENABLED` | API | `false` |
| `JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED` | API | `false` |
| `JOBENTRY_FILE_SCANNER_BACKEND` | API | `clamav` (required production value; never invoked while uploads are off) |
| `DJANGO_MEDIA_ROOT` | API | `/tmp/jobentry-media` (directory created by build/start; ephemeral) |
| `DJANGO_QUARANTINE_ROOT` | API | `/tmp/jobentry-quarantine` (ephemeral; unused while uploads are off) |
| `DJANGO_TRUST_PROXY_SSL` | API | `True` (trust Render's `X-Forwarded-Proto: https`) |
| `DB_NAME` | API | TiDB database name (`jobentry_stage9m_verify` for the approved verification target) |
| `DB_USER` | API | TiDB application user (least privilege) |
| `DB_PASSWORD` | API | TiDB application password |
| `DB_HOST` | API | TiDB Cloud host |
| `DB_PORT` | API | TiDB Cloud MySQL port (normally `4000`) |
| `DB_SSL_CA` | API | Absolute path to a readable TiDB CA certificate file on the Render service. Use a verified system CA bundle already present on the image or upload the CA as a Render Secret File and reference `/etc/secrets/<filename>`. Production settings fail closed if missing. |

Do not set `JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED=true` or uploads flags to
`true` in this free deployment. If real email or uploads are needed, use the
full-architecture plan in sections 4–8.

### 3.4 Deployment steps (all approval-gated)

1. **Git publication — completed 2026-12-27:** legitimate files were committed
   as `d016313c7db9d41ab973f9d22510e16a07710cc5` and pushed to
   `origin/django-backend`; remote ref verified. Docker/Compose files,
   `.vscode/settings.json`, and the public CA copy remain untracked and are not
   used by the native Render demo.
2. **TiDB readiness (blocked):** Confirm the TiDB CA certificate path/content,
   set `DB_*` values in Render (not in Git), and verify the database target is
   `jobentry_stage9m_verify` — never `jobportal_local` or an unrelated database.
   In this environment none of `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`,
   `DB_NAME` (primary value), or `DB_SSL_CA` exist in the process environment
   or recoverable account session, so this step is currently blocked.
   For the full automated suite, use the disposable
   `test_jobentry_stage9m_verify` database through the fail-closed test
   settings.
3. **Backup and migration approval:** Take a verified TiDB backup/snapshot
   before any schema change. Only after explicit approval, run migrations
   against `jobentry_stage9m_verify` (for example, a one-off shell command with
   the approved environment): `python manage.py migrate --noinput`. Do not add
   migrations to build/start commands, and never test migrations on the primary
   as a diagnostic step.
4. **Render Blueprint:** Create the Blueprint from the pushed repo using
   `render.yaml`. Confirm both services are `Free`, no paid disk/worker/service
   is added, no `preDeployCommand` is used, and auto-deploy remains off until
   verification is complete. Enter all `sync: false` env vars. If service names
   are already taken, update hostnames in `JOBENTRY_API_BASE`,
   `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and
   `FRONTEND_URL` consistently and redeploy.
5. **Pre-live checks:** Confirm `https://<api-host>/api/health/` returns 200
   with `database: connected`, frontend pages load over HTTPS, API base is
   correct, CORS allows only the frontend origin, and `/api/ready/` returns 503
   `{"status":"not_ready"}` without leaking internals (expected in the
   upload-disabled demo). Do not change the health check to `/api/ready/`.
6. **Post-HTTPS hardening and live verification:** After HTTPS is confirmed on
   both hosts, set `DJANGO_SECURE_HSTS_SECONDS` (for example `31536000`), re-run
   `check --deploy`, and perform the Stage 16 live checks only after explicit
   deployment approval. HSTS remains `0` until then (`security.W004` warning is
   expected offline).

### 3.5 Cost and platform limits

- Hosting cost for the limited demo: **₹0/month**, no paid add-ons, no credit
  card requirement for Render Free or TiDB Cloud Starter subject to provider
  eligibility and current terms.
- Render Free: 0.1 CPU / 512 MB per service, spin-down after inactivity with
  cold starts, ephemeral filesystem, 750 Free instance hours per workspace per
  month. Do not expect persistent local files or background workers.
- TiDB Cloud Starter: free quota (5 GiB row storage and 50 million request
  units per month per eligible instance at the time of research). Quota
  exhaustion restricts operations. Recheck current TiDB and Render terms before
  creating services; these limits are not a provider quote.

## 4. Full-architecture deployment (uploads, ClamAV, worker, SMTP enabled)

### 4.1 Staging and production

| Staging | Production |
| --- | --- |
| Separate non-production hostnames and database | Production hostnames and production database |
| Synthetic accounts and files only | Real user and application data |
| Isolated media and quarantine roots | Persistent private media and quarantine roots with access restricted to the API/worker |
| Test email sink or approved test sender | Verified transactional sender and domain authentication |
| Migration and recovery rehearsals are allowed on staging | Migrations and legacy-media registration require a verified backup and separate approval |
| Used to validate routing, security, scanning, and resource use | Used only after staging checks and production approval |

Do not copy production uploads or credentials into staging. Staging and
production need separate secrets, storage paths, database credentials, and
allowed origins.

### 4.2 Render Free assessment for the full architecture

Render Free is not suitable for the complete application:

- A Free web service has 512 MB RAM. ClamAV recommends at least 3 GiB, with
  3–4 GiB recommended for constrained containers, before accounting for Django,
  Gunicorn, and the worker. [Render Free limitations](https://render.com/docs/free), [ClamAV requirements](https://docs.clamav.net/)
- Free web services use ephemeral filesystems, cannot attach persistent disks,
  and can restart or spin down. They cannot safely retain filesystem-based
  media and quarantine. [Render Free limitations](https://render.com/docs/free), [Render persistent disks](https://render.com/docs/disks)
- Render's free offerings do not include a persistent background-worker
  service. Running the worker inside a Free web service inherits its resource
  and lifecycle limits.
- Render blocks outbound SMTP ports 465 and 587 on Free web services; a Free
  service must use a provider REST API, while the current Django configuration
  is SMTP-based. [Render outbound connection limits](https://render.com/docs/outbound-connections)
- Render's managed relational database offering is PostgreSQL, not MySQL.
  Self-hosting MySQL on Render requires a paid private service and persistent
  disk. [Render MySQL deployment guide](https://render.com/docs/deploy-mysql)
- TiDB Cloud Starter is MySQL-compatible and used by the approved limited demo,
  but MySQL views, `select_for_update()`, and StoredFile promotion behavior must
  be verified against a disposable TiDB instance before relying on it for the
  full upload architecture.

### 4.3 Recommended full-architecture shape

For a deployment that preserves the filesystem and security model:

1. **Flask web service:** frontend only; health check `/`.
2. **Django API service:** API, ClamAV, signature updater, and one serialized
   StoredFile worker loop. Attach one paid persistent disk to this service. Keep
   media, quarantine, and ClamAV definitions in separate private directories on
   that disk. Health check `/api/health/` (DB check); `/api/ready/` additionally
   requires schema, views, scanner, worker, and supervisor heartbeat.
3. **MySQL:** use a managed external MySQL provider with TLS and restricted
   network access, or deliberately operate a separate paid private MySQL
   service with its own persistent disk, backups, monitoring, and maintenance.
4. **Email:** use a production transactional provider. On paid Render, SMTP
   ports 465/587 are available; port 25 is blocked. A REST provider requires an
   application-compatible integration.
5. **TLS, domains, and operations:** configure HTTPS, exact allowed
   origins/hosts, monitoring, database and media backups, restore checks, alerts
   for stale/failed StoredFile work, and edge rate limiting/WAF.

The API and filesystem worker must remain colocated with the attached disk
unless storage is redesigned to shared object storage. A separate worker cannot
read a disk attached to the web service, and a disk-backed API must not scale
horizontally without redesigning storage and worker coordination.

The local uncommitted files `render.yaml` (now limited-demo only),
`backend/render_start.py`, `backend/render-entrypoint.sh`,
`backend/render-clamscan`, `backend/freshclam.conf`, Dockerfiles, and
`compose.yaml` were statically prepared in earlier stages; Docker/runtime
execution and Render deployment were not run. Do not use `render_start.py` as
the native limited-demo start command because it starts the unavailable
scanner/worker. A full-architecture Render service plan of 2 CPU / 8 GB was
used only as a planning starting point, not a benchmarked minimum.

## 5. Environment variables (full-architecture reference)

Set values only in the host's private environment/secret manager. This table
lists names and purpose; it contains no secret values.

| Variable names | Purpose |
| --- | --- |
| `JOBENTRY_ENV`, `JOBENTRY_API_BASE`, `JOBENTRY_UPLOADS_ENABLED` | Flask production mode, Django API base URL, upload gate |
| `DJANGO_ENV`, `DJANGO_DEBUG`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` | Django environment, debug guard, signing secret, host allowlist |
| `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, `FRONTEND_URL` | Browser origins and reset-link/base URL behavior |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_SSL_CA` | MySQL/TiDB connection and mandatory TLS CA verification |
| `DJANGO_MEDIA_ROOT`, `DJANGO_QUARANTINE_ROOT` | Separate absolute, writable, persistent private directories (production) |
| `JOBENTRY_FILE_SCANNER_BACKEND`, `JOBENTRY_CLAMAV_COMMAND`, `JOBENTRY_CLAMAV_TIMEOUT_SECONDS` | Required scanner backend (`clamav`) and scanner execution settings |
| `DJANGO_TRUST_PROXY_SSL`, `DJANGO_SECURE_HSTS_SECONDS` | Proxy HTTPS handling and HSTS duration; enable HSTS only after HTTPS is verified |
| `JOBENTRY_PASSWORD_RESET_EMAIL_ENABLED`, `DJANGO_EMAIL_BACKEND`, `DJANGO_DEFAULT_FROM_EMAIL`, `DJANGO_EMAIL_HOST`, `DJANGO_EMAIL_PORT`, `DJANGO_EMAIL_HOST_USER`, `DJANGO_EMAIL_HOST_PASSWORD`, `DJANGO_EMAIL_USE_TLS`, `DJANGO_EMAIL_USE_SSL`, `DJANGO_EMAIL_TIMEOUT_SECONDS` | Reset-email gate, transactional email backend, SMTP settings |

Production requires `DJANGO_DEBUG=False`, a strong non-placeholder Django
secret, valid HTTPS origins/hosts, the ClamAV scanner backend, explicit private
storage roots, and (when reset email is enabled) a real email delivery backend.
Never place actual values in Git, logs, or this document.

## 6. Capacity and cost snapshot (full architecture, 2026-12-26 list prices)

Recheck live price pages before purchasing; values can change.

- Render frontend 0.5 CPU / 512 MB: **$7/month**.
- Render Django 2 CPU / 8 GB: **$135/month**.
- Render persistent disk: **$0.25 per GB-month**.
- DigitalOcean Managed MySQL Standard, 1 GiB single node: **$15.15/month**.
  [Render pricing](https://render.com/pricing), [DigitalOcean Managed Databases pricing](https://www.digitalocean.com/pricing/managed-databases)

Using the 8 GB Django service, 0.5 CPU Flask service, 10 GB disk, and smallest
listed single-node MySQL plan gives approximately **$159.65/month** before
email, domain, taxes, overages, backups, or high availability. The earlier
$49.65/month draft used a 1 CPU / 2 GB Django service, which does not meet the
ClamAV memory guidance. Free alternatives researched earlier:

- **OCI Always Free:** Oracle lists up to 2 OCPUs, 12 GB RAM, and 200 GB block
  storage for eligible A1 resources in the home region; may reclaim idle
  instances, single-node only, ARM64/operations must be validated. Not a
  production recommendation without testing. [OCI Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- **Object storage (e.g. Cloudflare R2):** requires storage redesign, separate
  private quarantine/clean buckets, upload/scan/promote/reconciliation changes,
  and is not implemented in this repository.
- **TiDB Cloud Starter:** free quota as described in section 3.5; verify
  compatibility for the full architecture on a disposable instance.

The approved Render Free + TiDB limited demo in section 3 remains ₹0/month and
keeps uploads and reset email disabled.

## 7. Database and file backup, migration, and recovery

Database rows and private files must be backed up as a coordinated set. Before
taking a backup, pause uploads and the StoredFile worker (in the limited demo
uploads are already disabled), and confirm writes and file promotion are
quiescent so the database and file snapshots describe the same point in time.

Before any migration against a populated database:

1. Confirm the exact database target, schema state, maintenance window, and
   deployed code version. `jobportal_local` is never a test or migration target
   for deployment verification.
2. Make a provider-supported consistent snapshot or database dump. Keep backups
   outside the application repository.
3. Back up media and quarantine at a corresponding point in time. Restrict
   access and encrypt backups.
4. Verify that the database backup can be restored to an isolated database and
   that file backups can be read.
5. Review Django migration status and the migration plan against the actual
   database. This repository includes migrations for views, StoredFile schema,
   and a local SimpleJWT token-blacklist migration override for TiDB
   compatibility; do not assume the target schema matches them.
6. Obtain explicit production approval, then apply the approved migration once.
   Do not use production migrations as a diagnostic step. For TiDB, use
   `test_jobentry_stage9m_verify` for the automated suite and apply production
   migrations only to the approved target (`jobentry_stage9m_verify` for the
   demo verification database) after a verified backup.

For recovery, keep uploads and the StoredFile worker paused, restore the
database and matching media/quarantine snapshot, and verify file references,
StoredFile states, authorization, and scanner health before reopening traffic.
Restore quarantined files only to quarantine: never put them directly in clean
media. Rescan restored quarantined files with current ClamAV definitions before
any retry or promotion. A database-only restore can leave file references
inconsistent; a files-only restore can leave unreferenced or missing objects.

For legacy media, first back up the database and files, run
`register_legacy_media --dry-run`, and review the report. Never run an apply
mode against real media without separate approval. No production backup,
restore, or legacy-media backfill has been verified in this pass.

## 8. Staged deployment plan (full architecture)

### Staging

1. Select staging hostnames, a disposable MySQL/TiDB instance, private storage,
   ClamAV capacity, worker process, and email test delivery.
2. Set staging-only environment values and verify Flask-to-Django routing, CORS,
   CSRF, cookies, HTTPS, and health checks.
3. Run Django checks and automated tests with synthetic accounts and staging
   storage. Run the migration plan and apply migrations against the disposable
   MySQL/TiDB instance, then validate the view-creation migration and query
   results. The SQLite test suite does not validate MySQL/TiDB view SQL or
   transaction behavior.
4. Exercise upload validation, quarantine, clean/malicious test outcomes,
   worker retries, promotion, and authorized downloads. Confirm a scanner
   failure leaves the file unavailable.
5. Images are limited to 2 MiB and resumes to 5 MiB. Set the reverse-proxy
   request-body limit to allow a 5 MiB file plus multipart framing while leaving
   application file-size validation authoritative. Test both limits through
   ingress.
6. Review worker backlog, signature updates, memory/CPU, service restarts,
   logs, and backup/restore behavior.

### Production

1. Resolve every blocker below and approve provider plan, capacity, database,
   backup, sender, and domains.
2. Verify a recoverable database and matching file backup before migration or
   data changes.
3. Provision/configure production services and secrets only after approval.
4. Apply only the approved migration plan. Do not register or alter legacy
   media without separate approval.
5. Verify health, authentication, role authorization, uploads, malware
   scanning, worker processing, authorized download, email delivery, backups,
   monitoring, and alerts.
6. Keep rollback steps ready. Restore a matched database/fileset only after
   assessing writes made since the backup.

## 9. Current blockers and approval gates (2026-12-27)

- **TiDB full-suite verification is blocked:** no TiDB `DB_HOST`, `DB_PORT`,
  `DB_USER`, `DB_PASSWORD`, process-env `DB_NAME=jobentry_stage9m_verify`, or
  `DB_SSL_CA` in the current process environment, and prior credentials were not
  recoverable. A temp fail-closed guard exists;
  run `manage.py test api --settings=jobentry_tidb_test_settings` only after
  setting those values in process env so the disposable test database is
  `test_jobentry_stage9m_verify`. Never test against `jobportal_local` or the
  primary.
- **Git publication complete; deployment still blocked:** commits were pushed
  to `origin/django-backend` as authorized. Render Blueprint creation is
  blocked because no Render account/API token/session exists in this
  environment; TiDB migrations require explicit approval and a verified backup.
  No Render service was created or deployed.
- **No live URL exists:** Stage 16 live verification cannot start until the
  limited-demo or full-architecture deployment is approved and created.
- **Render Free limited-demo caveats:** CA file path must exist on the Render
  host; uploads and reset email stay disabled; `/api/ready/` returns 503 without
  worker/scanner heartbeat (use `/api/health/`); free services spin down and use
  ephemeral filesystems; `JOBENTRY_FILE_SCANNER_BACKEND=clamav` is required by
  settings validation even though the scanner is never invoked while uploads
  are off.
- **Full-architecture blockers:** no persistent private storage, ClamAV
  installation/signatures, supervisor/worker, SMTP provider/deliverability, real
  backup/restore rehearsal, rate limiting/WAF, HSTS enablement, or live
  performance testing has been provisioned or verified. Render Free cannot
  support this scope without paid/self-hosted resources.
- **Dependency vulnerability scanning:** `pip check` is clean in both local
  venvs; no external CVE scan tool was installed or run.
- **Known application gap:** the Assessments API remains an unimplemented
  proposal in `docs/API_DOCUMENTATION.md`; all currently implemented routes are
  covered by the test suite and documented in `docs/BACKEND_API_REFERENCE.md`.

Do not deploy, connect to a production database, apply a migration, enable
uploads/reset email on the free demo, or run real-media registration until
these items are resolved and the required operations are separately approved.
