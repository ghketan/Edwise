from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from pydantic import BaseModel, Field, ValidationError as ModelError, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.api.deps import get_db, limit_per_user, require_admin
from backend.app.core.exceptions import ConflictError, PayloadTooLargeError, ValidationError
from backend.app.core.rate_limit import CSV_IMPORTS_PER_USER
from backend.app.models.student_support import SchoolImportProfile, SchoolImportRun
from backend.app.models.user import User
from backend.app.schemas.school_imports import ImportMapping, ImportPreview, ImportTarget, ProfileInput, ProfileResult, RunResult
from backend.app.services.school_import_service import (
    MAX_IMPORT_BYTES, apply_import, file_headers, get_profile, import_source, plan_import,
)

router = APIRouter(prefix="/school-imports", tags=["School imports"])
limited = [Depends(limit_per_user(CSV_IMPORTS_PER_USER))]


class ImportConfig(BaseModel):
    target: ImportTarget
    profile_id: int | None = Field(default=None, gt=0)
    mapping: ImportMapping | None = None

    @model_validator(mode="after")
    def choose_mapping(self):
        if (self.mapping is None) == (self.profile_id is None):
            raise ValueError("Choose either a saved mapping or the source columns")
        return self


def resolve_config(db: Session, config_json: str, filename: str, content: bytes):
    try:
        config = ImportConfig.model_validate_json(config_json)
    except ModelError as exc:
        raise ValidationError(exc.errors(include_input=False)[0]["msg"]) from exc
    if config.profile_id is not None:
        profile = get_profile(db, config.profile_id)
        mapping = ImportMapping.model_validate(profile, from_attributes=True)
        source_name = profile.name
    else:
        mapping = config.mapping
        source_name = "Spreadsheet upload"
    source = import_source(config.target, mapping, filename, content, config.profile_id)
    return config.target, mapping, source, source_name


@router.get("/profiles", response_model=list[ProfileResult])
def list_profiles(db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return db.query(SchoolImportProfile).order_by(SchoolImportProfile.name).all()


@router.post("/profiles", response_model=ProfileResult, status_code=201)
def create_profile(payload: ProfileInput, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    profile = SchoolImportProfile(**payload.model_dump())
    db.add(profile)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if not db.query(SchoolImportProfile.id).filter_by(name=payload.name).first():
            raise
        raise ConflictError("A mapping with this name already exists") from exc
    return profile


@router.get("/history/{class_id}", response_model=list[RunResult])
def history(class_id: int, db: Session = Depends(get_db), _: User = Depends(require_admin)):
    return db.query(SchoolImportRun).filter_by(class_id=class_id).order_by(SchoolImportRun.id.desc()).limit(20).all()


@router.post("/headers", dependencies=limited, response_model=list[str])
def headers(file: Annotated[UploadFile, File()], _: User = Depends(require_admin)):
    return file_headers(*read_import_file(file))


def read_import_file(file: UploadFile):
    # Synchronous upload reads and workbook parsing run in FastAPI's worker pool.
    content = file.file.read(MAX_IMPORT_BYTES + 1)
    if len(content) > MAX_IMPORT_BYTES:
        raise PayloadTooLargeError("The import file must be at most 2 MiB")
    return file.filename or "", content


@router.post("/preview", dependencies=limited, response_model=ImportPreview)
def preview(file: Annotated[UploadFile, File()], config: Annotated[str, Form(max_length=8192)],
            db: Session = Depends(get_db), _: User = Depends(require_admin)):
    filename, content = read_import_file(file)
    target, mapping, source, _ = resolve_config(db, config, filename, content)
    return plan_import(db, filename, content, target, mapping, source).preview


@router.post("/apply", dependencies=limited, response_model=RunResult)
def apply(file: Annotated[UploadFile, File()], config: Annotated[str, Form(max_length=8192)],
          confirmation: Annotated[str, Form(pattern=r"^[0-9a-f]{64}$")],
          reason: Annotated[str, Form(min_length=5, max_length=255)],
          db: Session = Depends(get_db), admin: User = Depends(require_admin)):
    filename, content = read_import_file(file)
    target, mapping, source, source_name = resolve_config(db, config, filename, content)
    return apply_import(db, filename, content, target, mapping, source, source_name, confirmation, admin.id, reason)
