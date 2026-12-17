import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import bcrypt
import jwt
from backend.app.core.config import settings

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72  # bcrypt hard limit (counted in BYTES, not characters)
# OWASP-recommended bcrypt work factor: strong resistance against offline cracking while keeping
# login fast (~45ms locally, ~350ms on low-vCPU cloud instances vs ~1.6s at cost 12).
BCRYPT_ROUNDS = 10

# Claim codes use an alphabet without look-alike characters (no 0/O, 1/I/L).
_CLAIM_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_CLAIM_LENGTH = 12  # ~59 bits of entropy; hashed with a per-code salt (see hash_claim_code)


def validate_password_policy(password: str) -> None:
    """Raise ValueError if the password cannot be used. Length is measured in bytes for the upper bound."""
    if password is None or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Password is too long (limit is {MAX_PASSWORD_BYTES} bytes; "
            "non-English characters and emoji use several bytes each)"
        )
    if not password.strip():
        raise ValueError("Password cannot be only whitespace")


def get_password_hash(password: str) -> str:
    """Hash a password using bcrypt after enforcing the length policy (H-05)."""
    validate_password_policy(password)
    salt = bcrypt.gensalt(rounds=BCRYPT_ROUNDS)
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a bcrypt hash."""
    try:
        pw_bytes = plain_password.encode("utf-8")
        if len(pw_bytes) > MAX_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(pw_bytes, hashed_password.encode("utf-8"))
    except Exception:
        return False


def password_needs_rehash(hashed_password: str) -> bool:
    """Return True if a stored bcrypt hash uses a different cost factor than BCRYPT_ROUNDS."""
    try:
        parts = hashed_password.split("$")
        return len(parts) >= 4 and parts[1].startswith("2") and int(parts[2]) != BCRYPT_ROUNDS
    except Exception:
        return False


# A valid bcrypt hash with cost == BCRYPT_ROUNDS. Verifying against it makes "unknown user"
# take as long as "wrong password" (timing-safe login) without paying hash generation at import.
DUMMY_BCRYPT_HASH = bcrypt.hashpw(
    b"edwise-timing-equaliser", bcrypt.gensalt(rounds=BCRYPT_ROUNDS)
).decode("utf-8")


def burn_password_time(password: str = "x") -> None:
    """Spend one bcrypt verification's worth of time (used on every 'not found' path)."""
    verify_password(password, DUMMY_BCRYPT_HASH)


def generate_temporary_password() -> str:
    """Random initial password for accounts created by an administrator."""
    return secrets.token_urlsafe(9)  # 12 URL-safe characters


# --- Roster claim codes ---------------------------------------------------------------
# Claim codes are random (about 59 bits), single-use and rate limited, so a salted SHA-256 digest is
# sufficient and, unlike bcrypt, cheap enough to compute for a whole imported roster in one request.

def generate_claim_code() -> str:
    raw = "".join(secrets.choice(_CLAIM_ALPHABET) for _ in range(_CLAIM_LENGTH))
    return "-".join(raw[i:i + 4] for i in range(0, _CLAIM_LENGTH, 4))


def normalize_claim_code(code: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def hash_claim_code(code: str) -> str:
    salt = secrets.token_hex(8)
    digest = hashlib.sha256((salt + normalize_claim_code(code)).encode("utf-8")).hexdigest()
    return f"{salt}${digest}"


def verify_claim_code(code: Optional[str], hashed: Optional[str]) -> bool:
    """Constant-time comparison; does the same work whether or not a code is on file."""
    normalized = normalize_claim_code(code)
    salt, _, expected = (hashed or "").partition("$")
    candidate = hashlib.sha256((salt + normalized).encode("utf-8")).hexdigest()
    return bool(hashed and expected and normalized) and hmac.compare_digest(candidate, expected)


# --- JWT ---------------------------------------------------------------------------------

def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Create a signed JWT access token."""
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "iat": now, "type": "access"})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """
    Create a signed JWT refresh token. The caller supplies 'auth_time' (unix seconds of the
    original login) so the session can be capped at SESSION_MAX_DAYS no matter how often it
    is refreshed; the expiry never extends beyond that cap.
    """
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS))
    auth_time = to_encode.get("auth_time")
    if auth_time is not None:
        hard_stop = datetime.fromtimestamp(int(auth_time), tz=timezone.utc) + timedelta(days=settings.SESSION_MAX_DAYS)
        expire = min(expire, hard_stop)
    to_encode.setdefault("jti", secrets.token_urlsafe(24))
    to_encode.update({"exp": expire, "iat": now, "type": "refresh"})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> Dict[str, Any]:
    """Decode and validate a JWT token requiring essential claims (H-06)."""
    try:
        return jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"require": ["exp", "iat", "sub", "type"]},
        )
    except jwt.ExpiredSignatureError:
        raise ValueError("Token has expired")
    except jwt.PyJWTError:
        # Do not echo library error text to clients.
        raise ValueError("Invalid token")
