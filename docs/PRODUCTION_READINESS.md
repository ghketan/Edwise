# Edwise production readiness

## Hosted staging follow-up · 21 December 2026

The separate synthetic environment passed HTTPS, readiness, CORS, school-mode restrictions and external alert delivery. Both alert states were verified in Cloudflare Workers Logs. Keep the hold on real records while the hosted capacity and off-host restore gates remain open. See the [hosted rehearsal results](../ops/hosted/RESULTS.md) for the measured workloads and recovery evidence.

## Implementation follow-up · 18 December 2026

**Hold real records until the remaining release gates pass.** The findings below record the original review. Use this table for current status and the [school release runbook](SCHOOL_RELEASE.md) for acceptance steps.

| Items | Implemented in the repository | Outstanding evidence |
| --- | --- | --- |
| F1–F3 | Visible exam targeting, load guards, changed-only attendance, note preservation, retry and full-day confirmation | Reconcile the pilot class against school records |
| F4–F5 | Versions and conflicts, saved-record comparison, transactional audits, serialized administrator guards and session revocation | Review role assignments and rehearse staff changes on staging |
| U1–U2 | Node 24, workflow linting, dependency checks and Recharts 3 | Green checks for the exact release SHA and school dashboard review |
| U3–U5 | PostgreSQL 16 migrations, drift checks, parallel writes, built-browser tests and image smoke workflow | Rehearse on a sanitized copy of any existing installation |
| A1–A2 | Backup and restore tools, readiness, protected metrics, scheduled job examples and alert rules | Hosting backups, point-in-time recovery, alert delivery, rollback and named owners |
| A3–A4 | Staff TOTP enrollment and replacement, required school notice configuration, expired-session and limiter cleanup | Approved policy and retention schedule, school identity checks and support exercise |
| A5–A6 | Separate school configuration, CSP, scoped origins, time zone support, request limits, shared limiter and workload smoke | Verify actual proxy, peak load, resource budget and school timezone |
| R1–R3 | One backend image, separate development dependencies, retired archives and migration tree, school prediction restrictions | Confirm hosting uses the supported image and keep predictions disabled |

### Local verification

The following results use synthetic data in the working tree based on 5220b9b. They are separate from hosted release approval.

| Check | Result |
| --- | --- |
| Python 3.12 | 57 root tests and 70 backend tests passed |
| PostgreSQL 16 | 8 integration tests passed, including simultaneous administrator changes, marks, attendance, CSV, cleanup, refresh, blob rollback and school startup |
| Frontend | 19 Vitest checks passed. Production build and cross-origin CSP check passed |
| End to end | 247 distinct cases passed across separate runs and targeted reruns. Four use the built distribution against an isolated demo API |
| Recovery exercise | PostgreSQL 16.11 clients restored a synthetic database in 0.94 seconds. Counts were 5 users, 12 marks, 84 attendance records, one audit entry and one file. Academic rows, audit entries and file bytes matched the source. This time excludes provisioning, cutover and reconciliation |
| Security and workflow | npm audit and pip-audit reported no known advisories. Bandit passed the medium-or-higher threshold. Actionlint 1.7.7 with ShellCheck passed locally |

