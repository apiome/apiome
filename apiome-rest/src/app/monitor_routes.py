"""The monitor site's routes in apiome-rest (OPS-1.26, #8383).

``/v1/monitor`` is where the monitor API of #8177 lives. This module holds the session's own routes
and the guard that keeps the monitor site read-only:

* ``GET /v1/monitor/session``: whether the presented monitor session is valid, and until when.
* ``DELETE /v1/monitor/session``: sign that session out. apiome-ui calls it when someone signs out
  of ``/monitor``, so this process's copy of the sign-out list has it even while PostgreSQL is down.

Every route answers 404 while ``MONITOR_PASSWORD`` is unset. Only a monitor session opens them: an
admin session does not.

**Read-only** (owner, 2026-12-30). The monitor API accepts no request that changes anything: sign-out
is its one write (:data:`MONITOR_WRITE_ROUTES`), and ``test_monitor_routes.py`` lists the routes under
``/v1/monitor`` and fails when another accepts a write. :class:`MonitorReadOnlyMiddleware` refuses,
anywhere in the API, a request that would change something while it carries a monitor session, as
the ``X-Monitor-Session`` header or the ``monitor_session`` cookie.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .monitor_session import (
    MonitorSessionClaims,
    is_monitor_site_enabled,
    monitor_session_token,
    read_monitor_session_claims,
    require_monitor_session,
    require_monitor_site,
    revoke_monitor_session,
)

#: Prefix of every monitor route.
MONITOR_PREFIX = "/v1/monitor"

#: The only (method, path) pairs under the monitor prefix that write: signing out.
MONITOR_WRITE_ROUTES = frozenset({("DELETE", f"{MONITOR_PREFIX}/session")})

#: Name of the cookie that carries the monitor session (as in apiome-ui).
MONITOR_SESSION_COOKIE = "monitor_session"

#: Methods that change nothing.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

router = APIRouter(
    prefix=MONITOR_PREFIX,
    tags=["monitor"],
    dependencies=[Depends(require_monitor_site)],
)


class MonitorSessionView(BaseModel):
    """A valid monitor session."""

    subject: str = Field(..., description="Always `monitor`.")
    expires_at: datetime = Field(..., description="When the session ends by itself.")


class MonitorSignOutResult(BaseModel):
    """What signing out did."""

    signed_out: bool = Field(
        ..., description="Whether a session was signed out (`false`: the token was no session)."
    )
    database: bool = Field(
        ...,
        description=(
            "Whether PostgreSQL has the sign-out too. `false` while PostgreSQL is down: the sign-out "
            "holds in this process and is written once PostgreSQL answers."
        ),
    )


def _to_datetime(epoch_ms: int) -> datetime:
    """Convert epoch milliseconds to an aware UTC datetime."""
    return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc)


@router.get(
    "/session",
    response_model=MonitorSessionView,
    summary="Check a monitor session",
    responses={
        401: {"description": "No monitor session"},
        403: {"description": "Forged, expired, signed out, or not a monitor session"},
        404: {"description": "The monitor site is off (MONITOR_PASSWORD unset)"},
    },
)
def get_monitor_session(
    claims: MonitorSessionClaims = Depends(require_monitor_session),
) -> MonitorSessionView:
    """Return the presented monitor session's subject and expiry.

    The session is read from the ``monitor_session`` cookie or the ``X-Monitor-Session`` header.
    Works with PostgreSQL stopped.

    Args:
        claims: The verified session (dependency).

    Returns:
        The session's subject and expiry.
    """
    return MonitorSessionView(subject="monitor", expires_at=_to_datetime(claims["exp"]))


@router.delete(
    "/session",
    response_model=MonitorSignOutResult,
    summary="Sign a monitor session out",
    responses={
        401: {"description": "No monitor session"},
        404: {"description": "The monitor site is off (MONITOR_PASSWORD unset)"},
    },
)
def delete_monitor_session(
    token: Optional[str] = Depends(monitor_session_token),
) -> MonitorSignOutResult:
    """Sign the presented monitor session out, at once and on the server.

    Its token id goes on the sign-out list in this process's memory and in PostgreSQL (later, if
    PostgreSQL is down). Signing out a session that is already signed out is not an error.

    Args:
        token: The ``monitor_session`` cookie or ``X-Monitor-Session`` header (dependency).

    Returns:
        Whether a session was signed out, and whether PostgreSQL has it.

    Raises:
        HTTPException: ``401`` when no session is presented.
    """
    if not token:
        raise HTTPException(status_code=401, detail="Monitor site sign-in required.")
    claims = read_monitor_session_claims(token)
    if claims is None:
        return MonitorSignOutResult(signed_out=False, database=False)
    database = revoke_monitor_session(claims["jti"], claims["exp"])
    return MonitorSignOutResult(signed_out=True, database=database)


class MonitorReadOnlyMiddleware:
    """Pure-ASGI: refuse a request that would change something while it carries a monitor session.

    A monitor session is for reading. A request with an ``X-Monitor-Session`` header or a
    ``monitor_session`` cookie, or to a monitor route, whose method is not ``GET``, ``HEAD`` or
    ``OPTIONS`` is answered ``405`` before any route runs, unless it is one of
    :data:`MONITOR_WRITE_ROUTES` (signing out). While the monitor site is off, every request under
    ``/v1/monitor`` is answered ``404``, whatever its method.
    """

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI app.

        Args:
            app: The downstream ASGI application.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or answer 405 for a write made with a monitor session.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] == "http" and not is_monitor_site_enabled() and _on_monitor_route(
            scope.get("path", "")
        ):
            # The site is off: every monitor address is a 404, whatever the method.
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        if scope["type"] == "http" and refuses_write(
            scope.get("method", "GET"),
            scope.get("path", ""),
            _carries_monitor_session(scope.get("headers", [])),
        ):
            response = JSONResponse(
                {"detail": "The monitor site is read-only."},
                status_code=405,
                headers={"Allow": "GET, HEAD, OPTIONS"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def refuses_write(method: str, path: str, has_monitor_session: bool) -> bool:
    """Whether a request is a write the monitor site's read-only rule refuses.

    Args:
        method: The HTTP method.
        path: The request path.
        has_monitor_session: Whether it carries an ``X-Monitor-Session`` header or a
            ``monitor_session`` cookie.

    Returns:
        ``True`` for a write (any method but GET, HEAD, OPTIONS) made with a monitor session or to a
        monitor route, other than signing out.
    """
    method = method.upper()
    if method in SAFE_METHODS:
        return False
    normalized = path.rstrip("/") or "/"
    if (method, normalized) in MONITOR_WRITE_ROUTES:
        return False
    return has_monitor_session or _on_monitor_route(normalized)


def _carries_monitor_session(headers: list[tuple[bytes, bytes]]) -> bool:
    """Whether raw ASGI headers carry a monitor session: the header, or the cookie by name.

    Only presence counts, never validity: a write made with any monitor session is refused.
    """
    for name, value in headers:
        lowered = name.lower()
        if lowered == b"x-monitor-session":
            return True
        if lowered == b"cookie":
            for part in value.decode("latin-1").split(";"):
                if part.split("=", 1)[0].strip() == MONITOR_SESSION_COOKIE:
                    return True
    return False


def _on_monitor_route(path: str) -> bool:
    """Whether ``path`` is under :data:`MONITOR_PREFIX`."""
    normalized = path.rstrip("/") or "/"
    return normalized == MONITOR_PREFIX or normalized.startswith(f"{MONITOR_PREFIX}/")
