import logging
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.core.context import get_current_context

logger = logging.getLogger(__name__)


class AppError(Exception):
    def __init__(
        self,
        detail: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        code: str = "BAD_REQUEST",
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code
        self.headers = headers


class BadRequestError(AppError):
    def __init__(self, detail: str = "Bad request", code: str = "BAD_REQUEST") -> None:
        super().__init__(detail, status.HTTP_400_BAD_REQUEST, code)


class UnauthorizedError(AppError):
    def __init__(self, detail: str = "Not authenticated", code: str = "UNAUTHORIZED") -> None:
        super().__init__(
            detail,
            status.HTTP_401_UNAUTHORIZED,
            code,
            {"WWW-Authenticate": "Bearer"},
        )


class ForbiddenError(AppError):
    def __init__(
        self,
        detail: str = "Insufficient permissions",
        code: str = "FORBIDDEN",
    ) -> None:
        super().__init__(detail, status.HTTP_403_FORBIDDEN, code)


class NotFoundError(AppError):
    def __init__(self, detail: str = "Resource not found", code: str = "NOT_FOUND") -> None:
        super().__init__(detail, status.HTTP_404_NOT_FOUND, code)


class ConflictError(AppError):
    def __init__(self, detail: str = "Conflict", code: str = "CONFLICT") -> None:
        super().__init__(detail, status.HTTP_409_CONFLICT, code)


class RateLimitedError(AppError):
    def __init__(
        self,
        detail: str = "Too many requests",
        retry_after: int | None = None,
    ) -> None:
        headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
        super().__init__(detail, status.HTTP_429_TOO_MANY_REQUESTS, "RATE_LIMITED", headers)


class ServiceUnavailableError(AppError):
    def __init__(
        self,
        detail: str = "Service unavailable",
        code: str = "SERVICE_UNAVAILABLE",
    ) -> None:
        super().__init__(detail, status.HTTP_503_SERVICE_UNAVAILABLE, code)


def error_response(
    detail: str,
    status_code: int,
    code: str,
    errors: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    ctx = get_current_context()
    body: dict[str, Any] = {
        "detail": detail,
        "code": code,
        "status": status_code,
        "request_id": ctx.request_id if ctx else None,
    }
    if errors is not None:
        body["errors"] = errors
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.detail, exc.status_code, exc.code, headers=exc.headers)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        return error_response(str(exc.detail), exc.status_code, "HTTP_ERROR", headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return error_response(
            "Validation error",
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "VALIDATION_ERROR",
            errors,
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(_request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unhandled exception", exc_info=(type(exc), exc, exc.__traceback__))
        return error_response(
            "Internal server error",
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "INTERNAL_ERROR",
        )
