"""Contracts that re-run when the spec changes — SCT-3.4 (#7388).

A saved contract (SCT-3.1) that is only run by hand finds the break after the consumer does. For a
contract whose version policy is ``latest-published`` or ``every-version`` this module asks for runs
itself and carries them out:

* **On publish** (:func:`enqueue_on_publish`, a background task of
  ``POST /v1/versions/{t}/{project}/{version}/publish``): one ``INSERT … SELECT`` queues a run of
  every such contract bound to the project against the new version. It runs after the publish has
  committed and answered, and costs one statement whatever the number of contracts, so a tenant with
  1,000 bound contracts never delays the publish.
* **On a draft change** (:func:`enqueue_draft_changes`): a draft's content stamp
  (``versions.content_stamp``, COA-5.2) that moved since the contract last looked queues a run
  against the draft — at most one per contract per draft per ``contracts_draft_debounce_seconds``
  (5 minutes) — so the Publish dialog (SCT-7.1) has a fresh answer. The first time a contract sees a
  draft it records the stamp as a **baseline** and runs nothing: only a change after that counts.
  The draft sweep (:func:`process_contract_draft_sweep`, #7572) is its own scheduled job, every
  ``contracts_draft_sweep_interval_seconds`` (60 s), and only looks at drafts and contracts changed
  since its watermark — never every contract against every draft.
* **On a schedule** (:func:`enqueue_due_schedules`): a contract's optional schedule lives in
  ``verification_schedule`` (V253, ``contract_id`` since V470; :mod:`app.contract_schedule`) and,
  every ``cadence_seconds``, queues a run against the project's latest published version.

The **queue** (``contract_run_queue``) is drained by :func:`process_contract_automation_sweep`, which
the worker runs every ``contracts_automation_interval_seconds`` (10 s), so a publish that breaks
a bound contract has its failed run within a minute. Queueing is idempotent twice over: one open row
per (contract, version, content stamp), and a claimed row whose (contract revision, spec stamp) pair
already has a run is ``skipped`` as ``duplicate`` — the same pair is never run twice.

A run that finishes with a verdict different from the previous one for the same policy target raises
``contract.verdict.changed`` (:func:`app.contract_run_store.record_verdict_change`, called by
:func:`app.contract_run_service.execute_run` for every run, automatic or not).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .consumer_contract_store import ConsumerActor
from .contract_check_service import CheckError
from .contract_model import POLICY_EVERY_VERSION, POLICY_LATEST_PUBLISHED, ContractInvalidError, pinned_version
from .contract_run_service import (
    RunPlan,
    RunRefusedError,
    build_policy,
    execute_run,
    has_schema_cases,
    resolve_target,
    select_cases,
)
from .contract_run_store import pair_already_run, read_run, start_run
from .contract_settings_service import workspace_ignore_rules
from .contract_store import ContractNotFoundError, list_cases, read_contract, read_revision

__all__ = [
    "ACTOR_KIND_SYSTEM",
    "AUTOMATIC_POLICIES",
    "DRAFT_LOOKBACK_SECONDS",
    "OUTCOME_DONE",
    "OUTCOME_ERROR",
    "OUTCOME_SKIPPED",
    "SKIP_BASELINE",
    "SKIP_CONTRACT_DELETED",
    "SKIP_DUPLICATE",
    "SKIP_NO_CASES",
    "SKIP_POLICY_CHANGED",
    "SKIP_PROJECT_DELETED",
    "TRIGGER_DRAFT_CHANGE",
    "TRIGGER_PUBLISH",
    "TRIGGER_SCHEDULE",
    "claim_queued",
    "draft_lookback_seconds",
    "enqueue_draft_changes",
    "enqueue_due_schedules",
    "enqueue_for_gate",
    "enqueue_on_publish",
    "fail_stale_queue",
    "policy_target_key",
    "process_contract_automation_sweep",
    "process_contract_draft_sweep",
    "process_queue_item",
    "prune_contract_automation",
    "run_on_publish",
]

log = logging.getLogger(__name__)

#: The version policies whose contracts are run automatically.
AUTOMATIC_POLICIES = (POLICY_LATEST_PUBLISHED, POLICY_EVERY_VERSION)

#: Queue triggers (also the run's ``trigger``).
TRIGGER_PUBLISH = "publish"
TRIGGER_DRAFT_CHANGE = "draft-change"
TRIGGER_SCHEDULE = "schedule"

#: What became of a claimed queue row.
OUTCOME_DONE = "done"
OUTCOME_SKIPPED = "skipped"
OUTCOME_ERROR = "error"

#: Why a queue row was skipped.
SKIP_BASELINE = "baseline"
SKIP_DUPLICATE = "duplicate"
SKIP_CONTRACT_DELETED = "contract-deleted"
SKIP_PROJECT_DELETED = "project-deleted"
SKIP_POLICY_CHANGED = "policy-changed"
SKIP_NO_CASES = "no-cases"

#: The actor kind of an automatic run (no user; ``actor_id`` stays NULL).
ACTOR_KIND_SYSTEM = "system"

#: How each trigger reads as a run's actor.
_ACTOR_LABELS = {
    TRIGGER_PUBLISH: "Apiome (on publish)",
    TRIGGER_DRAFT_CHANGE: "Apiome (on draft change)",
    TRIGGER_SCHEDULE: "Apiome (on schedule)",
}

#: The schedule's ``last_status`` for a run verdict (V253's vocabulary).
_SCHEDULE_STATUS = {"passed": "passed", "failed": "failed"}

#: Finished queue rows are kept this long (the newest draft-change row of a pair always stays).
QUEUE_KEEP_DAYS = 7
#: ``contract_event`` rows are kept this long.
EVENT_KEEP_DAYS = 90

_AUTOMATIC_SQL = "('latest-published', 'every-version')"


# ------------------------------------------------------------------------------------ targets


def policy_target_key(version_policy: str, version_id: Optional[str], *, follows_policy: bool) -> Optional[str]:
    """The policy target a run answers for (``contract_run.policy_target``).

    A run's verdict is compared with the previous finished run for the same target to decide whether
    the verdict changed.

    Args:
        version_policy: The contract's ``version_policy``.
        version_id: The version the run checks.
        follows_policy: Whether the run checks the version the policy names (no override, or an
            automatic run on publish / schedule). A draft-change run or a run with a ``version``
            override does not.

    Returns:
        ``latest-published`` or ``pinned:<v>`` for a run of the policy's own target;
        ``version:<id>`` for an ``every-version`` contract, a draft or an override; ``None`` when the
        run names no version.
    """
    if follows_policy and version_policy != POLICY_EVERY_VERSION:
        return version_policy
    if not version_id:
        return None
    return f"version:{version_id}"


# ------------------------------------------------------------------------------------ enqueueing


_ENQUEUE_ON_PUBLISH_SQL = f"""
INSERT INTO apiome.contract_run_queue (tenant_id, contract_id, version_id, version_stamp, trigger)
SELECT c.tenant_id, c.id, v.id, v.content_stamp, 'publish'
FROM apiome.contract c
JOIN apiome.versions v
  ON v.id = %s::uuid AND v.project_id = c.project_id AND v.published IS TRUE AND v.deleted_at IS NULL
