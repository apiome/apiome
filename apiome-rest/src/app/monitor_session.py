"""Server-side verification of the monitor site's session (OPS-1.26, #8383).

The monitor site (``/monitor`` in apiome-ui) shows the Operations and Adoption dashboards behind a
password of its own. Its session is built like the admin console's (:mod:`app.admin_session`) and
shares nothing with it:

* token ``"<base64url(payload)>.<base64url(HMAC-SHA256(payload))>"``, base64url without padding;
* payload ``{"v": 1, "sub": "monitor", "jti": "<uuid>", "iat": <ms>, "exp": <ms>}``;
* signed with ``MONITOR_SESSION_SECRET``, or a key derived from ``MONITOR_PASSWORD`` as
  ``"apiome-monitor-session:<password>"`` (``apiome-ui/lib/auth/monitor-config.ts``);
* an admin session token is refused here (other subject, other key), and a monitor token is refused
  by :mod:`app.admin_session` for the same reasons.

With ``MONITOR_PASSWORD`` unset the site is off: :func:`require_monitor_site` answers 404 for every
monitor route.

**The sign-out list is not kept only in PostgreSQL.** The monitor site matters most on the day
PostgreSQL is down, so the list lives in two places:

1. this process's memory (:data:`_signed_out`): the UI tells REST of each sign-out
   (``DELETE /v1/monitor/session``), which is written here first and checked here first;
2. ``apiome.monitor_session_revocations`` in PostgreSQL, so the list survives a restart and holds
   the sign-outs REST was not told of directly.

After a restart the memory is empty. Until the list has been read from PostgreSQL once, a token
issued before this process started cannot be vouched for and is refused (fail closed). While
PostgreSQL does not answer it is not asked again for :data:`DATABASE_RETRY_SECONDS`, and no check waits for it longer
than :data:`DATABASE_TIMEOUT_SECONDS`.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from typing import Callable, Dict, Optional, TypedDict

from fastapi import Cookie, Header, HTTPException

from .config import settings

logger = logging.getLogger(__name__)

# Payload format version and subject. Must match MONITOR_SESSION_KIND in the UI.
_MONITOR_SESSION_VERSION = 1
_MONITOR_SESSION_SUBJECT = "monitor"

# Shape of a ``jti``: the UI mints a random UUID, and the sign-out table stores a ``uuid``.
_JTI_PATTERN = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

#: How long to leave PostgreSQL alone after it failed to answer, in seconds.
DATABASE_RETRY_SECONDS = 30.0

#: How long one PostgreSQL call may take before it counts as unreachable, in seconds (as the UI's
#: ``DATABASE_TIMEOUT_MS``). A PostgreSQL that hangs must not hold up the page that says so.
DATABASE_TIMEOUT_SECONDS = 2.0


class MonitorSessionClaims(TypedDict):
    """Claims of a verified monitor session token that callers need."""

    jti: str
    """Token id; the key a sign-out records."""
    iat: int
    """Issued-at, epoch milliseconds."""
    exp: int
    """Expiry, epoch milliseconds."""


def _now_ms() -> int:
    """Return the wall clock in epoch milliseconds."""
    return int(time.time() * 1000)


def monitor_password() -> Optional[str]:
    """Return ``MONITOR_PASSWORD``, or ``None`` when it is unset or blank (the site is off)."""
    value = settings.monitor_password
    return value if value and value.strip() else None


def is_monitor_site_enabled() -> bool:
    """Whether the monitor site is on: ``MONITOR_PASSWORD`` is set."""
    return monitor_password() is not None


def _resolve_signing_key() -> Optional[str]:
    """Resolve the key that verifies monitor sessions, as the UI's ``resolveMonitorSigningKey``.

    Returns:
        ``MONITOR_SESSION_SECRET`` when set, else a key derived from ``MONITOR_PASSWORD``; ``None``
        when the site is off (every token is then refused).
    """
    password = monitor_password()
    if not password:
        return None
    dedicated = (settings.monitor_session_secret or "").strip()
    return dedicated or f"apiome-monitor-session:{password.strip()}"


def monitor_settings_problem() -> Optional[str]:
    """Say what is wrong with the monitor settings, if anything.

    Returns:
        A message naming the setting to change when ``MONITOR_PASSWORD`` equals ``ADMIN_PASSWORD``
        or ``MONITOR_SESSION_SECRET`` equals ``ADMIN_SESSION_SECRET``; ``None`` otherwise.
    """
    password = monitor_password()
    if not password:
        return None
    admin_password = (settings.admin_password or "").strip()
    if admin_password and admin_password == password.strip():
        return (
            "MONITOR_PASSWORD is the same as ADMIN_PASSWORD. "
            "Give the monitor site a password of its own."
        )
    secret = (settings.monitor_session_secret or "").strip()
    admin_secret = (settings.admin_session_secret or "").strip()
    if secret and admin_secret and secret == admin_secret:
        return (
            "MONITOR_SESSION_SECRET is the same as ADMIN_SESSION_SECRET. "
            "Give the monitor site a secret of its own."
        )
    return None


def validate_monitor_settings() -> None:
    """Refuse to start when one password or key would open both the monitor site and the console.

    Raises:
        RuntimeError: Naming the setting to change.
    """
    problem = monitor_settings_problem()
    if problem:
        raise RuntimeError(f"Refusing to start: {problem}")


def _b64url_decode(segment: str) -> bytes:
    """Decode an unpadded base64url string, restoring the padding Python requires."""
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded)


def _sign(encoded_payload: str, key: str) -> str:
    """Return the unpadded base64url HMAC-SHA256 of ``encoded_payload`` under ``key``."""
    digest = hmac.new(key.encode("utf-8"), encoded_payload.encode("utf-8"), sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _is_int(value: object) -> bool:
    """Whether ``value`` is an int and not a bool (a stray ``true`` is no timestamp)."""
    return isinstance(value, int) and not isinstance(value, bool)


def read_monitor_session_claims(
    token: Optional[str], now_ms: Optional[int] = None
) -> Optional[MonitorSessionClaims]:
    """Check a token's signature, shape, subject and expiry, without the sign-out list.

    Args:
        token: The raw token (cookie or header value), or ``None`` when absent.
        now_ms: Current time in epoch milliseconds (injectable for tests).

    Returns:
        The claims when the token is a valid, unexpired monitor token; otherwise ``None``.
    """
    if not token:
        return None
    key = _resolve_signing_key()
    if not key:
        return None

    dot = token.find(".")
    if dot <= 0 or dot == len(token) - 1:
        return None
    encoded, signature = token[:dot], token[dot + 1:]
    if not hmac.compare_digest(signature, _sign(encoded, key)):
        return None

    try:
        payload = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("v") != _MONITOR_SESSION_VERSION or payload.get("sub") != _MONITOR_SESSION_SUBJECT:
        return None
    jti, iat, exp = payload.get("jti"), payload.get("iat"), payload.get("exp")
    if not isinstance(jti, str) or not _JTI_PATTERN.match(jti):
        return None
    if not _is_int(iat) or not _is_int(exp):
        return None

    current_ms = now_ms if now_ms is not None else _now_ms()
    if exp <= current_ms:
        return None
    return {"jti": jti, "iat": iat, "exp": exp}


# --------------------------------------------------------------------------------------------
# The sign-out list: memory first, PostgreSQL second
# --------------------------------------------------------------------------------------------

_lock = threading.Lock()
_signed_out: Dict[str, int] = {}
"""Signed-out token ids known to this process, each with the token's expiry (epoch ms)."""
_pending_writes: Dict[str, int] = {}
"""Sign-outs not yet written to PostgreSQL."""
_state = {
    "started_at_ms": _now_ms(),
    "loaded_from_database": False,
    "database_quiet_until": 0.0,
}


