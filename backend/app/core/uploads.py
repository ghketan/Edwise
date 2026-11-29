"""Shared helpers for validating user uploads (size cap, content sniffing, safe stored names)."""
import re
import uuid
from typing import BinaryIO

_SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".docx": (b"PK\x03\x04",),
    ".doc": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
}
_TEXT_EXTENSIONS = {".txt", ".csv"}


def content_matches_extension(ext: str, data: bytes) -> bool:
    """True when the file's leading bytes are plausible for the claimed extension."""
    ext = (ext or "").lower()
    if ext in _SIGNATURES:
        return any(data.startswith(sig) for sig in _SIGNATURES[ext])
    if ext == ".webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext in _TEXT_EXTENSIONS:
        sample = data[:8192]
        if b"\x00" in sample:
            return False
        try:
            sample.decode("utf-8")
        except UnicodeDecodeError as exc:
            # A multi-byte character cut off at the end of the sample is fine.
            if exc.start < len(sample) - 4:
                return False
        return True
    return False


def read_limited(upload_file: BinaryIO, max_bytes: int) -> bytes:
    """Read at most max_bytes; raise PayloadTooLargeError when the upload is bigger (never loads it all)."""
    from backend.app.core.exceptions import PayloadTooLargeError

    data = upload_file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise PayloadTooLargeError(f"File is too large (limit {max_bytes // (1024 * 1024)} MB)")
    return data


def make_stored_name(original_name: str) -> str:
    """Unguessable stored filename: random id + sanitised, shortened original name."""
    safe_base = re.sub(r"[^a-zA-Z0-9._-]", "_", original_name or "file")
    while ".." in safe_base:
        safe_base = safe_base.replace("..", "_")
    return f"{uuid.uuid4().hex}_{safe_base[-80:]}"
