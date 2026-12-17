"""
Storage for uploaded files (assignment submissions, exam datesheets).

FILE_STORAGE=db     (default) the bytes live in the stored_files table, in the same transaction as the row that
                    refers to them: survives redeploys/restarts and is covered by database backups.
FILE_STORAGE=local  files live under backend/uploads on the container disk (lost on redeploy unless a persistent
                    volume is mounted there).

Reads always fall back to the local folder, so files uploaded before the switch to "db" keep working.
Writes in "db" mode only add a row to the caller's session: the caller commits, so a request that fails after
saving a file leaves nothing behind.
"""
import mimetypes
import os
import time
from typing import Optional, Tuple
from sqlalchemy.orm import Session
from backend.app.core.config import settings
from backend.app.core.logging import logger
from backend.app.models.files import StoredFile

_LOCAL_SUBDIR = {"submission": "assignments", "datesheet": "datesheets"}


def _local_dir(kind: str) -> str:
    return os.path.join(settings.BASE_DIR, "uploads", _LOCAL_SUBDIR[kind])


def _local_path(kind: str, name: str) -> Optional[str]:
    """Path inside the upload folder for this name, or None if the name tries to leave it."""
    base = os.path.realpath(_local_dir(kind))
    candidate = os.path.realpath(os.path.join(base, os.path.basename(name)))
    return candidate if candidate.startswith(base + os.sep) else None


def guess_content_type(name: str) -> str:
    return mimetypes.guess_type(name)[0] or "application/octet-stream"


def display_name(stored_name: str) -> str:
    """Name shown to the user: the stored name without its random prefix."""
    head, sep, tail = stored_name.partition("_")
    return tail if sep and len(head) == 32 and tail else stored_name


def save_file(db: Session, kind: str, name: str, data: bytes) -> None:
    if settings.FILE_STORAGE == "db":
        row = db.query(StoredFile).filter(StoredFile.kind == kind, StoredFile.name == name).first()
        if row is None:
            row = StoredFile(kind=kind, name=name)
            db.add(row)
        row.content_type = guess_content_type(name)
        row.size = len(data)
        row.data = data
        return
    directory = _local_dir(kind)
    os.makedirs(directory, exist_ok=True)
    path = _local_path(kind, name)
    if path is None:
        raise ValueError("invalid file name")
    with open(path, "wb") as handle:
        handle.write(data)


def read_file(db: Session, kind: str, name: str) -> Optional[Tuple[bytes, str]]:
    """(bytes, content type) or None when the file does not exist anywhere."""
    row = db.query(StoredFile).filter(StoredFile.kind == kind, StoredFile.name == name).first()
    if row is not None:
        return bytes(row.data), row.content_type or guess_content_type(name)
    path = _local_path(kind, name)
    if path and os.path.isfile(path):
        with open(path, "rb") as handle:
            return handle.read(), guess_content_type(name)
    return None


def delete_db_file(db: Session, kind: str, name: str) -> bool:
    """Delete the database blob inside the caller's active transaction (commits/rolls back atomically)."""
    if not name:
        return False
    row = db.query(StoredFile).filter(StoredFile.kind == kind, StoredFile.name == name).first()
    if row is not None:
        db.delete(row)
        return True
    return False


def delete_local_file(kind: str, name: str, retries: int = 3, delay_seconds: float = 0.05) -> bool:
    """Delete a local disk file after commit with bounded retries on transient OS errors."""
    if not name:
        return False
    path = _local_path(kind, name)
    if not path or not os.path.isfile(path):
        return False

    attempts = max(1, retries)
    for attempt in range(attempts):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            if attempt + 1 < attempts:
                time.sleep(delay_seconds * (attempt + 1))
            else:
                logger.warning(
                    "Failed to remove superseded local file %s/%s after %d attempts: %s",
                    kind,
                    os.path.basename(name),
                    attempts,
                    type(exc).__name__,
                )
    return False


def delete_file(db: Session, kind: str, name: str) -> None:
    """Remove the file wherever it is stored (the database part commits with the caller's transaction)."""
    if not name:
        return
    delete_db_file(db, kind, name)
    delete_local_file(kind, name)
