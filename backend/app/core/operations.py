"""Readiness, low-cardinality metrics and bounded request bodies."""
import hmac
import time

from alembic.script import ScriptDirectory
from fastapi import Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CollectorRegistry, Histogram, Gauge, generate_latest, CONTENT_TYPE_LATEST
from sqlalchemy import text

from backend.app.core.config import settings
from backend.app.core.database import engine
from backend.app.core.mfa import cipher
from backend.app.core.migrations import make_config

REGISTRY = CollectorRegistry()
LATENCY = Histogram("edwise_http_seconds", "Time to response headers", ["route", "method", "status"],
                    registry=REGISTRY)
POOL = Gauge("edwise_connections_in_use", "Connections currently checked out", registry=REGISTRY)
CAPACITY = Gauge("edwise_connection_limit", "Configured connection capacity", registry=REGISTRY)


def validate_school():
    if not settings.school_mode:
        return
    cipher()
    if not (settings.SCHOOL_NAME and settings.PRIVACY_CONTACT
            and (settings.PRIVACY_NOTICE_URL or "").startswith("https://")):
        raise ValueError("Configure the school name, privacy contact and approved HTTPS notice URL")
    if settings.FILE_STORAGE != "db":
        raise ValueError("School deployments require database-backed uploads for backup coverage")


def ready():
    with engine.connect() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SET LOCAL statement_timeout = '1500ms'"))
        conn.execute(text("SELECT version, student_id FROM marks LIMIT 0"))
        conn.execute(text("SELECT mfa_counter FROM users LIMIT 0"))
        conn.execute(text("SELECT session_id FROM refresh_sessions LIMIT 0"))
        if settings.school_mode or settings.MIGRATE_ON_START:
            expected = ScriptDirectory.from_config(make_config()).get_current_head()
            if not expected or conn.scalar(text("SELECT version_num FROM alembic_version")) != expected:
                raise RuntimeError("Schema revision mismatch")


def metrics(request: Request):
    token = settings.METRICS_TOKEN
    supplied = request.headers.get("authorization", "")
    if not token or len(token) < 32 or not hmac.compare_digest(supplied.encode(), f"Bearer {token}".encode()):
        return Response(status_code=404)
    if hasattr(engine.pool, "checkedout"):
        POOL.set(engine.pool.checkedout())
        CAPACITY.set(settings.DB_POOL_SIZE + settings.DB_MAX_OVERFLOW)
    return Response(generate_latest(REGISTRY), headers={"Content-Type": CONTENT_TYPE_LATEST,
                                                        "Cache-Control": "no-store"})


class RequestMetrics:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        start = time.monotonic()

        async def observe(message):
            if message["type"] == "http.response.start":
                route = getattr(scope.get("route"), "path", "other")
                method = scope["method"]
                if method not in {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}:
                    method = "other"
                LATENCY.labels(route, method, str(message["status"])).observe(time.monotonic() - start)
            await send(message)

        return await self.app(scope, receive, observe)


class LimitStream:
    """Inspect requests of unknown length before FastAPI parses multipart or JSON."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or b"content-length" in dict(scope["headers"]):
            return await self.app(scope, receive, send)
        data = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(data) + len(chunk) > settings.MAX_REQUEST_BYTES:
                return await JSONResponse({"detail": "Request body too large"}, status_code=413)(
                    scope, receive, send)
            data.extend(chunk)
            if not message.get("more_body"):
                break
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": bytes(data), "more_body": False}

        return await self.app(scope, replay, send)
