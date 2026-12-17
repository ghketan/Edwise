from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from backend.app.api.deps import get_client_ip, get_current_user, get_db
from backend.app.core.exceptions import BadRequestError, UnauthorizedError
from backend.app.core.rate_limit import (
    LOGIN_FAILS_PER_IP,
    LOGIN_FAILS_PER_PAIR,
    LOGIN_REQUESTS_PER_IP,
    limiter_key_for_ip,
    PASSWORD_FAILS_PER_USER,
    REFRESH_REQUESTS_PER_IP,
    REGISTER_FAILS_PER_IP,
    REGISTER_FAILS_PER_PAIR,
    REGISTER_REQUESTS_PER_IP,
    sanitize_forwarded_for,
)
from backend.app.core.mfa import verify_staff_factor
from backend.app.models.user import User
from backend.app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RefreshTokenRequest,
    StudentRegisterRequest,
    StudentRegisterResponse,
    Token,
)
from backend.app.schemas.user import UserResponse
from backend.app.services.auth_service import (
    CLAIM_FAILURE_MESSAGE,
    authenticate_user,
    change_password,
    create_user_tokens,
    log_security_event,
    logout_user,
    refresh_user_token,
    register_student_account,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])
# RateLimitExceeded raised below is turned into an HTTP 429 (+ Retry-After) by a handler in main.py.


@router.post("/login", response_model=Token)
def login(request: LoginRequest, http_req: Request, db: Session = Depends(get_db)):
    """
    User authentication endpoint.
    H-06: Returns uniform 401 on all authentication failures (wrong password, inactive, unverified).
    Rate limited per IP, plus a short lock-out after repeated failures for the same IP + username.
    """
    ip = get_client_ip(http_req)
    limit_ip = limiter_key_for_ip(ip)  # IPv6 clients are limited per /64, not per single address
    pair_key = f"{limit_ip}|{request.username.strip().lower()}"
    LOGIN_REQUESTS_PER_IP.check_and_hit(limit_ip)
    LOGIN_FAILS_PER_PAIR.check(pair_key)
    LOGIN_FAILS_PER_IP.check(limit_ip)

    user = authenticate_user(db, request.username, request.password)
    if not user or not verify_staff_factor(db, user, request.otp):
        LOGIN_FAILS_PER_PAIR.hit(pair_key)
        LOGIN_FAILS_PER_IP.hit(limit_ip)
        log_security_event("login_failed", ip, request.username, xff=sanitize_forwarded_for(http_req.headers.get("x-forwarded-for")))
        raise UnauthorizedError("Invalid username or password")

    LOGIN_FAILS_PER_PAIR.reset(pair_key)
    return create_user_tokens(db, user)


@router.post("/register-student", response_model=StudentRegisterResponse, status_code=201)
def register_student(
    request: StudentRegisterRequest,
    http_req: Request,
    db: Session = Depends(get_db)
):
    """
    Contract API-002: Student claims a roster record using the one-time claim code issued by the school.
    Every failure to identify the roster row returns the same 400 message (no enumeration).
    """
    ip = get_client_ip(http_req)
    limit_ip = limiter_key_for_ip(ip)
    pair_key = f"{limit_ip}|{request.admission_number.strip().lower()}"
    REGISTER_REQUESTS_PER_IP.check_and_hit(limit_ip)
    REGISTER_FAILS_PER_PAIR.check(pair_key)
    REGISTER_FAILS_PER_IP.check(limit_ip)

    if not register_student_account(db, request, client_ip=ip):
        REGISTER_FAILS_PER_PAIR.hit(pair_key)
        REGISTER_FAILS_PER_IP.hit(limit_ip)
        log_security_event("claim_failed", ip, request.admission_number, xff=sanitize_forwarded_for(http_req.headers.get("x-forwarded-for")))
        raise BadRequestError(CLAIM_FAILURE_MESSAGE)

    REGISTER_FAILS_PER_PAIR.reset(pair_key)
    return StudentRegisterResponse()


@router.post("/refresh", response_model=Token)
def refresh_token(request: RefreshTokenRequest, http_req: Request, db: Session = Depends(get_db)):
    REFRESH_REQUESTS_PER_IP.check_and_hit(limiter_key_for_ip(get_client_ip(http_req)))
    return refresh_user_token(db, request.refresh_token)


@router.post("/logout")
def logout(
    http_req: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Revoke every outstanding token of the caller (all devices)."""
    logout_user(db, current_user, client_ip=get_client_ip(http_req))
    return {"status": "signed_out"}


@router.post("/change-password", response_model=Token)
def change_own_password(
    payload: ChangePasswordRequest,
    http_req: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change own password. Revokes all other sessions and returns a fresh token pair for this one."""
    ip = get_client_ip(http_req)
    key = str(current_user.id)
    PASSWORD_FAILS_PER_USER.check(key)
    try:
        tokens = change_password(
            db, current_user, payload.current_password, payload.new_password, client_ip=ip
        )
    except BadRequestError:
        PASSWORD_FAILS_PER_USER.hit(key)
        log_security_event("password_change_failed", ip, current_user.username, xff=sanitize_forwarded_for(http_req.headers.get("x-forwarded-for")))
        raise
    PASSWORD_FAILS_PER_USER.reset(key)
    return tokens


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user
