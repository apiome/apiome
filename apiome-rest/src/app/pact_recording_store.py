"""Reads and writes of standing CI recording — PFX-9.6 (#7324).

Two tables (apiome-db V463):

* ``pact_recording_setting`` — per mocked version and consumer: *Publish when* and *If the pact got
  looser* (:mod:`app.pact_recording`), and the last run's outcome for the page. No row means the
  defaults; a row a run created without anyone saving the policy has ``saved_at`` NULL.
* ``pact_held_pact`` — a pact held for review, its document stored as the exact text recorded,
  until someone approves (publishes) or discards it. A decision changes the status, never deletes.

Every statement is bound to the caller's ``tenant_id``, so nothing crosses a workspace. Writes a
person makes run in one transaction with their ``access_audit`` row
(:func:`app.pact_cleanup_store.audit_tx`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from .consumer_contract_store import ConsumerActor
from .pact_capture_store import CaptureNotFoundError, read_session
from .pact_cleanup_store import audit_tx
from .pact_recording import (
    DEFAULT_IF_LOOSER,
    DEFAULT_PUBLISH_WHEN,
    STATUS_DISCARDED,
    STATUS_HELD,
    STATUS_PUBLISHED,
    Policy,
)
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_HELD_DECIDED",
    "CODE_HELD_NOT_FOUND",
    "HeldPactError",
    "MockVersion",
    "claim_held",
    "count_held",
    "discard_held",
    "hold_pact",
    "list_held",
    "mock_version",
    "policy_of",
    "read_held",
    "read_setting",
    "record_run",
    "release_claim",
    "save_setting",
    "session_mock",
]

CODE_HELD_NOT_FOUND = "pact-held-not-found"
CODE_HELD_DECIDED = "pact-held-already-decided"

#: Most held pacts one list answers.
MAX_HELD_LIST = 200


class HeldPactError(LookupError):
    """A held pact that is not the workspace's, or was already decided.

    Attributes:
        code: :data:`CODE_HELD_NOT_FOUND` (404) or :data:`CODE_HELD_DECIDED` (409).
        status: The HTTP status.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = 409 if code == CODE_HELD_DECIDED else 404


@dataclass(frozen=True)
class MockVersion:
    """A mocked version of the workspace.

    Attributes:
        version_id: ``versions.id``.
        project_id: Its project.
        project: The project's slug.
        version: The version label.
    """

    version_id: str
    project_id: str
    project: str
    version: str


def _user_id(actor: ConsumerActor) -> Optional[str]:
    return str(actor.user_id) if actor.user_id and is_uuid_string(str(actor.user_id)) else None


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (dict, list)):
        return value
    return json.loads(value)


# ---------------------------------------------------------------------------------------------
# The mock
# ---------------------------------------------------------------------------------------------


