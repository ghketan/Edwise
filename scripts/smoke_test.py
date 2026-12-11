#!/usr/bin/env python3
"""
EDWISE post-deploy smoke test. Standard library only; run it from any machine after a deploy.

    python scripts/smoke_test.py \
        --api https://edwise-backend-wc1l.onrender.com \
        --frontend https://edwise-c2g.pages.dev

Optional, for the checks that need an account:

    --username USER --password PASS      sign-in, refresh and LOGOUT-REVOCATION test. Use a dedicated test account,
                                         NOT a shared demo account (sign-out deliberately does not revoke those).
    --claim ADMISSION:CLASS_ID:CODE:NEWPASSWORD
                                         roster-claim test, e.g. STU1003:1:DEMO-CLAIM:Smoke-Test-Pw-123.
                                         This CONSUMES the claim code (it can only be claimed once).
    --full-claim-test --admin-username A --admin-password P [--class-id N]
                                         end-to-end claim chain WITHOUT touching the demo codes: an administrator
                                         imports a throw-away student, the script claims it with the issued code,
                                         signs in, then deactivates the account. Leaves one inactive user and one
                                         roster row named SMOKE<hex> behind (they cannot be deleted through the API).

Options: --skip-lockout, --skip-413, --timeout SECONDS.   Exit code 0 = no FAIL, 1 = at least one FAIL.

What it can NOT confirm from outside (see docs/POST_DEPLOY_CHECKLIST.md): that TRUSTED_PROXY_HOPS is exactly right,
that uploaded files survive a redeploy, and that the schema upgrade lines appear in the server log.
"""
import argparse
import http.client
import json
import secrets
import sys
import time
from urllib.parse import urlparse

RESULTS = {"PASS": 0, "FAIL": 0, "WARN": 0, "SKIP": 0}
FAILURES = []


def record(status: str, name: str, detail: str = "") -> None:
    RESULTS[status] += 1
    if status == "FAIL":
        FAILURES.append(name)
    line = f"[{status:<4}] {name}"
    if detail:
        line += f"  - {detail}"
    print(line, flush=True)


def check(ok: bool, name: str, detail_if_fail: str = "") -> bool:
    record("PASS" if ok else "FAIL", name, "" if ok else detail_if_fail)
    return ok


