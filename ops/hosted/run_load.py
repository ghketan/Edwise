"""Measure traffic and connection use on an explicitly bound synthetic staging fixture."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime, timedelta
import io
import json
import math
import os
from pathlib import Path
from threading import Barrier, Event, Thread
from time import perf_counter, sleep
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from prometheus_client.parser import text_string_to_metric_families
import pyotp

from ops.hosted.verify_https import https_origin, verify

ROUNDS = 6
CLASS_SIZE = 30


def metric_origin(value):
    url = urlsplit(value)
    if (url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
            and url.username is None and url.password is None and url.path in ("", "/")
            and not url.query and not url.fragment):
        return value.rstrip("/")
    return https_origin(value)


def metrics(client, base, token):
    response = client.get(base + "/metrics", headers={"Authorization": f"Bearer {token}"})
    response.raise_for_status()
    names = {"edwise_connections_in_use", "edwise_connection_limit", "edwise_pool_acquire_seconds"}
    groups = {f.name: f.samples for f in text_string_to_metric_families(response.text) if f.name in names}
    return (int(groups["edwise_connections_in_use"][0].value),
            int(groups["edwise_connection_limit"][0].value),
            {float(s.labels["le"]): s.value for s in groups["edwise_pool_acquire_seconds"]
             if s.name.endswith("_bucket")})


def p95(values):
    return round(sorted(values)[math.ceil(.95 * len(values)) - 1] * 1000)


def bucket_p95(before, after):
    if set(before) != set(after) or math.inf not in after:
        raise ValueError("Pool histogram boundaries changed during the test")
    counts = {k: after[k] - before[k] for k in before}
    if any(v < 0 for v in counts.values()) or not counts[math.inf]:
        return None
    target = math.ceil(.95 * counts[math.inf])
    for edge in sorted(counts):
        if counts[edge] >= target:
            return None if math.isinf(edge) else edge
    return None


def login(client, account, password):
    for attempt in range(4):
        payload = {"username": account["username"], "password": password,
                   "otp": pyotp.TOTP(account["otp"]).now()}
        response = client.post("/api/v1/auth/login", json=payload)
        if response.status_code == 200:
            return {"Authorization": "Bearer " + response.json()["access_token"]}
        if response.status_code != 429 or attempt == 3:
            raise RuntimeError(f"Synthetic staff sign-in returned HTTP {response.status_code}")
        wait = response.headers.get("retry-after", "7")
        sleep(min(60, max(1, int(wait))) if wait.isdecimal() else 7)


def csv_content(roster):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Admission Number", "Score", "Version"])
    writer.writerows((number, 87, 0) for _, number in roster)
    return buffer.getvalue()


def send(client, fixture, staff, auth, date, index, round_no):
    common = {"session_id": fixture["session_id"]}
    kind = (index + round_no) % 6
    start = perf_counter()
    if kind == 0:
        operation = "csv_import"
        response = client.post("/api/v1/marks/upload-csv", headers=auth,
                               data={**common, "exam_id": staff["exams"][round_no], "reason": "Synthetic staging load"},
                               files={"file": ("grades.csv", csv_content(staff["pupils"]), "text/csv")})
        check = lambda r: r.json()["imported_count"] == CLASS_SIZE
    elif kind == 1:
        operation = "excel_export"
        response = client.get(f"/api/v1/reports/class/{staff['class_id']}/excel", headers=auth, params=common)
        check = lambda r: r.content.startswith(b"PK")
    else:
        operation = "attendance"
        response = client.put("/api/v1/attendance", headers=auth, json={
            **common, "class_id": staff["class_id"], "subject_id": fixture["subject_id"],
            "date": str(date - timedelta(days=round_no)), "reason": "Synthetic staging load",
            "entries": [{"student_id": student_id, "status": "present", "expected_versions": {}}
                        for student_id, _ in staff["pupils"]],
        })
        check = lambda r: r.json()["saved_count"] == CLASS_SIZE
    elapsed = perf_counter() - start
    return operation, response.status_code, elapsed, response.is_success and check(response)


def exercise(client, meter, token, fixture, auth, today, staff_count, offset):
    stop = Event()
    statuses = Counter()
    times = defaultdict(list)
    errors = []
    with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as scraper:
        peak, capacity, before = metrics(scraper, meter, token)

        def sample():
            nonlocal peak
            while not stop.wait(.15):
                try:
                    observed, _, _ = metrics(scraper, meter, token)
                    peak = max(peak, observed)
                except (httpx.HTTPError, ValueError, KeyError):
                    errors.append("metrics scrape failed")
                    return

        watcher = Thread(target=sample, daemon=True)
        watcher.start()
        try:
            with ThreadPoolExecutor(max_workers=staff_count) as pool:
                for round_no in range(offset, offset + ROUNDS):
                    barrier = Barrier(staff_count, timeout=20)

                    def worker(index):
                        barrier.wait()
                        staff = fixture["staff"][index]
                        try:
                            return send(client, fixture, staff, auth[index], today, index, round_no)
                        except (httpx.RequestError, ValueError, KeyError) as exc:
                            return type(exc).__name__

                    for outcome in pool.map(worker, range(staff_count)):
                        if isinstance(outcome, str):
                            errors.append(f"Workload request failed: {outcome}")
                            continue
                        operation, status, elapsed, valid = outcome
                        times[operation].append(elapsed)
                        statuses[status] += 1
                        if not valid:
                            errors.append(f"{operation} returned HTTP {status} or unexpected data")
        finally:
            stop.set()
            watcher.join()
        pool_p95 = None
        try:
            _, final_capacity, after = metrics(scraper, meter, token)
            if capacity == final_capacity:
                pool_p95 = bucket_p95(before, after)
                if pool_p95 is None:
                    errors.append("pool acquisition histogram did not produce a window percentile")
            else:
                errors.append("pool capacity changed during the sample")
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            status = f" (HTTP {exc.response.status_code})" if isinstance(exc, httpx.HTTPStatusError) else ""
            errors.append(f"final metrics scrape failed: {type(exc).__name__}{status}")
    return {"staff": staff_count, "students_per_class": CLASS_SIZE, "statuses": statuses, "errors": errors,
            "operations": {op: {"requests": len(v), "p95_ms": p95(v)} for op, v in times.items()},
            "peak_pool_connections_sampled": peak, "pool_capacity": capacity,
            "pool_acquisition_p95_bucket_upper_seconds": pool_p95}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", required=True)
    parser.add_argument("--api", required=True)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--school", default="Edwise Synthetic Staging")
    parser.add_argument("--metrics", help="Authorized metrics origin, normally the API or an operator loopback tunnel")
    parser.add_argument("--timezone", default="Asia/Kolkata")
    args = parser.parse_args()
    results = []
    try:
        base = https_origin(args.api)
        meter = metric_origin(args.metrics or base)
        token = os.environ.get("EDWISE_STAGING_METRICS_TOKEN")
        if not token:
            raise ValueError("Set EDWISE_STAGING_METRICS_TOKEN via the approved secret store.")
        fixture = json.loads(args.fixture.read_text(encoding="utf-8-sig"))
        if (fixture["api_origin"] != base or len(fixture["staff"]) < 18
                or len({r["class_id"] for r in fixture["staff"][:18]}) != 18
                or any(len(r["pupils"]) != CLASS_SIZE or len(set(r["exams"])) != ROUNDS * 2
                       for r in fixture["staff"][:18])):
            raise ValueError("Use a fresh synthetic fixture tagged with this staging API origin and 18 separate classes.")
        today = datetime.now(ZoneInfo(args.timezone)).date()
        with httpx.Client(base_url=base, timeout=30, trust_env=False, follow_redirects=False,
                          limits=httpx.Limits(max_connections=24, max_keepalive_connections=20)) as client:
            verify(client, args.frontend, base, args.school)
            auth = [login(client, account, fixture["password"]) for account in fixture["staff"][:18]]
            results.append(exercise(client, meter, token, fixture, auth, today, 12, 0))
            results.append(exercise(client, meter, token, fixture, auth, today, 18, ROUNDS))
        print(json.dumps({"api": base, "runs": results}, indent=2))
        if any(result["errors"] for result in results):
            parser.exit(1, "Synthetic workload reported request or measurement errors.\n")
    except (KeyError, OSError, ValueError, httpx.HTTPError, RuntimeError) as exc:
        if results:
            print(json.dumps({"api": base, "runs": results}, indent=2))
        parser.exit(1, f"Staging workload did not complete: {exc}\n")


if __name__ == "__main__":
    main()
