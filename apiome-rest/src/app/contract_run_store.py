"""Contract runs in the database — SCT-3.3 (#7387).

Reads and writes ``apiome.contract_run``, ``apiome.contract_run_case`` and
``apiome.contract_settings`` (apiome-db V469). :mod:`app.contract_run_service` decides what a run
checks; this module keeps the rules that need the database:

* **Every query is scoped by the caller's tenant**, and a run is always read through its contract.
* **Run numbers count up per contract**: :func:`start_run` takes the next number while it holds the
  contract's row lock, so two runs started at once never share one.
* **A run is written while it runs, then never again**: :func:`record_run_cases` appends checked
  cases and advances ``cases_done``; :func:`finish_run` / :func:`fail_run` close it. The database
  refuses any later change (V469's trigger) except :func:`mark_gate_referenced`.
* **Retention** (:func:`prune_contract_runs`) reads the runs in bounded windows that resume where the
  previous call stopped, and deletes runs beyond the newest N of their contract or older than D days
  (the workspace's ``contract_settings``; 200 / 180 without a row) — never the newest finished run of
  a contract against a version, and never a run a gate referenced. :func:`fail_stale_runs` closes runs
  whose process stopped while they ran.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .consumer_contract_store import ConsumerActor

__all__ = [
    "DEFAULT_KEEP_COUNT",
    "DEFAULT_KEEP_DAYS",
    "RUN_COMPLETE",
    "RUN_ERROR",
    "RUN_RUNNING",
    "RunNotFoundError",
    "fail_run",
    "VERDICT_CHANGED",
    "fail_stale_runs",
    "finish_run",
    "latest_runs_by_version",
    "list_run_cases",
    "list_runs",
    "mark_gate_referenced",
    "pair_already_run",
    "project_contract_verdicts",
    "prune_contract_runs",
    "read_run",
    "read_run_case",
    "record_run_cases",
    "record_run_completed",
    "record_verdict_change",
    "run_settings",
    "start_run",
]

#: Keep each contract's newest runs: the default when the workspace has no settings row.
DEFAULT_KEEP_COUNT = 200
#: Keep every run younger than this many days: the default without a settings row.
DEFAULT_KEEP_DAYS = 180

#: A run still checking (a large contract runs as a job).
RUN_RUNNING = "running"
#: A finished run with a verdict.
RUN_COMPLETE = "complete"
#: A run that stopped without a verdict.
RUN_ERROR = "error"

#: The ``contract_event`` type raised when a run's verdict differs from the previous one (SCT-3.4).
VERDICT_CHANGED = "contract.verdict.changed"
#: The ``contract_event`` type raised by every run that finishes with a verdict (SCT-7.3).
RUN_COMPLETED = "contract.run.completed"

_RUN_COLUMNS = """
    r.id::text AS id, r.number, r.contract_id::text AS contract_id, r.revision_id::text AS revision_id,
    r.revision_number, r.version_id::text AS version_id, r.version_label, r.spec_ref, r.spec_sha256,
    r.trigger, r.actor_label, r.message, r.profile, r.mode, r.ignore_rules, r.state, r.verdict, r.counts,
    r.case_count, r.cases_done, r.error, r.report_extra, r.started_at, r.finished_at, r.duration_ms,
    r.gate_referenced_at, r.created_at, r.policy_target, r.live
