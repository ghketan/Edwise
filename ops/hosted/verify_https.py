"""Read-only release checks for an authorized Edwise synthetic staging deployment."""
import argparse
from datetime import datetime, timezone
import json
import re
import socket
import ssl
from urllib.parse import urljoin, urlsplit

import httpx

DEMO_HOSTS = ("edwise-c2g.pages.dev", "edwise-backend-wc1l.onrender.com")


def https_origin(value):
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Use a verified HTTPS origin without credentials, a path, query parameters, or a fragment.")
    if any(url.hostname == demo or url.hostname.endswith("." + demo) for demo in DEMO_HOSTS):
        raise ValueError("The public Edwise demo cannot be used for a school staging check.")
    port = url.port
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    return f"https://{host}" + (f":{port}" if port is not None and port != 443 else "")


def tls(origin):
    url = urlsplit(origin)
    with socket.create_connection((url.hostname, url.port or 443), timeout=12) as tcp:
        with ssl.create_default_context().wrap_socket(tcp, server_hostname=url.hostname) as channel:
            cert = channel.getpeercert()
            return {"origin": origin, "negotiated_tls": channel.version(),
                    "certificate_expires_utc": datetime.fromtimestamp(
                        ssl.cert_time_to_seconds(cert["notAfter"]), timezone.utc).isoformat(),
                    "chain_and_hostname_verified": True}


def check(label, actual, expected):
    if actual != expected:
        raise RuntimeError(f"{label}: observed {actual!r}, expected {expected!r}")


def check_hsts(response, label):
    value = response.headers.get("strict-transport-security", "")
    age = re.search(r"(?:^|;)\s*max-age\s*=\s*(\d+)", value, re.I)
    if not age or int(age[1]) == 0:
        raise RuntimeError(f"{label} has no enabled Strict-Transport-Security header")


def check_http_redirect(client, origin, route):
    address = "http" + origin[5:] + route
    response = client.get(address)
    allowed = response.status_code in (301, 302, 303, 307, 308)
    target = urljoin(address, response.headers.get("location", ""))
    parsed = urlsplit(target)
    new_origin = f"{parsed.scheme}://{parsed.netloc}"
    if not allowed or new_origin != origin:
        raise RuntimeError(f"Expected the HTTP listener to redirect to {origin}; status was {response.status_code}")


def verify(client, frontend, api, school):
    frontend, api = map(https_origin, (frontend, api))
    page = client.get(frontend + "/login")
    check("Frontend login route", page.status_code, 200)
    check_hsts(page, "Frontend")
    policy = page.headers.get("content-security-policy", "")
    sources = next((d.strip().split()[1:] for d in policy.split(";")
                    if d.strip().split()[:1] == ["connect-src"]), [])
    expected_source = "'self'" if frontend == api else api
    if expected_source not in sources or "*" in sources or any(demo in policy for demo in DEMO_HOSTS):
        raise RuntimeError("The frontend Content-Security-Policy does not match the staging API")
    check_http_redirect(client, frontend, "/login")
    if frontend != api:
        check_http_redirect(client, api, "/health")

    ready = client.get(api + "/ready")
    check("Staging database readiness", ready.status_code, 200)
    check("Staging database readiness body", ready.json().get("status"), "ready")
    check_hsts(ready, "API")
    privacy = client.get(api + "/api/v1/legal/privacy")
    check("Privacy notice", privacy.status_code, 200)
    doc = privacy.json()
    check("School-mode privacy notice", doc.get("version"), "School edition")
    check("Synthetic staging name", doc.get("title", "").partition(" — ")[0], school)
    check("School mode prediction route", client.get(api + "/api/v1/ml/models").status_code, 404)
    check("Unauthenticated user route", client.get(api + "/api/v1/auth/me").status_code, 401)
    status = client.get(api + "/metrics").status_code
    if status not in (401, 403, 404):
        raise RuntimeError(f"Expected metrics access to be restricted; status was {status}")

    route = api + "/api/v1/auth/login"
    headers = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}
    if frontend != api:
        allowed = client.options(route, headers={**headers, "Origin": frontend})
        check("Allowed staging CORS preflight", allowed.status_code, 200)
        check("Allowed staging CORS origin", allowed.headers.get("access-control-allow-origin"), frontend)
    denied = client.options(route, headers={**headers, "Origin": "https://edwise-c2g.pages.dev"})
    check("Demo origin CORS grant", denied.headers.get("access-control-allow-origin"), None)
    return {"frontend_origin": frontend, "api_origin": api, "school": school,
            "verified": ["HTTP upgrade", "HSTS", "frontend CSP", "school-mode privacy notice", "ready database",
                         "restricted predictions", "restricted metrics", "approved CORS"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", required=True, help="Authorized staging frontend HTTPS origin")
    parser.add_argument("--api", required=True, help="Authorized staging API HTTPS origin")
    parser.add_argument("--school", default="Edwise Synthetic Staging", help="Exact staging value of SCHOOL_NAME")
    args = parser.parse_args()
    try:
        frontend, api = map(https_origin, (args.frontend, args.api))
        tls_results = [tls(origin) for origin in dict.fromkeys((frontend, api))]
        with httpx.Client(timeout=20, follow_redirects=False, trust_env=False) as client:
            results = verify(client, frontend, api, args.school)
        print(json.dumps({**results, "tls": tls_results}, indent=2))
    except (ValueError, OSError, httpx.HTTPError, RuntimeError) as exc:
        parser.exit(1, f"Hosted staging check failed: {exc}\n")


if __name__ == "__main__":
    main()
