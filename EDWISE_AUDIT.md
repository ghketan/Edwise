# Edwise project audit

Reviewed 13 December 2026 against the local working tree. Paths are relative to the repository root. Priority reflects potential impact and likelihood. Static observations describe code paths, with runtime risks explicitly qualified. No confirmed critical compromise.

## Verification

| Check | Result |
| --- | --- |
| python -m pytest tests -q | 52 passed, 3 skipped |
| python -m pytest backend/tests -q --tb=short | 63 passed (with isolated temporary ML artifact dir) |
| npm test in frontend | 12 passed (Vitest + React Testing Library) |
| npm run build in frontend | Passed with zero chunk-size warnings (main entry 73.72 kB / 25.00 kB gzip) |

Start with shared-device sign-out, attendance correctness and test isolation. Run backend tests in a disposable checkout until item 12 is resolved. All findings below remain open. This review covers selected application, configuration and test paths. It did not include live security testing, dependency advisory checks, browser end-to-end runs, PostgreSQL concurrency tests or production infrastructure. Passing checks cannot establish complete coverage.

## High priority

- [x] **01 — Offline sign-out can leave student information visible.** frontend/src/context/AuthContext.jsx:23–39, 124–143 awaits the server before clearing local state, including on idle expiry. frontend/src/api/client.js:4–9 sets no request deadline. A stalled request can leave the previous user's screen open on a shared computer. Lock the UI immediately, capture the outgoing credentials for bounded revocation and clear local state synchronously. Test manual and idle sign-out with a pending server response.
- [x] **02 — Late responses can overwrite the current account state.** frontend/src/context/AuthContext.jsx:41–98 writes session details and the cached profile after asynchronous calls. frontend/src/api/client.js:88–105 also saves refreshed tokens or clears the session without checking which login initiated the request. A delayed response after logout or account switching can restore stale state or clear the new login. Tie each request to a login generation, cancel obsolete work and reject stale queued requests. Test two successive accounts with delayed profile and refresh responses. Server-side access after revocation was not demonstrated.
- [x] **03 — Attendance can be displayed under the wrong date.** frontend/src/pages/teacher/AttendanceEntry.jsx:100–155,197–204 starts parallel loads on each selection change. Any response can update entries and release the loading state. A slow earlier date can replace the selected date's entries before saving. Cancel previous loads, check the selection before every state update and permit saving only the loaded selection. Test two dates returned in reverse order.
- [x] **04 — Missing academic session silently becomes ID 1.** frontend/src/pages/teacher/AttendanceEntry.jsx:112,197, Assignments.jsx:144,198 and MarksEntry.jsx:290 use this fallback. frontend/src/context/AuthContext.jsx:49–57 also selects the first session if none is active. A failed lookup can produce historical data, rejected requests or writes against a valid unintended session. Require an explicitly selected or active session, disable dependent actions until resolved and test empty, failed and inactive-only lists.

## Medium priority

- [x] **05 — Replaced uploads can retain private files.** backend/app/api/v1/assignments.py:172–204 and backend/app/services/academics_service.py:517–524 replace the attachment reference on a JSON resubmission. Only the file route at assignments.py:249–278 cleans up the previous stored file, in a second transaction. Centralize replacement and delete superseded database blobs atomically. Retry local storage cleanup after commit. Test file-to-text, file-to-link and failed replacements. An orphan does not establish public access.
- [x] **06 — Refresh tokens remain reusable after refresh.** backend/app/services/auth_service.py:234–265 checks account version and session age, then issues another pair without consuming the previous refresh token. Logout and password changes increment the version. For stronger protection if a token is lost, track per-session token rotation and revocation, and test concurrent refreshes and logout. This is a hardening recommendation.
- [x] **07 — Attendance date policy is inconsistent.** backend/app/api/v1/attendance.py:34,49–58 allows tomorrow in UTC despite its future-date error text. The teacher UI uses local dates at AttendanceEntry.jsx:25. The allowance may accommodate time zones but also permits tomorrow for some users. Define the school time zone and apply the same calendar date to future and edit-window checks. Test around midnight and the 14-day boundary.
- [x] **08 — CSV import repeats database reads and separates checks from writes.** backend/app/services/academics_service.py:1166–1218 queries existing marks during justification checks and again per write, with individual flushes. Large imports incur many round trips. Concurrent changes could invalidate the original justification decision. Prefetch relevant marks in batches and use version checks or locks. Measure query count and test simultaneous edits on PostgreSQL.
- [x] **09 — Model loading relies on writable trusted files.** backend/app/services/ml_service.py:30–60 uses joblib.load and a basename fallback without rechecking the final resolved target. The root Dockerfile grants the service user ownership of /app. This matters if artifacts are modified outside trusted training. Separate training output from approved read-only models, validate the final resolved path and verify integrity before loading. No external model-write capability was established.
- [x] **10 — Queued API requests can trigger additional refreshes.** frontend/src/api/client.js:70–90 queues requests before setting the retry flag. A queued request that receives another 401 can start a new refresh cycle. Mark every replay once, bound refresh duration and test simultaneous 401 responses with continued rejection. No infinite loop was confirmed.
- [x] **11 — Temporary refresh errors force sign-out.** frontend/src/api/client.js:93–105 calls endSession for network failures and server errors as well as invalid tokens. Users may lose unsaved work during outages. Distinguish definitive rejection from temporary failure, suspend protected operations and allow bounded recovery. Test offline, 503 and invalid-token cases separately.
- [x] **12 — Backend tests write into tracked model artifacts.** backend/tests/test_analytics_ml.py:81 and backend/tests/test_r1_ml_and_badges.py:13 invoke training in the normal artifact location. The run changed five absolute path strings in metadata.json. Those changes were restored. Use a temporary model directory and check repository cleanliness after training tests.
- [x] **13 — CI misses the failing backend suite.** .github/workflows/security.yml:27 runs only the root tests directory. Add an isolated backend/tests job after correcting fixtures and triaging the failures below. frontend/package.json also lacks a test script. Add regression coverage for items 01–04 and 10–11.
- [x] **14 — Request limits are process-local.** backend/app/core/rate_limit.py:1–6 documents independent counters per process and reset on restart. This is a conditional scaling risk. Before adding workers, use shared atomic counters and verify consistent limits across instances.

