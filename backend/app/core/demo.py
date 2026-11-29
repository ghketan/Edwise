"""Helpers for the public demo deployment (settings.DEMO_MODE=true)."""
from backend.app.core.config import settings

# Accounts created by backend/seed_data.py. Their credentials are public, so while DEMO_MODE is on
# they are protected: nobody (including the demo admin) can change their password / status, and
# logging out of a shared demo account does not revoke everybody else's session.
DEMO_ACCOUNT_USERNAMES = frozenset({"admin", "teacher_sarah", "teacher_alan", "STU1001", "STU1002"})
DEMO_ALIASES_FOR_STU1001 = frozenset({"alex_rivers", "alex_carter", "alex rivers", "alex carter"})
DEMO_CLAIM_CODE = "DEMO-CLAIM"  # claim code seeded on the unclaimed demo roster rows


def is_protected_demo_username(username: str) -> bool:
    return bool(settings.DEMO_MODE) and username in DEMO_ACCOUNT_USERNAMES