def request(method, url, headers=None, body=None, timeout=60, declared_length=None, raw_body=None):
    """Return (status, lower-cased headers, body bytes). No redirects are followed."""
    u = urlparse(url)
    conn_cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(u.netloc, timeout=timeout)
    path = (u.path or "/") + (("?" + u.query) if u.query else "")
    hdrs = dict(headers or {})
    hdrs.setdefault("User-Agent", "edwise-smoke-test/1.0")
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    if raw_body is not None:
        payload = raw_body
        hdrs.setdefault("Content-Type", "application/json")
    try:
        if declared_length is not None:
            # Announce a huge body without sending it: the server must refuse on the header alone.
            conn.putrequest(method, path)
            for key, value in hdrs.items():
                conn.putheader(key, value)
            conn.putheader("Content-Length", str(declared_length))
            conn.endheaders()
        else:
            try:
                conn.request(method, path, body=payload, headers=hdrs)
            except (BrokenPipeError, ConnectionResetError):
                # The server answered (e.g. 413) and hung up while we were still sending a large body:
                # the response may still be readable.
                pass
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def run_group(label: str, func, *args) -> None:
    """Run one group of checks; a network error or unexpected response becomes a FAIL instead of aborting the run."""
    try:
        func(*args)
    except (OSError, http.client.HTTPException) as exc:
        record("FAIL", f"{label}: request failed", f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - a smoke test must keep going and report
        record("FAIL", f"{label}: unexpected error", f"{type(exc).__name__}: {exc}")


def as_json(data: bytes):
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


def wake_up(api: str, timeout: int) -> bool:
    """Free Render services sleep when idle; the first request can take a minute."""
    deadline = time.time() + 120
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        try:
            status, _, _ = request("GET", api + "/health", timeout=min(timeout, 40))
            if status == 200:
                return True
        except OSError:
            pass
        print(f"       waiting for the API to wake up (attempt {attempt})...", flush=True)
        time.sleep(5)
    return False


# ------------------------------------------------------------------------------------------- backend checks

def check_basics(api: str, timeout: int) -> None:
    print("\n== Basics ==")
    status, headers, body = request("GET", api + "/health", timeout=timeout)
    data = as_json(body)
    check(status == 200 and data == {"status": "ok"}, "/health is up and reveals nothing else",
          f"status={status} body={body[:120]!r}")

    for path in ("/docs", "/redoc", "/openapi.json"):
        status, _, _ = request("GET", api + path, timeout=timeout)
        check(status == 404, f"{path} is hidden (ENVIRONMENT=production)", f"status={status}; is ENVIRONMENT=production set?")

    https = api.startswith("https://")
    status, headers, _ = request("GET", api + "/api/v1/institution/classes", timeout=timeout)
    check(status == 200, "public class list answers 200", f"status={status}")
    check(headers.get("x-content-type-options") == "nosniff", "X-Content-Type-Options: nosniff", str(headers.get("x-content-type-options")))
    check(headers.get("x-frame-options", "").upper() == "DENY", "X-Frame-Options: DENY", str(headers.get("x-frame-options")))
    check("referrer-policy" in headers, "Referrer-Policy present")
    check("no-store" in headers.get("cache-control", ""), "API responses are Cache-Control: no-store", headers.get("cache-control", "(missing)"))
    if https:
        check("max-age" in headers.get("strict-transport-security", ""), "HSTS header present", "(missing)")
        check("default-src 'none'" in headers.get("content-security-policy", ""), "API CSP is default-src 'none'",
              headers.get("content-security-policy", "(missing)"))
    else:
        record("SKIP", "HSTS / API CSP checks", "API is not https")


def preflight(api: str, origin: str, timeout: int):
    status, headers, _ = request(
        "OPTIONS", api + "/api/v1/auth/login", timeout=timeout,
        headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "authorization,content-type"})
    return headers.get("access-control-allow-origin"), headers.get("access-control-allow-credentials")


def check_cors(api: str, allowed_origin: str, timeout: int) -> None:
    print("\n== CORS ==")
    allow, credentials = preflight(api, allowed_origin, timeout)
    check(allow == allowed_origin, f"{allowed_origin} is allowed", f"access-control-allow-origin={allow!r}")
    check(credentials in (None, "false"), "credentialed CORS is off (Bearer tokens only)", f"allow-credentials={credentials!r}")

    host = urlparse(allowed_origin).netloc
    for origin in ("https://evil.pages.dev", f"https://{host}.evil.com", "http://localhost:5173", "null"):
        allow, _ = preflight(api, origin, timeout)
        check(allow is None, f"{origin} is refused", f"access-control-allow-origin={allow!r}")


def check_anonymous(api: str, timeout: int) -> None:
    print("\n== Anonymous access ==")
    for path in ("/api/v1/auth/me", "/api/v1/users", "/api/v1/institution/students", "/api/v1/audit/logs",
                 "/api/v1/ml/models", "/api/v1/doubts?session_id=1", "/api/v1/reports/class/1/excel?session_id=1"):
        status, _, _ = request("GET", api + path, timeout=timeout)
        check(status == 401, f"GET {path} requires sign-in", f"status={status}")


