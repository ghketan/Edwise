from typing import Dict, Optional
from fastapi import HTTPException, status


class EdwiseException(HTTPException):
    def __init__(self, status_code: int, detail: str, headers: Optional[Dict[str, str]] = None):
        super().__init__(status_code=status_code, detail=detail, headers=headers)


class NotFoundError(EdwiseException):
    def __init__(self, detail: str = "Resource not found or out of scope"):
        super().__init__(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


class ForbiddenError(EdwiseException):
    def __init__(self, detail: str = "Access forbidden"):
        super().__init__(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


class UnauthorizedError(EdwiseException):
    def __init__(self, detail: str = "Could not validate credentials"):
        super().__init__(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
            headers={"WWW-Authenticate": "Bearer"},
        )


class ConflictError(EdwiseException):
    def __init__(self, detail: str = "Resource conflict or state mismatch"):
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=detail)


class ValidationError(EdwiseException):
    def __init__(self, detail: str = "Validation error"):
        super().__init__(status_code=422, detail=detail)


class BadRequestError(EdwiseException):
    def __init__(self, detail: str = "Bad request"):
        super().__init__(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


class PayloadTooLargeError(EdwiseException):
    def __init__(self, detail: str = "Payload too large"):
        super().__init__(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=detail)


class ServiceUnavailableError(EdwiseException):
    def __init__(self, detail: str = "The server is busy. Please try again in a moment.", retry_after_seconds: int = 15):
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=detail,
            headers={"Retry-After": str(retry_after_seconds)},
        )