"""


class RunNotFoundError(LookupError):
    """``contracts-run-not-found``: no such run of this contract (it may have been pruned)."""

    code = "contracts-run-not-found"


def _json(value: Any) -> Any:
    """A JSONB value as Python (psycopg2 gives a str when it was cast to text)."""
    return json.loads(value) if isinstance(value, str) else value


def _run(row: Mapping[str, Any]) -> Dict[str, Any]:
    """A stored run row as the store answers it (JSON columns decoded)."""
    run = dict(row)
    run["ignore_rules"] = _json(run.get("ignore_rules")) or []
    run["counts"] = _json(run.get("counts")) or {}
    run["report_extra"] = _json(run.get("report_extra")) or {}
    run["live"] = _json(run.get("live")) or None
    if run.get("spec_sha256"):
        run["spec_sha256"] = str(run["spec_sha256"]).strip()
    return run


def _user_id(actor: ConsumerActor) -> Optional[str]:
    return actor.user_id if actor.kind == "user" else None


# ----------------------------------------------------------------------------------- settings


def run_settings(execute_query: Any, tenant_id: str) -> Tuple[int, int]:
    """The workspace's run retention.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The workspace.

    Returns:
        ``(keep_count, keep_days)``: 200 / 180 when the workspace has no settings row.
    """
    rows = execute_query(
        "SELECT run_keep_count, run_keep_days FROM apiome.contract_settings WHERE tenant_id = %s::uuid",
        (tenant_id,),
    )
    if not rows:
        return DEFAULT_KEEP_COUNT, DEFAULT_KEEP_DAYS
    row = dict(rows[0])
    return int(row["run_keep_count"]), int(row["run_keep_days"])


# ------------------------------------------------------------------------------------ writing


def start_run(
    db: Any,
    tenant_id: str,
    contract_id: str,
    *,
    revision: Mapping[str, Any],
    target: Mapping[str, Any],
    policy: Mapping[str, Any],
    case_count: int,
    disabled: int,
    trigger: str,
    actor: ConsumerActor,
    message: Optional[str] = None,
    policy_target: Optional[str] = None,
    live: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Open a run (state ``running``) with the next number of its contract.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        contract_id: The live contract (the caller has read it).
        revision: ``{id, number}`` of the revision whose cases are checked.
        target: ``{version_id, version_label, spec_ref, spec_sha256}`` of the version checked.
        policy: ``{profile, mode, ignore}`` the run uses.
        case_count: How many cases the run checks.
        disabled: How many cases of the revision are disabled (counted, not checked).
        trigger: ``manual`` | ``cli`` | ``publish`` | ``schedule`` | ``draft-change``.
        actor: Who started it.
        message: An optional note.
        policy_target: The policy target the run answers for (SCT-3.4,
            :func:`app.contract_automation.policy_target_key`); a run's verdict is compared with the
            previous finished run for the same target.
        live: For a live run (SCT-8.4), ``{target: {id, slug, name, environment, protocol, base_url},
            allow_mutating}`` (:func:`app.contract_run_live.live_out`); ``None`` for a run that
            checks the stored cases. A live run is kept apart: it is in the history, and never the
            contract's verdict for a version (status, badge, gates, ``contract.verdict.changed``).

    Returns:
        The run (see :func:`read_run`).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        cursor.execute(
            "SELECT 1 FROM apiome.contract WHERE id = %s::uuid AND tenant_id = %s::uuid FOR UPDATE",
            (contract_id, tenant_id),
        )
        cursor.execute(
            "SELECT COALESCE(MAX(number), 0) + 1 AS next FROM apiome.contract_run "
            "WHERE tenant_id = %s::uuid AND contract_id = %s::uuid",
            (tenant_id, contract_id),
        )
        number = int(dict(cursor.fetchone())["next"])
        cursor.execute(
            f"""
            INSERT INTO apiome.contract_run
              (tenant_id, contract_id, number, revision_id, revision_number, version_id, version_label,
               spec_ref, spec_sha256, trigger, actor_id, actor_label, message, profile, mode, ignore_rules,
               state, counts, case_count, policy_target, live)
            VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s, %s::uuid, %s, %s, %s, %s, %s::uuid, %s, %s, %s, %s,
                    %s::jsonb, 'running', %s::jsonb, %s, %s, %s::jsonb)
            RETURNING {_RUN_COLUMNS.replace("r.", "")}
            """,
            (
                tenant_id,
                contract_id,
                number,
                revision["id"],
                int(revision["number"]),
                target.get("version_id"),
                target.get("version_label"),
                target["spec_ref"],
                target["spec_sha256"],
                trigger,
                _user_id(actor),
                actor.label or "unknown",
                message,
                policy["profile"],
                policy["mode"],
                json.dumps(list(policy.get("ignore") or [])),
                json.dumps({"disabled": int(disabled)}),
                int(case_count),
                policy_target,
                json.dumps(dict(live)) if live is not None else None,
            ),
        )
        return _run(dict(cursor.fetchone()))

    return db._guarded_tx(work)


def record_run_cases(db: Any, tenant_id: str, run_id: str, cases: Sequence[Mapping[str, Any]]) -> int:
    """Append checked cases to a running run and advance its progress.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        run_id: The running run.
        cases: ``{position, case_id, name, verdict, operation, entry}`` per checked case.

    Returns:
        The run's ``cases_done`` after the append.
    """

    def work(cursor: Any) -> int:
        for case in cases:
            cursor.execute(
                """
                INSERT INTO apiome.contract_run_case
                  (tenant_id, run_id, position, case_id, name, verdict, operation, entry)
                VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s, %s, %s::jsonb, %s::jsonb)
                """,
                (
                    tenant_id,
                    run_id,
                    int(case["position"]),
                    case.get("case_id"),
                    str(case["name"])[:255],
                    case["verdict"],
                    json.dumps(case["operation"]) if case.get("operation") is not None else None,
                    json.dumps(case["entry"]),
                ),
            )
        cursor.execute(
            "UPDATE apiome.contract_run SET cases_done = cases_done + %s "
            "WHERE id = %s::uuid AND tenant_id = %s::uuid AND state = 'running' RETURNING cases_done",
            (len(cases), run_id, tenant_id),
        )
        row = cursor.fetchone()
        return int(dict(row)["cases_done"]) if row else 0

    return db._guarded_tx(work)


def finish_run(
    db: Any,
    tenant_id: str,
    run_id: str,
    *,
    verdict: str,
    counts: Mapping[str, int],
    report_extra: Mapping[str, Any],
    duration_ms: int,
) -> None:
    """Close a run with its verdict (it is immutable from then on).

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        run_id: The running run.
        verdict: ``passed`` | ``failed`` | ``unchecked``.
        counts: Counts by verdict, and ``disabled``.
        report_extra: ``coverage`` and ``expiredIgnores`` of the report, for exports.
        duration_ms: How long it took.
    """
    db.execute_query(
        """
        UPDATE apiome.contract_run SET state = 'complete', verdict = %s, counts = %s::jsonb,
               report_extra = %s::jsonb, finished_at = CURRENT_TIMESTAMP, duration_ms = %s
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND state = 'running'
        RETURNING id
        """,
        (
            verdict,
            json.dumps(dict(counts)),
            json.dumps(dict(report_extra)),
            max(0, int(duration_ms)),
            run_id,
            tenant_id,
        ),
    )


def fail_run(
    db: Any,
    tenant_id: str,
    run_id: str,
    error: str,
    *,
    duration_ms: Optional[int] = None,
    live_outcome: Optional[str] = None,
) -> None:
    """Close a run that could not finish (state ``error``, no verdict).

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        run_id: The running run.
        error: What went wrong (one sentence; at most 2,000 characters are kept).
        duration_ms: How long it ran, when known.
        live_outcome: For a live run, why it ended, written to ``live.outcome``
            (``could-not-connect`` when the target never answered, SCT-8.4). Ignored for a run
            that is not live.
    """
    db.execute_query(
        """
        UPDATE apiome.contract_run SET state = 'error', error = %s, finished_at = CURRENT_TIMESTAMP,
               duration_ms = %s,
               live = CASE WHEN live IS NOT NULL AND %s::text IS NOT NULL
                           THEN live || jsonb_build_object('outcome', %s::text) ELSE live END
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND state = 'running'
        RETURNING id
        """,
        (str(error)[:2000], duration_ms, live_outcome, live_outcome, run_id, tenant_id),
    )


def mark_gate_referenced(db: Any, tenant_id: str, run_id: str) -> bool:
    """Record that a gate relied on a finished run, so retention keeps it.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        run_id: The run.

    Returns:
        Whether the run exists (stamping it again keeps the first stamp).
    """
    rows = db.execute_query(
        """
        UPDATE apiome.contract_run SET gate_referenced_at = COALESCE(gate_referenced_at, CURRENT_TIMESTAMP)
        WHERE id = %s::uuid AND tenant_id = %s::uuid AND state <> 'running'
        RETURNING id
        """,
        (run_id, tenant_id),
    )
    return bool(rows)


def pair_already_run(
    execute_query: Any,
    tenant_id: str,
    revision_id: str,
    spec_sha256: str,
    *,
    policy: Mapping[str, Any],
    case_count: int,
) -> bool:
    """Whether a contract revision has already been run against a spec stamp (SCT-3.4).

    A run still checking counts; a run that ended in ``error`` does not, so a pair whose run was
    cut short (its server restarted) can be run again. Neither does a run that answered another
    question: one of only some cases, with another profile, mode or ignore rules (SCT-7.1), or a
    live run, which checked a deployment's answers (SCT-8.4).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The contract's tenant.
        revision_id: The contract revision.
        spec_sha256: The spec content stamp (SHA-256 of the rendered document).
        policy: ``{profile, mode, ignore}`` the new run would use.
        case_count: How many cases the new run would check (every enabled one).

    Returns:
        ``True`` when a run of that pair exists.
    """
    rows = execute_query(
        """
        SELECT 1 FROM apiome.contract_run
        WHERE revision_id = %s::uuid AND spec_sha256 = %s AND tenant_id = %s::uuid AND state <> 'error'
          AND live IS NULL
          AND profile = %s AND mode = %s AND ignore_rules = %s::jsonb AND case_count = %s
        LIMIT 1
        """,
        (
            revision_id,
            spec_sha256,
            tenant_id,
            policy["profile"],
            policy["mode"],
            json.dumps(list(policy.get("ignore") or [])),
            int(case_count),
        ),
    )
    return bool(rows)


_RUN_COMPLETED_SQL = """
INSERT INTO apiome.contract_event (tenant_id, contract_id, run_id, event_type, payload)
SELECT tenant_id, contract_id, id, %s, jsonb_build_object(
           'policy_target', policy_target,
           'verdict', verdict,
           'run', number,
           'revision', revision_number,
           'trigger', trigger,
           'version_id', version_id::text,
           'version_label', version_label,
           'spec_sha256', btrim(spec_sha256),
           'counts', counts,
           'live_target', live->'target'->>'slug'
       )