WHERE c.tenant_id = %s::uuid AND c.project_id = %s::uuid AND c.deleted_at IS NULL
  AND c.version_policy IN {_AUTOMATIC_SQL}
ON CONFLICT (contract_id, version_id, version_stamp) WHERE state IN ('queued', 'running') DO NOTHING
RETURNING id
"""


def enqueue_on_publish(database: Any, tenant_id: str, project_id: str, version_record_id: str) -> int:
    """Queue a run of every automatic contract bound to a project against its newly published version.

    One statement, whatever the number of contracts. The version is re-read: a version that is not
    (or no longer) published queues nothing.

    Args:
        database: The database layer.
        tenant_id: The publishing tenant.
        project_id: The project.
        version_record_id: The published version (revision row id).

    Returns:
        How many runs were queued (a contract with an open row for the same stamp adds none).
    """
    rows = database.execute_query(_ENQUEUE_ON_PUBLISH_SQL, (version_record_id, tenant_id, project_id))
    return len(rows or [])


def run_on_publish(*, tenant_id: str, project_id: str, version_record_id: str) -> None:
    """Background-task entry point for :func:`enqueue_on_publish`; never raises.

    Args:
        tenant_id: The publishing tenant.
        project_id: The project.
        version_record_id: The published version.
    """
    from .config import settings
    from .database import db

    if not settings.contracts_automation_enabled:
        return
    try:
        queued = enqueue_on_publish(db, tenant_id, project_id, version_record_id)
        if queued:
            log.info("queued %d contract run(s) after the publish of version %s", queued, version_record_id)
    except Exception:  # noqa: BLE001 - a background task after a committed publish
        log.exception("could not queue contract runs after the publish of version %s", version_record_id)


#: Seconds the draft sweep looks back past its watermark, at the least: a change whose transaction
#: commits after a pass started is still seen, and so is a pair the debounce held back (#7572).
DRAFT_LOOKBACK_SECONDS = 900

_ENQUEUE_DRAFT_SQL = f"""
WITH bounds AS (
    -- The watermark (minus infinity before the first complete pass), widened by the look-back.
    SELECT LEAST(
               COALESCE((SELECT s.watermark FROM apiome.contract_draft_sweep s WHERE s.id), '-infinity'::timestamptz),
               clock_timestamp() - make_interval(secs => %s)
           ) AS since,
           clock_timestamp() AS started
),
candidates AS (
    -- Drafts changed since then, with the automatic contracts of their project.
    SELECT c.id AS contract_id, v.id AS version_id
    FROM bounds b
    JOIN apiome.version_content_changes ch ON ch.changed_at >= b.since
    JOIN apiome.versions v
      ON v.id = ch.version_id AND v.published IS NOT TRUE AND v.deleted_at IS NULL
    JOIN apiome.contract c
      ON c.project_id = v.project_id AND c.deleted_at IS NULL AND c.version_policy IN {_AUTOMATIC_SQL}
    UNION
    -- Automatic contracts created or edited since then, with the drafts of their project.
    SELECT c.id, v.id
    FROM bounds b
    JOIN apiome.contract c
      ON c.updated_at >= b.since AND c.deleted_at IS NULL AND c.version_policy IN {_AUTOMATIC_SQL}
    JOIN apiome.versions v
      ON v.project_id = c.project_id AND v.published IS NOT TRUE AND v.deleted_at IS NULL
),
pairs AS (
    SELECT c.tenant_id, c.id AS contract_id, v.id AS version_id, v.content_stamp,
           last.version_stamp AS last_stamp
    FROM candidates k
    JOIN apiome.contract c ON c.id = k.contract_id
    JOIN apiome.versions v ON v.id = k.version_id
    JOIN apiome.projects p ON p.id = c.project_id AND p.deleted_at IS NULL
    LEFT JOIN LATERAL (
        SELECT q.version_stamp, q.created_at, q.reason
        FROM apiome.contract_run_queue q
        WHERE q.contract_id = c.id AND q.version_id = v.id AND q.trigger = 'draft-change'
        -- A baseline never outranks a run asked for at the same instant.
        ORDER BY q.created_at DESC, (q.reason IS NOT DISTINCT FROM 'baseline') ASC
        LIMIT 1
    ) last ON TRUE
    WHERE (last.version_stamp IS NULL OR last.version_stamp <> v.content_stamp)
      AND (
            last.created_at IS NULL
         OR last.reason IS NOT DISTINCT FROM 'baseline'
         OR last.created_at <= CURRENT_TIMESTAMP - make_interval(secs => %s)
      )
    ORDER BY last.created_at ASC NULLS FIRST
    LIMIT %s
),
queued AS (
    INSERT INTO apiome.contract_run_queue
        (tenant_id, contract_id, version_id, version_stamp, trigger, state, reason, finished_at)
    SELECT tenant_id, contract_id, version_id, content_stamp, 'draft-change',
           CASE WHEN last_stamp IS NULL THEN 'skipped' ELSE 'queued' END,
           CASE WHEN last_stamp IS NULL THEN 'baseline' END,
           CASE WHEN last_stamp IS NULL THEN CURRENT_TIMESTAMP END
    FROM pairs
    ON CONFLICT (contract_id, version_id, version_stamp) WHERE state IN ('queued', 'running') DO NOTHING
    RETURNING state
),
moved AS (
    -- A pass the limit did not cut short has seen every due pair: the next one starts from here.
    INSERT INTO apiome.contract_draft_sweep AS s (id, watermark, swept_at)
    SELECT TRUE, b.started, CURRENT_TIMESTAMP
    FROM bounds b
    WHERE (SELECT COUNT(*) FROM pairs) < %s
    ON CONFLICT (id) DO UPDATE
        SET watermark = GREATEST(s.watermark, EXCLUDED.watermark),
            swept_at = EXCLUDED.swept_at
    RETURNING watermark
)
SELECT (SELECT COUNT(*) FROM pairs) AS due,
       (SELECT COUNT(*) FROM queued WHERE state = 'queued') AS queued,
       (SELECT COUNT(*) FROM queued WHERE state = 'skipped') AS baselines,
       (SELECT COUNT(*) FROM moved) AS moved
