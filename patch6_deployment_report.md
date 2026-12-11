# EDWISE Patch 6 — Deployment & Post-Deploy Effects Report

**Date:** 2026-12-11  
**Branch / Commit:** `main` at [`87949dd`](https://github.com/ghketan/Edwise/commit/87949dd) (*Correct Render proxy-hop handling*)  
**Production API (Render):** `https://edwise-backend-wc1l.onrender.com`  
**Production Frontend (Cloudflare Pages):** `https://edwise-c2g.pages.dev`

> [!IMPORTANT]
> **Overall Status: PASS (Automated Checks)** — Local unit/security tests (**52/52**) and **two consecutive** live production smoke runs (**39/39 each, 0 failed, 0 warnings**) passed, including the stricter dual-probe sign-in lock-out verification (`plain` + rotating forged `X-Forwarded-For`). Authoritative confirmation of the exact logged `ip=` and `xff="..."` chain still requires a quick visual check in **Render → Logs** (Section 5).

---

## 1. Summary of Effects After Patch 6 Deployment

Patch 6 corrects Render's reverse-proxy hop count from `1` to `2` (Cloudflare edge + Render ingress), adds sanitized `X-Forwarded-For` (`xff="..."`) logging on security events, and upgrades the smoke test lock-out check to diagnose misconfigured hop counts.

| Area | Before Patch 6 (`TRUSTED_PROXY_HOPS=1`) | After Patch 6 (`TRUSTED_PROXY_HOPS=2` + Code Deploy) |
| :--- | :--- | :--- |
| **Client IP extraction on Render** | Read the right-most `X-Forwarded-For` entry (a **Cloudflare edge IP**), not the visitor's real IP. | Reads the **second entry from the right** (`<real client IP>`), skipping Render's ingress and Cloudflare's edge proxy. |
| **Sign-in lock-out reliability** | Unreliable — because Cloudflare edge IPs rotate between requests, the 5-failure per-IP/pair lock-out could fail intermittently or be dodged across requests. | **Consistent `429 Too Many Requests`** on the 6th failed attempt across consecutive runs, both with and without rotating forged `X-Forwarded-For` headers. |
| **Collateral lock-out risk** | Unrelated users sharing a Cloudflare edge IP shared the same rate-limit bucket, risking false lock-outs. | Each visitor (or IPv6 `/64` subnet) is isolated into their own rate-limit bucket. |
| **Spoofing resistance** | Client-supplied `X-Forwarded-For` headers were ignored, but keying was unstable due to hop count being too low. | Client-forged `X-Forwarded-For` headers still cannot bypass lock-outs (verified by the forged probe returning `429` on attempt 6). |
| **Security log observability** | `login_failed`, `claim_failed`, `password_change_failed`, and `rate_limited` logged `ip=...` only — no visibility into the upstream proxy chain. | Every one of those 4 security events now logs sanitized `xff="..."` (IP-list characters only, capped at 200 chars, safe against CRLF/log injection), allowing immediate proxy-chain verification from a single log line. |
| **Smoke test diagnostics** | Single forged probe could not distinguish "hop count too low" from "hop count too high". | Runs both **plain** and **forged** 6-attempt probes and explicitly diagnoses too-low (both fail), too-high (only forged fails), or healthy (both pass). |
| **Database / Frontend impact** | — | **Zero schema changes**, **zero frontend bundle changes**, **no user session disruption** beyond normal container restart. |

---

## 2. Commit & Deployed Files (`87949dd`)

- **Commit:** `87949dd` — *Correct Render proxy-hop handling* (`main`, synced with `origin/main`)
- **Code & Test Changes (11 patch files, `+126 / -32` lines):**
  - [rate_limit.py](file:///d:/Projects/Edwise/backend/app/core/rate_limit.py) — added `sanitize_forwarded_for()` allow-list sanitizer for safe `xff` logging
  - [auth.py](file:///d:/Projects/Edwise/backend/app/api/v1/auth.py) — attached `xff=...` to `login_failed`, `claim_failed`, and `password_change_failed` events
  - [auth_service.py](file:///d:/Projects/Edwise/backend/app/services/auth_service.py) — quoted `extra` log values containing spaces or commas in `log_security_event()`
  - [main.py](file:///d:/Projects/Edwise/backend/app/main.py) — attached `xff="..."` to `rate_limited` (`429`) security warnings
  - [config.py](file:///d:/Projects/Edwise/backend/app/core/config.py) — documented per-platform `TRUSTED_PROXY_HOPS` values (`2` Render, `1` bundled nginx, `0` direct/local)
  - [smoke_test.py](file:///d:/Projects/Edwise/scripts/smoke_test.py) — upgraded `check_lockout()` to dual plain + forged probe diagnostics
  - [test_rate_limit.py](file:///d:/Projects/Edwise/tests/test_rate_limit.py) — added `test_forwarded_for_is_safe_to_log()`
  - [PATCH_NOTES_6.md](file:///d:/Projects/Edwise/docs/PATCH_NOTES_6.md), [POST_DEPLOY_CHECKLIST.md](file:///d:/Projects/Edwise/docs/POST_DEPLOY_CHECKLIST.md), [README.md](file:///d:/Projects/Edwise/README.md), [.env.example](file:///d:/Projects/Edwise/.env.example)
- **Repo hygiene note:** `files.zip` (`8,713 B → 54,279 B`) was also included in commit `87949dd`. It has no runtime effect, though removing tracked zip archives in a follow-up cleanup commit is recommended.

---

## 3. Local Automated Verification

| Check | Command | Result |
| :--- | :--- | :--- |
| Security & Auth Test Suite | `python -m pytest tests -q` | **52 passed**, 0 failed (`25.29 s`, 1 Starlette deprecation warning on `HTTP_413_REQUEST_ENTITY_TOO_LARGE`) |
| New `xff` Log-Sanitizer Unit Test | `tests/test_rate_limit.py::test_forwarded_for_is_safe_to_log` | **PASS** (empty/None, IPv4/IPv6 lists, CRLF/quote/HTML stripping, 200-char truncation) |

---

## 4. Live Production Smoke Test Results (2 Consecutive Runs)

Command executed twice back-to-back against `https://edwise-backend-wc1l.onrender.com` and `https://edwise-c2g.pages.dev`:

```bash
python scripts/smoke_test.py \
  --api https://edwise-backend-wc1l.onrender.com \
  --frontend https://edwise-c2g.pages.dev \
  --skip-413
```

| Run | Duration | Summary | Sign-In Lock-Out (Plain + Forged) |
| :--- | :---: | :--- | :--- |
| **Run #1** (cold start wake-up) | `1m 10s` | **39 passed, 0 failed, 0 warnings, 4 skipped** (exit `0`) | **PASS** — 6th attempt `429` + `Retry-After` on both plain and forged probes |
| **Run #2** (warm instance) | `27s` | **39 passed, 0 failed, 0 warnings, 4 skipped** (exit `0`) | **PASS** — 6th attempt `429` + `Retry-After` on both plain and forged probes |

### Category Breakdown (Identical Across Both Runs)

| Category | Result | Verified Behaviour |
| :--- | :---: | :--- |
| Basics & API Security Headers | **11 / 11 PASS** | `/health` minimal; `/docs`, `/redoc`, `/openapi.json` hidden (`404`); `nosniff`, `DENY`, `Referrer-Policy`, `no-store`, HSTS, `default-src 'none'` |
| CORS Matrix | **6 / 6 PASS** | `edwise-c2g.pages.dev` allowed (no credentials); `evil.pages.dev`, look-alike subdomain, `localhost:5173`, and `null` refused |
| Anonymous Access Guards | **7 / 7 PASS** | `/auth/me`, `/users`, `/institution/students`, `/audit/logs`, `/ml/models`, `/doubts`, `/reports/class/1/excel` all require sign-in (`401`) |
| Error Messages & Privacy Notice | **5 / 5 PASS** | Uniform `401` + `WWW-Authenticate: Bearer`, uniform `400` on wrong claims, updated privacy notice live |
| **Sign-In Lock-Out (Patch 6 Focus)** | **2 / 2 PASS** | Both plain and rotating forged `X-Forwarded-For` probes hit `429` on attempt 6 with `Retry-After` on every run |
| Frontend (Cloudflare Pages) | **8 / 8 PASS** | `/` and `/login` serve app; `nosniff`, `DENY`, HSTS, CSP with Render API in `connect-src`, no demo passwords in HTML shell |
| Skipped Optional Probes | **4 SKIP** | `--skip-413` (per Patch 6 instructions), plus optional `--username`/`--password`, `--claim`, and `--full-claim-test` flags not supplied |

---

## 5. Step 2 Diagnostic Probes Triggered (For Render Logs Verification)

As noted by `scripts/smoke_test.py` and [PATCH_NOTES_6.md](file:///d:/Projects/Edwise/docs/PATCH_NOTES_6.md), passing the external lock-out probe confirms consistent, non-spoofable keying, while **Render → Logs** is the authoritative check that the logged `ip=` is your actual address.

Two diagnostic failed sign-ins were sent right after Run #1 from this machine:

| UTC Timestamp | Probe Username | Sent `X-Forwarded-For` | HTTP Response |
| :--- | :--- | :--- | :---: |
| `2026-12-11T14:41:24Z` | `patch6_ip_plain` | *(none)* | `401 Unauthorized` |
| `2026-12-11T14:41:26Z` | `patch6_ip_forged` | `1.2.3.4` | `401 Unauthorized` |

- **Observed Client Public Addresses at Probe Time:**
  - IPv6: `2401:4900:1c6e:e2f4:51c5:b851:a1e6:36ae`
  - IPv4: `223.178.210.126`
- **What to confirm in Render → Logs (around `14:41:24Z–14:41:26Z`):**
  1. Both `security event=login_failed` lines show `ip=` matching your real public address above (and **not** `1.2.3.4` or a Cloudflare edge IP).
  2. The second line (`patch6_ip_forged`) shows `xff="1.2.3.4, <your IP>, <Cloudflare IP>"` — confirming `<your IP>` sits **second from the right** (`TRUSTED_PROXY_HOPS=2`).

---

## 6. Remaining Open Items (From Patch 6 Notes & Checklist)

- **Manual Dashboard / Browser Checks (unchanged from Patch 5/6 notes):**
  - Render Logs check for the two `14:41:24Z` / `14:41:26Z` `xff="..."` entries above (Checklist Step 2).
  - Render Startup-log check confirming no `Schema upgrade ... failed`, `Index ... could not be created`, or `TRUSTED_PROXY_HOPS is 0` warnings (Checklist Step 3).
  - Upload persistence across a Render redeploy (Checklist Step 4).
  - Browser DevTools check on `https://edwise-c2g.pages.dev` for 0 CSP violations and tab-close sign-out (Checklist Step 5).
- **Future Engineering Backlog (per [PATCH_NOTES_6.md](file:///d:/Projects/Edwise/docs/PATCH_NOTES_6.md)):**
  - Alembic migrations, `react-router-dom` v7 upgrade, optional external object storage, and hash verification for ML model files.
  - Optional cleanup: remove tracked `files.zip` from git and update `HTTP_413_REQUEST_ENTITY_TOO_LARGE` → `HTTP_413_CONTENT_TOO_LARGE` in [uploads.py](file:///d:/Projects/Edwise/backend/app/core/uploads.py#L44).