def check_login_and_claim_errors(api: str, timeout: int) -> None:
    print("\n== Error messages do not leak ==")
    bodies, statuses = [], []
    for _ in range(2):
        status, headers, body = request("POST", api + "/api/v1/auth/login", timeout=timeout,
                                        body={"username": f"smoke-{secrets.token_hex(4)}", "password": "not-a-real-password"})
        statuses.append(status)
        bodies.append(as_json(body))
    if 429 in statuses:
        record("WARN", "login error message", "this IP is already rate limited; wait 15 minutes and rerun")
    else:
        check(statuses == [401, 401], "wrong sign-in -> 401", f"statuses={statuses}")
        check(bodies[0] == bodies[1] == {"detail": "Invalid username or password"},
              "unknown users get the generic message", f"bodies={bodies}")
        check("bearer" in headers.get("www-authenticate", "").lower(), "401 carries WWW-Authenticate: Bearer",
              headers.get("www-authenticate", "(missing)"))

    claims = []
    for _ in range(2):
        status, _, body = request("POST", api + "/api/v1/auth/register-student", timeout=timeout,
                                  body={"admission_number": f"SMOKE{secrets.token_hex(3)}", "class_id": 999999,
                                        "claim_code": "ZZZZ-ZZZZ-ZZZZ", "password": "Smoke-Test-Pw-123"})
        claims.append((status, as_json(body)))
    if any(s == 429 for s, _ in claims):
        record("WARN", "claim error message", "this IP is already rate limited; wait an hour and rerun")
    else:
        check(all(s == 400 for s, _ in claims) and claims[0][1] == claims[1][1],
              "a wrong claim always gets the same 400 (no enumeration)", f"{claims}")

    status, _, body = request("GET", api + "/api/v1/legal/privacy", timeout=timeout)
    text = json.dumps(as_json(body) or {})
    check(status == 200 and "Cryptographic" not in text and "OTP" not in text,
          "privacy notice is the corrected version", "old claims (cryptographic ledger / OTP) still present")


def _lockout_probe(api: str, timeout: int, forge: bool):
    """Six failed sign-ins for a made-up user (a real account is never locked). Fresh connection each time."""
    username = f"smoke-lock-{secrets.token_hex(4)}"
    statuses, headers = [], {}
    for _ in range(6):
        extra = {}
        if forge:  # a different forged X-Forwarded-For on every attempt
            extra["X-Forwarded-For"] = f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.{secrets.randbelow(250)}"
        status, headers, _ = request("POST", api + "/api/v1/auth/login", timeout=timeout, headers=extra,
                                     body={"username": username, "password": "wrong-password-x"})
        statuses.append(status)
    return statuses, headers


def check_lockout(api: str, timeout: int) -> None:
    print("\n== Sign-in lock-out ==")
    plain, plain_headers = _lockout_probe(api, timeout, forge=False)
    forged, _ = _lockout_probe(api, timeout, forge=True)
    if 429 in plain[:5] or 429 in forged[:5]:
        record("WARN", "lock-out test", f"inconclusive, this IP was already throttled: plain={plain} forged={forged}")
        return
    plain_ok = plain[:5] == [401] * 5 and plain[5] == 429
    forged_ok = forged[:5] == [401] * 5 and forged[5] == 429
    if plain_ok and forged_ok:
        check(True, "6th failed attempt is refused (429), with and without a forged X-Forwarded-For")
        check("retry-after" in plain_headers, "429 carries Retry-After")
    elif not plain_ok and not forged_ok:
        check(False, "sign-in lock-out triggers",
              f"plain={plain} forged={forged}. The app is most likely keying on a shared, rotating proxy/CDN address: "
              "TRUSTED_PROXY_HOPS is too LOW (behind Render's Cloudflare edge it must be 2)")
    elif plain_ok and not forged_ok:
        check(False, "a forged X-Forwarded-For cannot dodge the lock-out",
              f"plain={plain} forged={forged}. The app trusts an entry the client controls: TRUSTED_PROXY_HOPS is too HIGH")
    else:
        check(False, "lock-out results are consistent", f"plain={plain} forged={forged}; unstable keying (likely a rotating proxy "
              "address, TRUSTED_PROXY_HOPS too low). Rerun, then check the xff= field in the Render log")
    print("       note: from outside this cannot confirm that the logged address is YOURS (a count that is wrong but sticky can still"
          " pass); the Render log check in docs/POST_DEPLOY_CHECKLIST.md step 2 is authoritative.")


