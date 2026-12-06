# EDWISE patch 4: per-user rate limits + corrected README

Apply after patches 1-3 (`git apply --3way --whitespace=nowarn edwise-security-batch-4.patch`, or unzip over the repo root),
then `python -m pytest tests -q`.

## Per-user rate limits (signed-in users)
Login, claim and refresh were already limited per IP. This adds per-USER budgets, defined in `core/rate_limit.py` and applied with
`dependencies=[Depends(limit_per_user(...))]` (new helper in `api/deps.py`). Over budget -> HTTP 429 with `Retry-After`.

| Budget | Limit | Routes |
|---|---|---|
| `UPLOADS_PER_USER` | 30 / hour | `POST /assignments/{id}/submit-file`, `POST /exams/{id}/datesheet` |
| `EXPORTS_PER_USER` | 20 / 10 min | the three `/reports/...` downloads |
| `SIMULATOR_PER_USER` | 120 / minute | `POST /ml/predict-live` |
| `DOUBTS_PER_USER` | 20 / hour | `POST /doubts` |
| `ANNOUNCEMENTS_PER_USER` | 20 / hour | `POST /announcements` |
| `CSV_IMPORTS_PER_USER` | 20 / hour | marks CSV import - **manual step below** |

Limits are in memory in one process (right for one Render instance; use Redis if you ever run several). A rate-limited call
counts once even if it later fails validation. Change the numbers in `rate_limit.py` if a class legitimately needs more.

### Manual step: `backend/app/api/v1/marks.py` (file was not available)
```python
from backend.app.api.deps import limit_per_user                      # add to the existing deps import
from backend.app.core.rate_limit import CSV_IMPORTS_PER_USER

@router.post("/upload-csv", dependencies=[Depends(limit_per_user(CSV_IMPORTS_PER_USER))])   # was: @router.post("/upload-csv")
```

## README.md replaced with a corrected version
Based on the copy on GitHub dated 2026-11-27: merge it against anything you changed since (`git diff`). Fixed statements:
- `ALLOWED_ORIGINS=https://*.pages.dev` (literal wildcards never matched) -> exact origins + the project regex default.
- "uniform 202 anti-enumeration" -> one-time claim codes. "Docker automatically runs seed_data.py" -> only with `DEMO_MODE=true`.
- "immutable audit ledger" -> append-only in the application, not tamper-proof. Compliance wording replaced by an explicit "demonstration project, not certified" notice.
- Removed the unmeasured "< 1 MB / < 100 ms for 500 students" and the static "55/55 tests" badge (now a CI badge); `/docs` link marked local-only.
- Updated: demo accounts (public, `DEMO_MODE` only, `DEMO-CLAIM`), local setup (`seed_data.py --force`, `create_admin.py`), env-var table, Cloudflare variables,
  test command (`python -m pytest tests`), badge names, concurrency description, and an honest "Known limitations" section.

## Status
Still open: Alembic migrations, `react-router-dom` v7 upgrade, object-storage option for uploads, pickle hash verification.
Testing: compiled and name-scanned here; `tests/test_authorization_scope.py` gained one integration test for the budgets - run the suite.