def _forget_expired(now_ms: int) -> None:
    """Drop entries whose token has expired (it is refused by its expiry anyway). Hold the lock."""
    for table in (_signed_out, _pending_writes):
        for jti in [j for j, exp in table.items() if exp <= now_ms]:
            del table[jti]


def _db_execute(sql: str, params: tuple = ()) -> list:
    """Run one statement on the shared database and return its rows.

    Imported here so this module stays importable (and its pure checks testable) without the
    database layer.
    """
    from .database import db

    return db.execute_query(sql, params) or []


#: The one thread that talks to PostgreSQL, so that a check can stop waiting for it.
_database_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="monitor-sign-outs")


def _ask_database(sql: str, params: tuple = ()) -> list:
    """Run one statement, waiting :data:`DATABASE_TIMEOUT_SECONDS` at most.

    Raises:
        TimeoutError: PostgreSQL did not answer in time. The statement may still run: every one of
            this module's can run twice or late without harm.
    """
    future = _database_thread.submit(lambda: _db_execute(sql, params))
    try:
        return future.result(timeout=DATABASE_TIMEOUT_SECONDS)
    finally:
        future.cancel()


def _with_database(work: Callable[[], None]) -> bool:
    """Write pending sign-outs and run ``work`` on PostgreSQL, unless it failed recently.

    Args:
        work: What to do once the pending writes are in.

    Returns:
        ``True`` when PostgreSQL answered; ``False`` when it was skipped or failed.
    """
    now = time.monotonic()
    if now < _state["database_quiet_until"]:
        return False
    try:
        for jti, exp in list(_pending_writes.items()):
            _ask_database(
                "INSERT INTO apiome.monitor_session_revocations (jti, expires_at) "
                "VALUES (%s, to_timestamp(%s::double precision / 1000)) "
                "ON CONFLICT (jti) DO NOTHING RETURNING jti",
                (jti, exp),
            )
            _pending_writes.pop(jti, None)
        work()
        return True
    except Exception:  # noqa: BLE001 - PostgreSQL down: fall back to the copy in memory
        _state["database_quiet_until"] = now + DATABASE_RETRY_SECONDS
        logger.warning(
            "Monitor sign-out list: PostgreSQL did not answer; using the copy in memory",
            exc_info=True,
        )
        return False


