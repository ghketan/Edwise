import time
from sqlalchemy import create_engine, event
from sqlalchemy.exc import DisconnectionError
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import QueuePool
from prometheus_client import CollectorRegistry, Histogram
from backend.app.core.config import settings

REGISTRY = CollectorRegistry()
POOL_ACQUIRE = Histogram("edwise_pool_acquire_seconds", "Pool wait including connection setup and validation",
                         registry=REGISTRY)


class TimedQueuePool(QueuePool):
    def connect(self):
        with POOL_ACQUIRE.time():
            return super().connect()


# Re-verify a pooled PostgreSQL connection only if it has been idle longer than
# this many seconds. Avoids adding a synchronous SELECT 1 WAN round-trip to every
# active request while still recovering cleanly from Neon idle disconnects.
_POOL_IDLE_PING_SECONDS = 30.0

# Create engine with appropriate dialect arguments and tuned connection pool
if settings.DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        settings.DATABASE_URL,
        connect_args={"check_same_thread": False},
        echo=False
    )
else:
    # Production PostgreSQL pool tuning: TCP keepalives + recycle before Neon's 5m idle timeout
    engine = create_engine(
        settings.DATABASE_URL,
        poolclass=TimedQueuePool,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=3,
        pool_recycle=240,
        pool_pre_ping=False,
        connect_args={
            "connect_timeout": 3,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
        echo=False
    )

    @event.listens_for(engine, "checkin")
    def _record_pool_checkin(dbapi_connection, connection_record):
        connection_record.info["last_checkin"] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def _ping_if_idle(dbapi_connection, connection_record, connection_proxy):
        last_checkin = connection_record.info.get("last_checkin")
        if last_checkin is None or (time.monotonic() - last_checkin) < _POOL_IDLE_PING_SECONDS:
            return
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SELECT 1")
        except Exception as exc:
            raise DisconnectionError() from exc
        finally:
            cursor.close()

# Enforce foreign key constraints for SQLite
if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    """Dependency that yields a database session and ensures it's closed after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

