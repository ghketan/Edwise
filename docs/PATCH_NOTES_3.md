# EDWISE patch 3: persistent uploads, regression safety, remaining hardening

Apply **after** patches 1 and 2: `git apply --whitespace=nowarn edwise-security-batch-3.patch`
(or unzip `edwise_security_patch_3.zip` over the repo root), then `python -m pytest tests -q` and `npm run build`.

## 1. Uploaded files now survive redeploys (the main change)
Before: files were written to the container disk. On Render that disk is wiped on every redeploy **and** when a free
service spins down after idling, so submissions silently disappeared (the download then returned 404).

- New setting `FILE_STORAGE`: `db` (default) keeps each file in the new `stored_files` table, in the same transaction as the
  submission/exam it belongs to (a failed request leaves nothing behind; backups include the files). `local` keeps the old
  behaviour (only sensible with a persistent volume mounted at `backend/uploads`).
- The table is created automatically at startup. Reads fall back to the local folder, so nothing breaks while you switch.
- Replacing a submission or datesheet deletes the previous file (no orphans). Downloads are authorised exactly as before and
  are always sent as attachments.
- **Capacity:** Neon's free tier is 0.5 GB. At the 5 MB cap, about 100 full-size uploads would fill it; phone photos are
  usually 1-3 MB. Lower `MAX_UPLOAD_BYTES` (e.g. 2097152) if that worries you. Check usage with
  `SELECT pg_size_pretty(sum(size)) FROM stored_files;`. If you outgrow this, object storage (Cloudflare R2 / S3) can be added behind
  the same three functions in `core/file_store.py` (`save_file`, `read_file`, `delete_file`).

## 2. Regression safety
- `tests/test_endpoint_inventory.py`: discovers **every** `/api/v1` route and fails if one is reachable without signing in
  (except an explicit PUBLIC list) or if a role-protected route accepts the wrong role. A future endpoint without an auth
  dependency now fails CI instead of shipping.
- `tests/test_file_storage.py`: upload -> authorised download -> replace -> limits, end to end.
- `.github/workflows/security.yml`: on every push/PR and weekly - pytest, `pip-audit`, `bandit` (medium+), `npm audit`
  (fails on high/critical), production build, and gitleaks over the full history.

## 3. Other changes
- **Attendance:** teachers can record/correct only `ATTENDANCE_EDIT_WINDOW_DAYS` (14) back; changing a record older than
  `ATTENDANCE_REASON_AFTER_DAYS` (2) needs a reason (new input on the attendance page). Administrators have no window.
- **Grades:** changing an already-given grade needs a reason (new input in the grading form); it is written to the audit log.
- **Exam analytics:** statistics for a teacher only include students in the sections they teach.
- **Class subjects:** `get_class_subjects` no longer falls back to *every subject in the school*. A class with no configured
  subjects and no teacher assignments now has none - assign them in Admin -> Setup (students can only ask doubts about their class's subjects).
- **Model files:** artifact paths from the registry are confined to the artifacts folder (loaded with joblib/pickle).
  ML labels corrected (40 trees, shuffled CV); the registry page states that the metrics come from synthetic data.
- **Frontend:** idle sign-out after 30 minutes (`VITE_IDLE_MINUTES`, 0 disables), an error boundary so one broken page
  does not blank the app, a console log removed.

## 4. Still open / manual
1. `marks.py` change from patch 2 (see PATCH_NOTES_2.md) if you have not applied it yet.
2. `react-router-dom` advisory: on a branch run `npm install react-router-dom@7` (v7 still exports the v6 API used here),
   then `npm run build`, click every route, and commit the new `package-lock.json`. I could not do this offline.
3. README: remove the "<1 MB / <100 ms for 500 students" and OTP statements.
4. Alembic migrations (startup `schema_upgrades.py` is a stop-gap), object-storage option, pickle hash verification,
   per-user rate limits for authenticated endpoints.

## 5. Testing status
Run here: compile + undefined-name scan of all 53 Python files, unit tests (scope rules, rate limiter, upload checks, file-store
helpers), balance/syntax checks of every changed frontend file. **Not run here:** the app, database queries, the React build and the
three new integration test files - run them before deploying.