"""


def enqueue_draft_changes(
    database: Any, *, debounce_seconds: int, limit: int, lookback_seconds: int = DRAFT_LOOKBACK_SECONDS
) -> Dict[str, int]:
    """Queue a run for each (automatic contract, draft) whose draft content stamp moved.

    A pair is due when the draft's ``content_stamp`` differs from the stamp of the pair's newest
    ``draft-change`` queue row and that row is older than ``debounce_seconds`` — so a burst of edits
    yields one run now and one more, at the latest stamp, once the window has passed. A pair with no
    row yet gets a **baseline** row (``skipped``, reason ``baseline``) and no run.

    **Change-driven (#7572).** Only pairs that can be due are looked at: drafts whose content
    changed (``apiome.version_content_changes``, V501) and automatic contracts created or edited
    (``contract.updated_at``) since the sweep's watermark (``apiome.contract_draft_sweep``), less
    ``debounce_seconds + lookback_seconds``. A pass with fewer due pairs than ``limit`` moves the
    watermark to when it started; a pass cut short leaves it, so the next pass sees the rest. Before
    the first complete pass every pair is looked at once.

    Args:
        database: The database layer.
        debounce_seconds: At most one run per contract per draft per this many seconds.
        limit: Due pairs handled per call (the rest wait for the next pass).
        lookback_seconds: How far before the watermark (and the debounce window) changes are still
            looked at; covers late commits and the time between passes.

    Returns:
        ``{"queued": n, "baselines": m}``.
    """
    debounce = max(0, int(debounce_seconds))
    batch = max(1, int(limit))
    window = debounce + max(0, int(lookback_seconds))
    rows = database.execute_query(_ENQUEUE_DRAFT_SQL, (window, debounce, batch, batch))
    row = dict(rows[0]) if rows else {}
    return {"queued": int(row.get("queued") or 0), "baselines": int(row.get("baselines") or 0)}


_ENQUEUE_FOR_GATE_SQL = """
INSERT INTO apiome.contract_run_queue (tenant_id, contract_id, version_id, version_stamp, trigger)
SELECT c.tenant_id, c.id, v.id, v.content_stamp, 'draft-change'
FROM apiome.contract c
JOIN apiome.versions v
  ON v.id = %s::uuid AND v.project_id = c.project_id AND v.published IS NOT TRUE AND v.deleted_at IS NULL
WHERE c.tenant_id = %s::uuid AND c.id = ANY(%s::uuid[]) AND c.deleted_at IS NULL
ON CONFLICT (contract_id, version_id, version_stamp) WHERE state IN ('queued', 'running') DO NOTHING
RETURNING id
"""


def enqueue_for_gate(database: Any, tenant_id: str, version_record_id: str, contract_ids: Sequence[str]) -> int:
    """Queue a run of contracts against a draft the Publish dialog asks about (SCT-7.1, #7412).

    The rows are ``draft-change`` rows, so the draft sweep counts them as its own and never repeats
    them; unlike the sweep's, they are not held back by the debounce.

    Args:
        database: The database layer.
        tenant_id: The caller's tenant.
        version_record_id: The draft (a published version queues nothing).
        contract_ids: The contracts without a run that answers for the draft as it is.

    Returns:
        How many runs were queued (a contract with an open row for the same stamp adds none).
    """
    rows = database.execute_query(_ENQUEUE_FOR_GATE_SQL, (version_record_id, tenant_id, list(contract_ids)))
    return len(rows or [])


_ENQUEUE_SCHEDULES_SQL = f"""
WITH due AS (
    SELECT s.id, s.tenant_id, s.contract_id, c.project_id
    FROM apiome.verification_schedule s
    JOIN apiome.contract c ON c.id = s.contract_id AND c.tenant_id = s.tenant_id
    WHERE s.contract_id IS NOT NULL AND s.deleted_at IS NULL AND s.enabled
      AND c.deleted_at IS NULL AND c.version_policy IN {_AUTOMATIC_SQL}
      AND (s.last_run_at IS NULL OR s.last_run_at <= CURRENT_TIMESTAMP - make_interval(secs => s.cadence_seconds))
    ORDER BY s.last_run_at ASC NULLS FIRST, s.created_at ASC
    LIMIT %s
    FOR UPDATE OF s SKIP LOCKED
),
target AS (
    SELECT due.id, due.tenant_id, due.contract_id, latest.id AS version_id, latest.content_stamp
    FROM due
    LEFT JOIN LATERAL (
        SELECT v.id, v.content_stamp
        FROM apiome.versions v
        WHERE v.project_id = due.project_id AND v.deleted_at IS NULL AND v.published IS TRUE
        ORDER BY v.published_at DESC NULLS LAST, v.created_at DESC, v.id DESC
        LIMIT 1
    ) latest ON TRUE
),
queued AS (
    INSERT INTO apiome.contract_run_queue (tenant_id, contract_id, version_id, version_stamp, trigger, schedule_id)
    SELECT tenant_id, contract_id, version_id, content_stamp, 'schedule', id
    FROM target
    WHERE version_id IS NOT NULL
    ON CONFLICT (contract_id, version_id, version_stamp) WHERE state IN ('queued', 'running') DO NOTHING
    RETURNING id
),
ticked AS (
    UPDATE apiome.verification_schedule s
    SET last_run_at = CURRENT_TIMESTAMP, run_count = s.run_count + 1
    FROM target
    WHERE s.id = target.id
    RETURNING s.id
)
SELECT (SELECT COUNT(*) FROM ticked) AS ticked, (SELECT COUNT(*) FROM queued) AS queued
"""


def enqueue_due_schedules(database: Any, *, limit: int) -> Dict[str, int]:
    """Queue a run for each contract schedule whose cadence has elapsed.

    Each due schedule is stamped ``last_run_at = now()`` (its next tick is one cadence away) and, when
    its project has a published version, queues a run against the newest one. Locked rows are
    skipped, so two replicas never tick the same schedule.

    Args:
        database: The database layer.
        limit: Schedules looked at per call.

    Returns:
        ``{"ticked": n, "queued": m}``.
    """
    rows = database.execute_query(_ENQUEUE_SCHEDULES_SQL, (max(1, int(limit)),))
    row = dict(rows[0]) if rows else {}
    return {"ticked": int(row.get("ticked") or 0), "queued": int(row.get("queued") or 0)}


# ------------------------------------------------------------------------------------ draining

_QUEUE_COLUMNS = """
    q.id::text AS id, q.tenant_id::text AS tenant_id, q.contract_id::text AS contract_id,
    q.version_id::text AS version_id, q.version_stamp, q.trigger, q.schedule_id::text AS schedule_id
"""

_CLAIM_SQL = f"""
UPDATE apiome.contract_run_queue q
SET state = 'running', started_at = CURRENT_TIMESTAMP
WHERE q.id IN (
    SELECT id FROM apiome.contract_run_queue
    WHERE state = 'queued' AND due_at <= CURRENT_TIMESTAMP
    ORDER BY due_at, id
    LIMIT %s
    FOR UPDATE SKIP LOCKED
)
RETURNING {_QUEUE_COLUMNS}
"""


def claim_queued(database: Any, *, limit: int) -> List[Dict[str, Any]]:
    """Claim due queue rows (state ``running``), oldest first; rows another worker holds are skipped.

    Args:
        database: The database layer.
        limit: Rows claimed per call.

    Returns:
        The claimed rows: ``id``, ``tenant_id``, ``contract_id``, ``version_id``, ``version_stamp``,
        ``trigger``, ``schedule_id``.
    """
    return [dict(row) for row in database.execute_query(_CLAIM_SQL, (max(1, int(limit)),)) or []]


def _close(
    database: Any, row: Mapping[str, Any], state: str, *, reason: Optional[str] = None, run_id: Optional[str] = None
) -> None:
    """Close a claimed queue row as ``done``, ``skipped`` or ``error``."""
    database.execute_query(
        """
        UPDATE apiome.contract_run_queue
        SET state = %s, reason = %s, run_id = %s::uuid, finished_at = CURRENT_TIMESTAMP
        WHERE id = %s::uuid AND tenant_id = %s::uuid
        RETURNING id
        """,
        (state, (reason or None) and str(reason)[:2000], run_id, row["id"], row["tenant_id"]),
    )


def _record_schedule_result(database: Any, row: Mapping[str, Any], verdict: Optional[str]) -> None:
    """Write a scheduled run's result onto its schedule (V253's freshness columns).

    Args:
        database: The database layer.
        row: The queue row (with ``schedule_id``).
        verdict: The run's verdict, or ``None`` when it ended in error.
    """
    if not row.get("schedule_id"):
        return
    status = _SCHEDULE_STATUS.get(str(verdict), "errored")
    database.execute_query(
        """
        UPDATE apiome.verification_schedule
        SET last_status = %s,
            last_success_at = CASE WHEN %s = 'passed' THEN CURRENT_TIMESTAMP ELSE last_success_at END,
            consecutive_failures = CASE WHEN %s = 'passed' THEN 0 ELSE consecutive_failures + 1 END
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND contract_id IS NOT NULL
        RETURNING id
        """,
        (status, status, status, row["schedule_id"], row["tenant_id"]),
    )


def process_queue_item(database: Any, row: Mapping[str, Any]) -> str:
    """Run one claimed queue row and close it.

    The contract is re-read: a deleted contract, a deleted project, a policy that is no longer
    automatic, or a contract with no enabled case is ``skipped`` with the reason. The run checks the
    contract's **current** revision against the queued version; when that (revision, spec stamp) pair
    already has a run the row is ``skipped`` as ``duplicate``. Otherwise a run is started with the
    row's trigger and checked here (the sweep's thread), and the row is ``done`` with the run.

    Args:
        database: The database layer.
        row: A row from :func:`claim_queued`.

    Returns:
        :data:`OUTCOME_DONE`, :data:`OUTCOME_SKIPPED` or :data:`OUTCOME_ERROR`.
    """
    tenant_id = row["tenant_id"]
    execute_query = database.execute_query
    try:
        contract = read_contract(execute_query, tenant_id, contract_id=row["contract_id"])
    except ContractNotFoundError:
        _close(database, row, OUTCOME_SKIPPED, reason=SKIP_CONTRACT_DELETED)
        return OUTCOME_SKIPPED
    # A pinned contract is only queued by the Publish dialog, for the draft it is pinned to (SCT-7.1).
    pinned_draft = row["trigger"] == TRIGGER_DRAFT_CHANGE and pinned_version(contract["version_policy"]) is not None
    if contract["version_policy"] not in AUTOMATIC_POLICIES and not pinned_draft:
        _close(database, row, OUTCOME_SKIPPED, reason=SKIP_POLICY_CHANGED)
        return OUTCOME_SKIPPED
    if (contract.get("project") or {}).get("deleted"):
        _close(database, row, OUTCOME_SKIPPED, reason=SKIP_PROJECT_DELETED)
        return OUTCOME_SKIPPED
    if not (contract.get("revision") or {}).get("number"):
        _close(database, row, OUTCOME_SKIPPED, reason=SKIP_NO_CASES)
        return OUTCOME_SKIPPED
    try:
        revision = read_revision(execute_query, tenant_id, contract["id"], int(contract["revision"]["number"]))
        cases, disabled = select_cases(revision["cases"], list_cases(execute_query, tenant_id, contract["id"]))
        if not cases:
            _close(database, row, OUTCOME_SKIPPED, reason=SKIP_NO_CASES)
            return OUTCOME_SKIPPED
        policy, policy_out = build_policy(
            contract, workspace_ignore=workspace_ignore_rules(database.execute_query, tenant_id)
        )
        spec, target = resolve_target(
            contract, tenant_id, database, version=row["version_id"], schema_cases=has_schema_cases(cases)
        )
    except (RunRefusedError, CheckError, ContractInvalidError, LookupError) as exc:
        _close(database, row, OUTCOME_ERROR, reason=str(exc))
        _record_schedule_result(database, row, None)
        return OUTCOME_ERROR
    if pair_already_run(
        execute_query,
        tenant_id,
        revision["id"],
        target["spec_sha256"],
        policy=policy_out,
        case_count=len(cases),
    ):
        _close(database, row, OUTCOME_SKIPPED, reason=SKIP_DUPLICATE)
        return OUTCOME_SKIPPED
    trigger = str(row["trigger"])
    run = start_run(
        database,
        tenant_id,
        contract["id"],
        revision={"id": revision["id"], "number": revision["number"]},
        target=target,
        policy=policy_out,
        case_count=len(cases),
        disabled=disabled,
        trigger=trigger,
        actor=ConsumerActor(user_id=None, label=_ACTOR_LABELS.get(trigger, "Apiome"), kind=ACTOR_KIND_SYSTEM),
        policy_target=policy_target_key(
            contract["version_policy"], target.get("version_id"), follows_policy=trigger != TRIGGER_DRAFT_CHANGE
        ),
    )
    plan = RunPlan(
        spec=spec, target=target, policy=policy, policy_out=policy_out, cases=tuple(cases), disabled=disabled
    )
    execute_run(database, tenant_id, run["id"], plan)
    finished = read_run(execute_query, tenant_id, contract["id"], run["number"])
    _close(database, row, OUTCOME_DONE, run_id=run["id"])
    _record_schedule_result(database, row, finished.get("verdict"))
    return OUTCOME_DONE


# ------------------------------------------------------------------------------------ the sweep


def draft_lookback_seconds(interval_seconds: int) -> int:
    """How far past its watermark the draft sweep looks, for a given time between passes.

    At least :data:`DRAFT_LOOKBACK_SECONDS`, and at least two passes' worth, so a pair the debounce
    holds back is still looked at by a pass after its window ends.

    Args:
        interval_seconds: Seconds between draft sweep passes.

    Returns:
        The look-back in seconds (added to the debounce window).
    """
    return max(DRAFT_LOOKBACK_SECONDS, 2 * max(1, int(interval_seconds)))


def process_contract_draft_sweep(database: Any) -> Dict[str, int]:
    """One pass of the draft sweep (#7572): queue a run for each changed draft of an automatic contract.

    Its own scheduled job (``sweep.contract_draft_changes``, every
    ``contracts_draft_sweep_interval_seconds``), so one scheduler enqueues it once per slot for the
    whole installation; the queue drain (:func:`process_contract_automation_sweep`) runs what it
    queues. A fault is raised: the job fails and the next slot retries.

    Args:
        database: The sweep's database handle.

    Returns:
        Counts: ``drafts`` (runs queued) and ``baselines``.
    """
    from .config import settings

    if not settings.contracts_automation_enabled:
        return {"drafts": 0, "baselines": 0}
    batch = max(1, int(settings.contracts_automation_batch_size))
    drafts = enqueue_draft_changes(
        database,
        debounce_seconds=settings.contracts_draft_debounce_seconds,
        limit=batch * 10,
        lookback_seconds=draft_lookback_seconds(settings.contracts_draft_sweep_interval_seconds),
    )
    return {"drafts": drafts["queued"], "baselines": drafts["baselines"]}


def process_contract_automation_sweep(database: Any) -> Dict[str, int]:
    """One tick: queue due schedules, then run what is queued.

    Changed drafts are queued by their own job (:func:`process_contract_draft_sweep`, #7572). Each
    step is independent: a fault in one is logged and the next still runs; one queue row's failure
    closes that row as ``error`` and never stops the rest.

    Args:
        database: The sweep's database handle.

    Returns:
        Counts: ``scheduled``, ``done``, ``skipped``, ``error``.
    """
    from .config import settings

    counts = {"scheduled": 0, OUTCOME_DONE: 0, OUTCOME_SKIPPED: 0, OUTCOME_ERROR: 0}
    if not settings.contracts_automation_enabled:
        return counts
    batch = max(1, int(settings.contracts_automation_batch_size))
    try:
        counts["scheduled"] = enqueue_due_schedules(database, limit=batch)["queued"]
    except Exception:  # noqa: BLE001 - the next tick retries
        log.exception("contract automation: schedule selection failed")
    try:
        claimed = claim_queued(database, limit=batch)
    except Exception:  # noqa: BLE001 - the next tick retries
        log.exception("contract automation: queue claim failed")
        return counts
    for row in claimed:
        try:
            outcome = process_queue_item(database, row)
        except Exception as exc:  # noqa: BLE001 - one row never stops the rest
            log.exception("contract automation: queued run %s failed", row.get("id"))
            outcome = OUTCOME_ERROR
            try:
                _close(database, row, OUTCOME_ERROR, reason=f"The run could not start: {type(exc).__name__}.")
            except Exception:  # noqa: BLE001 - the stale sweep closes it later
                log.exception("contract automation: could not close queued run %s", row.get("id"))
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


# ------------------------------------------------------------------------------------ retention


def fail_stale_queue(database: Any, *, stale_minutes: int) -> int:
    """Close queue rows left ``running`` by a process that stopped.

    Args:
        database: The sweep's database handle.
        stale_minutes: A row running longer than this is taken to be stopped.

    Returns:
        How many rows were closed.
    """
    rows = database.execute_query(
        """
        UPDATE apiome.contract_run_queue
        SET state = 'error', finished_at = CURRENT_TIMESTAMP,
            reason = 'The run stopped before it finished (its server restarted).'
        WHERE state = 'running' AND started_at < CURRENT_TIMESTAMP - make_interval(mins => %s)
        RETURNING id
        """,
        (int(stale_minutes),),
    )
    return len(rows or [])


_PRUNE_QUEUE_SQL = """
WITH doomed AS (
    SELECT q.id FROM apiome.contract_run_queue q
    WHERE q.finished_at IS NOT NULL
      AND q.finished_at < CURRENT_TIMESTAMP - make_interval(days => %s)
      -- The newest draft-change row of a (contract, draft) is the draft debounce's memory.
      AND NOT (
            q.trigger = 'draft-change'
        AND NOT EXISTS (
            SELECT 1 FROM apiome.contract_run_queue n
            WHERE n.contract_id = q.contract_id AND n.version_id = q.version_id
              AND n.trigger = 'draft-change' AND n.created_at > q.created_at
        )
      )
    ORDER BY q.finished_at
    LIMIT %s
)
DELETE FROM apiome.contract_run_queue WHERE id IN (SELECT id FROM doomed) RETURNING id
"""

_PRUNE_EVENTS_SQL = """
DELETE FROM apiome.contract_event WHERE id IN (
    SELECT id FROM apiome.contract_event
    WHERE created_at < CURRENT_TIMESTAMP - make_interval(days => %s)
    ORDER BY created_at
    LIMIT %s
)
RETURNING id
"""


def prune_contract_automation(database: Any, *, limit: int = 1000) -> Dict[str, int]:
    """Delete old finished queue rows and old ``contract_event`` rows, a bounded batch at a time.

    Finished queue rows go after :data:`QUEUE_KEEP_DAYS` days — except the newest ``draft-change``
    row of each (contract, draft), which the draft debounce reads; events after
    :data:`EVENT_KEEP_DAYS` days.

    Args:
        database: The sweep's database handle.
        limit: Rows deleted per table per call.

    Returns:
        ``{"queue": n, "events": m}``.
    """
    queue = database.execute_query(_PRUNE_QUEUE_SQL, (QUEUE_KEEP_DAYS, int(limit)))
    events = database.execute_query(_PRUNE_EVENTS_SQL, (EVENT_KEEP_DAYS, int(limit)))
    return {"queue": len(queue or []), "events": len(events or [])}