The [first hosted run](https://github.com/ghketan/Edwise/actions/runs/50103797699) failed workflow lint and the PostgreSQL restore rehearsal. The workflow now groups shell redirects and selects PostgreSQL 16 clients. The [follow-up run](https://github.com/ghketan/Edwise/actions/runs/50148060966) passed those jobs and built and started the school Docker stack. Its remaining browser failure came from a navigation interrupting a demo forecast request. The updated test waits for the dashboard to render before changing routes.

### School-mode rehearsal

The API ran locally in school mode with synthetic data on PostgreSQL 16. Each staff account signed in with MFA and had a separate class of 30 pupils. Six rounds mixed attendance saves, CSV imports and Excel exports. Timings include HTTP response bodies and exclude sign-in.

| Measurement | 12 concurrent staff | 18 concurrent staff |
| --- | ---: | ---: |
| Successful requests | 72 of 72 | 108 of 108 |
| Attendance p95 | 1,023 ms | 1,606 ms |
| CSV import p95 | 1,013 ms | 1,613 ms |
| Excel export p95 | 1,137 ms | 1,667 ms |
| Attendance and mark rows reconciled | 1,440 and 360 | 2,160 and 540 |
| Peak checked-out database connections | 10 of 10 | 10 of 10 |
| Peak process working set | 170 MiB | 173 MiB |

The API and load driver shared a process. Memory figures exclude PostgreSQL. Both runs used the full connection pool. Repeat the rehearsal on school staging to measure proxy latency, connection wait and the hosting memory budget.

- **Database outage** — The health check stayed at HTTP 200 while readiness returned 503. Readiness returned to 200 after PostgreSQL restarted.
- **Recovery and rollback** — A restore containing three staff accounts, academic and audit rows and a stored datesheet completed in 0.67 seconds. The previous backend source at 5220b9b and the current backend both opened the restored database and passed MFA, file authorization, marks, attendance and Excel export checks. Time excludes provisioning and cutover. Rehearse the deployed image rollback and point-in-time recovery on staging.
- **Built frontend** — Administrator and teacher desktop journeys and a student journey at 390 pixels wide passed against the school-mode API. The teacher saved a mark and attendance. Both values were reconciled in PostgreSQL.
- **Alerting** — Promtool validated all seven rules and synthetic firing and recovery tests. A local receiver received both the outage notification and its resolution. External delivery and acknowledgment by the school's on-call owner remain open.

## Original assessment

Reviewed 17 December 2026 at commit `215f6b3`. This assessment assumes a first launch for one school handling real student records. The public demonstration can continue with synthetic data in a separate environment.

**Original decision — hold real student data.** A teacher can see one exam and save marks to another. A full-day attendance save can erase subject differences. The release workflow cannot parse as committed. Close the launch checklist below before onboarding a school.

## Evidence from this review

| Check | Result |
| --- | --- |
| Root Python tests | 52 passed, 3 migration tests skipped because there is no baseline |
| Backend tests | 63 passed, including the previously failing suite |
| Clean frontend install, Vitest and production build | 12 passed on Node 24.20.0. Main JS was 73.72 kB and the largest chart chunk was 468.23 kB before gzip |
| Dependency advisories | npm audit and pip-audit against backend/requirements.txt reported no known vulnerabilities at review time |
| Additional temporary UI checks | Three failed against mocked APIs, detailed in F1–F3. No live grades or attendance records were changed |
| Workflow validation | PyYAML failed at line 30, column 42. Quoting the database URL in memory allowed all three jobs to parse |
| Migration rehearsal | A temporary SQLite baseline made all three migration tests pass. A separate incomplete legacy schema still failed the table comparison after adoption |

Tests ran in a disposable copy. No production systems were tested. The extra checks and temporary database revision were not added to the application. Docker, PostgreSQL, hosted CI, full browser journeys, load testing, backup restoration and the deployed environment remain unverified. Local advisory checks cover known package advisories only.

Keep the recent session handling, refresh rotation, attendance request cancellation, file cleanup, model checksums, isolated training tests and route splitting. The earlier [audit](../EDWISE_AUDIT.md) describes the previous implementation. Use this checklist for the release decision.

## Fix before the first school pilot (original checklist)

### F1. Make the visible exam the only possible save target

- **Reproduced in a component test.** In [MarksEntry.jsx](../frontend/src/pages/teacher/MarksEntry.jsx#L619), the type filter changes the options but leaves the selected ID untouched. The [active exam](../frontend/src/pages/teacher/MarksEntry.jsx#L253) comes from the unfiltered list. With a unit test (41) and a final (42), filtering to Finals showed 42. Editing a score and confirming Save sent `exam_id=41` to the mock.
- Derive the selected exam from the filtered list, handle zero results, and prompt before discarding edits. Clear obsolete grades immediately. Disable editing, saving, CSV targeting and datesheet actions until the loaded session, class, subject and exam match the controls. Ignore late post-save reloads too.
- **Pass when** every displayed exam matches the submitted ID. Test changes during loading, failed reads, empty filters, switching during a save and returning to unsaved edits. Verify the original exam remains unchanged in an API-backed test.

### F2. Preserve subject-level attendance

- **Reproduced in a component test.** With one student present in Math and absent in English, opening Full Day and pressing Save without editing sent a full-day absence. [AttendanceEntry.jsx](../frontend/src/pages/teacher/AttendanceEntry.jsx#L178) collapses multiple rows and [submits all populated entries](../frontend/src/pages/teacher/AttendanceEntry.jsx#L241). The [service](../backend/app/services/academics_service.py#L145) applies them across eligible subjects. Subject-specific notes can also be overwritten.
- Show a mixed state, preserve notes by subject, send only explicit edits and preview the subjects affected by an intentional full-day override. Track bulk actions separately.
- **Pass when** an unchanged save makes no write, editing one student preserves everyone else's records, and intentional overrides produce accurate audit entries.

### F3. Separate unavailable attendance from an empty register

- **Reproduced in a component test.** A successful roster load plus a rejected attendance request left Save enabled. [AttendanceEntry.jsx](../frontend/src/pages/teacher/AttendanceEntry.jsx#L167) converts the error to an empty array and marks the selection loaded. A subsequent bulk action can replace unseen records.
- Propagate read failures, display Retry and disable editing, Mark All and Save until both requests succeed for the current selection. Keep a genuine successful empty result editable.
- **Pass when** a timeout, permission error or server error cannot produce a write. A successful retry must restore the saved state.

### F4. Protect concurrent academic changes

- **Code review.** The interactive [attendance and marks saves](../backend/app/services/academics_service.py) lack an expected record version. The CSV path's row locking does not cover a teacher editing stale data in another tab. Add version checks on updates and handle competing inserts using the unique constraints. Return a conflict with a reload and comparison option. Keep the audit entry in the same transaction.
- **Pass when** two PostgreSQL clients editing the same row cannot silently replace each other's work or create a misleading before-value. Exercise interactive saves against CSV imports as well.

### F5. Complete the account lifecycle

- **Code review.** [User updates](../backend/app/api/v1/users.py#L106) change active and verified flags, while the password-reset branch increments the token version. The [authentication check](../backend/app/api/deps.py#L67) rejects disabled users, but reactivation can restore an unexpired old session. Revoke refresh sessions and advance the token version on suspension or withdrawal of verification. Require a fresh login after reinstatement.
- Protect the last **active and verified** administrator across all status changes, including concurrent changes. Require newly created administrators to replace administrator-assigned passwords too. [Account creation](../backend/app/api/v1/users.py#L50) currently exempts them.
- **Pass when** restoring an account never restores old credentials from a prior session, and the last usable administrator cannot be removed by an ordinary status change.

## Upgrade the release process (original checklist)

- **U1 — Repair CI first.** In [security.yml](../.github/workflows/security.yml#L30) use `DATABASE_URL: "sqlite:///:memory:"`. Add workflow linting and require successful backend, frontend and secrets jobs on the exact commit being promoted. Check the run exists before relying on branch protection.
- **U2 — Align Node versions.** [CI](../.github/workflows/security.yml#L48) and the [frontend image](../frontend/Dockerfile#L1) use Node 20. The installed Vitest 5.1.2 and jsdom 31.3.0 exclude it. Use a patched Node 24 LTS release at least 24.15.0 in CI, Docker, hosting and local tooling. The clean build here used 24.20.0. See the [Node release schedule](https://nodejs.org/en/about/previous-releases). Plan Recharts 3 separately with visual checks for student and teacher dashboards. npm flagged the installed 2.x line as deprecated.
- **U3 — Establish a real migration baseline.** [The versions directory](../backend/migrations/versions) has no revision. Startup still falls back to `create_all` and the legacy updater. Generate and review the baseline on disposable PostgreSQL 16. Test fresh installation, adoption of an actual previous schema with synthetic rows, upgrade, repeat execution and schema drift. Make missing revisions fail release checks.
- **U4 — Verify schema before stamping.** With a scratch baseline and every current table except `refresh_sessions`, [the adoption path](../backend/app/core/migrations.py#L103) reported the database was at head while that table was absent. The [existing test](../tests/test_migrations.py#L45) constructs its legacy database from current models. Compare expected tables, columns, constraints and indexes before adoption. Repair known differences explicitly and stop on unexpected drift. [Alembic stamp](https://alembic.sqlalchemy.org/en/latest/api/commands.html#alembic.command.stamp) records a revision without running migrations. Do not enable the flag on live data until a restored copy passes.
- **U5 — Test the deployable stack.** Keep fast SQLite tests and add a PostgreSQL CI job with the production driver, migrations, concurrent writes, token rotation and file replacement. Build both images and exercise them together. [The end-to-end helper](../e2e_tests/helpers/servers.py#L15) assumes a particular Windows checkout, Edge installation and local database. Resolve paths from the repository, seed a disposable database, isolate uploads and use a CI-managed browser. Run teacher, student and administrator workflows against the built frontend.

## Add before handling real records (original checklist)

- **A1 — Recovery and rollback.** Assign an owner and agree how much data loss and downtime the school can tolerate. Enable protected backups and point-in-time recovery where available. Restore into an isolated environment, verify grades, attendance, file downloads and audit counts, and record actual recovery time. Include external files if local storage is used. Rehearse rollback to the previous image against a compatible schema. See [PostgreSQL backup and restore](https://www.postgresql.org/docs/16/backup.html).
- **A2 — Readiness and incident detection.** Keep [health](../backend/app/main.py) as a process check. Add a bounded database and schema readiness probe returning 503 when unavailable. Monitor request latency, 5xx errors, database pool waits, failed saves, export failures and backup age. Route actionable alerts to a named owner. Correlate errors with request IDs while excluding credentials and student data. Test alert delivery on staging. See [OWASP logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html).
- **A3 — Staff authentication.** Require MFA for administrators and staff with export or grade-edit rights, using school SSO where practical. Document recovery, offboarding, identity checks for resets and an audited emergency access process. Test losing a second factor. See [OWASP MFA guidance](https://cheatsheetseries.owasp.org/cheatsheets/Multifactor_Authentication_Cheat_Sheet.html).
- **A4 — Data governance.** Replace the [demonstration notice](../backend/app/api/v1/legal.py) with school-reviewed information on purposes, providers, retention, access, correction and incident contacts. Agree on applicable privacy requirements with the school before importing records. Define retention by data type, including exported reports, uploaded files, expired sessions, rate-limit events, logs and backups. Test deletion and retention exceptions. For the first school, use one dedicated database and environment. Require explicit tenant isolation before sharing a deployment across schools.
- **A5 — Production configuration.** Separate demo, staging and real databases, secrets, origins and build settings. Disable demo seeding and demo UI in the school environment. Verify the deployed frontend CSP permits the intended API and excludes the demo API, and restrict production CORS to approved origins. [Cloudflare headers](../frontend/public/_headers) and [API settings](../backend/app/core/config.py) contain project-specific demo hosts. Set the school time zone explicitly and align calendar dates in attendance, exams and the UI. Test across midnight.
- **A6 — Capacity and availability.** Simulate the school's busiest attendance period plus concurrent reports and imports. Measure response times, errors, memory and database connections. Enforce actual request size at the deployment edge, including requests with no declared length. Before adding workers, configure and test shared rate limiting. Memory remains the default. The Redis option needs a client dependency, and the database option needs retention cleanup and pool capacity tests. Verify proxy settings on the actual hosting path.

## Remove or isolate (original checklist)

- **R1 — Retire conflicting deployment paths.** Keep the [root Dockerfile](../Dockerfile) as the single supported backend image after verifying hosting configuration. The [alternate Dockerfile](../backend/Dockerfile) copies the full context, lacks a non-root user and invokes the seed script on every boot. The script has its own demo guard. Consolidate duplicate requirements and separate test-only dependencies from the runtime image.
- **R2 — Remove outdated release material from the build path.** Review `files.zip` and `edwise_frontend_files.zip` for unique content, then archive them outside the source tree. Retire the old `backend/alembic/` tree after confirming no tools use it. [alembic.ini](../backend/alembic.ini) targets `backend/migrations/`. Update the [migration guide](MIGRATIONS.md) to reflect the wiring already present.
- **R3 — Keep unvalidated predictions out of real decisions.** The [README](../README.md) documents synthetic training data. Disable risk labels, predictions and model-driven recommendations in both the API and school UI until validated for the intended population. Keep descriptive marks and attendance reports. Require documented error rates, subgroup evaluation, human review and a way to correct inputs before enabling predictions.

## Suggested release order (original checklist)

1. **Engineering** fixes CI and Node, commits failing regression tests for F1–F3, then fixes the UI and account lifecycle.
2. **Backend and operations** rehearse PostgreSQL upgrades and recovery, verify concurrency and deploy a reproducible staging build with synthetic data.
3. **School and operations** approve access, privacy, support and recovery procedures. Conduct a mock school day covering attendance, exam entry, exports, account recovery and a service outage.
4. **Release owner** records the tested commit, image versions, green CI run, restore evidence and rollback owner. Start with one class, reconcile its first attendance and marks against the source records, and expand only after discrepancies are resolved.

Defer multi-school hosting, new AI features, and infrastructure rewrites until the pilot establishes a need.
