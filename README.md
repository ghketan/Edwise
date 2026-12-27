# EDWISE — Learning Analytics & Academic Intelligence Platform

> **Using real records?** Start with the [school release runbook](docs/SCHOOL_RELEASE.md) and [migration guide](docs/MIGRATIONS.md). School mode requires staff MFA and disables predictive features. Keep the public demo separate.

[![Python](https://img.shields.io/badge/Python-3.12-blue.svg?logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18-61DAFB.svg?logo=react&logoColor=black)](https://react.dev)
[![Vite](https://img.shields.io/badge/Vite-5.0+-646CFF.svg?logo=vite&logoColor=white)](https://vitejs.dev)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind-3.4-38B2AC.svg?logo=tailwind-css&logoColor=white)](https://tailwindcss.com)
[![Scikit-Learn](https://img.shields.io/badge/Scikit--Learn-1.5+-F7931E.svg?logo=scikit-learn&logoColor=white)](https://scikit-learn.org)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-336791.svg?logo=postgresql&logoColor=white)](https://postgresql.org)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-edwise--c2g.pages.dev-success.svg?logo=cloudflare-pages&logoColor=white)](https://edwise-c2g.pages.dev)
[![CI](https://github.com/ghketan/Edwise/actions/workflows/security.yml/badge.svg)](https://github.com/ghketan/Edwise/actions/workflows/security.yml)

> 🌐 **Live demo (synthetic data only):** [https://edwise-c2g.pages.dev](https://edwise-c2g.pages.dev)
> 🩺 **Backend health check:** [https://edwise-backend-wc1l.onrender.com/health](https://edwise-backend-wc1l.onrender.com/health)
> 📖 **API documentation:** the interactive Swagger UI is available locally at `http://localhost:8000/docs`. It is
> deliberately disabled on the production server (`ENVIRONMENT=production`).

A student–teacher management and learning-analytics platform built with **FastAPI**, **SQLAlchemy**, **scikit-learn**
and **React 18 + Tailwind CSS**. It tracks attendance, marks, assignments and doubts, produces cautious, explainable
performance estimates for teachers, and is designed to run on a small free-tier stack (512 MB container).

> ⚠️ **Status: demonstration project.** EDWISE has not been audited or certified under any privacy law or education
> regulation, and its machine-learning models are trained on **synthetic data**, so their accuracy on real students is
> unknown. Anyone who deploys it with real student data is responsible for their own legal and security review.

---

## 🌟 Key Features

### 👨‍💼 Administrator workspace
- **Institutional setup:** academic sessions, classes, sections, subjects, teachers and teacher assignments.
- **Model registry:** live switcher between Linear Regression, Random Forest and HistGradientBoosting with the stored
  metrics ($R^2$, MAE, RMSE, cross-validation). The metrics come from a synthetic dataset and describe the data
  generator, not real-world accuracy.
- **Audit trail:** append-only log of changes to marks, attendance, enrollments, accounts, teacher assignments and report
  exports, with before/after values and the reason where one is required. It is append-only *inside the application*; it
  is not cryptographically sealed.
- **Users and roster:** roster import, account status, administrator password resets, and **one-time claim codes** for
  student self-registration (shown once, stored only as a salted hash, re-issuable per class).

### 👩‍🏫 Teacher workspace
- **Scoped access:** a teacher sees only students in the **classes and sections** they are assigned to, and only the marks,
  attendance, assignments and doubts of the **subjects** they teach. Contact details are never shown to teachers.
- **Attendance:** real-time ledger (present / absent / late / excused). Teachers can record or correct up to 14 days back;
  changing a record older than 2 days needs a written reason.
- **Marks:** score boundary validation, blank vs. zero kept distinct, and a mandatory reason for changing an existing mark
  or an already-given grade.
- **Homework and submissions:** assignments with deadlines, submissions as text, link or uploaded PDF/image/document
  (stored in the database), and grading with feedback.
- **Exports:** class and student reports in Excel (`.xlsx`) and PDF, limited to the teacher's own sections and subjects.
- **Early-support aids:** performance estimates, rule-based recommendations, declining-performance list and a
  rule-based remedial lesson plan (advisory only; never an automated decision).

### 🧑‍🎓 Student workspace
- **Personal dashboard:** own attendance, marks, subject trends and teacher feedback.
- **No stigma by design:** risk labels, risk estimates and class rank are **not** shown to students. Badges and the
  subject view use only the student's own results.
- **"What-if" simulator:** sliders to see how study habits could change a projected score (numbers only, no risk label).
- **Achievement badges:** High Achiever, Attendance Champ, Subject Ace, All-Rounder and Active Learner, computed from the
  student's own data.
- **Homework portal:** submit text, a link, or an uploaded file; files are checked for type and size and stored safely.

---

## 🏛️ System Architecture

```mermaid
flowchart TD
    User([Browser Client]) --> CDN[Cloudflare Pages CDN]
    CDN --> SPA[React 18 + Vite SPA]
    SPA -->|HTTPS / REST API| API[FastAPI Application]

    subgraph "Backend container (512 MB RAM)"
        API --> Auth[JWT auth, token revocation, rate limits, RBAC + teacher scope]
        API --> Slots[Bounded concurrency slots with timeouts]
        Slots --> ML[ML engine - HistGradientBoosting / Random Forest]
        Slots --> Reports[Streaming reports - OpenPyXL / ReportLab]
        API --> Pool[SQLAlchemy pool: size 3, overflow 2]
    end

    Pool --> DB[(PostgreSQL: data + uploaded files)]
```

---

## ⚡ Memory profiling & optimization (512 MB container)

To avoid Out-Of-Memory crashes on free-tier platforms (such as Render's 512 MB tier) the backend was profiled and tuned.

### 1. HistGradientBoosting instead of XGBoost

XGBoost's OpenMP runtime added an unshared **~130 MB** of resident memory, so the boosting model was ported to scikit-learn's
`HistGradientBoostingRegressor`. Both were compared on identical 5-fold splits ($N=400$, `random_seed=42`):

| Evaluation metric                | XGBoost        | HistGradientBoosting | Delta          |
| -------------------------------- | -------------- | -------------------- | -------------- |
| **$R^2$ score**                  | 0.7950         | 0.7897               | **-0.0053**    |
| **5-fold CV mean $R^2$**         | 0.7921         | 0.7875               | **-0.0046**    |
| **Mean absolute error (MAE)**    | 5.936          | 6.088                | **+0.152**     |
| **Root mean squared error**      | 7.538          | 7.636                | **+0.098**     |
| **Classification accuracy / F1** | 90.50% / 0.814 | 90.50% / 0.814       | **0.0000**     |
| **Classification ROC AUC**       | 0.9443         | 0.9515               | **+0.0072**    |
| **5-fold training latency**      | 1,996 ms       | 454 ms               | **-1,542 ms**  |
| **Process RSS memory delta**     | **+129.54 MB** | **+0.55 MB**         | **-128.99 MB** |

> The figures come from a **synthetic dataset** (the target is a formula of the same features) and in-process tests. They show
> that the two models are practically interchangeable *on that data* and that HistGradientBoosting is much lighter. They say
> nothing about accuracy on real students. Peak RSS under 16 concurrent mixed operations was measured at about 223 MB before the
> later security work (database-stored uploads, rate limiting); re-measure on the deployed instance.

### 2. Optimizations applied
- **Bounded concurrency:** at most two report exports run at once (`threading.BoundedSemaphore`, 20 s wait, then a clear
  `503`); at most two simulator calls (`asyncio.Semaphore`, 10 s wait). Blocking work runs in the thread pool, not on the event loop.
- **Float32 vectorised inference:** contiguous NumPy vectors instead of per-request Pandas DataFrames.
- **Tree pruning and compression:** Random Forest reduced from 120 trees / depth 12 to 40 trees / depth 6 with
  `joblib.dump(..., compress=3)`; the artifact shrank from 3.84 MB to about 90 KB.
- **Cheaper exports:** class-wide figures are computed once per export instead of once per student, and streamed through
  `io.BytesIO`. (An earlier "under 1 MB and 100 ms for 500 students" figure was never measured at that size and has been removed.)
- **Container and pool tuning:** `MALLOC_ARENA_MAX=2` against heap fragmentation; PostgreSQL pool of 3 + 2 overflow with
  connection recycling suited to Neon's idle suspension.

---

## 🚀 Local development setup

### Prerequisites
- **Python 3.12+**, **Node.js 24 LTS (24.15.0 or later)** with npm, **Git**

Pillow temporarily builds from a pinned upstream security fix. For a native Python install, follow Pillow's platform-specific source build instructions. The Docker stack installs the build dependencies automatically. [Pillow source build instructions](https://pillow.readthedocs.io/en/latest/installation/building-from-source.html)

### 1. Clone
```bash
git clone https://github.com/ghketan/Edwise.git
cd Edwise
```

### 2. Backend
```bash
python -m venv venv
# Windows: venv\Scripts\activate      Linux/macOS: source venv/bin/activate
pip install -r backend/requirements-dev.txt

cp .env.example .env            # optional: in development a random SECRET_KEY is generated if left empty

# Seed the public demo accounts (local development only; the seed is skipped unless DEMO_MODE=true or --force is given)
python -m backend.seed_data --force

uvicorn backend.app.main:app --reload --port 8000
```
- Swagger UI: <http://localhost:8000/docs>   ·   Health: <http://localhost:8000/health>
- For a real (non-demo) installation create the first administrator instead of seeding demo accounts:
  [follow the school bootstrap and MFA procedure](docs/SCHOOL_RELEASE.md).

### 3. Frontend
```bash
cd frontend
npm ci
npm run dev          # Vite dev server on http://localhost:5173, proxies /api to http://localhost:8000
```

---

## 🔑 Demo accounts (public, synthetic data)

These accounts exist **only when `DEMO_MODE=true`** and their passwords are public. They are meant for trying the application
at **[https://edwise-c2g.pages.dev](https://edwise-c2g.pages.dev)**. Never enable `DEMO_MODE` with real student data.

| Role              | Username        | Password      | Purpose                                                  |
| ----------------- | --------------- | ------------- | -------------------------------------------------------- |
| **Administrator** | `admin`         | `Admin@123`   | Institution setup, audit log, model registry             |
| **Teacher**       | `teacher_sarah` | `Teacher@123` | Mathematics teacher (Class 10-A, 10-B)                   |
| **Teacher**       | `teacher_alan`  | `Teacher@123` | Science teacher (Class 10-A, 11-A)                       |
| **Student**       | `STU1001`       | `Student@123` | Alex Carter (evaluated coursework)                       |
| **Student**       | `STU1002`       | `Student@123` | Priya Sharma (evaluated coursework)                      |
| **Unclaimed**     | `STU1003`–`1006`| claim code `DEMO-CLAIM` | Try the roster claim: pick the class, enter the admission number and the code |

While `DEMO_MODE=true` these shared accounts are protected: their passwords and status cannot be changed, and signing out of
them does not revoke other visitors' sessions.

---

## 🧪 Testing & verification

```bash
python -m pytest tests -q
python -m pytest backend/tests -q
npm --prefix frontend test
npm --prefix frontend run build
```
The suite covers sign-in, lock-out, token revocation and logout, forced password change, roster claim codes, teacher
section/subject scoping, student PII, file upload/download, CORS and security headers, and an **endpoint inventory** that
fails if any `/api/v1` route is reachable without authentication or accepts the wrong role. The same checks run in CI
(`.github/workflows/security.yml`) together with `pip-audit`, `bandit`, `npm audit`, a production build and a secret scan.

For the synthetic public demo, run the smoke test and the manual checklist after deployment.
```bash
python scripts/smoke_test.py --api https://<api-host> --frontend https://<frontend-host>
```
See [`docs/POST_DEPLOY_CHECKLIST.md`](docs/POST_DEPLOY_CHECKLIST.md).

---

## 🌐 Public demo deployment

This section applies only to the isolated public demo with synthetic records. Use the [school release runbook](docs/SCHOOL_RELEASE.md) for a real deployment.

Demo stack using **Neon** (PostgreSQL), **Render** (Docker web service, 512 MB) and **Cloudflare Pages** (frontend).

### 1. Database (Neon)
Create a database and copy the connection string (`postgresql://<user>:<password>@<host>/<db>?sslmode=require`).
The application refuses to start on SQLite in production.

### 2. Backend on Render
Create a **Web Service** from the repository using the **Docker** runtime (the root `Dockerfile`) and set:

| Variable | Value |
| --- | --- |
| `ENVIRONMENT` | `production` (disables `/docs`, enables strict settings and HSTS) |
| `SECRET_KEY` | a unique random value, 32+ characters: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `DATABASE_URL` | the Neon connection string |
| `TRUSTED_PROXY_HOPS` | `2` on Render (Cloudflare edge + Render ingress); `1` behind the bundled nginx; verify the logged client IP (see the checklist) |
| `DEMO_MODE` | `true` **only** for the public demo; unset for real use |
| `FILE_STORAGE` | `db` (default: uploads are kept in PostgreSQL and survive redeploys) |
| `ALLOWED_ORIGINS` | optional exact extra origins (comma-separated); the Cloudflare project is allowed by default |

On start-up the application creates missing tables, adds any missing columns and indexes (a stop-gap until Alembic is
introduced), and — only when `DEMO_MODE=true` — seeds the demo data. Secrets are never committed: the application refuses to
start in production with a missing, short or publicly known `SECRET_KEY`.

### 3. Frontend on Cloudflare Pages
- Framework preset `Vite`, root directory `frontend`, build command `npm run build`, output directory `dist`.
- Environment variables: `VITE_API_URL=https://<render-host>/api/v1`; for the demo only `VITE_SHOW_DEMO=true`;
  optional `VITE_IDLE_MINUTES` (default 30; `0` disables the idle sign-out).
- `frontend/public/_redirects` provides SPA routing and `frontend/public/_headers` sets the security headers and a
  Content-Security-Policy. The build adds the HTTPS origin from `VITE_API_URL` to `connect-src`.

---

## 🛡️ Security & privacy safeguards

- **Student claim codes:** a student account can only be created with the admission number, class **and** a one-time claim
  code issued by the school. Every failed attempt gets the same message and repeated failures are temporarily blocked.
- **Authentication:** bcrypt password hashes, JWT access (60 min) and refresh tokens, logout / password change / admin reset
  revoke every session of the account, refresh sessions end after 14 days, sign-in lock-out and per-IP rate limits, per-user
  limits on uploads, exports, the simulator and posting, tokens in `sessionStorage`, optional idle sign-out.
- **Authorization:** role checks plus object-level scoping: teachers are limited to their classes, sections and subjects;
  students see only their own records; teachers never receive contact details. Out-of-scope access returns `404`.
- **No student stigma:** ML risk estimates, risk labels and rankings are never sent to or shown on student accounts.
- **Safe estimates:** at least 2 evaluated exams are required before an estimate is produced; otherwise the API returns
  `not_enough_data`. Estimates are advisory prompts for a teacher, never decisions.
- **Uploads:** 5 MB cap, extension allow-list plus content (magic-byte) check, unguessable stored names, authenticated
  attachment-only downloads, files stored in the database.
- **Injection and headers:** Excel formula escaping, XML escaping in PDFs, strict CORS (no wildcard origins, no cookies),
  security headers and a CSP, request-size guard, generic error messages.
- **Audited changes:** edits to marks, grades, attendance, accounts and roster actions are logged with a reason where required.

### Known limitations
- Predictive models use synthetic data and are disabled in school mode.
- The default in-memory rate limiter applies to one process. School Compose uses shared PostgreSQL limits.
- The audit log is append-only in the application but not tamper-proof against someone with direct database access.
- Sessions use a shared HS256 secret; rotating `SECRET_KEY` signs everyone out.
- School startup requires a verified Alembic revision. Development and demo can use legacy initialization.
- Size hosting for the peak school day and include database-backed uploads in recovery and storage estimates.

---

## 📜 License

This project is open-source and available under the [MIT License](https://github.com/ghketan/Edwise/blob/main/LICENSE).
