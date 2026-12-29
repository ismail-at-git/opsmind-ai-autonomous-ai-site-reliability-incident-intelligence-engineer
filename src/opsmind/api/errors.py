"""One error format for every failure: a stable code, a safe message and the request ID."""

import logging
import re
import time
import uuid
from collections.abc import Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from opsmind.domain.errors import ConflictError, NotFoundError
from opsmind.logs import request_context

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
HEALTH = "/api/v1/health"  # asked every few seconds


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    fields: list[str] = []


class ErrorResponse(BaseModel):
    error: ErrorBody


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def request_id(request: Request) -> str:
    return str(request.scope.get("opsmind.request_id", ""))


def _respond(
    request: Request,
    status: int,
    code: str,
    message: str,
    fields: list[str] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorBody(
        code=code, message=message, request_id=request_id(request), fields=fields or []
    )
    return JSONResponse(ErrorResponse(error=body).model_dump(), status, headers=headers)


class RequestGuard:
    """Gives each request an ID and refuses oversized bodies before they are read."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        identifier = str(uuid.uuid4())
        scope["opsmind.request_id"] = identifier
        request_context.set(identifier)
        started = time.monotonic()
        status = 500

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [*message.get("headers", []), (b"x-request-id", identifier.encode())]
                if scope["path"].startswith("/api/"):
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        headers = dict(scope["headers"])
        length = headers.get(b"content-length", b"0")
        refused: JSONResponse | None = None
        if b"transfer-encoding" in headers:
            refused = _respond(Request(scope), 411, "length_required", "Send a Content-Length.")
        elif not re.fullmatch(rb"\d{1,12}", length) or int(length) > MAX_BODY_BYTES:
            refused = _respond(Request(scope), 413, "too_large", "The request is too large.")
        try:
            await (refused or self.app)(scope, receive, send_with_id)
        finally:
            route = scope.get("route")
            fields = {
                "method": scope["method"],
                # The pattern, not the address: an address may contain what someone typed.
                "route": getattr(route, "path", "other"),
                "status": status,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
            level = logging.DEBUG if fields["route"].startswith(HEALTH) else logging.INFO
            logger.log(level, "request", extra={"fields": fields})


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError) -> JSONResponse:
        return _respond(request, error.status, error.code, error.message, headers=error.headers)

    @app.exception_handler(NotFoundError)
    async def not_found(request: Request, error: NotFoundError) -> JSONResponse:
        return _respond(request, 404, error.code, error.message)

    @app.exception_handler(ConflictError)
    async def conflict(request: Request, error: ConflictError) -> JSONResponse:
        return _respond(request, 409, error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        # Name the fields and the problem, but never repeat the submitted values.
        problems = [
            f"{'.'.join(str(part) for part in item['loc'][1:])}: {item['msg']}"
            for item in error.errors()
        ]
        return _respond(request, 422, "invalid_request", "Check the listed fields.", problems)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(error.status_code, "http_error")
        return _respond(
            request, error.status_code, code, "Request not possible.", headers=error.headers
        )

    async def unavailable(request: Request, error: Exception) -> JSONResponse:
        logger.warning(
            "database problem %s request_id=%s", type(error).__name__, request_id(request)
        )
        return _respond(
            request,
            503,
            "database_unavailable",
            "The database is unavailable. Try again shortly.",
            headers={"Retry-After": "5"},
        )

    for kind in (OperationalError, InterfaceError, PoolTimeoutError):
        app.add_exception_handler(kind, unavailable)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, _: Exception) -> JSONResponse:
        # Uvicorn logs the traceback. The client gets only the ID to quote.
        return _respond(request, 500, "internal_error", "Something went wrong.")