def check_body_limit(api: str, timeout: int) -> None:
    print("\n== Request size guard ==")
    # 1) an announced 20 MB body: cloud edges often close the connection before the app can answer
    try:
        status, _, _ = request("POST", api + "/api/v1/auth/login", timeout=min(timeout, 20), declared_length=20 * 1024 * 1024)
        check(status == 413, "announced 20 MB request is refused with 413", f"status={status}")
    except (OSError, http.client.HTTPException) as exc:
        record("WARN", "announced 20 MB request is refused with 413",
               f"inconclusive ({type(exc).__name__}): the hosting edge closed the connection first")
    # 2) a real body just over the application's 8 MB limit: this one reaches the app and proves its own guard
    try:
        status, _, body = request("POST", api + "/api/v1/auth/login", timeout=max(timeout, 60),
                                  raw_body=b" " * (8 * 1024 * 1024 + 1024))
        check(status == 413, "real 8 MB + 1 KB request is refused with 413 by the application", f"status={status} body={body[:100]!r}")
    except (OSError, http.client.HTTPException) as exc:
        record("WARN", "real 8 MB + 1 KB request is refused with 413",
               f"inconclusive ({type(exc).__name__}): the connection was closed before a response was read")


def check_session_lifecycle(api: str, username: str, password: str, timeout: int) -> None:
    print("\n== Sign-in, refresh and logout revocation (dedicated test account) ==")
    status, _, body = request("POST", api + "/api/v1/auth/login", timeout=timeout, body={"username": username, "password": password})
    tokens = as_json(body) or {}
    if not check(status == 200 and "access_token" in tokens, "sign-in works", f"status={status}"):
        return
    if tokens.get("must_change_password"):
        record("WARN", "account must change its password first", "sign in via the app once, then rerun")
        return
    auth_a = {"Authorization": f"Bearer {tokens['access_token']}"}
    status, _, _ = request("GET", api + "/api/v1/auth/me", headers=auth_a, timeout=timeout)
    check(status == 200, "/auth/me with the access token", f"status={status}")

    status, _, body = request("POST", api + "/api/v1/auth/refresh", timeout=timeout, body={"refresh_token": tokens["refresh_token"]})
    refreshed = as_json(body) or {}
    check(status == 200 and "access_token" in refreshed, "refresh issues a new token pair", f"status={status}")
    if "access_token" not in refreshed:
        return
    status, _, _ = request("POST", api + "/api/v1/auth/refresh", timeout=timeout, body={"refresh_token": tokens["access_token"]})
    check(status == 401, "an access token is not accepted as a refresh token", f"status={status}")

    status, _, _ = request("POST", api + "/api/v1/auth/logout", timeout=timeout, headers={"Authorization": f"Bearer {refreshed['access_token']}"})
    check(status == 200, "logout succeeds", f"status={status}")
    status, _, _ = request("GET", api + "/api/v1/auth/me", headers=auth_a, timeout=timeout)
    check(status == 401, "the OLD access token stops working after logout", f"status={status}; shared demo account? (they are exempt)")
    status, _, _ = request("POST", api + "/api/v1/auth/refresh", timeout=timeout, body={"refresh_token": tokens["refresh_token"]})
    check(status == 401, "the OLD refresh token stops working after logout", f"status={status}")
    status, _, _ = request("POST", api + "/api/v1/auth/refresh", timeout=timeout, body={"refresh_token": refreshed["refresh_token"]})
    check(status == 401, "the NEW refresh token stops working after logout", f"status={status}")


def check_claim(api: str, spec: str, timeout: int) -> None:
    print("\n== Roster claim (consumes the claim code) ==")
    try:
        admission, class_id, code, password = spec.split(":", 3)
        payload = {"admission_number": admission, "class_id": int(class_id), "claim_code": code, "password": password}
    except ValueError:
        record("FAIL", "--claim format", "use ADMISSION:CLASS_ID:CODE:NEWPASSWORD")
        return
    status, _, body = request("POST", api + "/api/v1/auth/register-student", timeout=timeout, body=payload)
    data = as_json(body) or {}
    if not check(status == 201 and data.get("status") == "activated", "claim with the code activates the account",
                 f"status={status} body={body[:150]!r}"):
        return
    status, _, _ = request("POST", api + "/api/v1/auth/register-student", timeout=timeout, body=payload)
    check(status == 400, "the same code cannot be used twice", f"status={status}")
    status, _, body = request("POST", api + "/api/v1/auth/login", timeout=timeout, body={"username": admission, "password": password})
    check(status == 200, "the claimed account can sign in", f"status={status}")