def mock_version(execute_query: Any, tenant_id: str, project: str, version: str) -> MockVersion:
    """Find a version of one of the workspace's projects by slug and label.

    Raises:
        CaptureNotFoundError: ``capture-version-not-found`` when it is not the workspace's.
    """
    rows = (
        execute_query(
            """
        SELECT v.id::text AS version_id, p.id::text AS project_id, p.slug AS project_slug,
               v.version_id AS version_label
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
    return MockVersion(row["version_id"], row["project_id"], row["project_slug"], row["version_label"])


def session_mock(execute_query: Any, tenant_id: str, session_id: str) -> tuple[Dict[str, Any], MockVersion]:
    """A live capture session of the workspace and the mocked version behind it.

    Returns:
        ``(session, mock)``: the session as :func:`app.pact_capture_store.read_session` reads it.

    Raises:
        CaptureNotFoundError: ``capture-session-not-found`` — unknown, another workspace's, or expired.
    """
    session = read_session(execute_query, tenant_id, session_id)
    rows = (
        execute_query(
            """
        SELECT s.version_id::text AS version_id, v.project_id::text AS project_id
        FROM apiome.mock_consumer_capture_session s
        INNER JOIN apiome.versions v ON v.id = s.version_id
        INNER JOIN apiome.projects p ON p.id = v.project_id AND p.tenant_id = s.tenant_id
        WHERE s.id = %s::uuid AND s.tenant_id = %s::uuid
        """,
            (session_id, tenant_id),
        )
        or []
    )
    if not rows:
        raise CaptureNotFoundError("capture-session-not-found", f"No capture session {session_id}.")
    row = dict(rows[0])
    return session, MockVersion(row["version_id"], row["project_id"], session["project"], session["version"])


# ---------------------------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------------------------


def read_setting(execute_query: Any, tenant_id: str, mock: MockVersion, consumer: str) -> Dict[str, Any]:
    """The policy of one mocked version and consumer, with the defaults when none was saved.

    Returns:
        ``project``, ``version``, ``consumer``, ``publish_when``, ``if_looser``, ``saved``,
        ``saved_at``, ``updated_by_label``, ``last_run`` (or ``None``), ``last_run_at``.
    """
    rows = (
        execute_query(
            """
        SELECT publish_when, if_looser, saved_at, updated_by_label, last_run, last_run_at
        FROM apiome.pact_recording_setting
        WHERE tenant_id = %s::uuid AND version_id = %s::uuid AND consumer = %s
        """,
            (tenant_id, mock.version_id, consumer),
        )
        or []
    )
    row = dict(rows[0]) if rows else {}
    saved = row.get("saved_at") is not None
    return {
        "project": mock.project,
        "version": mock.version,
        "consumer": consumer,
        "publish_when": row.get("publish_when") if saved else DEFAULT_PUBLISH_WHEN,
        "if_looser": row.get("if_looser") if saved else DEFAULT_IF_LOOSER,
        "saved": saved,
        "saved_at": row.get("saved_at"),
        "updated_by_label": row.get("updated_by_label") if saved else None,
        "last_run": _json(row.get("last_run")),
        "last_run_at": row.get("last_run_at"),
    }


def policy_of(setting: Dict[str, Any]) -> Policy:
    """The :class:`Policy` of a setting :func:`read_setting` read."""
    return Policy(publish_when=setting["publish_when"], if_looser=setting["if_looser"])


def save_setting(
    db: Any, tenant_id: str, mock: MockVersion, consumer: str, policy: Policy, *, actor: ConsumerActor
) -> Dict[str, Any]:
    """Save the policy, audited as ``pacts.recording.settings``.

    It applies to the next run; a run already recorded keeps its outcome, and a held pact stays held.

    Returns:
        The setting as stored (:func:`read_setting`).
    """

    def work(cursor: Any) -> bool:
        cursor.execute(
            """
            INSERT INTO apiome.pact_recording_setting
              (tenant_id, version_id, project_slug, version_label, consumer, publish_when, if_looser,
               saved_at, updated_by, updated_by_label, updated_at)
            VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, %s::uuid, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (version_id, consumer) DO UPDATE SET
              publish_when = EXCLUDED.publish_when,
              if_looser = EXCLUDED.if_looser,
              saved_at = CURRENT_TIMESTAMP,
              updated_by = EXCLUDED.updated_by,
              updated_by_label = EXCLUDED.updated_by_label,
              updated_at = CURRENT_TIMESTAMP
            """,
            (
                tenant_id,
                mock.version_id,
                mock.project,
                mock.version,
                consumer,
                policy.publish_when,
                policy.if_looser,
                _user_id(actor),
                actor.label or "unknown",
            ),
        )
        audit_tx(
            db,
            cursor,
            tenant_id,
            "pacts.recording.settings",
            actor,
            f"pact-recording/settings/{mock.project}/{mock.version}/{consumer}",
            {"publish_when": policy.publish_when, "if_looser": policy.if_looser},
        )
        return True  # a None return would roll the transaction back

    db._guarded_tx(work)
    return read_setting(db.execute_query, tenant_id, mock, consumer)


def record_run(db: Any, tenant_id: str, mock: MockVersion, consumer: str, last_run: Dict[str, Any]) -> None:
    """Keep the outcome of a run for the page's *Last run* line (the route's audit covers the run).

    A run of a consumer nobody configured creates the row with the defaults and ``saved_at`` NULL,
    so the defaults keep applying.
    """
    db.execute_query(
        """
        INSERT INTO apiome.pact_recording_setting
          (tenant_id, version_id, project_slug, version_label, consumer, last_run, last_run_at, updated_at)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s::jsonb, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        ON CONFLICT (version_id, consumer) DO UPDATE SET
          last_run = EXCLUDED.last_run,
          last_run_at = CURRENT_TIMESTAMP
        RETURNING id
        """,
        (tenant_id, mock.version_id, mock.project, mock.version, consumer, json.dumps(last_run, default=str)),
    )


# ---------------------------------------------------------------------------------------------
# Held pacts
# ---------------------------------------------------------------------------------------------

_HELD_SUMMARY = """
    h.id, h.project_slug, h.version_label, h.consumer, h.provider, h.consumer_version, h.branch, h.tags,
    h.build_url, h.sha, h.interaction_count, h.changes, h.previous_consumer_version, h.status,
    h.held_by_label, h.held_at, h.decided_by_label, h.decided_at, h.decision_note
"""


def _held(row: Dict[str, Any], *, with_content: bool = False) -> Dict[str, Any]:
    found = {
        "id": str(row["id"]),
        "project": row["project_slug"],
        "version": row["version_label"],
        "consumer": row["consumer"],
        "provider": row["provider"],
        "consumer_version": row["consumer_version"],
        "branch": row.get("branch"),
        "tags": list(row.get("tags") or []),
        "build_url": row.get("build_url"),
        "sha": row["sha"],
        "interaction_count": int(row.get("interaction_count") or 0),
        "changes": _json(row.get("changes")) or {},
        "previous_consumer_version": row.get("previous_consumer_version"),
        "status": row["status"],
        "held_by_label": row.get("held_by_label"),
        "held_at": row["held_at"],
        "decided_by_label": row.get("decided_by_label"),
        "decided_at": row.get("decided_at"),
        "decision_note": row.get("decision_note"),
    }
    if with_content:
        found["content"] = row["content"]
    return found


def hold_pact(
    db: Any,
    tenant_id: str,
    mock: MockVersion,
    *,
    consumer: str,
    provider: str,
    consumer_version: str,
    branch: Optional[str],
    tags: Sequence[str],
    build_url: Optional[str],
    content: str,
    sha: str,
    interaction_count: int,
    changes: Dict[str, Any],
    previous_consumer_version: Optional[str],
    actor: ConsumerActor,
) -> Dict[str, Any]:
    """Keep a pact for review instead of publishing it.

    Args:
        content: The document exactly as it will be published on approval.

    Returns:
        The held pact (without its content).
    """
    rows = db.execute_query(
        f"""
        INSERT INTO apiome.pact_held_pact AS h
          (tenant_id, version_id, project_slug, version_label, consumer, provider, consumer_version, branch,
           tags, build_url, content, sha, interaction_count, changes, previous_consumer_version, held_by,
           held_by_label)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s::text[], %s, %s, %s, %s, %s::jsonb, %s, %s::uuid, %s)
        RETURNING {_HELD_SUMMARY}
        """,
        (
            tenant_id,
            mock.version_id,
            mock.project,
            mock.version,
            consumer,
            provider,
            consumer_version,
            branch,
            list(tags),
            build_url,
            content,
            sha,
            interaction_count,
            json.dumps(changes, default=str),
            previous_consumer_version,
            _user_id(actor),
            actor.label or "unknown",
        ),
    )
    return _held(dict(rows[0]))


def list_held(
    execute_query: Any, tenant_id: str, *, status: Optional[str] = STATUS_HELD, limit: int = 50
) -> List[Dict[str, Any]]:
    """The workspace's held pacts, newest first.

    Args:
        status: One of the statuses, or ``None`` for every status.
        limit: Most rows (capped at :data:`MAX_HELD_LIST`).
    """
    where = "h.tenant_id = %s::uuid" + (" AND h.status = %s" if status else "")
    params: List[Any] = [tenant_id] + ([status] if status else [])
    rows = (
        execute_query(
            f"""
            SELECT {_HELD_SUMMARY}
            FROM apiome.pact_held_pact h
            WHERE {where}
            ORDER BY h.held_at DESC, h.id DESC
            LIMIT %s
            """,
            (*params, max(1, min(limit, MAX_HELD_LIST))),
        )
        or []
    )
    return [_held(dict(row)) for row in rows]


def count_held(execute_query: Any, tenant_id: str) -> int:
    """How many pacts of the workspace wait for review."""
    rows = (
        execute_query(
            "SELECT count(*) AS n FROM apiome.pact_held_pact WHERE tenant_id = %s::uuid AND status = %s",
            (tenant_id, STATUS_HELD),
        )
        or []
    )
    return int(dict(rows[0])["n"]) if rows else 0


def read_held(execute_query: Any, tenant_id: str, held_id: str) -> Dict[str, Any]:
    """One held pact of the workspace, with its document text (``content``).

    Raises:
        HeldPactError: :data:`CODE_HELD_NOT_FOUND`.
    """
    rows = (
        execute_query(
            f"""
            SELECT {_HELD_SUMMARY}, h.content
            FROM apiome.pact_held_pact h
            WHERE h.id = %s::uuid AND h.tenant_id = %s::uuid
            """,
            (held_id, tenant_id),
        )
        if is_uuid_string(held_id)
        else []
    ) or []
    if not rows:
        raise HeldPactError(CODE_HELD_NOT_FOUND, f"No held pact {held_id}.")
    return _held(dict(rows[0]), with_content=True)


def claim_held(db: Any, tenant_id: str, held_id: str, *, actor: ConsumerActor) -> Dict[str, Any]:
    """Mark a held pact published before publishing it, so two approvals cannot both publish.

    Returns:
        The held pact, with its content.

    Raises:
        HeldPactError: not found, or :data:`CODE_HELD_DECIDED` when it is no longer held.
    """
    current = read_held(db.execute_query, tenant_id, held_id)
    rows = (
        db.execute_query(
            """
        UPDATE apiome.pact_held_pact
        SET status = %s, decided_at = CURRENT_TIMESTAMP, decided_by = %s::uuid, decided_by_label = %s
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND status = %s
        RETURNING id
        """,
            (STATUS_PUBLISHED, _user_id(actor), actor.label or "unknown", held_id, tenant_id, STATUS_HELD),
        )
        or []
    )
    if not rows:
        raise HeldPactError(CODE_HELD_DECIDED, f"This pact was already {current['status']}; it is no longer held.")
    return current


def release_claim(db: Any, tenant_id: str, held_id: str) -> None:
    """Put a claimed pact back on hold when its publish was refused, so it is not lost."""
    db.execute_query(
        """
        UPDATE apiome.pact_held_pact
        SET status = %s, decided_at = NULL, decided_by = NULL, decided_by_label = NULL
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND status = %s
        RETURNING id
        """,
        (STATUS_HELD, held_id, tenant_id, STATUS_PUBLISHED),
    )


def discard_held(db: Any, tenant_id: str, held_id: str, *, note: Optional[str], actor: ConsumerActor) -> Dict[str, Any]:
    """Decide not to publish a held pact, audited as ``pacts.held.discard``. The row is kept.

    Returns:
        The pact as stored now (without content).

    Raises:
        HeldPactError: not found, or :data:`CODE_HELD_DECIDED`.
    """
    current = read_held(db.execute_query, tenant_id, held_id)

    def work(cursor: Any) -> Optional[int]:
        cursor.execute(
            """
            UPDATE apiome.pact_held_pact
            SET status = %s, decided_at = CURRENT_TIMESTAMP, decided_by = %s::uuid, decided_by_label = %s,
                decision_note = %s
            WHERE id = %s::uuid AND tenant_id = %s::uuid AND status = %s
            """,
            (STATUS_DISCARDED, _user_id(actor), actor.label or "unknown", note, held_id, tenant_id, STATUS_HELD),
        )
        changed = int(cursor.rowcount or 0)
        if not changed:
            return None  # someone decided first: nothing to commit
        audit_tx(
            db,
            cursor,
            tenant_id,
            "pacts.held.discard",
            actor,
            f"pact-recording/held/{held_id}",
            {
                "consumer": current["consumer"],
                "provider": current["provider"],
                "consumer_version": current["consumer_version"],
                "sha": current["sha"],
                "note": note,
            },
        )
        return changed

    if not db._guarded_tx(work):
        raise HeldPactError(CODE_HELD_DECIDED, f"This pact was already {current['status']}; it is no longer held.")
    found = read_held(db.execute_query, tenant_id, held_id)
    found.pop("content", None)
    return found
