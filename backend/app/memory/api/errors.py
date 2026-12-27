"""Translate Member 2 ``PortError``s into the shared ``ErrorResponse`` envelope.

Routes use ``MemoryRoute``, which converts any ``PortError`` raised by a handler or its
dependencies into a ``TrustMemoryError`` with an HTTP status; the application's
existing exception handler renders it (with the correlation ID). Messages are the
already-sanitised port messages: no SQL, parameters or stack traces.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

from backend.app.core.errors import TrustMemoryError
from backend.app.ports.base import (
    PortConflictError,
    PortError,
    PortNotFoundError,
    PortTimeoutError,
    PortUnavailableError,
    PortValidationError,
)

_STATUS: tuple[tuple[type[PortError], int], ...] = (
    (PortNotFoundError, 404),
    (PortValidationError, 422),
    (PortConflictError, 409),
    (PortTimeoutError, 504),
    (PortUnavailableError, 503),
)


def http_status_for(exc: PortError) -> int:
    for kind, status in _STATUS:
        if isinstance(exc, kind):
            return status
    return 500


def to_api_error(exc: PortError) -> TrustMemoryError:
    return TrustMemoryError(
        exc.message[:2000] or "Collective memory request failed.",
        code=exc.code,
        http_status=http_status_for(exc),
        retryable=exc.retryable,
        stage=(exc.stage or "MEMORY")[:64],
    )


class MemoryRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except PortError as exc:
                raise to_api_error(exc) from None

        return handler


__all__ = ["MemoryRoute", "http_status_for", "to_api_error"]
