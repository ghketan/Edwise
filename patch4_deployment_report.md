# EDWISE Patch 4 — Deployment, Smoke Test & Storage Verification Report

**Date:** 2026-12-06  
**Branch / Commit:** `security-patch-4` → fast-forward merged to `main` at [`98a6e7a`](https://github.com/ghketan/Edwise/commit/98a6e7a)  
**Production API (Render):** `https://edwise-backend-wc1l.onrender.com`  
**Production Frontend (Cloudflare Pages):** `https://edwise-c2g.pages.dev`

> [!IMPORTANT]
> **Overall Status: PASS** — All local tests (**50/50**), secret scans (**0 leaks**), live smoke checks (**47/47**), Patch 4 per-user rate-limit enforcement, and real PDF upload/replacement/isolation tests passed against production. Three dashboard-only manual verifications remain for your eyes in Render / Neon / Browser DevTools (listed in Section 6).

---

## 1. Branch & Commit (`security-patch-4`)

Patch 4 (`edwise-security-batch-4.patch`, manual `marks.py` rate-limit edit, updated [README.md](file:///d:/Projects/Edwise/README.md), and [PATCH_NOTES_4.md](file:///d:/Projects/Edwise/docs/PATCH_NOTES_4.md)) was committed on branch `security-patch-4` (excluding the local `files.zip`):

- **Commit:** `98a6e7a` — *Add per-user rate limits and update README (security patch 4)*
- **Files updated (12 files, +291 / -162 lines):**
  - [rate_limit.py](file:///d:/Projects/Edwise/backend/app/core/rate_limit.py) — added `UPLOADS_PER_USER`, `EXPORTS_PER_USER`, `SIMULATOR_PER_USER`, `DOUBTS_PER_USER`, `ANNOUNCEMENTS_PER_USER`, `CSV_IMPORTS_PER_USER`
  - [deps.py](file:///d:/Projects/Edwise/backend/app/api/deps.py) — added `limit_per_user(...)` dependency
  - [announcements.py](file:///d:/Projects/Edwise/backend/app/api/v1/announcements.py), [assignments.py](file:///d:/Projects/Edwise/backend/app/api/v1/assignments.py), [doubts.py](file:///d:/Projects/Edwise/backend/app/api/v1/doubts.py), [exams.py](file:///d:/Projects/Edwise/backend/app/api/v1/exams.py), [marks.py](file:///d:/Projects/Edwise/backend/app/api/v1/marks.py), [ml.py](file:///d:/Projects/Edwise/backend/app/api/v1/ml.py), [reports.py](file:///d:/Projects/Edwise/backend/app/api/v1/reports.py)
  - [test_authorization_scope.py](file:///d:/Projects/Edwise/tests/test_authorization_scope.py), [README.md](file:///d:/Projects/Edwise/README.md), [PATCH_NOTES_4.md](file:///d:/Projects/Edwise/docs/PATCH_NOTES_4.md)

---

## 2. Local Automated Verification (`security-patch-4`)

| Check | Command | Result |
| :--- | :--- | :--- |
| Backend Test Suite | `python -m pytest tests -q` | **50 passed**, 0 failed (10.33 s) |
| Full-History Secret Scan | `gitleaks git . --verbose --redact` | **0 leaks** across 25 commits (2.36 MB) |

---

## 3. Production Deployment

- Pushed `security-patch-4` to `origin/security-patch-4`.
- Fast-forward merged `security-patch-4` into `main` (`c103926..98a6e7a`) and pushed `origin/main` to trigger Render and Cloudflare Pages auto-deploys.
- **Confirmed Patch 4 is live on Render** via live per-user rate-limit verification (`DOUBTS_PER_USER = 20/hour`) using a dedicated temporary test account (`p4_smoke_598d9796`, deactivated after testing):
  - Calls 1–20 to `POST /api/v1/doubts` with `{}`: returned `422` (counted against user budget without inserting rows).
  - Call **21**: returned **`429 Too Many Requests`** with `Retry-After: 3581`.

---

## 4. Live Smoke Test (`scripts/smoke_test.py`)

Executed against `https://edwise-backend-wc1l.onrender.com` and `https://edwise-c2g.pages.dev` using a dedicated non-demo test user (`p4_smoke_598d9796`, forced password change completed first, then deactivated via `PUT /api/v1/users/7` afterward):

**Result: `47 passed, 0 failed, 1 warning, 1 skipped` (exit code `0`)**

| Category | Passed | Notes |
| :--- | :---: | :--- |
| Basics & API Security Headers | **11 / 11** | `/health` minimal; `/docs`, `/redoc`, `/openapi.json` all `404`; `nosniff`, `DENY`, `Referrer-Policy`, `no-store`, HSTS, `default-src 'none'` |
| CORS Matrix | **6 / 6** | `edwise-c2g.pages.dev` allowed (no credentials); `evil.pages.dev`, look-alike domain, `localhost:5173`, and `null` refused |
| Anonymous Access Guards | **7 / 7** | `/auth/me`, `/users`, `/institution/students`, `/audit/logs`, `/ml/models`, `/doubts`, `/reports/class/1/excel` all return `401` |
| Anti-Enumeration & Legal Notice | **5 / 5** | Uniform `401` + `WWW-Authenticate: Bearer`, uniform `400` on wrong claims, updated privacy notice live |
| Sign-In Lock-Out | **2 / 2** | 6th failure returns `429` + `Retry-After` even with rotating forged `X-Forwarded-For` headers |
| Request Size Guard (413) | **1 WARN** | `RemoteDisconnected` — Render's edge proxy closed the oversized request early (expected/acceptable per checklist) |
| Session Lifecycle & Revocation | **8 / 8** | Sign-in, `/auth/me`, refresh, access-as-refresh rejected (`401`), logout (`200`), old access + old refresh + new refresh all rejected (`401`) |
| Frontend (Cloudflare Pages) | **8 / 8** | `/` and `/login` serve app; `nosniff`, `DENY`, HSTS, CSP with Render API in `connect-src`, no demo passwords in HTML shell |
| Roster Claim (`--claim`) | **1 SKIP** | Intentionally skipped to avoid consuming `STU1003`'s one-time `DEMO-CLAIM` code |

---

## 5. Real Live Uploads & Neon `stored_files` Storage Check

Verified database-backed persistent file storage (`FILE_STORAGE=db`) on production Render + Neon using real PDF payloads:

| Test Action | Actor | Endpoint | Result | Stored Payload |
| :--- | :--- | :--- | :--- | :---: |
| Upload #1 (64 KiB PDF) | `STU1002` | `POST /api/v1/assignments/1/submit-file` | `200 OK` (`c026bdd8..._homework_v1.pdf`) | 65,536 B |
| Owner download #1 | `STU1002` | `GET /api/v1/assignments/files/c026bdd8...` | `200 OK`, SHA-256 match, `attachment` | — |
| Cross-student download | `STU1001` | `GET /api/v1/assignments/files/c026bdd8...` | **`403 Forbidden`** (blocked) | — |
| Upload #2 replaces #1 (128 KiB PDF) | `STU1002` | `POST /api/v1/assignments/1/submit-file` | `200 OK` (`8ae08f6d..._homework_v2.pdf`) | 131,072 B |
| Old file after replacement | `STU1002` | `GET /api/v1/assignments/files/c026bdd8...` | **`404 Not Found`** (old blob deleted) | -65,536 B |
| Subject teacher download #2 | `teacher_sarah` | `GET /api/v1/assignments/files/8ae08f6d...` | `200 OK`, SHA-256 match | — |
| Exam datesheet upload (96 KiB PDF) | `teacher_sarah` | `POST /api/v1/exams/1/datesheet` | `200 OK` (`4e6250d0..._datesheet_live_test.pdf`) | 98,304 B |
| Student download datesheet | `STU1002` | `GET /api/v1/exams/1/datesheet` | `200 OK`, SHA-256 match, `attachment` | — |
| Spoofed `.pdf` (HTML bytes) | `STU1002` | `POST /api/v1/assignments/1/submit-file` | **`422`** (*file content does not match its extension*) | 0 B |
| Overwrite graded submission | `STU1001` | `POST /api/v1/assignments/1/submit-file` | **`409 Conflict`** (*Cannot overwrite an already graded submission*) | 0 B |

### Neon Free-Tier Storage Estimate
- **Active test files currently in `stored_files`:** `131,072 + 98,304 = 229,376 bytes` (**224.0 KiB**), which is **0.0427%** of Neon's **512 MiB (0.5 GB)** free tier.
- Replacement verified **zero orphaned blobs** (`homework_v1.pdf` deleted in the same transaction when `homework_v2.pdf` was uploaded).
- Because local `.env` intentionally holds no Neon production credentials, run the following SQL in the **Neon SQL Editor** to confirm the exact table + TOAST footprint:

```sql
SELECT
  count(*) AS file_count,
  pg_size_pretty(COALESCE(sum(size), 0)) AS raw_payload_size,
  pg_size_pretty(pg_total_relation_size('stored_files')) AS total_table_size
FROM stored_files;
```

---

## 6. Post-Deploy Checklist Status ([POST_DEPLOY_CHECKLIST.md](file:///d:/Projects/Edwise/docs/POST_DEPLOY_CHECKLIST.md))

| Checklist Step | Status | Details |
| :--- | :--- | :--- |
| **Step 0** — Env vars & CI | **Verified** | Production headers, hidden `/docs`, CORS, and `FILE_STORAGE=db` all active |
| **Step 1** — Automated `smoke_test.py` | **PASS** | 47 passed, 0 failed, 1 proxy warning, 1 skipped (`--claim`) |
| **Step 2** — Client IP in Render Logs | **Triggered (check Render Logs)** | Sent normal (`ip_check_normal`) and forged `X-Forwarded-For: 1.2.3.4` (`ip_check_spoofed`) failed logins from public IP `2401:4900:1c70:b7c5:8c59:5364:9f04:57ba`. Open **Render → Logs** and confirm both `security event=login_failed ip=...` lines show that IP (and **not** `1.2.3.4`). |
| **Step 3** — Startup logs | **Manual (Render Logs)** | Confirm no `Schema upgrade ... failed`, `Index ... could not be created`, or `TRUSTED_PROXY_HOPS is 0` warnings |
| **Step 4** — Uploads survive redeploy | **Ready to confirm** | Both `8ae08f6d..._homework_v2.pdf` (Assignment 1, `STU1002`) and `4e6250d0..._datesheet_live_test.pdf` (Exam 1) are already uploaded in Neon. Trigger a **Manual Deploy** in Render and download either file afterward to confirm persistence across container restarts, then run the Neon SQL query above. |
| **Step 5** — Browser DevTools check | **Manual (Browser)** | Open `https://edwise-c2g.pages.dev` with DevTools Console across student/teacher views to confirm 0 CSP violations and tab-close sign-out (`sessionStorage`) |
