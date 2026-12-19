# First school release

**Current decision — keep real records out until the release owner signs off.** This procedure assumes one school per isolated installation, one API process and PostgreSQL 16. Use a separate synthetic environment for every rehearsal. The [review](PRODUCTION_READINESS.md) lists the changes that motivated these controls.

## Phase 1 · Verify a candidate

Use Python 3.12 and Node 24 LTS at least 24.15.0. From a clean checkout, activate a fresh virtual environment and run these commands at the repository root. Use SQLite in memory for the application test suites. Unset external E2E server overrides. Never aim the tests or demo seed at a school database.

    python -m pip install -r backend/requirements-dev.txt
    python -m pip check
    python -m pytest tests -q
    python -m pytest backend/tests -q
    npm ci --prefix frontend
    npm --prefix frontend audit --audit-level=high
    npm --prefix frontend test
    npm --prefix frontend run build
    python -m playwright install chromium
    python -m pytest e2e_tests/test_api_tier1_features.py e2e_tests/test_api_tier2_boundaries.py -q
    python -m pytest e2e_tests/test_browser_tier1_features.py -q
    python -m pytest e2e_tests/test_browser_tier2_edges.py -q
    python -m pytest e2e_tests/test_tier3_combinations.py e2e_tests/test_tier4_scenarios.py -q

Set EDWISE_E2E_BUILT=1 and run python -m pytest e2e_tests/test_release.py -q against the distribution. The other browser tests use the development server and demo-only features. The automatic harness uses temporary synthetic SQLite data and uploads. Set EDWISE_BROWSER_CHANNEL=msedge only when testing installed Edge.

Use a disposable PostgreSQL 16 service for DATABASE_URL and TEST_POSTGRES_URL. Run the [migration rehearsal](MIGRATIONS.md), then python -m pytest integration -q -s. The suite creates and removes a randomly named schema. The small workload test exercises six workers and sixteen operations on synthetic rows. Measure the real school workload separately.

Require successful [workflow](../.github/workflows/security.yml) jobs for backend, frontend, workflow-lint, postgres, stack, browser and secrets on the exact SHA. Check that all seven ran. Configure required checks on the protected release branch. Record the workflow URL, SHA, dependency locks, immutable image digests, migration revision, UTC test time and approving release owner. Repeat checks after changes.

## Phase 2 · Stage the supported stack

For a managed synthetic staging environment, see the [hosted setup and rehearsal](../ops/hosted/README.md).

Use the root Dockerfile, frontend/Dockerfile and docker-compose.yml. Copy .env.compose.example to an untracked environment file for an isolated rehearsal. Supply real values through the hosting secret manager. Use distinct values for demo, staging and school deployments. Keep raw credentials out of shell history, browser bundles, support tickets and the repository.

| Setting | School value or check |
| --- | --- |
| ENVIRONMENT and DEMO_MODE | production and false. Never reuse a demo database or seed a school. |
| DATABASE_URL or Compose POSTGRES_* | Dedicated PostgreSQL 16 database, private connectivity and TLS across networks. Use a dedicated application role. Restrict schema changes to the deployment path. |
| SECRET_KEY and METRICS_TOKEN | Independent high-entropy random values of at least 32 characters each. Use secrets.token_urlsafe(48) separately for each. Without a metrics token the route stays closed. |
| MFA_ENCRYPTION_KEY | Separate Fernet key generated with cryptography.fernet.Fernet.generate_key(). Store a protected recovery copy separately from the database. |
| SCHOOL_NAME, PRIVACY_CONTACT, PRIVACY_NOTICE_URL | Approved school name, monitored contact and HTTPS notice. Verify the actual text displayed at /api/v1/legal/privacy and /api/v1/legal/terms. |
| FILE_STORAGE and RATE_LIMIT_BACKEND | db and database. Rehearse shared limits and cleanup before increasing worker count. If choosing Redis separately, verify shared operation and failover with the actual service. |
| SCHOOL_TIMEZONE and VITE_SCHOOL_TIMEZONE | Same explicit IANA zone approved by the school. Compose passes the API value to the build. Test a date at both sides of local midnight. |
| ALLOWED_ORIGINS and TRUSTED_PROXY_HOPS | Exact approved HTTPS frontend origins. Leave preview regex unset. Count trusted reverse proxies from the API outward. Verify with distinct client addresses on the actual route. |
| VITE_SHOW_DEMO and VITE_API_URL | false and /api/v1 behind nginx. For separate hosting set the full HTTPS API base ending in /api/v1 at build time. Inspect deployed CSP connect-src and reject demo origins. |

Run docker compose config --quiet and docker compose up --build --wait in an isolated project. Restrict the host ports to the trusted TLS ingress and operator network. Use /health for process liveness and /ready for traffic routing. Verify the school notice through the frontend proxy, TLS, CSP, CORS, the nginx 6 MiB and API 8 MiB request caps with both fixed and streamed bodies, and the 5 MiB file limit. Rebuild when frontend settings change. Check chart labels, keyboard use and small screens on student and teacher dashboards. Confirm predictive routes and simulator controls are absent. Require documented error rates, subgroup evaluation, input correction and human review before separately approving predictive features.

