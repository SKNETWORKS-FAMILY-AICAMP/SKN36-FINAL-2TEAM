from datetime import UTC, datetime
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


class ErrorMeta(BaseModel):
    request_id: str


class ResponseMeta(ErrorMeta):
    timestamp: datetime


class SuccessResponse[T](BaseModel):
    success: bool = True
    data: T
    meta: ResponseMeta


class ErrorDetail(BaseModel):
    field: str
    issue: str


class ErrorInfo(BaseModel):
    code: str
    message: str
    details: list[ErrorDetail]


class ErrorResponse(BaseModel):
    success: bool = False
    error: ErrorInfo
    meta: ErrorMeta


def response_meta(request: Request) -> ResponseMeta:
    return ResponseMeta(request_id=request.state.request_id, timestamp=datetime.now(UTC))


def register_error_handlers(app: FastAPI) -> None:
    def error_response(request: Request, error: ApiError, details: list[ErrorDetail]) -> JSONResponse:
        body = ErrorResponse(
            error=ErrorInfo(code=error.code, message=error.message, details=details),
            meta=ErrorMeta(request_id=request.state.request_id),
        )
        return JSONResponse(body.model_dump(mode="json"), status_code=error.status, headers={"Cache-Control": "no-store"})

    @app.middleware("http")
    async def identify_request(request: Request, call_next):
        request.state.request_id = str(uuid4())
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, error: ApiError) -> JSONResponse:
        return error_response(request, error, [])

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, error: RequestValidationError) -> JSONResponse:
        details = [ErrorDetail(field=".".join(map(str, item["loc"])), issue=item["type"]) for item in error.errors()]
        return error_response(request, ApiError(422, "INVALID_INPUT", "입력값을 확인해 주세요."), details)

    @app.exception_handler(HTTPException)
    async def handle_http_error(request: Request, error: HTTPException) -> JSONResponse:
        code = {400: "INVALID_REQUEST", 401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND",
                422: "INVALID_INPUT", 429: "RATE_LIMITED", 503: "SERVICE_UNAVAILABLE"}.get(error.status_code, "HTTP_ERROR")
        response = error_response(request, ApiError(error.status_code, code, "요청을 처리할 수 없습니다."), [])
        for name, value in (error.headers or {}).items():
            response.headers[name] = value
        return response

    @app.exception_handler(OperationalError)
    async def handle_db_unavailable(request: Request, error: OperationalError) -> JSONResponse:
        return error_response(request, ApiError(503, "SERVICE_UNAVAILABLE", "잠시 후 다시 시도해 주세요."), [])