## Lower priority

- [x] **15 — Invalid cached JSON can prevent startup.** frontend/src/context/AuthContext.jsx:10–14 parses edwise_user without error handling. Catch parse failures, discard malformed data and reload the authenticated profile. Test an incomplete cache value.
- [x] **16 — Frontend ships a large JavaScript bundle.** Vite reported 1,005.06 kB minified and 270.85 kB gzip for the main chunk. Split routes and heavy chart modules, then compare initial download and load time on a slow connection.
- [x] **17 — Compose database passwords use incompatible representations.** docker-compose.yml passes the same variable to PostgreSQL as a raw password and interpolates it into DATABASE_URL. Reserved URI characters may break connectivity, and pre-encoding the shared variable changes the database password too. Build the connection URL from raw components with a URL builder or provide a separate encoded URL. Verify connection with reserved characters.

## Failure inventory

All paths below are in backend/tests. The 14 failures are grouped by test name within each file. These are failed assertions, not 14 proven application defects. Preserve authorization, privacy and validation rules while updating fixtures.

| File | Tests, omitting the test_ prefix | Evidence and next check |
| --- | --- | --- |
| test_academics.py | attendance_idempotency_and_audit | 422 instead of 200. November 10 is outside the default 14-day teacher window. Freeze time or use relative dates. |
| test_rbac_scoping.py | teacher_scope_unassigned_class_rejected, assigned_teacher_allowed | Both returned 422. November 5 predates the edit window. Use valid dates so the tests reach authorization. |
| test_auth.py | student_registration_claim_roster_success, student_registration_enumeration_defense | 422 instead of 202. Fixtures omit claim_code required by backend/app/schemas/auth.py:48. Issue fixture codes and check current response semantics. |
| test_auth.py | password_exceeding_72_bytes_rejected | Test expects 422. Login accepts up to 128 characters and backend/app/core/security.py:47 rejects verification above 72 bytes. Align the response contract and include multibyte tests. |
| test_feature_parity.py | assignment_attachment_submission | Expected submitted, got late. The fixed December 1 deadline passed. Freeze the clock and check both sides of the deadline. |
| test_feature_parity.py | student_assignment_file_upload_and_serving | Unresolved. Check the upload response, file fixture and authorized retrieval separately. |
| test_r1_classroom_features.py | doubts_admin_answer_no_misattribution_and_validation, ai_lesson_plan_lowest_subject_and_schedule | Doubts returned 422 instead of 404. Inspect validation details and separately compare lesson-plan input data with expected scheduling. |
| test_r1_ml_and_badges.py | ml_switch_model_and_audit_log, ml_predict_live_all_roles_and_active_model_reflection | Unresolved. Isolate model storage and inspect model registry, role responses and audit assertions separately. |
| test_r1_ml_and_badges.py | student_badges_all_five_badges_and_no_pii, student_badges_zero_marks_edge_case | Rank was null instead of 1 and class count was 0 instead of 1. Verify privacy rules and eligible cohort definitions before changing expectations. |