def check_full_claim_chain(api: str, admin_user: str, admin_password: str, class_id, timeout: int) -> None:
    print("\n== End-to-end roster claim (throw-away student; demo claim codes untouched) ==")
    status, _, body = request("POST", api + "/api/v1/auth/login", timeout=timeout,
                              body={"username": admin_user, "password": admin_password})
    admin = as_json(body) or {}
    if not check(status == 200 and "access_token" in admin, "administrator sign-in", f"status={status}"):
        return
    if admin.get("must_change_password"):
        record("WARN", "administrator must change the password first", "sign in via the app once, then rerun")
        return
    auth = {"Authorization": f"Bearer {admin['access_token']}"}

    if class_id is None:
        status, _, body = request("GET", api + "/api/v1/institution/classes", timeout=timeout)
        classes = as_json(body) or []
        if not check(status == 200 and bool(classes), "a class exists to import into", f"status={status}"):
            return
        class_id = classes[0]["id"]

    admission = "SMOKE" + secrets.token_hex(3).upper()
    status, _, body = request("POST", api + "/api/v1/institution/roster/import", headers=auth, timeout=timeout,
                              body={"students": [{"admission_number": admission, "full_name": "Smoke Test Student", "class_id": class_id}]})
    data = as_json(body) or {}
    codes = data.get("claim_codes") or []
    if not check(status == 200 and data.get("imported") == 1 and len(codes) == 1 and bool(codes[0].get("claim_code")),
                 "roster import issues a one-time claim code", f"status={status} body={body[:160]!r}"):
        return
    code = codes[0]["claim_code"]
    password = "Smoke-" + secrets.token_urlsafe(12)
    payload = {"admission_number": admission, "class_id": class_id, "claim_code": code, "password": password}

    status, _, _ = request("POST", api + "/api/v1/auth/register-student", timeout=timeout,
                           body={**payload, "claim_code": "ZZZZ-ZZZZ-ZZZZ"})
    check(status == 400, "a wrong code does not claim the account", f"status={status}")
    status, _, body = request("POST", api + "/api/v1/auth/register-student", timeout=timeout, body=payload)
    check(status == 201 and (as_json(body) or {}).get("status") == "activated", "the issued code claims the account", f"status={status}")
    status, _, _ = request("POST", api + "/api/v1/auth/register-student", timeout=timeout, body=payload)
    check(status == 400, "the code cannot be used a second time", f"status={status}")
    status, _, body = request("POST", api + "/api/v1/auth/login", timeout=timeout, body={"username": admission, "password": password})
    check(status == 200, "the new student can sign in", f"status={status}")

    # clean up: deactivate the throw-away account so it cannot be used again
    status, _, body = request("GET", api + "/api/v1/users", headers=auth, timeout=timeout)
    users = as_json(body) or []
    match = next((u for u in users if isinstance(u, dict) and u.get("username") == admission), None)
    if not check(match is not None, "throw-away account found for clean-up", f"status={status}"):
        return
    status, _, _ = request("PUT", api + f"/api/v1/users/{match['id']}", headers=auth, timeout=timeout, body={"is_active": False})
    check(status == 200, "throw-away account deactivated", f"status={status}")
    status, _, _ = request("POST", api + "/api/v1/auth/login", timeout=timeout, body={"username": admission, "password": password})
    check(status == 401, "a deactivated account cannot sign in", f"status={status}")


# ------------------------------------------------------------------------------------------- frontend checks

def check_frontend(frontend: str, api: str, timeout: int) -> None:
    print("\n== Frontend (Cloudflare Pages) ==")
    https = frontend.startswith("https://")
    for path in ("/", "/login"):
        status, headers, body = request("GET", frontend + path, timeout=timeout)
        check(status == 200 and b"<div id=\"root\"" in body, f"{path} serves the app", f"status={status}")
    check(headers.get("x-content-type-options") == "nosniff", "frontend: X-Content-Type-Options", str(headers.get("x-content-type-options")))
    check(headers.get("x-frame-options", "").upper() == "DENY", "frontend: X-Frame-Options: DENY", str(headers.get("x-frame-options")))
    csp = headers.get("content-security-policy", "")
    check("script-src 'self'" in csp and "object-src 'none'" in csp, "frontend: Content-Security-Policy is set", csp or "(missing: is public/_headers deployed?)")
    api_host = urlparse(api).netloc
    check(api_host in csp, "CSP allows the API host in connect-src", f"{api_host} not in CSP")
    if https:
        check("max-age" in headers.get("strict-transport-security", ""), "frontend: HSTS present", "(missing)")
    status, _, body = request("GET", frontend + "/login", timeout=timeout)
    check(b"admin@" not in body.lower() and b"Admin@123" not in body, "no demo password in the HTML shell")


