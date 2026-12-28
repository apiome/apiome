"""Which operations an agent may call at all — reads only (REL-26, #8129).

``docs/decisions/0002-mcp-is-read-only.md``: an agent reaches a customer's own API through Apiome's MCP
endpoint with a valid key, and can be talked into anything, so it is offered nothing that writes. There is
no switch and no exception.

This module is that rule and nothing else. It touches no database, so apiome-rest (which seeds and curates
toolsets, :mod:`app.agent_toolsets`) and apiome-mcp (which serves them) apply the same one.

**One limit.** Apiome goes by the method. An API whose ``GET`` changes something is not made safe by this.
"""

from __future__ import annotations

from .canonical_model import Operation, OperationKind

__all__ = ["READ_HTTP_METHODS", "is_write_operation"]

#: HTTP methods that read. Every other method is a write operation.
READ_HTTP_METHODS = frozenset({"GET", "HEAD"})


def is_write_operation(operation: Operation) -> bool:
    """Return whether an operation is a write, which no agent may call.

    An operation with an HTTP method is a read only for ``GET`` and ``HEAD``. Without one, only a
    GraphQL ``query`` is a read. Anything that cannot be shown to be a read counts as a write, an
    unknown verb or an RPC method included.

    Args:
        operation: A canonical operation.

    Returns:
        ``True`` when the operation must never be exposed to agents.
    """
    if operation.http_method:
        return operation.http_method.strip().upper() not in READ_HTTP_METHODS
    return operation.kind != OperationKind.QUERY
