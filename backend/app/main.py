import anyio
import os
import re
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from backend.app.api.deps import get_client_ip
from backend.app.api.v1.api import api_router
from backend.app.core.config import settings
from backend.app.core.database import Base, engine
from backend.app.core.exceptions import EdwiseException
from backend.app.core.logging import logger, request_id_ctx, setup_logging, user_id_ctx
from backend.app.core.migrations import migrate_database
from backend.app.core.operations import LimitStream, RequestMetrics, metrics, ready, validate_school
from backend.app.core.rate_limit import (
    RateLimitExceeded,
    configure_rate_limit_store,
    sanitize_forwarded_for,
)
from backend.app.core.schema_upgrades import ensure_schema_upgrades


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Setup structured logging
    setup_logging()
    validate_school()
    logger.info("Initializing EDWISE API application...")

    if settings.is_production and settings.TRUSTED_PROXY_HOPS == 0:
        logger.warning(
            "TRUSTED_PROXY_HOPS is 0 in production: every client will appear to share the proxy's IP, "
            "so per-IP rate limits cannot tell users apart. Set it to the number of proxies in front of the app."
        )
    if settings.is_production and settings.DEMO_MODE:
        logger.warning("DEMO_MODE is ON in production: public demo accounts exist. Never use with real student data.")

    # Create tables, then add any columns introduced after the table was first created
    if migrate_database(engine) is None:     # migrations not in use (flag off / no baseline): legacy path
        Base.metadata.create_all(bind=engine)
        ensure_schema_upgrades(engine)
    logger.info("Database tables initialized.")

    if settings.RATE_LIMIT_BACKEND != "memory" or settings.RATE_LIMIT_STORAGE_URL:
        configure_rate_limit_store(
            backend=settings.RATE_LIMIT_BACKEND,
            storage_url=settings.RATE_LIMIT_STORAGE_URL,
            engine=engine,
        )
        logger.info("Configured shared rate-limit backend: %s", settings.RATE_LIMIT_BACKEND)

    yield

    logger.info("Shutting down EDWISE API application...")


is_prod = settings.is_production

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    description="Backend API for the EDWISE Learning Analytics Platform",
    lifespan=lifespan,
    docs_url=None if is_prod else "/docs",
    redoc_url=None if is_prod else "/redoc",
    openapi_url=None if is_prod else "/openapi.json"
)

# ---------------------------------------------------------------------------------------------
# CORS. The API authenticates with a Bearer header (not cookies), so credentialed CORS is not needed.
# ---------------------------------------------------------------------------------------------
_LOCAL_ORIGIN_RE = re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$")

cors_origins = list(settings.BACKEND_CORS_ORIGINS)
for _o in (settings.ALLOWED_ORIGINS or "").split(","):
    clean_o = _o.strip().rstrip("/")
    if not clean_o:
        continue
    if "*" in clean_o:
        # Starlette matches origins literally, so a wildcard here would silently do nothing.
        logger.warning("Ignoring wildcard CORS origin %r; use CORS_ALLOW_ORIGIN_REGEX for pattern matching", clean_o)
        continue
    if clean_o not in cors_origins:
        cors_origins.append(clean_o)
if is_prod:
    explicit = {o.strip().rstrip("/") for o in (settings.ALLOWED_ORIGINS or "").split(",")}
    cors_origins = [o for o in cors_origins if not _LOCAL_ORIGIN_RE.match(o) or o in explicit]

REQUEST_ID_REGEX = re.compile(r"^[a-zA-Z0-9\-_]{1,64}$")


