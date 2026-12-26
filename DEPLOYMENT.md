# JobEntry deployment guide

## 1. Current application architecture

JobEntry is a server-rendered Flask frontend with a separate Django REST Framework API. Django uses MySQL in production.

| Component | Responsibility |
| --- | --- |
| Flask/Jinja | Public pages, login and registration screens, seeker/recruiter/admin dashboards, browser assets, and API-base configuration |
| Django REST Framework | Authentication, authorization, dashboards, jobs, applications, profile APIs, notifications, uploads, and authorized file serving |
| MySQL | Persistent application records, relationships, and migration-managed views |
| Private media storage | Clean, promoted profile images, company logos, and resumes |
| Private quarantine storage | Newly uploaded files held until validation and malware scanning complete |
| ClamAV | Scans validated uploads. Production configuration requires the ClamAV scanner and fails closed when scanning cannot run |
| StoredFile worker | Processes queued file states and promotes only clean files. The current implementation is a serialized worker loop |
| Email | Django email backend supports SMTP configuration. An email provider REST API needs a compatible backend or integration; it is not enabled by merely changing the SMTP port |

Files must never be served directly from media or quarantine directories. Django checks the current clean StoredFile record and authorization before returning an upload.

The Flask frontend can call a separate API host through `JOBENTRY_API_BASE`. A root-relative base such as `/api` requires a reverse proxy that actually routes `/api/` to Django. When the two services use different hosts, set the API base to the API's HTTPS origin and configure CORS, CSRF trusted origins, and frontend URL consistently.

## 2. Deployment status and scope

At the time of this review, the published application commit was `9ea0997a256b3be7b838d30611f76264354d2c21`. No hosting resources or production database had been created or verified, and no production migration or real-media registration had been run.

The `DEPLOYMENT.md` in that commit described a Vercel frontend and a future Django/MySQL integration. This guide replaces those instructions with the current architecture. That statement is scoped to the named commit; before provisioning, inspect the exact commit selected for deployment and confirm which deployment configuration files it contains.

## 3. Staging and production

| Staging | Production |
| --- | --- |
| Separate non-production hostnames and database | Production hostnames and production database |
| Synthetic accounts and files only | Real user and application data |
| Isolated media and quarantine roots | Persistent private media and quarantine roots with access restricted to the API/worker |
| Test email sink or approved test sender | Verified transactional sender and domain authentication |
| Migration and recovery rehearsals are allowed on staging | Migrations and legacy-media registration require a verified backup and separate approval |
| Used to validate routing, security, scanning, and resource use | Used only after staging checks and production approval |

Do not copy production uploads or credentials into staging. Staging and production need separate secrets, storage paths, database credentials, and allowed origins.

## 4. Render Free assessment

Render Free is not suitable for the complete current application:

