from typing import List
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.orm import Session
from backend.app.api.deps import get_client_ip, get_db, require_admin
from backend.app.core.demo import is_protected_demo_username
from backend.app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from backend.app.core.security import get_password_hash
from backend.app.models.user import User, UserRole
from backend.app.schemas.user import UserCreate, UserResponse, UserUpdate
from backend.app.services.audit_service import create_audit_entry
from backend.app.services.auth_service import _revoke_user_refresh_sessions
from backend.app.services import coordinator_service

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/{user_id}/coordinator-scope")
def coordinator_scope(user_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return coordinator_service.access_details(db, user_id)


@router.post("/{user_id}/coordinator-scope")
def assign_coordinator_scope(user_id: int, payload: coordinator_service.AssignmentInput, db: Session = Depends(get_db),
                             admin: User = Depends(require_admin)):
    return coordinator_service.grant_access(db, admin, user_id, payload)


@router.delete("/{user_id}/coordinator-scope/{assignment_id}")
def remove_coordinator_scope(user_id: int, assignment_id: int, db: Session = Depends(get_db),
                             admin: User = Depends(require_admin)):
    return coordinator_service.revoke_access(db, admin, user_id, assignment_id)


@router.get("", response_model=List[UserResponse])
def list_users(db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    return db.query(User).order_by(User.id).all()


@router.post("", response_model=UserResponse)
def create_user(
    user_in: UserCreate,
    http_req: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    username = user_in.username.strip()
    if db.query(User).filter(func.lower(User.username) == username.lower()).first():
        raise ConflictError(f"User with username '{username}' already exists")

    if user_in.email:
        email_str = str(user_in.email)
        if db.query(User).filter(func.lower(User.email) == email_str.lower()).first():
            raise ConflictError(f"Email '{user_in.email}' is already in use")

    try:
        hashed_pwd = get_password_hash(user_in.password)
    except ValueError as e:
        raise ValidationError(str(e))

    user = User(
        username=username,
        email=str(user_in.email) if user_in.email else None,
        hashed_password=hashed_pwd,
        role=user_in.role,
        is_active=user_in.is_active,
        is_verified=user_in.is_verified,
        # The administrator chose this password, so the owner must replace it at first sign-in.
        must_change_password=True,
    )
    db.add(user)
    db.flush()

    create_audit_entry(
        db=db,
        user_id=admin.id,
        action="user.created",
        entity_name="user",
        entity_id=user.id,
        new_values={"username": user.username, "role": user.role.value, "is_active": user.is_active},
        reason="Admin created user account",
        ip_address=get_client_ip(http_req),
    )
    db.commit()
    db.refresh(user)
    return user


@router.put("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    user_in: UserUpdate,
    http_req: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    # Serialize status changes in a consistent order, then recheck the acting administrator.
    if user_in.is_active is False or user_in.is_verified is False:
        admins = db.query(User).filter(User.role == UserRole.ADMINISTRATOR).order_by(
            User.id
        ).with_for_update().populate_existing().all()
        usable = {a.id for a in admins if a.is_active and a.is_verified}
        if admin.id not in usable or user_id == admin.id or not (usable - {user_id}):
            raise ForbiddenError("Cannot disable yourself or the last verified administrator.")
    user = db.query(User).filter(User.id == user_id).with_for_update().populate_existing().first()
    if not user:
        raise NotFoundError("User not found")

    if is_protected_demo_username(user.username):
        raise ForbiddenError("The shared demo accounts cannot be modified.")

    old_vals = {"email": user.email, "is_active": user.is_active, "is_verified": user.is_verified}

    if user_in.email is not None:
        email_str = str(user_in.email)
        existing_email = db.query(User).filter(
            func.lower(User.email) == email_str.lower(), User.id != user_id
        ).first()
        if existing_email:
            raise ConflictError(f"Email '{email_str}' is already in use by another user")
        user.email = email_str

    if user_in.is_active is not None:
        user.is_active = user_in.is_active
    if user_in.is_verified is not None:
        user.is_verified = user_in.is_verified

    password_reset = False
    if user_in.password:
        try:
            user.hashed_password = get_password_hash(user_in.password)
        except ValueError as e:
            raise ValidationError(str(e))
        password_reset = True
        user.must_change_password = user.id != admin.id          # the owner must pick their own password

    if password_reset or user_in.is_active is False or user_in.is_verified is False:
        user.token_version = (user.token_version or 0) + 1
        _revoke_user_refresh_sessions(db, user.id)
    db.flush()
    new_vals = {"email": user.email, "is_active": user.is_active, "is_verified": user.is_verified}
    if password_reset:
        new_vals["password_reset"] = True  # never log the password itself
    create_audit_entry(
        db=db,
        user_id=admin.id,
        action="user.updated",
        entity_name="user",
        entity_id=user.id,
        old_values=old_vals,
        new_values=new_vals,
        reason="Admin updated user account" + (" (password reset)" if password_reset else ""),
        ip_address=get_client_ip(http_req),
    )
    db.commit()
    db.refresh(user)
    return user


@router.post("/{user_id}/verify", response_model=UserResponse)
def verify_user(
    user_id: int,
    http_req: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise NotFoundError("User not found")

    old_val = user.is_verified
    user.is_verified = True
    db.flush()

    create_audit_entry(
        db=db,
        user_id=admin.id,
        action="user.verified",
        entity_name="user",
        entity_id=user.id,
        old_values={"is_verified": old_val},
        new_values={"is_verified": True},
        reason="Admin verified user account",
        ip_address=get_client_ip(http_req),
    )
    db.commit()
    db.refresh(user)
    return user
