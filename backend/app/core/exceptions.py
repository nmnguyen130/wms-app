import logging

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.context import get_current_context

logger = logging.getLogger(__name__)


class AppException(HTTPException):
    def __init__(
        self,
        detail: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        error_code: str = "BAD_REQUEST",
        headers: dict[str, str] | None = None,
    ):
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error_code = error_code

    @classmethod
    def unauthorized(cls, detail: str = "Not authenticated", error_code: str = "UNAUTHORIZED"):
        return cls(detail, status.HTTP_401_UNAUTHORIZED, error_code)

    @classmethod
    def forbidden(cls, detail: str = "Insufficient permissions"):
        return cls(detail, status.HTTP_403_FORBIDDEN, "FORBIDDEN")

    @classmethod
    def not_found(cls, detail: str = "Resource not found"):
        return cls(detail, status.HTTP_404_NOT_FOUND, "NOT_FOUND")

    @classmethod
    def conflict(cls, detail: str = "Conflict"):
        return cls(detail, status.HTTP_409_CONFLICT, "CONFLICT")

    @classmethod
    def too_many_requests(cls, detail: str = "Too many requests", retry_after: int | None = None):
        headers = {"Retry-After": str(retry_after)} if retry_after else None
        return cls(detail, status.HTTP_429_TOO_MANY_REQUESTS, "RATE_LIMITED", headers=headers)


def _error_response(
    detail: str,
    status_code: int,
    error_code: str,
    errors: list[dict] | None = None,
) -> JSONResponse:
    context = get_current_context()
    content: dict = {
        "detail": detail,
        "error_code": error_code,
        "status_code": status_code,
        "request_id": context.request_id if context else None,
    }
    if errors is not None:
        content["errors"] = errors
    return JSONResponse(status_code=status_code, content=content)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        return _error_response(
            str(exc.detail),
            exc.status_code,
            getattr(exc, "error_code", "HTTP_ERROR"),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = [
            {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]}
            for e in exc.errors()
        ]
        return _error_response(
            "Validation error",
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "VALIDATION_ERROR",
            errors,
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled exception", exc_info=(type(exc), exc, exc.__traceback__))
        return _error_response(
            "Internal server error",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
        )