def main() -> int:
    parser = argparse.ArgumentParser(description="EDWISE post-deploy smoke test")
    parser.add_argument("--api", required=True, help="API base URL, e.g. https://edwise-backend-wc1l.onrender.com")
    parser.add_argument("--frontend", help="frontend URL, e.g. https://edwise-c2g.pages.dev (also the CORS origin to allow)")
    parser.add_argument("--allowed-origin", help="origin that must be allowed by CORS (default: --frontend)")
    parser.add_argument("--username")
    parser.add_argument("--password")
    parser.add_argument("--claim", help="ADMISSION:CLASS_ID:CODE:NEWPASSWORD (consumes the claim code)")
    parser.add_argument("--full-claim-test", action="store_true",
                        help="import a throw-away student, claim it, sign in, deactivate (needs --admin-username/--admin-password)")
    parser.add_argument("--admin-username")
    parser.add_argument("--admin-password")
    parser.add_argument("--class-id", type=int, help="class for the throw-away student (default: first class)")
    parser.add_argument("--skip-lockout", action="store_true")
    parser.add_argument("--skip-413", action="store_true")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args()

    api = args.api.rstrip("/")
    frontend = args.frontend.rstrip("/") if args.frontend else None
    origin = (args.allowed_origin or frontend or "").rstrip("/")

    print(f"EDWISE smoke test -> API {api}" + (f", frontend {frontend}" if frontend else ""))
    if not wake_up(api, args.timeout):
        record("FAIL", "API reachable", "no healthy /health response within 2 minutes")
        return 1

    run_group("basics", check_basics, api, args.timeout)
    if origin:
        run_group("CORS", check_cors, api, origin, args.timeout)
    else:
        record("SKIP", "CORS checks", "pass --frontend or --allowed-origin")
    run_group("anonymous access", check_anonymous, api, args.timeout)
    run_group("error messages", check_login_and_claim_errors, api, args.timeout)
    if args.skip_lockout:
        record("SKIP", "lock-out test")
    else:
        run_group("lock-out", check_lockout, api, args.timeout)
    if args.skip_413:
        record("SKIP", "413 size guard")
    else:
        run_group("size guard", check_body_limit, api, args.timeout)
    if args.username and args.password:
        run_group("session lifecycle", check_session_lifecycle, api, args.username, args.password, args.timeout)
    else:
        record("SKIP", "logout-revocation test", "pass --username/--password of a dedicated test account")
    if args.claim:
        run_group("roster claim", check_claim, api, args.claim, args.timeout)
    else:
        record("SKIP", "roster-claim test", "pass --claim ADMISSION:CLASS_ID:CODE:NEWPASSWORD")
    if args.full_claim_test:
        if args.admin_username and args.admin_password:
            run_group("full claim chain", check_full_claim_chain, api, args.admin_username, args.admin_password,
                      args.class_id, args.timeout)
        else:
            record("FAIL", "--full-claim-test", "needs --admin-username and --admin-password")
    else:
        record("SKIP", "end-to-end claim chain", "pass --full-claim-test --admin-username ... --admin-password ...")
    if frontend:
        run_group("frontend", check_frontend, frontend, api, args.timeout)
    else:
        record("SKIP", "frontend checks", "pass --frontend")

    print(f"\nSummary: {RESULTS['PASS']} passed, {RESULTS['FAIL']} failed, {RESULTS['WARN']} warnings, {RESULTS['SKIP']} skipped")
    if FAILURES:
        print("FAILED:\n  - " + "\n  - ".join(FAILURES))
        return 1
    print("Reminder: also do the manual steps in docs/POST_DEPLOY_CHECKLIST.md (client IP in logs, file persistence).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
