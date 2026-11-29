# EDWISE security patch: identity, deploy and upload hardening

Covers review batches 1, 3 and 4 plus the frontend changes that must ship with them.
**Not included yet: batch 2 (teacher authorization scoping)** - it needs one product decision (see "Still open").

## 1. Apply

```
git checkout -b security-hardening
# unzip edwise_security_patch.zip over the repo root (files are in repo layout)   -or-
git apply --whitespace=nowarn edwise-security-batch.patch
python -m pytest tests -q          # needs the backend requirements installed
```

## 2. Environment changes BEFORE you deploy

| Where | Variable | Value |
|---|---|---|
| Render | `ENVIRONMENT` | `production` |
| Render | `SECRET_KEY` | **new** value: `python -c "import secrets; print(secrets.token_urlsafe(48))"` (the old default is public; rotating signs everyone out once) |
| Render | `DATABASE_URL` | your Neon URL (`...?sslmode=require`). The app now refuses to start on SQLite in production |
| Render | `DEMO_MODE` | `true` while this is a public demo (keeps demo accounts + `DEMO-CLAIM` code); **unset/false for real data** |
| Render | `TRUSTED_PROXY_HOPS` | `1`, then verify (section 3) |
| Cloudflare Pages | `VITE_API_URL` | `https://edwise-backend-wc1l.onrender.com/api/v1` |
| Cloudflare Pages | `VITE_SHOW_DEMO` | `true` for the demo site only |

Without `DEMO_MODE=true` the container no longer seeds demo accounts on boot. Existing accounts in Neon are untouched,
so the demo keeps working, but they would not be recreated on a fresh database.

## 3. Verify `TRUSTED_PROXY_HOPS` on Render (do this once)

Rate limits and audit logs need the real client IP. The patch reads `X-Forwarded-For` counting N entries from the **right**
(entries on the left are client-controlled). It deliberately does **not** use uvicorn's `--forwarded-allow-ips='*'`
(which I suggested earlier): as I read uvicorn, in wildcard mode it trusts the left-most entry, which a client can set.

1. Get your public IP: `curl ifconfig.me`
2. Make one failed login against the API, then read the Render log line `security event=login_failed ip=...`.
3. Repeat with `curl -H "X-Forwarded-For: 1.2.3.4" ...`. The logged `ip` must still be **yours**, not `1.2.3.4`.
4. If the logged IP is not yours (e.g. a Cloudflare or internal address), try `TRUSTED_PROXY_HOPS=2`.
Leaving it at `0` on Render makes every visitor share the proxy's IP; the app logs a warning at startup if that happens.

## 3b. After deploying, check

- `https://<api>/docs` and `/openapi.json` return **404** (this is now the way to confirm `ENVIRONMENT=production`;
  `/health` no longer reveals the environment).
- Startup log shows `Schema upgrade applied: users.token_version` etc. (new columns are added automatically; the DB role needs ALTER).
- `curl -sI https://edwise-c2g.pages.dev` shows the CSP/nosniff headers from `public/_headers`.

## 4. What changed

**Identity (batch 1)**
- Roster claim now needs a one-time **claim code** (12 chars, shown once at import, stored only as a salted hash). Failures are
  identical for unknown number / wrong class / wrong code / already claimed. Success is `201 activated` (the old "OTP sent" text was false).
- `POST /auth/change-password`, `POST /auth/logout`; tokens carry a version so logout / password change / admin reset revokes all
  sessions. Refresh tokens now have an absolute cap (`SESSION_MAX_DAYS`, default 14).
- Login/claim/refresh rate limits (per IP, plus short lock-out per IP+username / IP+admission number).
- Admin-created accounts and admin password resets must change password at first sign-in; teachers created with
  `create_user_account` and no password get a random one returned **once**; the `Teacher@123` default is gone.
- Admin guard rails: cannot deactivate self or the last admin; demo accounts protected while `DEMO_MODE=true`.
- Login no longer matches `Student.contact_email` (siblings sharing a parent email). Demo alias only when `DEMO_MODE`.
- Generic auth error text; `WWW-Authenticate`/`Retry-After` headers forwarded.

**Config / deploy (batch 3)**
- No committed secret; production requires a unique 32+ char `SECRET_KEY`, refuses SQLite, known-bad keys, non-HS algorithms.
- CORS limited to `edwise-c2g.pages.dev` (+ previews) and exact origins; no credentials mode; localhost dropped in production.
- Security headers on every response; request-size guard; `/health` minimal.
- Dockerfile: non-root, no build tools in the final image, no `.git/.env/uploads` in the image (`.dockerignore`), seeding only with `DEMO_MODE`.
- Compose: Postgres not published, secrets required from `.env`, backend bound to localhost, nginx unprivileged with auth rate limit.
- `.gitignore` broadened; `.gitleaksignore` for the two historical placeholder findings.

**Uploads / limits (batch 4)**
- 5 MB per file (2 MB CSV), magic-byte check, unguessable stored names, forced `attachment` downloads, exact-match file lookup,
  section check on submissions, no client-set internal `attachment_url`, client-set `datesheet_filename` ignored, audit entry for datesheets.
- Length limits on free-text fields and list sizes (request schemas only, so old rows still load).

**Frontend**
- Refresh URL bug fixed; tokens in `sessionStorage` (old `localStorage` tokens migrated once); real logout call.
- Claim-code field, honest messages, demo logins only when `VITE_SHOW_DEMO=true`.
- Roster page shows the one-time codes (CSV download) and can re-issue them; CSV parser handles quotes/BOM/row cap.
- Uploaded files open through an authenticated download (plain links were rejected by the API); external links shown safely.
- Change-password page + forced redirect; `public/_headers` with a CSP; nginx/Docker updated.

## 5. Behaviour changes people will notice
- Students need a claim code from the school office. **Existing non-demo roster rows have no code** until an admin re-issues one.
- After closing the browser users must sign in again; "sign out" ends every device.
- Teacher creation response contains `initial_password` once; copy it then.
- Exports of codes are CSV: treat the file like a password sheet.
- `get_class_subjects` fallback, student-list scoping, rank/risk labels etc. are unchanged (see below).

## 6. Testing status (please read)
Run here: syntax check of every changed file; undefined-name scan; unit tests of the rate limiter, client-IP logic, claim-code
hashing, upload content checks and the production-config rules (`tests/test_rate_limit.py` and inline checks - all passed).
**Not run here:** the FastAPI app itself, SQLAlchemy queries, pydantic validators, the React build (no FastAPI/SQLAlchemy/pydantic/
node_modules available offline). `tests/test_security_batch.py` exercises those paths end to end - run it first, then click through
login, claim, roster import, change password, file upload/download on a staging copy. `npm run build` must be run once.

## 7. Still open (not in this patch)
1. **Teacher authorization (batch 2):** subject/section scoping for doubts, student list, class reports, declining-performance,
   lesson plan, estimates. Needs your decision: filter by the teacher's own subjects/sections, or limit class-wide views to a class teacher/admin.
2. Students currently see risk labels (simulator, subject diagnostic) and class rank; README/legal text says they do not.
3. Legal/privacy page claims that the code does not support (OTP, immutable audit ledger, inactivity timeout, FERPA/DPDP compliance).
4. Class export / analytics query volume (one-query-per-row), missing DB indexes, Alembic migrations.
5. Uploaded files live on the container disk (lost on redeploy).
6. `react-router-dom` advisory (test a v7 upgrade on a branch), ML metadata labels, `.joblib` handling.
