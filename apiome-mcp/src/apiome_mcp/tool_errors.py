"""What an API Library tool may say when it fails (RCM-9, #7640).

The server masks unexpected exceptions (``mask_error_details=True``), so only the text of a
:class:`~fastmcp.exceptions.ToolError` reaches the client. This module holds the ways to make one:

* :class:`InvalidToolArgumentError` — the caller's own input is wrong; the message says how.
* :func:`logged_tool_error` — something behind the server failed; the client gets fixed text and a
  correlation id, and the operator's log gets the cause under the same id.
* :func:`sanitize_upstream_errors` — the second of these for every database or HTTP error a tool
  builder lets through.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import Any, ParamSpec, TypeVar

import httpx
import psycopg
import structlog
from fastmcp.exceptions import ToolError

__all__ = ["InvalidToolArgumentError", "logged_tool_error", "sanitize_upstream_errors"]

_log = structlog.get_logger(__name__)

P = ParamSpec("P")
R = TypeVar("R")


class InvalidToolArgumentError(ToolError, ValueError):
    """An argument of a ``tools/call`` is wrong. The message is written for the client."""


def logged_tool_error(message: str, *, event: str, **log_fields: Any) -> ToolError:
    """Log a failure under a new correlation id and return the error that names only that id.

    Args:
        message: Fixed text for the client, without a final full stop. Never put exception text,
            an address or an upstream body in it.
        event: The log event name.
        **log_fields: What the operator needs (``exc_info``, ``status_code``, ``body``); logged only.

    Returns:
        ``ToolError("<message> (correlation id: <id>).")``, for the caller to raise.
    """
    correlation_id = uuid.uuid4().hex
    _log.warning(event, correlation_id=correlation_id, **log_fields)
    return ToolError(f"{message} (correlation id: {correlation_id}).")


def sanitize_upstream_errors(build: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Turn a tool builder's ``psycopg.Error`` / ``httpx.HTTPError`` into fixed text.

    Args:
        build: An ``async`` tool builder. Its name is logged with the cause.

    Returns:
        The builder, raising :func:`logged_tool_error`'s ``ToolError`` for those errors.
    """

    @wraps(build)
    async def sanitized(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await build(*args, **kwargs)
        except (psycopg.Error, httpx.HTTPError) as exc:
            raise logged_tool_error(
                "The call failed: the database or an upstream service did not answer. Try again later",
                event="mcp_tool_upstream_error",
                builder=build.__name__,
                exc_info=exc,
            ) from None

    return sanitized
