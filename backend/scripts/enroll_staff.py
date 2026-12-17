"""Run privately at a trusted console after in-person identity verification."""
import argparse
import getpass
import sys

import pyotp

from backend.app.core.database import SessionLocal
from backend.app.core.mfa import cipher, matching_counter
from backend.app.models.user import User, UserRole
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.auth_service import _revoke_user_refresh_sessions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("username")
    parser.add_argument("--ticket", required=True, help="Approved identity verification ticket reference")
    args = parser.parse_args()
    if not sys.stdout.isatty() or not sys.stdin.isatty() or not 3 <= len(args.ticket.strip()) <= 100:
        parser.error("Use a private interactive terminal and supply a valid ticket")
    key = cipher()
    with SessionLocal() as db:
        user = db.query(User).filter_by(username=args.username).one()
        if user.role == UserRole.STUDENT or not user.is_active or not user.is_verified:
            parser.error("Expected an active verified staff account")
        version = user.token_version
        db.rollback()
        secret = pyotp.random_base32()
        print("Enter this setup key into the staff member's authenticator only:", secret)
        counter = matching_counter(secret, getpass.getpass("Authenticator code: ").strip())
        if counter is None:
            parser.error("Incorrect code. No changes saved.")
        user = db.query(User).filter_by(username=args.username, token_version=version,
                                        is_active=True, is_verified=True).with_for_update().one()
        user.mfa_secret = key.encrypt(secret.encode()).decode()
        user.mfa_counter = counter
        user.token_version += 1
        _revoke_user_refresh_sessions(db, user.id)
        create_audit_entry(db=db, user_id=None, action="staff.mfa.enrolled", entity_name="user",
                           entity_id=user.id, reason="Operator ticket " + args.ticket)
        db.commit()
        print("Enrolled. Wait for a new code before signing in. Clear terminal scrollback.")


if __name__ == "__main__":
    main()
