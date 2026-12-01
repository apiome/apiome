"""A contract's optional run schedule — SCT-3.4 (#7388).

A contract whose version policy is ``latest-published`` or ``every-version`` may also run on a
schedule: every ``cadence_seconds`` the contract automation sweep (:mod:`app.contract_automation`)
queues a run against the project's newest published version. Combined with the queue's
deduplication — a (contract revision, spec stamp) pair is never run twice — a schedule catches what
the publish and draft triggers missed (a server that was down when a version was published, a
contract edited since the last run) without re-running an unchanged pair.

The schedule is a row of ``verification_schedule`` (V253) with ``contract_id`` set (V470): the same
cadence vocabulary and bounds as a provider-verification schedule
(:func:`app.verification_schedule.resolve_cadence_seconds` — a preset such as ``hourly`` or a number
of seconds, 5 minutes to 30 days) and the same freshness columns (``last_run_at``,
``last_status``, ``last_success_at``, ``consecutive_failures``, ``run_count``). Its deployment
columns stay NULL, and provider-verification reads never see it (they filter ``contract_id IS NULL``).
A contract has at most one live schedule; removing it is a soft delete, as for V253's rows.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from .contract_model import POLICY_EVERY_VERSION, POLICY_LATEST_PUBLISHED
from .verification_schedule import ScheduleValidationError, resolve_cadence_seconds

__all__ = [
    "CODE_SCHEDULE_INVALID",
    "CODE_SCHEDULE_NOT_FOUND",
    "ContractScheduleError",
    "delete_schedule",
    "put_schedule",
    "read_schedule",
    "schedule_out",
]

#: ``contracts-schedule-invalid``: a cadence outside the bounds, or a policy that is not automatic.
CODE_SCHEDULE_INVALID = "contracts-schedule-invalid"
#: ``contracts-schedule-not-found``: the contract has no schedule.
CODE_SCHEDULE_NOT_FOUND = "contracts-schedule-not-found"

_SCHEDULABLE = (POLICY_LATEST_PUBLISHED, POLICY_EVERY_VERSION)

_COLUMNS = """
    id::text AS id, cadence_seconds, enabled, last_run_at, last_status, last_success_at,
    consecutive_failures, run_count, created_at, updated_at
"""


class ContractScheduleError(ValueError):
    """A schedule that cannot be saved.

    Attributes:
        code: :data:`CODE_SCHEDULE_INVALID`.
        location: The request field at fault.
    """

    def __init__(self, message: str, *, location: str) -> None:
        super().__init__(message)
        self.code = CODE_SCHEDULE_INVALID
        self.location = location

    def detail(self) -> Dict[str, Any]:
        """The HTTP error detail: ``code``, ``message`` and ``location``."""
        return {"code": self.code, "message": str(self), "location": self.location}


def schedule_out(row: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """A stored schedule row as the API answers it.

    Args:
        row: The row, or ``None``.

    Returns:
        ``cadence_seconds``, ``enabled``, ``last_run_at``, ``last_status``, ``last_success_at``,
        ``consecutive_failures``, ``run_count``, ``created_at``, ``updated_at``; ``None`` without a row.
    """
    if row is None:
        return None
    out = dict(row)
    out.pop("id", None)
    return out


def read_schedule(execute_query: Any, tenant_id: str, contract_id: str) -> Optional[Dict[str, Any]]:
    """A contract's live schedule.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract.

    Returns:
        The row (see :data:`_COLUMNS`), or ``None`` when it has none.
    """
    rows = execute_query(
        f"""
        SELECT {_COLUMNS} FROM apiome.verification_schedule
        WHERE contract_id = %s::uuid AND tenant_id = %s::uuid AND deleted_at IS NULL
        """,
        (contract_id, tenant_id),
    )
    return dict(rows[0]) if rows else None


def _cadence(cadence: Any) -> int:
    """The cadence in seconds (V253's presets and bounds), or :class:`ContractScheduleError`."""
    try:
        return resolve_cadence_seconds(cadence)
    except ScheduleValidationError as exc:
        raise ContractScheduleError(str(exc), location="cadence") from exc


def put_schedule(
    db: Any,
    tenant_id: str,
    contract: Mapping[str, Any],
    *,
    cadence: Any,
    enabled: bool = True,
    actor_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create or replace a contract's schedule.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        contract: The live contract (see :func:`app.contract_store.read_contract`).
        cadence: A preset (``5m``, ``15m``, ``30m``, ``hourly``, ``6h``, ``12h``, ``daily``,
            ``weekly``) or a number of seconds between 300 and 2,592,000.
        enabled: Whether it runs (a paused schedule keeps its history).
        actor_id: The acting user, when there is one.

    Returns:
        The stored row.

    Raises:
        ContractScheduleError: An invalid cadence, or a ``pinned:`` contract (its version never
            changes, so it has nothing to re-run).
    """
    if contract["version_policy"] not in _SCHEDULABLE:
        raise ContractScheduleError(
            "Only `latest-published` and `every-version` contracts run on a schedule; a pinned version never changes.",
            location="version_policy",
        )
    seconds = _cadence(cadence)
    contract_id = str(contract["id"])

    def work(cursor: Any) -> Dict[str, Any]:
        cursor.execute(
            "SELECT 1 FROM apiome.contract WHERE id = %s::uuid AND tenant_id = %s::uuid FOR UPDATE",
            (contract_id, tenant_id),
        )
        cursor.execute(
            f"""
            UPDATE apiome.verification_schedule
            SET cadence_seconds = %s, enabled = %s, updated_at = CURRENT_TIMESTAMP, updated_by = %s::uuid
            WHERE contract_id = %s::uuid AND tenant_id = %s::uuid AND deleted_at IS NULL
            RETURNING {_COLUMNS}
            """,
            (seconds, bool(enabled), actor_id, contract_id, tenant_id),
        )
        row = cursor.fetchone()
        if row is None:
            cursor.execute(
                f"""
                INSERT INTO apiome.verification_schedule
                    (tenant_id, contract_id, slug, name, version_ref, cadence_seconds, enabled,
                     alert_on_recovery, created_by)
                VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, FALSE, %s::uuid)
                RETURNING {_COLUMNS}
                """,
                (
                    tenant_id,
                    contract_id,
                    f"contract-{contract_id}",
                    f"Contract {contract['slug']}"[:200],
                    f"contract/{contract_id}",
                    seconds,
                    bool(enabled),
                    actor_id,
                ),
            )
            row = cursor.fetchone()
        return dict(row)

    return db._guarded_tx(work)


def delete_schedule(db: Any, tenant_id: str, contract_id: str, *, actor_id: Optional[str] = None) -> bool:
    """Remove a contract's schedule (a soft delete: the row keeps its history).

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        contract_id: The contract.
        actor_id: The acting user, when there is one.

    Returns:
        Whether the contract had a schedule.
    """
    rows = db.execute_query(
        """
        UPDATE apiome.verification_schedule
        SET deleted_at = CURRENT_TIMESTAMP, enabled = FALSE, updated_at = CURRENT_TIMESTAMP, updated_by = %s::uuid
        WHERE contract_id = %s::uuid AND tenant_id = %s::uuid AND deleted_at IS NULL
        RETURNING id
        """,
        (actor_id, contract_id, tenant_id),
    )
    return bool(rows)
