from datetime import date, datetime, timezone
import hashlib
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import os
import secrets
from typing import Any, List, Optional
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL as SQLAlchemyURL

# SHA-256 digests of secrets that were published in this repository (the old
# built-in default and the docker-compose fallback) plus a few classic weak
# values. Only digests are stored, so no secret appears in the source.
_KNOWN_BAD_SECRET_SHA256 = {
    "570dad43de1af4c925f92c16a68a50936da42b7dd6fdeb24850507a1199aac89",
    "1c5bd2a5379120ffe4a772ac29ad18ccd71b26a2e69eaa397f95efd014d24310",
    "057ba03d6c44104863dc7361fe4578965d1887360f90a0895882e58a6248fc86",
    "2bb80d537b1da3e38bd30361aa855686bde0eacd7162fef6a25fe97bf527a25b",
    "048af2438891a89a3536ac09cc96ccbd34a1714e88cf8fdb63e6186dcc3ff89d",
}
MIN_SECRET_LENGTH = 32
_ALLOWED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}

_DEV_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:5173",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:5173",
    "http://localhost:8000",
]


def is_known_bad_secret(value: str) -> bool:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest() in _KNOWN_BAD_SECRET_SHA256


class Settings(BaseSettings):
    PROJECT_NAME: str = "EDWISE Learning Analytics Platform"
    VERSION: str = "1.0.0"
    API_V1_STR: str = "/api/v1"

    # Environment
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    # Public demo deployment: seeds well-known demo accounts and enables the
    # demo-only conveniences. MUST be false for any deployment with real data.
    DEMO_MODE: bool = False
    MFA_ENCRYPTION_KEY: Optional[str] = None
    METRICS_TOKEN: Optional[str] = None
    SCHOOL_NAME: Optional[str] = None
    PRIVACY_CONTACT: Optional[str] = None
    PRIVACY_NOTICE_URL: Optional[str] = None

    @property
    def school_mode(self) -> bool:
        return self.is_production and not self.DEMO_MODE

    @property
    def predictions_enabled(self) -> bool:
        return not self.school_mode

    # Database (either DATABASE_URL directly or raw POSTGRES_* components safely encoded via URL builder)
    DATABASE_URL: str = "sqlite:///./edwise.db"
    POSTGRES_HOST: Optional[str] = None
    POSTGRES_PORT: int = 5432
    POSTGRES_USER: Optional[str] = None
    POSTGRES_PASSWORD: Optional[str] = None
    POSTGRES_DB: Optional[str] = None
    MIGRATE_ON_START: bool = False
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 5

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_database_url(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("postgres://"):
                return "postgresql+psycopg2://" + v[len("postgres://"):]
            if v.startswith("postgresql://"):
                return "postgresql+psycopg2://" + v[len("postgresql://"):]
        return v

    # Security & JWT
    # No built-in default: in development an ephemeral random key is generated
    # at startup; in production the variable is mandatory (see validator below).
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    # Hard cap on how long one login can be kept alive by refreshing.
    SESSION_MAX_DAYS: int = 14

    # Reverse-proxy handling. The client IP is read from X-Forwarded-For counting this many entries from the RIGHT
    # (entries further left are client-controlled and untrusted). Set it to the number of proxies in front of the app:
    #   * Render (its edge is Cloudflare, followed by Render's own ingress)  -> 2   (measured on the live service)
    #   * docker-compose with the bundled nginx                               -> 1
    #   * app exposed directly / local development                            -> 0
    # Too LOW and the app keys on a shared, rotating CDN address (limits can be dodged and unrelated visitors share a
    # bucket); too HIGH and it keys on an entry the client can forge. Verify with the checklist after any change.
    TRUSTED_PROXY_HOPS: int = 0

    # Request size guard (bytes) applied via Content-Length before parsing.
    MAX_REQUEST_BYTES: int = 8 * 1024 * 1024
    # Per-file cap for uploads (assignment files, datesheets).
    MAX_UPLOAD_BYTES: int = 5 * 1024 * 1024
    # Where uploaded files live: "db" (PostgreSQL, survives redeploys - the default) or "local" (container disk;
    # lost on redeploy unless a persistent volume is mounted at backend/uploads).
    FILE_STORAGE: str = "db"

    # Attendance corrections: teachers may record/correct up to this many days back (administrators: no limit),
    # and changing a record older than ATTENDANCE_REASON_AFTER_DAYS needs a written reason.
    # SCHOOL_TIMEZONE defines the school's canonical calendar date for future-date and edit-window checks.
    SCHOOL_TIMEZONE: str = "UTC"
    ATTENDANCE_EDIT_WINDOW_DAYS: int = 14
    ATTENDANCE_REASON_AFTER_DAYS: int = 2

    # CORS
    BACKEND_CORS_ORIGINS: List[str] = list(_DEV_CORS_ORIGINS)
    ALLOWED_ORIGINS: Optional[str] = None
    # Preview/production hosts of the Cloudflare Pages project (NOT all of pages.dev).
    CORS_ALLOW_ORIGIN_REGEX: Optional[str] = r"^https://([a-z0-9-]+\.)?edwise-c2g\.pages\.dev$"

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> List[str]:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",") if i.strip()]
        elif isinstance(v, list):
            return v
        return list(_DEV_CORS_ORIGINS)

    # File paths
    BASE_DIR: str = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    # Approved read-only model artifacts directory used by inference.
    MODEL_ARTIFACTS_DIR: str = os.path.join(BASE_DIR, "app", "ml_engine", "artifacts")
    # Separate writable directory for offline training outputs before promotion/approval.
    MODEL_TRAINING_OUTPUT_DIR: Optional[str] = None
    # Rate limiting backend: "memory" (single-worker), "database" (shared SQL atomic), or "redis".
    RATE_LIMIT_BACKEND: str = "memory"
    RATE_LIMIT_STORAGE_URL: Optional[str] = None
    EXPORT_DIR: str = os.path.join(BASE_DIR, "exports")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore"
    )

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.strip().lower() == "production"

    @model_validator(mode="after")
    def validate_runtime_safety(self) -> "Settings":
        # If DATABASE_URL was not explicitly overridden and raw Postgres components are provided
        # (e.g. docker-compose), build the URI with SQLAlchemy's URL builder so reserved characters
        # in POSTGRES_PASSWORD (@, :, /, ?, #, %, &) are safely percent-encoded.
        if (
            "DATABASE_URL" not in self.model_fields_set
            and self.POSTGRES_HOST
            and self.POSTGRES_USER
            and self.POSTGRES_DB
        ):
            self.DATABASE_URL = SQLAlchemyURL.create(
                drivername="postgresql+psycopg2",
                username=self.POSTGRES_USER,
                password=self.POSTGRES_PASSWORD,
                host=self.POSTGRES_HOST,
                port=self.POSTGRES_PORT,
                database=self.POSTGRES_DB,
            ).render_as_string(hide_password=False)

        # Uses the validated field values (so a value that only exists in .env is
        # honoured, unlike the previous os.environ lookup).
        if self.ALGORITHM not in _ALLOWED_JWT_ALGORITHMS:
            raise ValueError(f"ALGORITHM must be one of {sorted(_ALLOWED_JWT_ALGORITHMS)}")
        if self.FILE_STORAGE not in ("db", "local"):
            raise ValueError("FILE_STORAGE must be 'db' or 'local'")
        if self.RATE_LIMIT_BACKEND not in ("memory", "database", "redis"):
            raise ValueError("RATE_LIMIT_BACKEND must be 'memory', 'database', or 'redis'")
        try:
            ZoneInfo(self.SCHOOL_TIMEZONE)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid SCHOOL_TIMEZONE '{self.SCHOOL_TIMEZONE}'") from exc

        if self.school_mode and "CORS_ALLOW_ORIGIN_REGEX" not in self.model_fields_set:
            self.CORS_ALLOW_ORIGIN_REGEX = None
        if self.is_production:
            key = self.SECRET_KEY or ""
            if len(key) < MIN_SECRET_LENGTH or is_known_bad_secret(key):
                raise ValueError(
                    "SECRET_KEY must be set to a unique random value of at least "
                    f"{MIN_SECRET_LENGTH} characters in production "
                    "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")"
                )
            if self.DATABASE_URL.lower().startswith("sqlite"):
                raise ValueError(
                    "DATABASE_URL points to SQLite in production. Refusing to start: "
                    "the container disk is ephemeral and would silently lose all data."
                )
        else:
            if not self.SECRET_KEY:
                # Ephemeral development key; tokens stop working when the process restarts.
                self.SECRET_KEY = secrets.token_urlsafe(48)
            elif is_known_bad_secret(self.SECRET_KEY):
                raise ValueError("SECRET_KEY is a publicly known value; generate a fresh one.")
        return self


settings = Settings()
os.makedirs(settings.MODEL_ARTIFACTS_DIR, exist_ok=True)
os.makedirs(settings.EXPORT_DIR, exist_ok=True)


def get_school_timezone() -> ZoneInfo:
    return ZoneInfo(settings.SCHOOL_TIMEZONE)


def school_today(now_utc: Optional[datetime] = None) -> date:
    """Return the school's current calendar date according to SCHOOL_TIMEZONE."""
    current = now_utc or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    return current.astimezone(get_school_timezone()).date()
