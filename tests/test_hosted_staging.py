from datetime import date

import httpx
import pytest

from ops.hosted import run_load
from ops.hosted.run_load import bucket_p95, send
from ops.hosted.verify_https import https_origin, verify


FRONTEND = "https://school-staging.example"
API = "https://school-api-staging.example"


def staging_response(request):
    path = request.url.path
    if request.url.scheme == "http":
        return httpx.Response(308, headers={"location": str(request.url.copy_with(scheme="https"))})
    security = {"strict-transport-security": "max-age=31536000"}
    if path == "/login":
        return httpx.Response(200, headers={**security, "content-security-policy": f"connect-src 'self' {API}"})
    if path == "/ready":
        return httpx.Response(200, json={"status": "ready"}, headers=security)
    if path == "/api/v1/legal/privacy":
        return httpx.Response(200, json={"version": "School edition", "title": "Synthetic School — Privacy"})
    if path == "/api/v1/auth/me":
        return httpx.Response(401)
    if request.method == "OPTIONS" and request.headers.get("origin") == FRONTEND:
        return httpx.Response(200, headers={"access-control-allow-origin": FRONTEND})
    if request.method == "OPTIONS":
        return httpx.Response(400)
    return httpx.Response(404)


@pytest.mark.parametrize("value", [
    "http://school-staging.example", "https://edwise-c2g.pages.dev",
    "https://abc.edwise-c2g.pages.dev", "https://edwise-backend-wc1l.onrender.com",
    "https://alice@school-staging.example", "https://school-staging.example/login",
])
def test_rejects_demo_and_invalid_origins(value):
    with pytest.raises(ValueError):
        https_origin(value)


def test_hosted_contract_accepts_the_named_synthetic_staging_service():
    with httpx.Client(transport=httpx.MockTransport(staging_response)) as client:
        result = verify(client, FRONTEND, API, "Synthetic School")
    assert result["frontend_origin"] == FRONTEND
    assert result["api_origin"] == API


def test_hosted_contract_rejects_an_unrelated_school_deployment():
    with httpx.Client(transport=httpx.MockTransport(staging_response)) as client:
        with pytest.raises(RuntimeError, match="Synthetic staging name"):
            verify(client, FRONTEND, API, "Another School")


def test_pool_histogram_uses_only_observations_in_the_window():
    baseline = {0.5: 100, 1.0: 100, 2.5: 100, float("inf"): 100}
    during = {0.5: 105, 1.0: 115, 2.5: 120, float("inf"): 120}
    assert bucket_p95(baseline, during) == 2.5
    assert bucket_p95(during, baseline) is None


def test_load_preserves_completed_requests_when_final_metrics_scrape_fails(monkeypatch):
    def scrape(*_):
        if round_results:
            request = httpx.Request("GET", f"{API}/metrics")
            httpx.Response(502, request=request).raise_for_status()
        return 0, 24, {1.0: 0, float("inf"): 0}

    def completed(*_):
        round_results.append(200)
        return "attendance", 200, 0.01, True

    round_results = []
    monkeypatch.setattr(run_load, "metrics", scrape)
    monkeypatch.setattr(run_load, "send", completed)
    result = run_load.exercise(None, API, "test-token", {"staff": [{}]}, [{}], date(2026, 12, 21), 1, 0)

    assert result["statuses"] == {200: run_load.ROUNDS}
    assert result["pool_acquisition_p95_bucket_upper_seconds"] is None
    assert any("HTTP 502" in error for error in result["errors"])


@pytest.mark.parametrize("index,status,json_data,body,operation", [
    (0, 200, {"imported_count": 30}, None, "csv_import"),
    (1, 200, None, b"PK", "excel_export"),
    (2, 200, {"saved_count": 30}, None, "attendance"),
    (3, 503, {"detail": "Unavailable"}, None, "attendance"),
])
def test_load_driver_distinguishes_completed_operations(index, status, json_data, body, operation):
    def respond(request):
        assert request.url.host == "school-api-staging.example"
        assert request.headers["authorization"] == "Bearer synthetic"
        return httpx.Response(status, json=json_data, content=body)

    staff = {"class_id": 3, "exams": [10], "pupils": [(i, f"SYN{i}") for i in range(1, 31)]}
    with httpx.Client(base_url=API, transport=httpx.MockTransport(respond)) as client:
        name, actual, elapsed, valid = send(client, {"session_id": 1, "subject_id": 2}, staff,
                                            {"Authorization": "Bearer synthetic"}, date(2026, 12, 19), index, 0)
    assert name == operation
    assert actual == status
    assert valid == (status == 200)
    assert elapsed >= 0