def _apply_security_headers(response, path: str) -> None:
    h = response.headers
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    h["Referrer-Policy"] = "no-referrer"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if path.startswith(settings.API_V1_STR):
        h.setdefault("Cache-Control", "no-store")  # API responses hold personal data
    if is_prod:
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        h["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"


# Request pipeline: request id, size guard, security headers, safe 500s (D-014, R-017, H-01).
# NOTE: registered BEFORE CORSMiddleware so CORS stays the outermost layer and error responses
# (413/500) still carry CORS headers the browser can read.
app.add_middleware(LimitStream)


@app.middleware("http")
async def request_pipeline_middleware(request: Request, call_next):
    raw_id = request.headers.get("X-Request-ID", "")
    req_id = raw_id if raw_id and REQUEST_ID_REGEX.match(raw_id) else str(uuid.uuid4())

    token_req = request_id_ctx.set(req_id)
    token_user = user_id_ctx.set(None)
    path = request.url.path

    try:
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                too_big = int(declared) > settings.MAX_REQUEST_BYTES
            except ValueError:
                resp = JSONResponse(status_code=400, content={"detail": "Invalid Content-Length header"})
                resp.headers["X-Request-ID"] = req_id
                _apply_security_headers(resp, path)
                return resp
            if too_big:
                resp = JSONResponse(
                    status_code=413,
                    content={"detail": f"Request body too large (limit {settings.MAX_REQUEST_BYTES // (1024 * 1024)} MB)"},
                )
                resp.headers["X-Request-ID"] = req_id
                _apply_security_headers(resp, path)
                return resp

        logger.info(f"Incoming request: {request.method} {path}")
        response = await call_next(request)
        # Check if user_id was set on request state by auth dependency (H-01)
        if hasattr(request.state, "user_id"):
            user_id_ctx.set(request.state.user_id)
        response.headers["X-Request-ID"] = req_id
        _apply_security_headers(response, path)
        return response
    except Exception:
        logger.error(f"Unhandled error processing request: {request.method} {path}", exc_info=False)
        # R-017: Never leak internal SQL parameters, tracebacks, or student PII to client
        resp = JSONResponse(
            status_code=500,
            content={"detail": "An internal server error occurred. Please contact the administrator."},
            headers={"X-Request-ID": req_id},
        )
        _apply_security_headers(resp, path)
        return resp
    finally:
        request_id_ctx.reset(token_req)
        user_id_ctx.reset(token_user)


app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=settings.CORS_ALLOW_ORIGIN_REGEX,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    expose_headers=["Content-Disposition", "X-Request-ID", "Retry-After"],
    max_age=600,
)


app.add_middleware(RequestMetrics)


# Request Validation Error Handler (stripping sensitive 'input' fields per R-017)
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = []
    for err in exc.errors():
        errors.append({
            "type": err.get("type"),
            "loc": err.get("loc"),
            "msg": err.get("msg"),
        })

    return JSONResponse(
        status_code=422,
        content={"detail": errors},
        headers={"X-Request-ID": request_id_ctx.get() or ""}
    )


# Custom Application Exception Handler (forwards WWW-Authenticate etc.)
@app.exception_handler(EdwiseException)
async def edwise_exception_handler(request: Request, exc: EdwiseException):
    headers = dict(exc.headers or {})
    headers["X-Request-ID"] = request_id_ctx.get() or ""
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=headers)


# Rate limiter -> HTTP 429
@app.exception_handler(RateLimitExceeded)
async def rate_limit_exception_handler(request: Request, exc: RateLimitExceeded):
    xff = sanitize_forwarded_for(request.headers.get("x-forwarded-for"))
    logger.warning(f'security event=rate_limited ip={get_client_ip(request)} path={request.url.path} xff="{xff}"')
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many attempts. Please wait a little and try again."},
        headers={"Retry-After": str(exc.retry_after), "X-Request-ID": request_id_ctx.get() or ""},
    )


# Note: /uploads is NOT mounted as StaticFiles to prevent unauthenticated direct file enumeration.
# All downloads (datesheets, assignment submissions) are strictly routed through authenticated,
# scoped endpoints: /api/v1/exams/{id}/datesheet and /api/v1/assignments/files/{filename}.
uploads_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "backend", "uploads")
os.makedirs(uploads_dir, exist_ok=True)

# Include API v1 Router
app.include_router(api_router, prefix=settings.API_V1_STR)


app.add_api_route("/metrics", metrics, methods=["GET"], include_in_schema=False)


@app.get("/ready", include_in_schema=False)
async def readiness():
    try:
        with anyio.fail_after(4):
            await anyio.to_thread.run_sync(ready, abandon_on_cancel=True)
    except Exception:
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return {"status": "ready"}


@app.get("/health", tags=["System"])
def health_check():
    # Deliberately minimal: no version or environment details for anonymous callers.
    return {"status": "ok"}


@app.get("/", tags=["System"])
def root():
    return {"message": "EDWISE API"}