def is_monitor_session_revoked(jti: str, issued_at_ms: int, now_ms: Optional[int] = None) -> bool:
    """Whether the monitor session with this token id was signed out.

    Args:
        jti: The token id of a token whose signature already verified.
        issued_at_ms: The token's ``iat``.
        now_ms: Current time in epoch milliseconds (injectable for tests).

    Returns:
        ``True`` when it was signed out, or when that can't be known (a token older than this
        process while the list has never been read from PostgreSQL): fail closed.
    """
    current = now_ms if now_ms is not None else _now_ms()
    with _lock:
        _forget_expired(current)
        if jti in _signed_out:
            return True

        def lookup() -> None:
            if not _state["loaded_from_database"]:
                rows = _ask_database(
                    "SELECT jti::text AS jti, (extract(epoch from expires_at) * 1000)::bigint AS exp "
                    "FROM apiome.monitor_session_revocations WHERE expires_at > now()"
                )
                for row in rows:
                    _signed_out[str(row["jti"])] = int(row["exp"])
                _state["loaded_from_database"] = True
                return
            rows = _ask_database(
                "SELECT (extract(epoch from expires_at) * 1000)::bigint AS exp "
                "FROM apiome.monitor_session_revocations WHERE jti = %s LIMIT 1",
                (jti,),
            )
            if rows:
                _signed_out[jti] = int(rows[0]["exp"])

        answered = _with_database(lookup)
        if jti in _signed_out:
            return True
        if answered or _state["loaded_from_database"]:
            return False
        return issued_at_ms < _state["started_at_ms"]


