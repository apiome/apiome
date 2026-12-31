"""The operations timeline: deploys, changes and threshold crossings (OPS-1.5, #8176).

"What changed?" is the first question in an incident. Each row of ``apiome.ops_event`` is one answer:
a service started on a new version (``deploy``), a setting or state changed (``change``), or a
limit drawn on a chart was crossed (``threshold``).

* **One event per change of version.** :func:`record_deploy` skips a version the service's latest
  deploy already has, and writes under the key ``deploy:<service>:<version>:after:<previous event>``;
  the table's unique index on ``dedup_key`` makes five replicas starting on one version write one row,
  and a rollback (A -> B -> A) is recorded.
* **Marks only.** A threshold crossing is a mark on the timeline. Nothing here sends an alert.
* **Never in the way.** Recording at start is best effort: a failure is logged and the service starts.
* **Notes** are added by a platform administrator through the admin console
  (:func:`add_note`); the monitor site only reads events.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from .logging_config import get_logger

__all__ = [
    "EVENT_KINDS",
    "MAX_EVENT_LIMIT",
    "add_note",
    "list_events",
    "record_deploy",
    "record_event",
    "record_threshold_crossing",
]

_log = get_logger("app.ops_events")

#: The kinds an event may have (the table's ``ops_event_kind_ck``).
EVENT_KINDS = ("deploy", "change", "threshold")

#: The most events one read returns.
MAX_EVENT_LIMIT = 500

_COLUMNS = "id, occurred_at, kind, service, summary, version, note, noted_at"


def _clip(text: str, length: int) -> str:
    """Trim ``text`` to ``length`` characters (the table's checks refuse longer)."""
    return text.strip()[:length]


def record_event(
    db: Any,
    *,
    kind: str,
    service: str,
    summary: str,
    version: Optional[str] = None,
    dedup_key: Optional[str] = None,
    occurred_at: Optional[datetime] = None,
) -> bool:
    """Write one event.

    Args:
        db: The database wrapper (``execute_query``).
        kind: One of :data:`EVENT_KINDS`.
        service: The service the event is about (``rest-api``, ``ui``, ...).
        summary: A short text, at most 500 characters.
        version: The version, for a deploy.
        dedup_key: When given, a second recording with the same key writes nothing.
        occurred_at: When it happened; now when omitted.

    Returns:
        True when a row was written, False when the key already had one.

    Raises:
        ValueError: ``kind`` is not a known kind or ``summary`` is empty.
    """
    if kind not in EVENT_KINDS:
        raise ValueError(f"unknown ops event kind: {kind!r}")
    text = _clip(summary, 500)
    if not text:
        raise ValueError("an ops event needs a summary")
    rows = db.execute_query(
        """
        INSERT INTO apiome.ops_event (occurred_at, kind, service, summary, version, dedup_key)
        VALUES (COALESCE(%s, now()), %s, %s, %s, %s, %s)
        ON CONFLICT (dedup_key) WHERE dedup_key IS NOT NULL DO NOTHING
        RETURNING id
        """,
        (occurred_at, kind, _clip(service, 100), text, version, dedup_key),
    )
    return bool(rows)


def record_deploy(db: Any, service: str, version: str) -> bool:
    """Record that ``service`` started on ``version``, once per change of version, and never raise.

    The dedup key names the transition (the version and the deploy event it follows), not the
    version alone: five replicas starting on one version read the same previous event and write
    one row, while a rollback (A -> B -> A) follows a different event and is recorded.

    Returns:
        True when this call wrote the event; False when the service's latest deploy is already
        this version, when another replica already wrote it, or when recording failed (logged
        as ``ops_event.record_failed``).
    """
    if not service or not version:
        return False
    try:
        latest = db.execute_query(
            """
            SELECT id, version FROM apiome.ops_event
            WHERE kind = 'deploy' AND service = %s
            ORDER BY occurred_at DESC, id DESC
            LIMIT 1
            """,
            (_clip(service, 100),),
        )
        previous = "none"
        if latest:
            if latest[0]["version"] == version:
                return False
            previous = str(latest[0]["id"])
        return record_event(
            db,
            kind="deploy",
            service=service,
            summary=f"{service} {version} deployed",
            version=version,
            dedup_key=f"deploy:{service}:{version}:after:{previous}",
        )
    except Exception as exc:  # noqa: BLE001 - the timeline must never stop a service from starting
        _log.warning("ops_event.record_failed", service=service, error=str(exc))
        return False


def record_threshold_crossing(
    db: Any,
    *,
    service: str,
    metric: str,
    limit: float,
    value: float,
    crossed_at: datetime,
) -> bool:
    """Mark the moment ``metric`` crossed its charted ``limit``. A mark only; it alerts nobody.

    The key holds the metric and the minute, so recording the same crossing twice writes one row.
    """
    return record_event(
        db,
        kind="threshold",
        service=service,
        summary=f"{metric} crossed its limit of {limit:g} (reading {value:g})",
        dedup_key=f"threshold:{service}:{metric}:{crossed_at.strftime('%Y%m%dT%H%M')}",
        occurred_at=crossed_at,
    )


def list_events(
    db: Any,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    kind: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """Read events, newest first.

    Args:
        since: Only events at or after this time.
        until: Only events before this time.
        kind: Only this kind.
        limit: At most this many, between 1 and :data:`MAX_EVENT_LIMIT`.
    """
    if kind is not None and kind not in EVENT_KINDS:
        raise ValueError(f"unknown ops event kind: {kind!r}")
    capped = max(1, min(int(limit), MAX_EVENT_LIMIT))
    rows = db.execute_query(
        f"""
        SELECT {_COLUMNS}
        FROM apiome.ops_event
        WHERE (%s::timestamptz IS NULL OR occurred_at >= %s)
          AND (%s::timestamptz IS NULL OR occurred_at < %s)
          AND (%s::text IS NULL OR kind = %s)
        ORDER BY occurred_at DESC, id
        LIMIT %s
        """,
        (since, since, until, until, kind, kind, capped),
    )
    return [_present(row) for row in rows]


def add_note(db: Any, event_id: str, note: Optional[str]) -> Optional[Dict[str, Any]]:
    """Set (or, with an empty text, clear) an event's note.

    Returns:
        The updated event, or None when there is no such event.

    Raises:
        ValueError: The note is longer than 2000 characters.
    """
    text = (note or "").strip()
    if len(text) > 2000:
        raise ValueError("a note is at most 2000 characters")
    rows = db.execute_query(
        f"""
        UPDATE apiome.ops_event
        SET note = NULLIF(%s, ''),
            noted_at = CASE WHEN %s = '' THEN NULL ELSE now() END
        WHERE id = %s
        RETURNING {_COLUMNS}
        """,
        (text, text, event_id),
    )
    return _present(rows[0]) if rows else None


def _present(row: Dict[str, Any]) -> Dict[str, Any]:
    """One row as the JSON the API returns."""
    out = dict(row)
    out["id"] = str(out["id"])
    for key in ("occurred_at", "noted_at"):
        if out.get(key) is not None:
            out[key] = out[key].isoformat()
    return out