- A Free web service has 512 MB RAM. ClamAV recommends at least 3 GiB, with 3–4 GiB recommended for constrained containers, before accounting for Django, Gunicorn, and the worker. [Render Free limitations](https://render.com/docs/free), [ClamAV requirements](https://docs.clamav.net/)
- Free web services use ephemeral filesystems, cannot attach persistent disks, can restart or spin down, and are intended for testing or hobby use. They cannot safely retain the existing filesystem-based media and quarantine. Render documents 750 Free instance hours per workspace per month; free Render Postgres expires after 30 days. [Render Free limitations](https://render.com/docs/free), [Render persistent disks](https://render.com/docs/disks)
- Render's free offerings do not include a persistent background-worker service. Running the worker inside a Free web service would inherit its resource and lifecycle limits.
- Render blocks outbound SMTP ports 465 and 587 on Free web services; a Free service must use a provider REST API. The current Django configuration is SMTP-based, so REST delivery needs an integration or compatible email backend. [Render outbound connection limits](https://render.com/docs/outbound-connections)
- Render's managed relational database offering is Postgres, not MySQL. Render documents self-hosting MySQL as a private Docker service with a paid service plan and persistent disk. [Render MySQL deployment guide](https://render.com/docs/deploy-mysql)

A Free Render frontend/API prototype would not preserve the full application's persistent uploads, dependable malware scanning, background processing, and email behavior. Do not disable scanning, expose quarantine, or serve unscanned files to fit a free plan.

## 5. Recommended Render production shape

For a Render deployment that preserves the current filesystem and security model:

1. **Flask web service:** frontend only; health check `/`.
2. **Django API service:** API, ClamAV, signature updater, and one serialized StoredFile worker loop. Attach one paid persistent disk to this service. Keep media, quarantine, and ClamAV definitions in separate private directories on that disk. Health check: `/api/health/`, which checks database connectivity.
3. **MySQL:** use a managed external MySQL provider with TLS and restricted network access, or deliberately operate a separate paid private MySQL service. A self-hosted MySQL service needs its own persistent disk, backups, monitoring, and maintenance.
4. **Email:** use a production transactional provider. On paid Render, SMTP ports 465/587 are available; port 25 is blocked. A REST provider requires application-compatible integration.
5. **TLS, domains, and operations:** configure HTTPS, exact allowed origins/hosts, monitoring, database and media backups, restore checks, and alerts for stale or failed StoredFile work.

The API and its filesystem worker must remain colocated with the attached disk unless the application is changed to use shared object storage. A separate worker cannot read a disk attached to the web service. Do not scale the disk-backed API horizontally without redesigning storage and worker coordination. Render's disk limitations are documented at [Render persistent disks](https://render.com/docs/disks).

### Candidate commands and health checks

These are candidates reflected by the local, uncommitted Render preparation files, not deployment instructions that are present in the published commit:

| Service | Candidate build/start | Health check |
| --- | --- | --- |
| Flask | `pip install -r requirements.txt`; `python -m gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4` | `/` |
| Django | Docker build from `backend/Dockerfile`; `./render-entrypoint.sh` starts the updater, Gunicorn, and worker supervisor | `/api/health/` |

The current local Render Blueprint assigns the Django service 1 CPU / 2 GB, which is below ClamAV's documented RAM recommendation. Do not deploy it at that size. A safer planning starting point is 2 CPU / 8 GB for the combined Django, ClamAV, updater, and worker service, subject to staging load and memory tests. This is a planning assumption, not a benchmarked minimum.

## 6. Capacity and cost estimate

### Verified published prices

The prior deployment cost table recorded these provider list prices as verified on **2026-12-26**. Recheck the live price pages before purchasing; these values can change:

- Render frontend plan at 0.5 CPU / 512 MB: **$7/month**.
- Render plan at 2 CPU / 8 GB: **$135/month**.
- Render persistent disk: **$0.25 per GB-month**.
- DigitalOcean Managed MySQL Standard, 1 GiB single node: **$15.15/month**. [Render pricing](https://render.com/pricing), [DigitalOcean Managed Databases pricing](https://www.digitalocean.com/pricing/managed-databases)

### Planning estimate

Using the 8 GB Django service, 0.5 CPU Flask service, a 10 GB disk, and the smallest listed single-node MySQL plan gives:

| Item | Estimate |
| --- | ---: |
| Flask service | $7.00/month |
| Django + ClamAV + worker service | $135.00/month |
| 10 GB Render disk | $2.50/month |
| MySQL, 1 GiB single node | $15.15/month |
| **Estimated baseline subtotal** | **$159.65/month** |

This is arithmetic from listed prices, not a provider quote or tested sizing. It excludes email delivery, domain, taxes, traffic/build overages, larger database sizing, high availability, and additional backup requirements. The $15.15 MySQL choice is a low-end single node, not an HA recommendation.

The local, uncommitted Render draft's **$49.65/month** estimate used a 1 CPU / 2 GB Django service. That capacity does not meet the ClamAV memory guidance and should not be treated as a secure production estimate.

### Lower-cost and free options

- **OCI Always Free:** Oracle lists up to 2 OCPUs, 12 GB RAM, and 200 GB block storage for eligible A1 resources in the tenancy home region. One VM could technically host Flask, Django, MySQL, ClamAV, worker, and private files for $0 within the allowance. Oracle may reclaim instances meeting its seven-day idle thresholds; there is no multi-node availability from this design, and ARM64 compatibility and operations must be validated. It is a best-effort option, not a dependable production recommendation. [OCI Always Free resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)
- **Cloudflare R2:** Standard storage includes 10 GB-month, 1 million Class A operations, 10 million Class B operations, and free egress. Overages are billable. R2 requires code changes because current upload, quarantine, scanning, promotion, and legacy-media flows use filesystem paths. Use separate private quarantine and clean-media buckets. Upload only to quarantine, download to a restricted local temporary file for validation and ClamAV scanning, and never expose bucket URLs directly. For a clean file, copy it to the clean-media bucket, verify the destination object size and content hash, then use a database transaction and row lock to update the StoredFile record to its promoted clean state. Keep the quarantine object until that database transition commits; retry deletion if cleanup fails. If the copy or database transition fails, leave the file unavailable and retry idempotently or clean up the unreferenced destination object. Object-store operations and MySQL transactions are not atomic together, so add reconciliation for orphaned objects and database references to missing objects. [R2 pricing](https://developers.cloudflare.com/r2/pricing/)
- **TiDB Cloud Starter:** the MySQL-compatible plan lists 5 GiB row storage and 50 million request units/month per eligible instance. Quota exhaustion restricts connections/operations. TiDB documents unsupported MySQL features including triggers, stored procedures/functions, events, and full-text features. This repository uses MySQL view-creation migrations and transaction locks; no trigger/procedure definitions were found in the repository. Test migration, `select_for_update()`, and StoredFile concurrency behavior against an isolated TiDB instance before considering a database change. Do not treat it as a verified production drop-in. [TiDB Starter limits](https://docs.pingcap.com/tidbcloud/serverless-limitations/), [TiDB MySQL compatibility](https://docs.pingcap.com/tidbcloud/mysql-compatibility/), [TiDB pessimistic transactions](https://docs.pingcap.com/tidbcloud/pessimistic-transaction/)

## 7. Production environment variables

Set values only in the host's private environment/secret manager. This table lists names and purpose; it contains no secret values.

| Variable names | Purpose |
| --- | --- |
| `JOBENTRY_ENV`, `JOBENTRY_API_BASE` | Flask production mode and Django API base URL |
| `DJANGO_ENV`, `DJANGO_DEBUG`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS` | Django environment, debug guard, signing secret, and host allowlist |
| `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, `FRONTEND_URL` | Browser origins and reset-link/base URL behavior |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` | MySQL connection configuration |
| `DJANGO_MEDIA_ROOT`, `DJANGO_QUARANTINE_ROOT` | Separate absolute, writable, persistent private directories |
| `JOBENTRY_FILE_SCANNER_BACKEND`, `JOBENTRY_CLAMAV_COMMAND`, `JOBENTRY_CLAMAV_TIMEOUT_SECONDS` | Required scanner backend and scanner execution settings |
| `DJANGO_TRUST_PROXY_SSL`, `DJANGO_SECURE_HSTS_SECONDS` | Proxy HTTPS handling and HSTS duration; enable HSTS only after HTTPS is verified |
| `DJANGO_EMAIL_BACKEND`, `DJANGO_DEFAULT_FROM_EMAIL`, `DJANGO_EMAIL_HOST`, `DJANGO_EMAIL_PORT`, `DJANGO_EMAIL_HOST_USER`, `DJANGO_EMAIL_HOST_PASSWORD`, `DJANGO_EMAIL_USE_TLS`, `DJANGO_EMAIL_USE_SSL`, `DJANGO_EMAIL_TIMEOUT_SECONDS` | Transactional email backend and SMTP settings |

Production requires `DJANGO_DEBUG=False`, a strong non-placeholder Django secret, valid HTTPS origins/hosts, the ClamAV scanner backend, explicit private storage roots, and a real email delivery backend. Never place actual values in Git, logs, or this document.

## 8. Database and file backup, migration, and recovery

Database rows and private files must be backed up as a coordinated set. Before taking a backup, pause uploads and the StoredFile worker, then confirm writes and file promotion are quiescent so the database and file snapshots describe the same point in time.

Before any migration against a populated database:

1. Confirm the exact database target, schema state, maintenance window, and deployed code version.
2. Make a provider-supported consistent snapshot or database dump. Keep backups outside the application repository.
3. Back up media and quarantine at a corresponding point in time. Restrict access and encrypt backups.
4. Verify that the database backup can be restored to an isolated database and that file backups can be read.
5. Review Django migration status and the migration plan against the actual database. This repository includes migrations for views and StoredFile schema; do not assume the production schema matches them.
6. Obtain explicit production approval, then apply the approved migration once. Do not use production migrations as a diagnostic step.

For recovery, keep uploads and the StoredFile worker paused, restore the database and the matching media/quarantine snapshot, and verify file references, StoredFile states, authorization, and scanner health before reopening traffic. Restore quarantined files only to quarantine: never put them directly in clean media. Rescan restored quarantined files with current ClamAV definitions before any retry or promotion. A database-only restore can leave file references inconsistent; a files-only restore can leave unreferenced or missing objects.

For legacy media, first back up the database and files, run `register_legacy_media --dry-run`, and review the report. Never run an apply/confirm mode against real media without separate approval.

## 9. Staged deployment plan

### Staging

1. Select staging hostnames, a disposable MySQL instance, private storage, ClamAV capacity, worker process, and email test delivery.
2. Set staging-only environment values and verify Flask-to-Django routing, CORS, CSRF, cookies, HTTPS, and health checks.
3. Run Django checks and automated tests with synthetic accounts and staging storage. Also run the migration plan and apply migrations against the disposable MySQL instance, then validate the MySQL-specific view-creation migration and query results. The SQLite test suite does not validate MySQL view SQL or MySQL transaction behavior.
4. Exercise upload validation, quarantine, clean/malicious test outcomes, worker retries, promotion, and authorized downloads. Confirm a scanner failure leaves the file unavailable.
5. The application limits images to 2 MiB and resumes to 5 MiB. Set the reverse-proxy/ingress request-body limit to allow a 5 MiB file plus multipart framing, while leaving application file-size validation authoritative. Test both file limits and just-over-limit rejection through staging ingress.
6. Review worker backlog, signature updates, memory/CPU, service restarts, logs, and backup/restore behavior.

### Production

1. Resolve every production blocker below and approve provider plan, capacity, database, backup, sender, and domains.
2. Verify a recoverable database and matching file backup before migration or data changes.
3. Provision/configure production services and secrets only after approval.
4. Apply only the approved migration plan. Do not register or alter legacy media without its separate approval.
5. Verify health, authentication, role authorization, uploads, malware scanning, worker processing, authorized download, email delivery, backups, and alerts.
6. Keep rollback steps ready. Restore a matched database/fileset only after assessing writes made since the backup.

## 10. Remaining production blockers

- No production host, MySQL provider, database, private storage, SMTP provider, DNS, or production service has been provisioned or verified.
- The committed deployment guide was outdated; this replacement is currently a local document change until separately approved for publication.
- Render deployment files are not in the published commit. The current local Blueprint uses a Django plan below ClamAV's memory recommendation and needs review/capacity adjustment before any deployment.
- The actual production MySQL schema, views, migration state, and records have not been inspected. No production backup/restore has been verified.
- Media/quarantine capacity, retention, backup schedule, recovery point, and recovery time have not been measured or approved.
- ClamAV host capacity, signature freshness, worker behavior under restarts, alerting, and malware-test outcomes have not been verified on a target host.
- A production transactional email provider, sender domain authentication, deliverability, and applicable Render networking method remain unverified.
- Production domains, HTTPS/proxy settings, CORS/CSRF values, host allowlists, secret provisioning, rate limiting, and operational monitoring remain to be configured and checked.
- No staging deployment or production deployment has been created.

Do not deploy, connect to a production database, apply a migration, or register real media until these blockers are resolved and the required operations are separately approved.
