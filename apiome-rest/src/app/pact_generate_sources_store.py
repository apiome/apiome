"""Read the other sources a pact is generated from: past traffic, and the mock's scenarios — PFX-9.5 (#7323).

A recorded session (PFX-9.1) is one source. This module reads the two others, inside the caller's
tenant only:

* **Past traffic** — every live captured call to one mock version that was tagged for one
  consumer (any of its versions), narrowed to a window and, optionally, to one caller: the API
  key the calls were made with, or calls made with none. Calls are read newest first up to
  :data:`MAX_TRAFFIC_CALLS` and handed to the engine in the order they were made; a range holding
  more says so (never a silent cut). Captured calls carry no environment label, so the history
  cannot be narrowed by one.
* **The mocked version** — by project slug and version label — with its stored ``mock_settings``,
  which :mod:`app.pact_generate_scenarios` reads the scenarios from.

Expired captures are never read (``expires_at > CURRENT_TIMESTAMP`` on every statement).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .pact_capture_store import CaptureNotFoundError, read_settings
from .pact_capture_store import _json as decode_json  # the decoding list_calls applies

__all__ = [
    "CALLER_NONE",
    "MAX_CALLERS",
    "MAX_TRAFFIC_CALLS",
    "TrafficFilter",
    "find_version",
    "traffic_calls",
    "traffic_summary",
]

#: The ``caller`` filter for calls made without an API key (a capture URL, a public mock).
CALLER_NONE = "none"

#: Most calls one generation reads from the history (one session holds at most 5,000, too).
MAX_TRAFFIC_CALLS = 5000

#: Most callers the summary lists, most calls first.
MAX_CALLERS = 50


@dataclass(frozen=True)
class TrafficFilter:
    """Which captured calls are "past traffic".

    Attributes:
        version_id: The mocked version (already known to be the tenant's).
        consumer: The consumer the calls were tagged for (any of its versions).
        since: Only calls captured at or after this instant.
        until: Only calls captured before this instant.
        caller: ``None`` for any caller, :data:`CALLER_NONE` for calls made without an API key,
            else the API key's id.
    """

    version_id: str
    consumer: str
    since: Optional[datetime] = None
    until: Optional[datetime] = None
    caller: Optional[str] = None


def find_version(execute_query: Any, tenant_id: str, project: str, version: str) -> Dict[str, Any]:
    """One live version of the tenant, by project slug and version label.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        project: The project slug.
        version: The version label.

    Returns:
        ``version_id``, ``project_id``, ``project`` (slug), ``version`` (label) and the raw
        ``mock_settings``.

    Raises:
        CaptureNotFoundError: ``capture-version-not-found`` when it is not the tenant's.
    """
    rows = (
        execute_query(
            """
        SELECT v.id::text AS version_id, p.id::text AS project_id, v.mock_settings
        FROM apiome.versions v
        INNER JOIN apiome.projects p ON p.id = v.project_id AND p.deleted_at IS NULL
        WHERE p.tenant_id = %s::uuid AND p.slug = %s AND v.version_id = %s AND v.deleted_at IS NULL
        """,
            (tenant_id, project, version),
        )
        or []
    )
    if not rows:
        raise CaptureNotFoundError("capture-version-not-found", f"No version {version!r} of project {project!r}.")
    row = dict(rows[0])
    return {
        "version_id": str(row["version_id"]),
        "project_id": str(row["project_id"]),
        "project": project,
        "version": version,
        "mock_settings": row.get("mock_settings"),
    }


def _where(tenant_id: str, traffic: TrafficFilter, *, with_caller: bool = True) -> Tuple[str, List[Any]]:
    """The ``FROM … WHERE`` of a traffic read, bound to the tenant on both tables."""
    sql = """
        FROM apiome.mock_consumer_capture_call c
        INNER JOIN apiome.mock_consumer_capture_session s
          ON s.id = c.session_id AND s.tenant_id = c.tenant_id
        WHERE c.tenant_id = %s::uuid AND s.version_id = %s::uuid AND s.consumer = %s
          AND c.expires_at > CURRENT_TIMESTAMP AND s.expires_at > CURRENT_TIMESTAMP
    """
    params: List[Any] = [tenant_id, traffic.version_id, traffic.consumer]
    if traffic.since is not None:
        sql += " AND c.captured_at >= %s"
        params.append(traffic.since)
    if traffic.until is not None:
        sql += " AND c.captured_at < %s"
        params.append(traffic.until)
    if with_caller and traffic.caller == CALLER_NONE:
        sql += " AND c.api_key_id IS NULL"
    elif with_caller and traffic.caller is not None:
        sql += " AND c.api_key_id = %s::uuid"
        params.append(traffic.caller)
    return sql, params


def _count(execute_query: Any, tenant_id: str, traffic: TrafficFilter) -> Dict[str, Any]:
    sql, params = _where(tenant_id, traffic)
    rows = (
        execute_query(
            f"""
        SELECT COUNT(*) AS calls, COUNT(DISTINCT c.session_id) AS sessions,
               MIN(c.captured_at) AS first_call_at, MAX(c.captured_at) AS last_call_at
        {sql}
        """,
            tuple(params),
        )
        or []
    )
    row = dict(rows[0]) if rows else {}
    return {
        "calls": int(row.get("calls") or 0),
        "sessions": int(row.get("sessions") or 0),
        "first_call_at": row.get("first_call_at"),
        "last_call_at": row.get("last_call_at"),
    }


def traffic_calls(execute_query: Any, tenant_id: str, traffic: TrafficFilter) -> Tuple[List[Dict[str, Any]], int]:
    """The captured calls of a traffic filter, in the order they were made.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        traffic: The filter.

    Returns:
        ``(calls, total)``: at most :data:`MAX_TRAFFIC_CALLS` calls — the newest, oldest first —
        in the shape :func:`app.pact_capture_store.list_calls` reads them, and how many the range
        holds (equal to ``len(calls)`` unless the range holds more).
    """
    sql, params = _where(tenant_id, traffic)
    rows = (
        execute_query(
            f"""
        SELECT c.id, c.captured_at, c.via, c.link_id, c.method, c.path, c.path_template, c.operation_key,
               c.status, c.origin, c.origin_detail, c.scenario, c.mock_session, c.request, c.response,
               c.redactions, c.redaction_count, c.protocol, c.session_id::text AS session_id
        {sql}
        ORDER BY c.id DESC
        LIMIT %s
        """,
            (*params, MAX_TRAFFIC_CALLS + 1),
        )
        or []
    )
    calls = [
        {
            **row,
            "id": int(row["id"]),
            "link_id": str(row["link_id"]) if row.get("link_id") else None,
            "request": decode_json(row["request"], {}),
            "response": decode_json(row["response"], {}),
            "redactions": decode_json(row["redactions"], []),
        }
        for row in (dict(raw) for raw in rows[:MAX_TRAFFIC_CALLS])
    ]
    calls.reverse()
    total = len(calls) if len(rows) <= MAX_TRAFFIC_CALLS else _count(execute_query, tenant_id, traffic)["calls"]
    return calls, total


def traffic_summary(execute_query: Any, tenant_id: str, traffic: TrafficFilter) -> Dict[str, Any]:
    """What a traffic filter holds, for the page's line and its caller choices.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        traffic: The filter.

    Returns:
        ``calls``, ``sessions``, ``first_call_at``, ``last_call_at`` (for the filter as given),
        ``callers`` — every caller of the window whatever ``caller`` says, most calls first: ``id``
        (an API key id, or :data:`CALLER_NONE`), ``name`` (``None`` for a deleted key or no key)
        and ``calls`` — ``max_calls`` (what one generation reads) and ``retention_days``.
    """
    summary = _count(execute_query, tenant_id, traffic)
    sql, params = _where(tenant_id, traffic, with_caller=False)
    rows = (
        execute_query(
            f"""
        SELECT c.api_key_id::text AS id, MAX(k.name) AS name, COUNT(*) AS calls
        FROM ({"SELECT c.api_key_id, c.tenant_id " + sql}) c
        LEFT JOIN apiome.api_keys k ON k.id = c.api_key_id AND k.tenant_id = c.tenant_id
        GROUP BY c.api_key_id
        ORDER BY COUNT(*) DESC, c.api_key_id::text NULLS LAST
        LIMIT %s
        """,
            (*params, MAX_CALLERS),
        )
        or []
    )
    callers = [
        {
            "id": str(row["id"]) if row.get("id") else CALLER_NONE,
            "name": row.get("name"),
            "calls": int(row.get("calls") or 0),
        }
        for row in (dict(raw) for raw in rows)
    ]
    return {
        **summary,
        "callers": callers,
        "max_calls": MAX_TRAFFIC_CALLS,
        "retention_days": read_settings(execute_query, tenant_id)["retention_days"],
    }