def revoke_monitor_session(jti: str, expires_at_ms: int, now_ms: Optional[int] = None) -> bool:
    """Put a session on the sign-out list: in memory at once, in PostgreSQL now or later.

    Args:
        jti: The token id being signed out.
        expires_at_ms: The token's own expiry, epoch milliseconds.
        now_ms: Current time in epoch milliseconds (injectable for tests).

    Returns:
        ``True`` when PostgreSQL has the entry too; ``False`` when only memory has it for now.
    """
    current = now_ms if now_ms is not None else _now_ms()
    with _lock:
        _forget_expired(current)
        _signed_out[jti] = expires_at_ms
        _pending_writes[jti] = expires_at_ms
        return _with_database(
            lambda: _ask_database(
                "DELETE FROM apiome.monitor_session_revocations WHERE expires_at < now() "
                "RETURNING jti"
            )
        )


def reset_monitor_revocations_for_tests(started_at_ms: Optional[int] = None) -> None:
    """Forget everything this process knows, as a restart would. For tests only."""
    with _lock:
        _signed_out.clear()
        _pending_writes.clear()
        _state["started_at_ms"] = started_at_ms if started_at_ms is not None else _now_ms()
        _state["loaded_from_database"] = False
        _state["database_quiet_until"] = 0.0


def verify_monitor_session_token(token: Optional[str], now_ms: Optional[int] = None) -> bool:
    """Verify a monitor session: signature, shape, subject and expiry, then the sign-out list.

    Args:
        token: The raw token (cookie or header value), or ``None`` when absent.
        now_ms: Current time in epoch milliseconds (injectable for tests).

    Returns:
        ``True`` only for a valid, unexpired monitor token that was not signed out.
    """
    claims = read_monitor_session_claims(token, now_ms)
    if claims is None:
        return False
    try:
        return not is_monitor_session_revoked(claims["jti"], claims["iat"], now_ms)
    except Exception:  # noqa: BLE001 - any failure must refuse, never admit
        logger.exception("Monitor sign-out list could not be read; refusing the session")
        return False


# --------------------------------------------------------------------------------------------
# FastAPI dependencies
# --------------------------------------------------------------------------------------------


def require_monitor_site() -> None:
    """FastAPI dependency: answer 404 while the monitor site is off (``MONITOR_PASSWORD`` unset).

    Raises:
        HTTPException: ``404`` when the site is off.
    """
    if not is_monitor_site_enabled():
        raise HTTPException(status_code=404, detail="Not Found")


def monitor_session_token(
    monitor_session: Optional[str] = Cookie(default=None),
    x_monitor_session: Optional[str] = Header(default=None, alias="X-Monitor-Session"),
) -> Optional[str]:
    """Read the monitor session from the ``monitor_session`` cookie or ``X-Monitor-Session``.

    Args:
        monitor_session: Value of the cookie, if present (wins when both are present).
        x_monitor_session: Value of the header, if present (server-to-server callers).

    Returns:
        The raw token, or ``None``.
    """
    return monitor_session or x_monitor_session


def require_monitor_session(
    monitor_session: Optional[str] = Cookie(default=None),
    x_monitor_session: Optional[str] = Header(default=None, alias="X-Monitor-Session"),
) -> MonitorSessionClaims:
    """FastAPI dependency: allow the request only for a verified monitor session.

    Never accepts an admin session: an ``admin_session`` cookie or ``X-Admin-Session`` header is
    not read, and an admin token sent as the monitor session fails verification.

    Raises:
        HTTPException: ``404`` while the site is off; ``401`` with no session; ``403`` when the
            session is forged, expired, signed out or not a monitor session.

    Returns:
        The verified claims.
    """
    require_monitor_site()
    token = monitor_session_token(monitor_session, x_monitor_session)
    if not token:
        raise HTTPException(status_code=401, detail="Monitor site sign-in required.")
    claims = read_monitor_session_claims(token)
    if claims is None or not verify_monitor_session_token(token):
        raise HTTPException(status_code=403, detail="Invalid, expired or signed-out monitor session.")
    return claims
