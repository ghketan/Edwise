# EDWISE patch 5: IPv6 rate-limit fix + smoke-test additions

Apply after patches 1-4: `git apply --3way --whitespace=nowarn edwise-security-batch-5.patch` (or unzip over the repo root).
Then `python -m pytest tests -q`.

## 1. Security fix: per-IP limits could be reset by rotating IPv6 addresses
The limiter keyed on the exact client address. One IPv6 connection normally controls a whole /64 (about 1.8e19 addresses), so an
attacker could change source address between attempts and reset the sign-in lock-out, the claim limit and the refresh limit, which
makes password and claim-code guessing unlimited. (Spotted because the deployment report's test traffic came from an IPv6 address.)
- `core/rate_limit.limiter_key_for_ip()` keys IPv6 clients by their `/64` prefix (IPv4-mapped addresses count as IPv4); logs still record
  the exact address. Applied to login, claim and refresh in `api/v1/auth.py`.
- Unit test added (`tests/test_rate_limit.py`): addresses in one /64 share a budget, the next /64 does not.
- Accepted limitation: a botnet with many different IPv4/IPv6 networks is limited only per network. A per-username global
  counter would stop that but lets an attacker lock a victim out, so it was not added.

## 2. Smoke test (`scripts/smoke_test.py`)
- `--full-claim-test --admin-username ... --admin-password ...`: end-to-end roster claim without touching the demo codes
  (import a throw-away student -> wrong code refused -> claim -> replay refused -> sign in -> deactivate -> cannot sign in).
- The size-guard check now makes a second, realistic probe (a real 8 MB + 1 KB body). On Render the first probe (an announced 20 MB body)
  only WARNs because the edge closes the connection; the second one reaches the application and proves its own 413 guard.
- Exercised here against a mock API (55 checks passed); not against your live services.

## 3. Review of the Patch 4 deployment report
Everything in it is consistent with the code: 50 tests, 0 secret leaks, 47 live checks, the 429 on the 21st call (`Retry-After` 3581 = the
rest of the 1-hour window), replacement deleting the old blob, graded submissions refusing overwrite (409), and the 422 for a spoofed PDF.
Still to do by hand (dashboards the script cannot see):
1. **Client IP in Render's log (checklist step 2).** Both `login_failed` lines must show *your* address and neither may show `1.2.3.4`.
   If they show an internal/Cloudflare address, set `TRUSTED_PROXY_HOPS=2` and repeat. The smoke lock-out check passes in either case,
   so only the log can confirm this.
2. **Startup log** (step 3): no `Schema upgrade ... failed`, no `Index ... could not be created`, no `TRUSTED_PROXY_HOPS is 0`.
3. **Persistence** (step 4): Manual Deploy on Render, then download `..._homework_v2.pdf` / the datesheet again; run the Neon size query.
4. **Browser** (step 5): no CSP violations in the console on a student and a teacher page; closing the tab signs you out.
5. Run `--full-claim-test` once (replaces the skipped `--claim`).

## 4. Housekeeping for the live demo (optional)
The live tests left data on the *public* demo: a submission by `STU1002` on Assignment 1 and a datesheet on Exam 1 (both small fake PDFs),
plus a deactivated test account. Inspect first - if `STU1002` already had a seeded submission on Assignment 1, do **not** delete it:
```sql
SELECT id, assignment_id, student_id, status, attachment_url FROM submissions WHERE attachment_url LIKE '%homework_v2.pdf';
SELECT id, name, datesheet_filename FROM exams WHERE datesheet_filename LIKE '%datesheet_live_test.pdf';
-- then, only if both rows were created by the test:
BEGIN;
DELETE FROM stored_files WHERE name LIKE '%homework_v2.pdf' OR name LIKE '%datesheet_live_test.pdf';
DELETE FROM submissions WHERE attachment_url LIKE '%homework_v2.pdf';
UPDATE exams SET datesheet_filename = NULL WHERE datesheet_filename LIKE '%datesheet_live_test.pdf';
COMMIT;
```

## 5. Still open
Alembic migrations, `react-router-dom` v7 upgrade, object-storage option, hash verification for model files.
