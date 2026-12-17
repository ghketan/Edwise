"""Staff TOTP. The successful counter and session are committed together."""
import time

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import or_

from backend.app.core.config import settings
from backend.app.models.user import User, UserRole


def cipher():
    key = settings.MFA_ENCRYPTION_KEY
    if not key or key == settings.SECRET_KEY:
        raise ValueError("A separate MFA_ENCRYPTION_KEY is required")
    return Fernet(key.encode())


def matching_counter(secret, code):
    if not code:
        return None
    totp = pyotp.TOTP(secret)
    counter = int(time.time()) // totp.interval
    for candidate in (counter, counter - 1, counter + 1):
        if pyotp.utils.strings_equal(totp.generate_otp(candidate), code):
            return candidate
    return None


def verify_staff_factor(db, user, code):
    if user.role == UserRole.STUDENT or not settings.school_mode:
        return True
    if not user.mfa_secret:
        return False
    try:
        secret = cipher().decrypt(user.mfa_secret.encode()).decode()
    except (ValueError, InvalidToken):
        return False
    counter = matching_counter(secret, code)
    if counter is None:
        return False
    return db.query(User).filter(
        User.id == user.id, User.mfa_secret == user.mfa_secret,
        User.token_version == user.token_version, User.is_active.is_(True),
        User.is_verified.is_(True),
        or_(User.mfa_counter.is_(None), User.mfa_counter < counter),
    ).update({User.mfa_counter: counter}, synchronize_session=False) == 1
