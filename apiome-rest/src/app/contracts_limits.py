"""Limits and counting for the Contracts check routes — SCT-1.4 (#7377).

The stateless check routes of the Contracts area (``POST /v1/tenants/{tenant}/contracts/check``,
``…/check-trace`` and building cases with ``…/contracts/{slug}/cases/from``) read a whole document
of exchanges and run the check engine over it. Three guards keep them cheap to expose:

* **A per-workspace budget.** :func:`enforce_contract_check_budget` counts one check against the
  workspace's ``contracts_check_rate_limit_per_minute`` and answers ``429
  contracts-check-rate-limited`` with ``Retry-After`` once it is spent. It is separate from the
  general per-key limit of :mod:`app.rate_limit`, as the pre-publish pact check's is.
* **A body limit.** :func:`read_contract_check_body` reads the body as a stream and abandons it at
  ``contracts_check_max_bytes`` with ``413 contracts-check-too-large``, so an oversized upload is
  never held in memory. :func:`read_contract_cases_body` is the same reader for ``…/cases/from``,
  where a HAR capture may be as large as ``contracts_cases_from_max_bytes`` (SCT-3.6).
* **A count, not an audit row.** A check changes nothing, so it writes no ``access_audit`` row;
  :func:`count_contract_check` adds it to an in-process counter (per replica, reset on restart, the
  posture of :mod:`app.import_export_metrics`) and logs one structured line. Every tag comes from a
  closed vocabulary: no tenant, user, payload or free text is ever a tag.

The routes that use these land with SCT-2.5, 3.6 and 4.3; ``docs/contracts-permission-matrix.json``
marks them ``"limits": "check"``.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List, Tuple

from fastapi import HTTPException, Request

from .config import settings
from .logging_config import get_logger
from .rate_limit import FixedWindowRateLimiter, _client_ip

__all__ = [
    "CHECK_KINDS",
    "CHECK_OUTCOMES",
    "CODE_CHECK_RATE_LIMITED",
    "CODE_CHECK_TOO_LARGE",
    "KIND_PUBLIC_CHECK",
    "OTHER",
    "check_counts",
    "count_contract_check",
    "enforce_contract_check_budget",
    "enforce_public_check_project_budget",
    "read_contract_cases_body",
    "read_contract_check_body",
    "read_public_check_body",
    "reset_contract_check_state",
]

_log = get_logger("app.contracts_limits")

#: Problem code of a check refused because the workspace's budget is spent.
CODE_CHECK_RATE_LIMITED = "contracts-check-rate-limited"
#: Problem code of a check whose body is over ``contracts_check_max_bytes``.
CODE_CHECK_TOO_LARGE = "contracts-check-too-large"

#: The anonymous check of a published, public version (SCT-7.5).
KIND_PUBLIC_CHECK = "public-check"
#: The check routes, as counter tags: ``check`` (exchanges), ``check-trace`` (a workflow trace),
#: ``cases-from`` (candidate cases built and checked for review, nothing saved) and ``public-check``.
CHECK_KINDS = frozenset({"check", "check-trace", "cases-from", KIND_PUBLIC_CHECK})
#: How a check ended: ``ok`` (a report was returned, whatever its verdicts), ``invalid`` (the input
#: or reference was refused), ``rate-limited`` and ``too-large``.
CHECK_OUTCOMES = frozenset({"ok", "invalid", "rate-limited", "too-large"})
#: The tag a value outside its vocabulary is folded into — never stored verbatim.
OTHER = "other"

_budget = FixedWindowRateLimiter()
_counts: Dict[Tuple[str, str], int] = {}
_counts_lock = threading.Lock()


def _clamp(value: str, vocabulary: frozenset) -> str:
    """Return ``value`` when it is in ``vocabulary``, else :data:`OTHER`.

    Args:
        value: A candidate tag.
        vocabulary: The closed set of allowed tags.

    Returns:
        The tag to store.
    """
    return value if value in vocabulary else OTHER


def count_contract_check(kind: str, outcome: str, exchanges: int = 0) -> None:
    """Count one stateless check (checks are counted, not audited).

    Args:
        kind: One of :data:`CHECK_KINDS`; anything else is counted as :data:`OTHER`.
        outcome: One of :data:`CHECK_OUTCOMES`; anything else is counted as :data:`OTHER`.
        exchanges: How many exchanges (or trace steps) the check read; logged, never a tag.
    """
    key = (_clamp(kind, CHECK_KINDS), _clamp(outcome, CHECK_OUTCOMES))
    with _counts_lock:
        _counts[key] = _counts.get(key, 0) + 1
    _log.info("contracts.check", kind=key[0], outcome=key[1], exchanges=max(0, int(exchanges)))


def check_counts() -> Dict[str, Dict[str, int]]:
    """A snapshot of the counter, ``{kind: {outcome: count}}``.

    Returns:
        A copy that later counts do not change.
    """
    with _counts_lock:
        snapshot: Dict[str, Dict[str, int]] = {}
        for (kind, outcome), count in sorted(_counts.items()):
            snapshot.setdefault(kind, {})[outcome] = count
        return snapshot


def reset_contract_check_state() -> None:
    """Forget every count and spent budget (for tests and a process that reloads its settings)."""
    global _budget
    with _counts_lock:
        _counts.clear()
    _budget = FixedWindowRateLimiter()


def _spend(key: str, limit: int, kind: str, who: str) -> None:
    """Count one check against a budget, refusing it once the budget is spent.

    Does nothing when rate limiting is switched off (``rate_limit_enabled``).

    Args:
        key: The budget's key.
        limit: The checks it allows per window (at least 1).
        kind: The route's :data:`CHECK_KINDS` tag, counted when the check is refused.
        who: The subject of the refusal's sentence (``this workspace``).

    Raises:
        HTTPException: 429 ``contracts-check-rate-limited`` with ``Retry-After`` (seconds).
    """
    if not settings.rate_limit_enabled:
        return
    limit = max(1, limit)
    window = max(1, settings.rate_limit_window_seconds)
    allowed, _remaining, _reset_after, retry_after = _budget.check(key, limit, window, time.monotonic())
    if allowed:
        return
    count_contract_check(kind, "rate-limited")
    raise HTTPException(
        status_code=429,
        detail={
            "code": CODE_CHECK_RATE_LIMITED,
            "message": f"{who} may run {limit} contract checks per {window} seconds; retry later",
        },
        # Exposed, so a browser on another origin (Browse) can say how long to wait.
        headers={"Retry-After": str(retry_after), "Access-Control-Expose-Headers": "Retry-After"},
    )


def enforce_contract_check_budget(tenant_id: str, kind: str = "check") -> None:
    """Count one check against the workspace's budget, refusing it once the budget is spent.

    Does nothing when rate limiting is switched off (``rate_limit_enabled``).

    Args:
        tenant_id: The caller's workspace; every check route of one workspace shares its budget.
        kind: The route's :data:`CHECK_KINDS` tag, counted when the check is refused.

    Raises:
        HTTPException: 429 ``contracts-check-rate-limited`` with ``Retry-After`` (seconds).
    """
    _spend(
        f"contractscheck:{tenant_id}", settings.contracts_check_rate_limit_per_minute, kind, "this workspace"
    )


def enforce_public_check_project_budget(project_id: str) -> None:
    """Count one anonymous check against its project's budget (SCT-7.5).

    The caller's own budget is spent by :func:`read_public_check_body`; this one bounds what many
    addresses together can ask of one project. It is separate from the workspace's budget, so
    anonymous readers never use up the members' checks.

    Args:
        project_id: The project of the published version.

    Raises:
        HTTPException: 429 ``contracts-check-rate-limited`` with ``Retry-After`` (seconds).
    """
    _spend(
        f"publiccheck:project:{project_id}",
        settings.contracts_public_check_project_rate_limit_per_minute,
        KIND_PUBLIC_CHECK,
        "readers of this API",
    )


async def _read_body(request: Request, limit: int) -> bytes:
    """Read a request body as a stream, refusing it at ``limit`` bytes.

    A declared ``Content-Length`` over the limit is refused before anything is read; otherwise the
    stream is read chunk by chunk and abandoned at the limit.

    Args:
        request: The incoming request.
        limit: The most bytes read.

    Returns:
        The body bytes.

    Raises:
        HTTPException: 413 ``contracts-check-too-large`` naming the limit.
    """
    too_large = HTTPException(
        status_code=413,
        detail={"code": CODE_CHECK_TOO_LARGE, "message": f"the request body is over the limit of {limit} bytes"},
    )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    chunks: List[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


async def read_contract_check_body(request: Request) -> bytes:
    """Read a check request's body, refusing it at ``contracts_check_max_bytes``.

    Use as a FastAPI dependency (see :func:`_read_body`).

    Args:
        request: The incoming request.

    Returns:
        The body bytes.

    Raises:
        HTTPException: 413 ``contracts-check-too-large`` naming the limit.
    """
    return await _read_body(request, max(1, settings.contracts_check_max_bytes))


async def read_contract_cases_body(request: Request) -> bytes:
    """Read the body of ``POST …/cases/from``: the body limit of a check, or a HAR capture's.

    With ``?source=har`` the body is the capture itself, which may be as large as
    ``contracts_cases_from_max_bytes`` (64 MiB by default); any other source sends a small JSON
    body under the check limit. Use as a FastAPI dependency.

    Args:
        request: The incoming request.

    Returns:
        The body bytes.

    Raises:
        HTTPException: 413 ``contracts-check-too-large`` naming the limit that applies.
    """
    if request.query_params.get("source") == "har":
        return await _read_body(request, max(1, settings.contracts_cases_from_max_bytes))
    return await _read_body(request, max(1, settings.contracts_check_max_bytes))


async def read_public_check_body(request: Request) -> bytes:
    """Spend the caller's budget, then read an anonymous check's body (SCT-7.5).

    The budget comes first, so a refused caller's body is never read. It is kept per address: the
    direct peer, as every public limit here (forwarded headers are not trusted). Use as a FastAPI
    dependency.

    Args:
        request: The incoming request.

    Returns:
        The body bytes, at most ``contracts_public_check_max_bytes``.

    Raises:
        HTTPException: 429 ``contracts-check-rate-limited`` with ``Retry-After``; 413
            ``contracts-check-too-large`` naming the limit.
    """
    _spend(
        f"publiccheck:ip:{_client_ip(request)}",
        settings.contracts_public_check_rate_limit_per_minute,
        KIND_PUBLIC_CHECK,
        "each reader",
    )
    try:
        return await _read_body(request, max(1, settings.contracts_public_check_max_bytes))
    except HTTPException:
        count_contract_check(KIND_PUBLIC_CHECK, "too-large")
        raise