## Phase 3 · Staff and records

1. Have the designated first administrator enter a private password via python -m backend.scripts.create_admin at a trusted console connected to the intended database. Create a second individually accountable administrator before onboarding. Administrators created through the API must replace their assigned password.
2. Verify staff identity in person against the staff roster and record the approving operator and ticket. In a private, unrecorded terminal run python -m backend.scripts.enroll_staff USERNAME --ticket TICKET. Enter the setup key directly into the authenticator and validate its code. Clear scrollback. Wait for a new code, sign in and confirm assigned classes, subjects and export access.
3. For a lost device, suspend access immediately and revoke any identity-provider sessions. Require fresh identity verification and independent approval. Restore the account under supervision and immediately repeat enrollment. Verify the old login and device cannot be used and review the staff.mfa.enrolled audit entry against the ticket. For emergency access use a second named administrator with MFA, time-limited approval and post-incident review. Never disable MFA for recovery.
4. For offboarding suspend or withdraw verification, remove assignments and export access, collect school devices and verify old access and refresh tokens fail. Reinstatement requires fresh sign-in. For a key compromise isolate the service, revoke refresh sessions, rotate signing and metrics credentials and arrange verified staff reenrollment before reopening. Changing the Fernet key without a recovery plan locks staff out.
5. Have the school approve processors, purposes, access, correction, incident contacts, notification procedures, deletion deadlines and holds. Supply the approved notice at the configured URL. Restrict backups and report exports as carefully as the source records.

| Data | Required handling and rehearsal |
| --- | --- |
| Roster, grades, attendance and audit history | School records owner approves retention periods and correction procedure. Preserve required audit history. Test approved deletion on synthetic records, including dependent rows and hold exceptions. |
| Uploads and exported reports | Approve per-type expiry. Check access, remove superseded exports from recipient storage, verify file replacement and retrieval. |
| Refresh and limiter metadata | Preview python -m backend.scripts.maintenance then use --apply on the approved schedule. Sessions expire from storage after a one-day grace period. Database events age out after the longest configured limiter window plus one minute. |
| Operational logs and backups | Approve storage region, access, expiry, destruction and hold exceptions. Exclude credentials, request bodies and student data from logs. Reapply approved deletions after restore. |

Only authentication metadata cleanup is automated by the maintenance command. Keep any scheduled cleanup subject to approved holds. Keep academic and backup deletion under the responsible owner's control.

## Phase 4 · Operations and recovery

- Assign a named on-call owner and backup. Authenticate private Prometheus scrapes of /metrics using the bearer token. Probe /ready externally. Install [alert rules](../ops/alerts.yml), route warnings and critical alerts to the assigned team, and verify delivery, acknowledgment and recovery on staging. Correlate incidents using the request ID. Connection acquisition time includes validation and connection setup.
- Adapt the [schedule](../ops/edwise.cron.example) for an operator environment with the correct database, secrets, clock and storage. The examples do nothing until installed. Make edwise_backup.prom available through a restricted textfile collector. Monitor job failures as well as backup age.
- Agree recovery time and maximum data loss with the school. Enable protected off-host backups and provider point-in-time recovery. Match pg_dump and pg_restore to the PostgreSQL 16 server major. Use libpq PGHOST, PGPORT, PGUSER, PGDATABASE and a protected credential file. Run python scripts/backup.py BACKUP_DIRECTORY with an existing encrypted directory.
- Restore only trusted dumps. Point libpq at a separate, restricted recovery instance and pre-create an empty database named edwise_restore_drill. Run python scripts/backup.py PATH_TO_DUMP --restore-into edwise_restore_drill. Compare counts and sample values against the source, verify audit history and authorized file downloads, test MFA, record elapsed time and compare with the agreed objectives. Also rehearse point-in-time recovery. Never restore over the source.
- Rehearse a database outage and a rollback with writes paused. Use the [compatibility checks](MIGRATIONS.md) before switching images. Preserve evidence and isolate access during incidents. Escalate to the school privacy contact as required by the approved process.
- Replay the estimated peak attendance period alongside exports and CSV imports using synthetic staging data. Record staff concurrency, roster size, p95 latency, failure counts, memory, database pool usage and wait time. Verify alerts and rate limits. Set acceptance thresholds with the school and repeat at peak plus headroom before launch.

## Phase 5 · Go or hold

The release owner records evidence for each item. Leave the launch on hold while any item is open.

- [ ] Exact commit and image digests have green CI, a reviewed migration and a tested rollback owner.
- [ ] Named school and operations owners approved the notice, retention, identity checks, access roster, recovery objectives and support channels.
- [ ] Hosting checks, backup schedule, restore, alert delivery and capacity rehearsal passed.
- [ ] Staff completed a synthetic school day including attendance, exam entry, export, account recovery, service outage and reconciliation.
- [ ] Authorize one pilot class. Reconcile the first attendance register and exam scores with their source records before expanding.
