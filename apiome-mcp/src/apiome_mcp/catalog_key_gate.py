"""API Library key gate — no MCP API key, no access.

Every request to the API Library server (:data:`apiome_mcp.server.mcp`) must present a valid MCP
API key: ``tools/list`` and every ``tools/call``, on HTTP and on stdio alike. The protocol ``ping``
passes without one, and so does the ``initialize`` handshake on stdio, where a host has to connect
before it can send a key; neither returns API Library data. Over HTTP the key travels with every
request, so ``initialize`` needs it too (RCM-5, #7636).

A direct in-process call (``await mcp.list_tools()`` from server code or tests) is not a client
request — it has no MCP request context and no HTTP request — and is not gated. An HTTP request is
always gated, session or not.

The key is verified once per request and recorded for it
(:func:`~apiome_mcp.mcp_auth.bind_current_mcp_auth`), so the other gates and the tools'
:func:`~apiome_mcp.mcp_auth.require_mcp_auth` reuse it instead of checking bcrypt again. On
``tools/call`` the capability gate (:mod:`apiome_mcp.capability_middleware`) runs first — FastMCP
runs the first-added middleware outermost — and has already verified the key, together with the
called tool's tenant policy, in one statement (DBP-1.21); this gate then reuses that verification.
On every other request this gate verifies the key.

A refusal is a JSON-RPC error with code :data:`MCP_KEY_REJECTED_CODE`. On ``tools/call`` the MCP
Python SDK turns any error into an ``isError: true`` tool result, so there a client gets the message
without the code; the tool does not run. A failure to verify (database unreachable, anything
unexpected) fails closed.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import mcp.types as mt
import structlog
from fastmcp.exceptions import AuthorizationError
from fastmcp.server.dependencies import get_http_headers
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from mcp import McpError

from apiome_mcp.database_pool import get_db_pool
from apiome_mcp.mcp_auth import (
    MCP_KEY_REQUIRED_MESSAGE,
    bind_current_mcp_auth,
    current_mcp_auth,
    on_http_request,
    presented_mcp_api_key,
    reset_current_mcp_auth,
    validate_mcp_api_key,
)

_log = structlog.get_logger(__name__)

__all__ = [
    "MCP_KEY_REJECTED_CODE",
    "McpKeyRequiredError",
    "McpKeyRequiredMiddleware",
    "refusing_unverified_key",
]

#: JSON-RPC error code for a missing or unusable MCP API key (server-defined range).
MCP_KEY_REJECTED_CODE = -32001


def _needs_no_key(method: str | None) -> bool:
    """True for the protocol liveness check, and for the handshake of a stdio host."""
    return method == "ping" or (method == "initialize" and not on_http_request())


def _is_in_process(fc: Any) -> bool:
    """True for a direct server call: no MCP request context and no HTTP request in flight."""
    request_context = fc.request_context if fc is not None else None
    return request_context is None and not on_http_request()


def _called_tool(context: MiddlewareContext[Any]) -> str | None:
    """The tool a ``tools/call`` names, so its policy row is read with the key (DBP-1.21)."""
    if context.method != "tools/call":
        return None
    name = getattr(context.message, "name", None)
    return name if isinstance(name, str) and name else None


class McpKeyRequiredError(McpError):
    """The request carried no usable MCP API key. A JSON-RPC error, or an error result on ``tools/call``."""

    def __init__(self, message: str, *, code: int = MCP_KEY_REJECTED_CODE) -> None:
        super().__init__(mt.ErrorData(code=code, message=message))


@contextmanager
def refusing_unverified_key(method: str | None) -> Iterator[None]:
    """Turn any failure to verify a caller into the refusal a client may read; fail closed.

    Both gates that verify a key run it inside this (this one and
    :mod:`apiome_mcp.capability_middleware`), so neither lets exception text through (RCM-9, #7640).

    Args:
        method: The MCP method, for the log.

    Raises:
        McpKeyRequiredError: A missing key, a rejected key (with the validator's reason), or a
            verification that failed for any other reason (fixed text, ``INTERNAL_ERROR``).
    """
    try:
        yield
    except McpKeyRequiredError:
        _log.info("mcp_key_missing", method=method)
        raise
    except AuthorizationError as rejected:
        _log.info("mcp_key_rejected", method=method, reason=str(rejected))
        raise McpKeyRequiredError(str(rejected)) from None
    except Exception:
        _log.warning("mcp_key_verification_unavailable", method=method, exc_info=True)
        raise McpKeyRequiredError(
            "The MCP API key could not be verified; try again later.",
            code=mt.INTERNAL_ERROR,
        ) from None


class McpKeyRequiredMiddleware(Middleware):
    """Refuse every API Library request but ``ping`` (and a stdio ``initialize``) without a valid MCP API key."""

    async def on_request(
        self,
        context: MiddlewareContext[mt.Request[Any, Any]],
        call_next: CallNext[mt.Request[Any, Any], Any],
    ) -> Any:
        if _needs_no_key(context.method):
            return await call_next(context)

        # A request nested in one already verified — the MCP SDK re-runs tools/list inside
        # tools/call to look the tool up — rides on that verification.
        if current_mcp_auth() is not None:
            return await call_next(context)
        fc = context.fastmcp_context
        if _is_in_process(fc):
            return await call_next(context)
        with refusing_unverified_key(context.method):
            secret = await presented_mcp_api_key(
                fc, headers=get_http_headers(include={"authorization"}), message=context.message
            )
            if secret is None or fc is None:
                raise McpKeyRequiredError(MCP_KEY_REQUIRED_MESSAGE)
            auth = await validate_mcp_api_key(get_db_pool(fc), secret, tool_name=_called_tool(context))

        token = bind_current_mcp_auth(auth)
        try:
            return await call_next(context)
        finally:
            reset_current_mcp_auth(token)