FROM apiome.contract_run
WHERE id = %s::uuid AND tenant_id = %s::uuid AND state = 'complete'
RETURNING id::text AS id
"""


def record_run_completed(db: Any, tenant_id: str, run_id: str) -> Optional[str]:
    """Raise ``contract.run.completed`` for a run that finished with a verdict (SCT-7.3, #7414).

    Args:
        db: The database.
        tenant_id: The run's tenant.
        run_id: The run that just finished.

    Returns:
        The event's id, or ``None`` when the run is not ``complete`` (it ended in ``error``).
    """
    rows = db.execute_query(_RUN_COMPLETED_SQL, (RUN_COMPLETED, run_id, tenant_id))
    return str(rows[0]["id"]) if rows else None


_VERDICT_CHANGE_SQL = """
WITH cur AS (
    SELECT id, tenant_id, contract_id, number, verdict, policy_target, version_id, version_label,
           spec_sha256, revision_number, trigger, counts
    FROM apiome.contract_run
    WHERE id = %s::uuid AND tenant_id = %s::uuid AND state = 'complete' AND policy_target IS NOT NULL
      AND live IS NULL
),
prev AS (
    SELECT r.number, r.verdict, r.version_id, r.version_label
    FROM apiome.contract_run r, cur
    WHERE r.tenant_id = cur.tenant_id AND r.contract_id = cur.contract_id
      AND r.policy_target = cur.policy_target AND r.state = 'complete' AND r.live IS NULL
      AND r.number < cur.number
    ORDER BY r.number DESC
    LIMIT 1
)
INSERT INTO apiome.contract_event (tenant_id, contract_id, run_id, event_type, payload)
SELECT cur.tenant_id, cur.contract_id, cur.id, %s,
       jsonb_build_object(
           'policy_target', cur.policy_target,
           'verdict', cur.verdict,
           'previous_verdict', prev.verdict,
           'run', cur.number,
           'previous_run', prev.number,
           'revision', cur.revision_number,
           'trigger', cur.trigger,
           'version_id', cur.version_id::text,
           'version_label', cur.version_label,
           'previous_version_label', prev.version_label,
           'spec_sha256', btrim(cur.spec_sha256),
           'counts', cur.counts
       )
FROM cur JOIN prev ON prev.verdict IS DISTINCT FROM cur.verdict
RETURNING id::text AS id, payload
"""


def record_verdict_change(db: Any, tenant_id: str, run_id: str) -> Optional[Dict[str, Any]]:
    """Raise ``contract.verdict.changed`` when a finished run's verdict differs from the previous one.

    "The previous one" is the newest finished (``complete``) run of the same contract for the same
    policy target (``contract_run.policy_target``) with a lower number. A contract's first run for a
    target has nothing to differ from and raises nothing; a run without a policy target (one started
    before SCT-3.4) neither. The event goes to the ``contract_event`` outbox, which SCT-7.3 reads.

    Args:
        db: The database.
        tenant_id: The run's tenant.
        run_id: The run that just finished.

    Returns:
        ``{id, payload}`` of the event raised, or ``None``.
    """
    rows = db.execute_query(_VERDICT_CHANGE_SQL, (run_id, tenant_id, VERDICT_CHANGED))
    if not rows:
        return None
    event = dict(rows[0])
    event["payload"] = _json(event.get("payload")) or {}
    return event


# ------------------------------------------------------------------------------------ reading


def read_run(execute_query: Any, tenant_id: str, contract_id: str, number: int) -> Dict[str, Any]:
    """One run of a contract, by number.

    Raises:
        RunNotFoundError: No such run (never started, another workspace's, or pruned).
    """
    rows = execute_query(
        f"SELECT {_RUN_COLUMNS} FROM apiome.contract_run r "
        "WHERE r.tenant_id = %s::uuid AND r.contract_id = %s::uuid AND r.number = %s",
        (tenant_id, contract_id, int(number)),
    )
    if not rows:
        raise RunNotFoundError(f"No run {number} of this contract.")
    return _run(dict(rows[0]))


def list_runs(
    execute_query: Any,
    tenant_id: str,
    contract_id: str,
    *,
    limit: int = 50,
    before: Optional[int] = None,
    verdict: Optional[str] = None,
    trigger: Optional[str] = None,
    version: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """A contract's runs, newest first (served by ``idx_contract_run_history``).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract.
        limit: At most this many (1–500).
        before: Only runs numbered below this (the next page).
        verdict: ``passed`` | ``failed`` | ``unchecked`` | ``running`` | ``error``.
        trigger: Only runs started this way.
        version: Only runs against this version label or version id.

    Returns:
        The runs (see :func:`read_run`).
    """
    clauses: List[str] = []
    params: List[Any] = [tenant_id, contract_id]
    if before is not None:
        clauses.append(" AND r.number < %s")
        params.append(int(before))
    if verdict in ("running", "error"):
        clauses.append(" AND r.state = %s")
        params.append(verdict)
    elif verdict:
        clauses.append(" AND r.verdict = %s")
        params.append(verdict)
    if trigger:
        clauses.append(" AND r.trigger = %s")
        params.append(trigger)
    if version:
        clauses.append(" AND (r.version_label = %s OR r.version_id::text = %s)")
        params.extend([version, version])
    params.append(max(1, min(int(limit), 500)))
    rows = execute_query(
        f"SELECT {_RUN_COLUMNS} FROM apiome.contract_run r "
        "WHERE r.tenant_id = %s::uuid AND r.contract_id = %s::uuid"
        + "".join(clauses)
        + " ORDER BY r.number DESC LIMIT %s",
        tuple(params),
    )
    return [_run(dict(row)) for row in rows or []]


def list_workspace_runs(
    execute_query: Any,
    tenant_id: str,
    *,
    limit: int = 50,
    after: Optional[Tuple[str, str]] = None,
    contract: Optional[str] = None,
    project_id: Optional[str] = None,
    verdict: Optional[str] = None,
    trigger: Optional[str] = None,
    version: Optional[str] = None,
    since: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Every run of the workspace's live contracts, newest first — SCT-6.5 (#7407).

    Served by ``idx_contract_run_workspace`` (``tenant_id, started_at DESC, id DESC``, V473): a page is
    a range scan from the key of the previous page's last row, with the filters applied to the rows
    the range reads. Runs of a deleted contract are left out (their pages cannot be opened).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        limit: At most this many (1–500).
        after: ``(started_at ISO text, run id)`` of the previous page's last run; only older runs.
        contract: Only runs of the contract with this handle.
        project_id: Only runs of contracts of this project (a UUID).
        verdict: ``passed`` | ``failed`` | ``unchecked`` | ``running`` | ``error``.
        trigger: Only runs started this way.
        version: Only runs against this version label or version id.
        since: Only runs started at or after this ISO timestamp.

    Returns:
        The runs (see :func:`read_run`), each with ``contract_slug``, ``contract_name``,
        ``project_id`` and ``project_name``.
    """
    clauses: List[str] = []
    params: List[Any] = [tenant_id]
    if after is not None:
        clauses.append(" AND (r.started_at, r.id) < (%s::timestamptz, %s::uuid)")
        params.extend([after[0], after[1]])
    if contract:
        clauses.append(" AND c.slug = %s")
        params.append(contract)
    if project_id:
        clauses.append(" AND c.project_id = %s::uuid")
        params.append(project_id)
    if verdict in ("running", "error"):
        clauses.append(" AND r.state = %s")
        params.append(verdict)
    elif verdict:
        clauses.append(" AND r.verdict = %s")
        params.append(verdict)
    if trigger:
        clauses.append(" AND r.trigger = %s")
        params.append(trigger)
    if version:
        clauses.append(" AND (r.version_label = %s OR r.version_id::text = %s)")
        params.extend([version, version])
    if since:
        clauses.append(" AND r.started_at >= %s::timestamptz")
        params.append(since)
    params.append(max(1, min(int(limit), 500)))
    rows = execute_query(
        f"SELECT {_RUN_COLUMNS}, c.slug AS contract_slug, c.name AS contract_name, "
        "c.project_id::text AS project_id, p.name AS project_name "
        "FROM apiome.contract_run r "
        "INNER JOIN apiome.contract c ON c.id = r.contract_id AND c.tenant_id = r.tenant_id "
        "AND c.deleted_at IS NULL "
        "LEFT JOIN apiome.projects p ON p.id = c.project_id AND p.tenant_id = c.tenant_id "
        "WHERE r.tenant_id = %s::uuid" + "".join(clauses) + " ORDER BY r.started_at DESC, r.id DESC LIMIT %s",
        tuple(params),
    )
    return [_run(dict(row)) for row in rows or []]


def _run_case(row: Mapping[str, Any]) -> Dict[str, Any]:
    case = dict(row)
    case["operation"] = _json(case.get("operation"))
    case["entry"] = _json(case.get("entry")) or {}
    return case


_CASE_COLUMNS = "position, case_id::text AS case_id, name, verdict, operation, entry"


def list_run_cases(execute_query: Any, tenant_id: str, run_id: str) -> List[Dict[str, Any]]:
    """A run's checked cases, in order (at most 500)."""
    rows = execute_query(
        f"SELECT {_CASE_COLUMNS} FROM apiome.contract_run_case "
        "WHERE tenant_id = %s::uuid AND run_id = %s::uuid ORDER BY position",
        (tenant_id, run_id),
    )
    return [_run_case(dict(row)) for row in rows or []]


def read_run_case(execute_query: Any, tenant_id: str, run_id: str, position: int) -> Dict[str, Any]:
    """One checked case of a run, by its 0-based position.

    Raises:
        RunNotFoundError: No such case in the run.
    """
    rows = execute_query(
        f"SELECT {_CASE_COLUMNS} FROM apiome.contract_run_case "
        "WHERE tenant_id = %s::uuid AND run_id = %s::uuid AND position = %s",
        (tenant_id, run_id, int(position)),
    )
    if not rows:
        raise RunNotFoundError(f"No case {position} in this run.")
    return _run_case(dict(rows[0]))


def latest_runs_by_version(
    execute_query: Any, tenant_id: str, contract_id: str, *, limit: int = 100
) -> List[Dict[str, Any]]:
    """The newest finished run of a contract against each version it was run against.

    Live runs are left out: they say what a deployment answers, not how the version stands (SCT-8.4).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract.
        limit: At most this many versions (newest run first).

    Returns:
        One run per version (keyed by version id, or by label once the version row is gone).
    """
    rows = execute_query(
        f"""
        SELECT * FROM (
            SELECT DISTINCT ON (COALESCE(r.version_id::text, 'label:' || COALESCE(r.version_label, '')))
                   {_RUN_COLUMNS}
            FROM apiome.contract_run r
            WHERE r.tenant_id = %s::uuid AND r.contract_id = %s::uuid AND r.state = 'complete'
              AND r.live IS NULL
            ORDER BY COALESCE(r.version_id::text, 'label:' || COALESCE(r.version_label, '')), r.number DESC
        ) latest
        ORDER BY number DESC LIMIT %s
        """,
        (tenant_id, contract_id, max(1, min(int(limit), 500))),
    )
    return [_run(dict(row)) for row in rows or []]


def project_contract_verdicts(
    execute_query: Any, tenant_id: str, project_id: str, *, limit: int = 500
) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    """How a project's live contracts stand, over all and per version — SCT-6.7 (#7409).

    Only each contract's newest *finished* run counts: over every version for the project, and against
    each version for the versions. Runs whose version row is gone are left out of the versions.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        project_id: The project, or catalog item (a UUID).
        limit: At most this many versions (the most recently run first).

    Returns:
        ``(counts, versions)``: the project's contracts per verdict (``never-run`` included), and one
        ``{version_id, version_label, counts}`` per version a contract was run against.
    """
    totals = execute_query(
        """
        SELECT COALESCE(latest.verdict, 'never-run') AS verdict, COUNT(*) AS contracts
        FROM apiome.contract c
        LEFT JOIN LATERAL (
            SELECT verdict FROM apiome.contract_run
            WHERE contract_id = c.id AND tenant_id = c.tenant_id AND state = 'complete' AND live IS NULL
            ORDER BY number DESC LIMIT 1
        ) latest ON true
        WHERE c.tenant_id = %s::uuid AND c.project_id = %s::uuid AND c.deleted_at IS NULL
        GROUP BY 1
        """,
        (tenant_id, project_id),
    )
    rows = execute_query(
        """
        SELECT latest.version_id::text AS version_id, v.version_id AS version_label,
               COUNT(*) FILTER (WHERE latest.verdict = 'failed') AS failed,
               COUNT(*) FILTER (WHERE latest.verdict = 'unchecked') AS unchecked,
               COUNT(*) FILTER (WHERE latest.verdict = 'passed') AS passed
        FROM (
            SELECT DISTINCT ON (r.version_id, r.contract_id) r.version_id, r.verdict, r.started_at
            FROM apiome.contract_run r
            INNER JOIN apiome.contract c ON c.id = r.contract_id AND c.tenant_id = r.tenant_id
            WHERE r.tenant_id = %s::uuid AND c.project_id = %s::uuid AND c.deleted_at IS NULL
              AND r.state = 'complete' AND r.version_id IS NOT NULL AND r.live IS NULL
            ORDER BY r.version_id, r.contract_id, r.number DESC
        ) latest
        INNER JOIN apiome.versions v ON v.id = latest.version_id AND v.project_id = %s::uuid
        GROUP BY latest.version_id, v.version_id
        ORDER BY MAX(latest.started_at) DESC, latest.version_id
        LIMIT %s
        """,
        (tenant_id, project_id, project_id, max(1, min(int(limit), 500))),
    )
    counts = {str(row["verdict"]): int(row["contracts"]) for row in map(dict, totals or [])}
    versions = [
        {
            "version_id": row["version_id"],
            "version_label": row["version_label"],
            "counts": {name: int(row[name]) for name in ("failed", "unchecked", "passed") if row[name]},
        }
        for row in map(dict, rows or [])
    ]
    return counts, versions


# ---------------------------------------------------------------------------------- retention


def fail_stale_runs(database: Any, *, stale_minutes: int) -> int:
    """Close runs left ``running`` by a process that stopped.

    Args:
        database: The sweep's database handle.
        stale_minutes: A run running longer than this is taken to be stopped.

    Returns:
        How many runs were closed.
    """
    rows = database.execute_query(
        """
        UPDATE apiome.contract_run
        SET state = 'error', finished_at = CURRENT_TIMESTAMP,
            error = 'The run stopped before it finished (its server restarted). Start it again.'
        WHERE state = 'running' AND started_at < CURRENT_TIMESTAMP - make_interval(mins => %s)
        RETURNING id
        """,
        (int(stale_minutes),),
    )
    return len(rows or [])


#: The nil cursor: before every run.
_START = ("-infinity", "00000000-0000-0000-0000-000000000000")

_PRUNE_SQL = """
WITH win AS (
    SELECT id, created_at FROM apiome.contract_run
    WHERE (created_at, id) > (%s::timestamptz, %s::uuid)
    ORDER BY created_at, id
    LIMIT %s
),
doomed AS (
    SELECT r.id
    FROM apiome.contract_run r
    INNER JOIN win ON win.id = r.id
    LEFT JOIN apiome.contract_settings s ON s.tenant_id = r.tenant_id
    WHERE r.state <> 'running'
      AND r.gate_referenced_at IS NULL
      AND (
            r.created_at < CURRENT_TIMESTAMP - make_interval(days => COALESCE(s.run_keep_days, %s))
         OR (SELECT MAX(m.number) FROM apiome.contract_run m
             WHERE m.tenant_id = r.tenant_id AND m.contract_id = r.contract_id) - r.number
            >= COALESCE(s.run_keep_count, %s)
      )
      -- The newest finished run of the contract against this version always stays (a live run is
      -- neither kept by this rule nor a reason to let the run before it go, SCT-8.4).
      AND NOT (
            r.state = 'complete' AND r.live IS NULL
        AND NOT EXISTS (
            SELECT 1 FROM apiome.contract_run n
            WHERE n.tenant_id = r.tenant_id AND n.contract_id = r.contract_id AND n.state = 'complete'
              AND n.live IS NULL
              AND n.number > r.number
              AND n.version_id IS NOT DISTINCT FROM r.version_id
              AND n.version_label IS NOT DISTINCT FROM r.version_label
        )
      )
),
gone AS (
    DELETE FROM apiome.contract_run WHERE id IN (SELECT id FROM doomed) RETURNING id
)
SELECT (SELECT COUNT(*) FROM gone) AS deleted,
       (SELECT COUNT(*) FROM win) AS seen,
       (SELECT created_at FROM win ORDER BY created_at DESC, id DESC LIMIT 1) AS last_at,
       (SELECT id::text FROM win ORDER BY created_at DESC, id DESC LIMIT 1) AS last_id
"""

#: Where this process's prune resumes between ticks: ``(created_at, id)``, or ``None`` for the start.
_prune_cursor: Optional[Tuple[Any, str]] = None


def prune_contract_runs(database: Any, *, window: int = 1000, max_windows: int = 10) -> int:
    """Delete runs past their workspace's retention, a bounded window at a time.

    Each window reads at most ``window`` runs in ``(created_at, id)`` order from where the previous
    window stopped (across calls too, wrapping around at the newest run), and deletes those that are
    beyond the newest N runs of their contract or older than D days — except the newest finished run
    of a contract against each version and any run a gate referenced. Run cases go with their run.

    Args:
        database: The sweep's database handle.
        window: Runs read per window.
        max_windows: Windows per call.

    Returns:
        How many runs were deleted.
    """
    global _prune_cursor
    deleted = 0
    for _ in range(max(1, max_windows)):
        after = _prune_cursor or _START
        rows = database.execute_query(
            _PRUNE_SQL, (after[0], after[1], int(window), DEFAULT_KEEP_DAYS, DEFAULT_KEEP_COUNT)
        )
        row = dict(rows[0]) if rows else {"deleted": 0, "seen": 0}
        deleted += int(row.get("deleted") or 0)
        if int(row.get("seen") or 0) < window:
            _prune_cursor = None  # reached the newest run: the next window starts over
            break
        _prune_cursor = (row["last_at"], row["last_id"])
    return deleted


def reset_prune_cursor() -> None:
    """Start the next prune from the oldest run (for tests)."""
    global _prune_cursor
    _prune_cursor = None
