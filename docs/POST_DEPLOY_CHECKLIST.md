# EDWISE public demo post-deploy checklist

This checklist assumes synthetic data and the demo hosts. For a school use the [school release runbook](SCHOOL_RELEASE.md). Keep school credentials out of the demo and smoke-test commands.

Run after every deploy that touches the backend, the headers or the auth code. About 15 minutes.

## 0. Before deploying
- Render env: `ENVIRONMENT=production`, `SECRET_KEY` (new, 32+ chars), `DATABASE_URL` (Neon, `sslmode=require`),
  `TRUSTED_PROXY_HOPS=2` (Render sits behind Cloudflare, so two proxies; measured on the live service), `DEMO_MODE=true` for the public demo only, optional `FILE_STORAGE=db` (default).
- Cloudflare Pages env: `VITE_API_URL=https://<api>/api/v1`, `VITE_SHOW_DEMO=true` for the demo site only.
- Check all release jobs on the exact commit being deployed.

## 1. Automated checks (2 minutes)

```
python scripts/smoke_test.py \
  --api https://edwise-backend-wc1l.onrender.com \
  --frontend https://edwise-c2g.pages.dev \
  --username <dedicated-test-user> --password <its-password>
```

- The first request may take up to a minute while the free Render service wakes up; the script waits.
- `--username/--password` must be a **dedicated test account** (create one in Admin -> Users, sign in once to replace
  its password, then use it here). Shared demo accounts are exempt from logout revocation on purpose, so they would "fail".
- `--full-claim-test --admin-username <admin> --admin-password <pw>` runs the whole claim chain **without touching the
  demo codes**: the admin imports a throw-away student, the script claims it with the issued code, signs in and
  deactivates it again. It leaves one inactive user and one roster row named `SMOKE<hex>` (the API cannot delete them).
- `--claim STU1003:<class id>:DEMO-CLAIM:<new password>` tests the roster claim with a demo code but **uses it up**
  (a claimed student cannot be re-claimed; prefer `--full-claim-test`).
- The lock-out test uses a made-up username, so no real account is ever locked. Running the script several times in a row
  can trip the per-IP limits (it then reports a WARN, not a FAIL; wait 15 minutes).
- Exit code 0 = no FAIL. Anything FAIL: see the table at the bottom.

## 2. Is the client IP correct? (once, then after any proxy/CDN change)
The script cannot see server logs, so this is manual:
1. `curl ifconfig.me` -> note your public IP.
2. Make one failed sign-in from that machine, then open the Render log and find `security event=login_failed ip=...`.
3. The logged `ip` must be yours.
   - Using IPv6? The log shows your full address, but the limits count the whole `/64` prefix as one client (a single IPv6
     connection controls billions of addresses), so rotating addresses does not reset a lock-out.
4. Repeat with `curl -s -X POST <api>/api/v1/auth/login -H "Content-Type: application/json" -H "X-Forwarded-For: 1.2.3.4" -d '{"username":"x","password":"y"}'`
   - the logged `ip` must **still be yours**, not `1.2.3.4`.
5. The same log line also prints `xff="..."`, the raw header as the app received it, e.g. `xff="1.2.3.4, <your IP>, <Cloudflare IP>"`.
   Your IP must be the **second from the right** when `TRUSTED_PROXY_HOPS=2` (the last entry is the Cloudflare edge). If the
   chain ever has a different length (Render changes its setup), the count here is the number to use.
6. Wrong (a Cloudflare/internal address, or `1.2.3.4`)? Adjust `TRUSTED_PROXY_HOPS` to match the `xff` entry that is YOUR address
   (counting from the right), redeploy, repeat.
   With `0` every visitor shares the proxy's address, so one person's failed sign-ins lock out everyone.

## 3. Startup log (Render -> Logs, right after the deploy)
- `Schema upgrade applied: users.token_version`, `users.must_change_password`, `students.claim_code_hash` (first deploy only).
- No `Schema upgrade ... failed` or `Index ... could not be created` lines (if present: the Neon role lacks ALTER/CREATE INDEX).
- No warning `TRUSTED_PROXY_HOPS is 0 in production`, and no `DEMO_MODE is ON in production` unless this is the demo.

## 4. Uploaded files survive a redeploy (the most important manual test)
1. Sign in as a demo student, submit a small PDF to an assignment, open it from "Download uploaded file".
2. Trigger **Manual Deploy** on Render (or let the free service idle until it sleeps, then wake it).
3. Download the same file again: it must still be there.
4. Storage use: `SELECT pg_size_pretty(sum(size)) FROM stored_files;` (Neon free tier = 0.5 GB; lower `MAX_UPLOAD_BYTES` if it grows).

## 5. Browser check (3 minutes)
- Open the site with DevTools -> Console. No `Content Security Policy` violations while you sign in, open a student page and a
  teacher page. If there are: change the header to `Content-Security-Policy-Report-Only` in `frontend/public/_headers`, fix the
  list, switch back.
- Sign in, close the tab, reopen: you must be signed out (tokens live in sessionStorage).
- Sign out in one tab; an already-open second tab's next request must send you to the login page.

## 6. Roll-back
- Frontend: Cloudflare Pages -> Deployments -> "Rollback" to the previous build.
- Verify [schema and access compatibility](MIGRATIONS.md) on an isolated copy before switching back to the previous backend.
- A leaked or doubted `SECRET_KEY`: set a new value and redeploy (everyone is signed out once).

## If the smoke test reports a FAIL
| Failing check | Most likely cause |
|---|---|
| `/docs` hidden / `/health` reveals nothing else | `ENVIRONMENT` is not `production` on Render, or an old build is still live |
| CORS refuses/accepts the wrong origin | `CORS_ALLOW_ORIGIN_REGEX` / `ALLOWED_ORIGINS` overridden on Render; the Pages project slug changed |
| Frontend CSP missing | `public/_headers` not in the build output (`dist/_headers`), or the Pages build used an old commit |
| CSP missing the API host | `connect-src` in `_headers` still has the old Render hostname |
| Lock-out FAILS (the script prints which case) | `TRUSTED_PROXY_HOPS` too LOW: the app keys on a rotating CDN address (Render: use 2). Or too HIGH: it keys on an entry the client can forge |
| OLD token still works after logout | you used a shared demo account (exempt), or the `token_version` column was not added |
| Claim returns 400 for the right code | the roster row has no claim code (re-issue from the roster page) or the class id is wrong |
| 413 announced-body check is a WARN | the hosting edge closed the connection first (normal on Render). The second probe (a real 8 MB + 1 KB body) must PASS; if it is also a WARN the app's own guard is unconfirmed |
