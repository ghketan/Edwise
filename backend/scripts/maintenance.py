"""Prune expired authentication metadata. No academic records or audit logs are removed."""
import argparse
from datetime import datetime, timedelta, timezone
import time
from sqlalchemy import inspect, text

from backend.app.core.database import SessionLocal
from backend.app.core.rate_limit import ALL_LIMITERS
from backend.app.models.user import RefreshSession


def cleanup(db, apply=False):
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)
    sessions = db.query(RefreshSession).filter(RefreshSession.expires_at < cutoff)
    count = sessions.count()
    if apply:
        sessions.delete(synchronize_session=False)
    events = 0
    if inspect(db.connection()).has_table("rate_limit_events"):
        params = {"cutoff": time.time() - max(l.window for l in ALL_LIMITERS) - 60}
        events = db.scalar(text("SELECT count(*) FROM rate_limit_events WHERE ts < :cutoff"), params)
        if apply:
            db.execute(text("DELETE FROM rate_limit_events WHERE ts < :cutoff"), params)
    if apply:
        db.commit()
    return {"expired_sessions": count, "old_limit_events": events, "applied": apply}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="Commit cleanup. Default is a dry run.")
    with SessionLocal() as session:
        print(cleanup(session, parser.parse_args().apply))
