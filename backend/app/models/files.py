from sqlalchemy import Column, DateTime, Integer, LargeBinary, String
from sqlalchemy.sql import func
from backend.app.core.database import Base


class StoredFile(Base):
    """
    An uploaded file kept in the database (FILE_STORAGE=db) so it survives redeploys and restarts of the
    web container. (kind, name) is unique; `name` is the unguessable stored filename.
    """
    __tablename__ = "stored_files"

    kind = Column(String(30), primary_key=True)    # "submission" | "datesheet"
    name = Column(String(200), primary_key=True)
    content_type = Column(String(100), nullable=False, default="application/octet-stream")
    size = Column(Integer, nullable=False, default=0)
    data = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
