"""
Create the first administrator for a non-demo deployment.

    python backend/scripts/create_admin.py                      # prompts for username and password
    ADMIN_USERNAME=... ADMIN_PASSWORD=... python backend/scripts/create_admin.py   # non-interactive

Refuses to overwrite an existing user. Use a long, unique password; it is never printed.
"""
import getpass
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from sqlalchemy import func  # noqa: E402
from backend.app.core.database import Base, SessionLocal, engine  # noqa: E402
from backend.app.core.migrations import migrate_database  # noqa: E402
from backend.app.core.schema_upgrades import ensure_schema_upgrades  # noqa: E402
from backend.app.core.security import get_password_hash, validate_password_policy  # noqa: E402
from backend.app.models.user import User, UserRole  # noqa: E402


def main() -> int:
    username = (os.environ.get("ADMIN_USERNAME") or input("Admin username: ")).strip()
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password: ")
    email = (os.environ.get("ADMIN_EMAIL") or "").strip() or None

    if not username:
        print("A username is required.")
        return 1
    try:
        validate_password_policy(password)
    except ValueError as exc:
        print(f"Password rejected: {exc}")
        return 1

    if migrate_database(engine) is None:     # migrations not in use (flag off / no baseline): legacy path
        Base.metadata.create_all(bind=engine)
        ensure_schema_upgrades(engine)
    db = SessionLocal()
    try:
        if db.query(User).filter(func.lower(User.username) == username.lower()).first():
            print(f"A user named '{username}' already exists; nothing changed.")
            return 1
        db.add(User(
            username=username,
            email=email,
            hashed_password=get_password_hash(password),
            role=UserRole.ADMINISTRATOR,
            is_active=True,
            is_verified=True,
            must_change_password=False,
        ))
        db.commit()
        print(f"Administrator '{username}' created.")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
