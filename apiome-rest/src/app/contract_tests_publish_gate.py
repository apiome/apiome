"""Contracts publish gate — which saved contracts a version would break (SCT-7.1, #7412).

Answers one question about a draft that is about to publish: do the saved contracts (SCT-3.1) bound to
its project still hold against it? The workspace's ``gate_policy`` (SCT-6.8: ``off`` / ``warn`` /
``block``) decides what a failing contract does. Under ``block`` the publish is refused with::

    422 {"detail": {"message": "...", "contractTestsPublishGate": {policy, status, blocked, ...}}}

and the GOV-2.5 force-publish (``skipPublishChecks`` + ``forcePublishReason``) is the only way past it,
audited as :data:`AUDIT_ACTION`. The names say *contract tests* because ``contracts-publish-gate`` and
``contractsPublishGate`` are still deprecated aliases of the separate pacts gate (SCT-1.1).

**Which contracts:** the live ones of the project with an enabled case whose version policy includes
the candidate: ``latest-published``, ``every-version`` or ``pinned:<the candidate's label>``.

**Which run:** one that answers for the contract as it is now, against the candidate as it is now — the
latest revision, every case, the current profile, mode and ignore rules, and the candidate's spec
stamp. A run of some cases, with another profile, or of an earlier draft does not count. A contract
without such a run has one queued (:func:`app.contract_automation.enqueue_for_gate`; idempotent) and
reads ``checking``.

Status vocabulary (``blocked`` is the only one that refuses):

* ``disabled``     — the policy is ``off``; nothing is read or queued.
* ``no-contracts`` — no contract includes the candidate.
* ``ok``           — none fails.
* ``warning`` / ``blocked`` — at least one fails, under ``warn`` / ``block``.
* ``checking``     — none fails so far and a run is not finished. Publishing does not wait for it.
* ``unavailable``  — a run could not be made or read, or the caller may not read contracts.

Faults degrade to ``unavailable``: a broken gate must never break publishing.

The ``contract-tests`` signal of the deploy gate and the check suite (SCT-7.2, #7413) reads the same
contracts and runs through :func:`read_contract_tests`, so a pipeline and the card agree. The
workspace's ``gate_policy`` belongs to publishing only and does not change the signal.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .contract_automation import enqueue_for_gate
from .contract_case_schema import case_schema
from .contract_check_service import CheckError, load_spec
from .contract_model import POLICY_PINNED_PREFIX
from .contract_run_service import spec_stamp
from .contract_run_store import mark_gate_referenced
from .contract_settings_service import DEFAULT_GATE_POLICY, read_settings
from .contract_tests_state import (
    STATE_CHECKING,
    STATE_FAILED,
    STATE_NOT_RUN,
    STATE_PASSED,
    STATE_UNCHECKED,
    STATES,
    BoundContracts,
)

logger = logging.getLogger(__name__)

__all__ = [
    "AUDIT_ACTION",
    "ContractTestsAssessment",
    "MAX_CONTRACTS",
    "REASON_FORBIDDEN",
    "assess_contract_tests_gate",
    "read_contract_tests",
    "reference_runs",
]

#: Workflow-audit action for every publish the gate warned about or that was forced past it.
AUDIT_ACTION = "version.contract_tests_gate"

STATUS_DISABLED = "disabled"
STATUS_NO_CONTRACTS = "no-contracts"
STATUS_OK = "ok"
STATUS_WARNING = "warning"
STATUS_BLOCKED = "blocked"
STATUS_CHECKING = "checking"
STATUS_UNAVAILABLE = "unavailable"

#: ``reason`` of an ``unavailable`` answer to a caller without ``contracts:view``.
REASON_FORBIDDEN = "contracts-forbidden"
#: ``reason`` when the runs, or the version, could not be read.
REASON_UNREADABLE = "contracts-unreadable"

#: Most contracts listed in a payload; ``total`` and ``counts`` always report all of them.
MAX_CONTRACTS = 50

#: A run that could not be made is not asked for again for this long.
RETRY_SECONDS = 300

_CONTRACTS_SQL = """
SELECT c.id::text AS id, c.slug, c.name, tm.name AS owner_name, tm.slug AS owner_slug,
       run.id::text AS run_id, run.number AS run_number, run.state AS run_state, run.verdict, run.counts,
       run.gate_referenced_at IS NOT NULL AS run_kept,
       (q.state IN ('queued', 'running')) IS TRUE AS queue_open,
       (
           q.finished_at > CURRENT_TIMESTAMP - make_interval(secs => %(retry)s)
           AND (q.state = 'error' OR queued_run.state = 'error')
       ) IS TRUE AS run_failed,
       COALESCE(queued_run.error, q.reason) AS run_error
FROM apiome.contract c
JOIN apiome.versions v ON v.id = %(version)s::uuid AND v.project_id = c.project_id
LEFT JOIN apiome.teams tm ON tm.id = c.owner_team_id AND tm.tenant_id = c.tenant_id AND tm.deleted_at IS NULL
JOIN LATERAL (
    SELECT id, case_count FROM apiome.contract_revision
    WHERE contract_id = c.id AND tenant_id = c.tenant_id ORDER BY number DESC LIMIT 1
) rev ON TRUE
LEFT JOIN LATERAL (
    SELECT r.id, r.number, r.state, r.verdict, r.counts, r.gate_referenced_at FROM apiome.contract_run r
    WHERE r.revision_id = rev.id AND r.tenant_id = c.tenant_id AND r.spec_sha256 = %(stamp)s
      AND r.state <> 'error' AND r.live IS NULL AND r.profile = c.profile AND r.mode = c.mode
      AND r.ignore_rules = c.ignore_rules || %(ignore)s::jsonb
      -- Every case of the revision, not a chosen few.
      AND r.case_count + COALESCE((r.counts->>'disabled')::int, 0) = rev.case_count
    -- A finished answer stands while the same check is being repeated.
    ORDER BY (r.state = 'complete') DESC, r.number DESC LIMIT 1
) run ON TRUE
LEFT JOIN LATERAL (
    SELECT state, reason, finished_at, run_id FROM apiome.contract_run_queue
    WHERE contract_id = c.id AND version_id = v.id AND version_stamp = v.content_stamp
    ORDER BY (state IN ('queued', 'running')) DESC, created_at DESC LIMIT 1
) q ON TRUE
LEFT JOIN apiome.contract_run queued_run ON queued_run.id = q.run_id AND queued_run.tenant_id = c.tenant_id
WHERE c.tenant_id = %(tenant)s::uuid AND c.project_id = %(project)s::uuid AND c.deleted_at IS NULL
  AND c.version_policy IN ('latest-published', 'every-version', %(pinned)s)
  -- `latest-published` follows the newest published version: an older one is no longer its target.
  AND (c.version_policy <> 'latest-published' OR v.published IS NOT TRUE OR v.id = (
        SELECT latest.id FROM apiome.versions latest
        WHERE latest.project_id = v.project_id AND latest.deleted_at IS NULL AND latest.published IS TRUE
        ORDER BY latest.published_at DESC NULLS LAST, latest.created_at DESC, latest.id DESC LIMIT 1))
  AND EXISTS (SELECT 1 FROM apiome.contract_case k
              WHERE k.contract_id = c.id AND k.tenant_id = c.tenant_id AND k.enabled)
ORDER BY c.name, c.slug
"""

#: Whether a contract is bound at all, and whether any bound one holds a schema case (that row first).
_BOUND_SQL = """
SELECT EXISTS (SELECT 1 FROM apiome.contract_case s
               WHERE s.contract_id = c.id AND s.tenant_id = c.tenant_id AND s.enabled AND s.kind = 'schema')
       AS schema_cases
FROM apiome.contract c
WHERE c.tenant_id = %s::uuid AND c.project_id = %s::uuid AND c.deleted_at IS NULL
  AND c.version_policy IN ('latest-published', 'every-version', %s)
  AND EXISTS (SELECT 1 FROM apiome.contract_case k
              WHERE k.contract_id = c.id AND k.tenant_id = c.tenant_id AND k.enabled)
ORDER BY schema_cases DESC
LIMIT 1
"""

_FIRST_FAILED_SQL = """
SELECT DISTINCT ON (run_id) run_id::text AS run_id, name, entry
FROM apiome.contract_run_case
WHERE tenant_id = %s::uuid AND run_id = ANY(%s::uuid[]) AND verdict = 'failed'
ORDER BY run_id, position
"""


@dataclass(frozen=True)
class ContractTestsAssessment:
    """The gate's verdict on one candidate publish.

    Attributes:
        policy: ``off`` / ``warn`` / ``block``.
        status: One of the ``STATUS_*`` constants.
        contracts: The bound contracts (at most :data:`MAX_CONTRACTS`), what needs attention first.
        counts: How many bound contracts are in each state, over all of them.
        run_ids: The finished runs relied on that no gate has kept yet (for :func:`reference_runs`).
        reason: Why the status is ``unavailable``, as a code.
        detail: Why, in words.
    """

    policy: str = DEFAULT_GATE_POLICY
    status: str = STATUS_NO_CONTRACTS
    contracts: Tuple[Dict[str, Any], ...] = ()
    counts: Mapping[str, int] = field(default_factory=dict)
    run_ids: Tuple[str, ...] = ()
    reason: Optional[str] = None
    detail: Optional[str] = None

    @property
    def triggered(self) -> bool:
        """Whether a contract fails (audited, and the card warns or blocks)."""
        return self.status in (STATUS_WARNING, STATUS_BLOCKED)

    @property
    def blocked(self) -> bool:
        """Whether publish must be refused unless force-published."""
        return self.status == STATUS_BLOCKED

    @property
    def total(self) -> int:
        """How many contracts include the candidate."""
        return sum(self.counts.values())

    def message(self) -> str:
        """One sentence for the dialog, the API error and the audit row."""
        total = self.total
        noun = "contract" if total == 1 else "contracts"
        failed = self.counts.get(STATE_FAILED, 0)
        if self.triggered:
            return f"{failed} of {total} bound {noun} {'fails' if failed == 1 else 'fail'} on this version."
        if self.status == STATUS_CHECKING:
            return (
                f"Checking {self.counts.get(STATE_CHECKING, 0)} of {total} bound {noun} against this version. "
                "Publishing does not wait for these runs."
            )
        if self.status == STATUS_OK:
            unchecked = self.counts.get(STATE_UNCHECKED, 0)
            if unchecked:
                return f"No bound contract fails on this version; {unchecked} of {total} could not be checked."
            return f"{total} bound {noun} {'passes' if total == 1 else 'pass'} on this version."
        if self.status == STATUS_UNAVAILABLE:
            return self.detail or "Could not read contract runs. Publishing is not blocked by this check."
        if self.status == STATUS_DISABLED:
            return "Contracts are not checked when a version is published."
        return "No contract is bound to this version."

    def as_payload(self) -> Dict[str, Any]:
        """The camelCase shape the 422 body, the preflight and the audit row share."""
        return {
            "policy": self.policy,
            "status": self.status,
            "triggered": self.triggered,
            "blocked": self.blocked,
            "total": self.total,
            "counts": {state: self.counts.get(state, 0) for state in STATES} if self.counts else {},
            "contracts": [dict(contract) for contract in self.contracts],
            "reason": self.reason,
            "message": self.message(),
        }


def _loads(value: Any) -> Any:
    """A JSONB value as Python (some cursors give text)."""
    return json.loads(value) if isinstance(value, str) else value


def _state(row: Mapping[str, Any], *, can_start: bool) -> str:
    """How one bound contract stands against the candidate.

    Args:
        row: A row of ``_CONTRACTS_SQL``.
        can_start: Whether a missing run is queued, or can be queued now.

    Returns:
        One of the ``STATE_*`` constants.
    """
    if row.get("run_state") == "complete":
        verdict = str(row.get("verdict"))
        return verdict if verdict in (STATE_FAILED, STATE_PASSED) else STATE_UNCHECKED
    if row.get("run_state") == "running":
        return STATE_CHECKING
    if not can_start or row.get("run_failed"):
        return STATE_NOT_RUN
    return STATE_CHECKING


def _first_finding(name: Any, entry: Any) -> Dict[str, Any]:
    """The finding to show for a failing contract: the first error of its first failing case.

    Args:
        name: The case's name.
        entry: The case's stored report entry.

    Returns:
        ``{case, schema, code, message}``: ``schema`` is ``{name, pointer}`` for a schema case and
        ``None`` for any other. A case that fails without an error finding (it expected the exchange
        or the payload to be refused) says so.
    """
    entry = _loads(entry) or {}
    case = {"case": name, "schema": case_schema(entry)}
    for finding in entry.get("findings") or []:
        if finding.get("severity") == "error" and finding.get("ignored") is None:
            return {**case, "code": finding.get("code"), "message": finding.get("message") or ""}
    return {**case, "code": None, "message": "The case did not end as it expects."}


def _listed(execute_query: Any, tenant_id: str, rows: Sequence[Tuple[str, Mapping[str, Any]]]) -> List[Dict[str, Any]]:
    """The contracts as the payload lists them, with the first finding of each failing one.

    Args:
        execute_query: ``database.execute_query``.
        tenant_id: The caller's tenant.
        rows: ``(state, row)`` per contract, already cut to :data:`MAX_CONTRACTS`.

    Returns:
        ``{slug, name, owner, state, run, finding, uncheckedCases, detail}`` per contract.
    """
    failing = [row["run_id"] for state, row in rows if state == STATE_FAILED]
    findings: Dict[str, Dict[str, Any]] = {}
    if failing:
        for case in execute_query(_FIRST_FAILED_SQL, (tenant_id, failing)) or []:
            findings[str(case["run_id"])] = _first_finding(case["name"], case["entry"])
    out: List[Dict[str, Any]] = []
    for state, row in rows:
        counts = _loads(row.get("counts")) or {}
        owner = {"slug": row.get("owner_slug"), "name": row["owner_name"]} if row.get("owner_name") else None
        out.append(
            {
                "slug": row["slug"],
                "name": row["name"],
                "owner": owner,
                "state": state,
                "run": row.get("run_number"),
                "finding": findings.get(str(row.get("run_id"))) if state == STATE_FAILED else None,
                "uncheckedCases": int(counts.get("unchecked") or 0),
                "detail": row.get("run_error") if state == STATE_NOT_RUN else None,
            }
        )
    return out


def _status(policy: str, counts: Mapping[str, int]) -> str:
    """The gate's status from the policy and the contracts' states."""
    if not counts:
        return STATUS_NO_CONTRACTS
    if counts.get(STATE_FAILED):
        return STATUS_BLOCKED if policy == "block" else STATUS_WARNING
    if counts.get(STATE_CHECKING):
        return STATUS_CHECKING
    return STATUS_UNAVAILABLE if counts.get(STATE_NOT_RUN) else STATUS_OK


def _read_bound(
    database: Any,
    tenant_id: str,
    project_id: str,
    version: Mapping[str, Any],
    settings: Any,
    loader: Callable[..., Any],
) -> BoundContracts:
    """Read the bound contracts' runs and queue a draft's missing ones (may raise).

    Args:
        database: The database layer.
        tenant_id: The tenant.
        project_id: The project owning the version.
        version: The revision row (``id``, ``version_id``, ``published``).
        settings: The workspace's contract settings (its ignore rules are part of a run's policy).
        loader: Reads the version's document.

    Returns:
        How each bound contract stands.
    """
    from .config import settings as app_settings

    execute_query = database.execute_query
    pinned = f"{POLICY_PINNED_PREFIX}{version.get('version_id') or ''}"
    # Most projects have no contract: do not render the version for them.
    bound = execute_query(_BOUND_SQL, (tenant_id, project_id, pinned))
    if not bound:
        return BoundContracts()
    # As a run reads it (`resolve_target`): a version with nothing to call still has schemas to check,
    # so a broken schema case is judged there too.
    options: Dict[str, Any] = {"require_operations": False} if bound[0].get("schema_cases") else {}

    version_id = str(version["id"])
    project = execute_query(
        "SELECT slug FROM apiome.projects WHERE id = %s::uuid AND tenant_id = %s::uuid", (project_id, tenant_id)
    )
    spec = loader(f"project/{project[0]['slug']}/{version_id}", tenant_id=tenant_id, database=database, **options)
    rows = [
        dict(row)
        for row in execute_query(
            _CONTRACTS_SQL,
            {
                "tenant": tenant_id,
                "project": project_id,
                "version": version_id,
                "stamp": spec_stamp(spec),
                "ignore": json.dumps(list(settings.ignore)),
                "pinned": pinned,
                "retry": RETRY_SECONDS,
            },
        )
        or []
    ]
    # The automation sweep carries a queued run out; with it off, a queued run would never start.
    automatic = bool(app_settings.contracts_automation_enabled)
    can_queue = automatic and not version.get("published")
    judged = [(_state(row, can_start=can_queue or (automatic and bool(row["queue_open"]))), row) for row in rows]
    missing = [
        row["id"]
        for state, row in judged
        if state == STATE_CHECKING and not row.get("run_state") and not row["queue_open"]
    ]
    if missing:
        enqueue_for_gate(database, tenant_id, version_id, missing)
    judged.sort(key=lambda item: STATES.index(item[0]))
    counts: Dict[str, int] = {}
    for state, _row in judged:
        counts[state] = counts.get(state, 0) + 1
    return BoundContracts(
        contracts=tuple(_listed(execute_query, tenant_id, judged[:MAX_CONTRACTS])),
        counts=counts,
        run_ids=tuple(
            str(row["run_id"])
            for _state_, row in judged
            if row.get("run_state") == "complete" and not row.get("run_kept")
        ),
    )


def read_contract_tests(
    database: Any,
    tenant_id: str,
    project_id: str,
    version: Mapping[str, Any],
    *,
    loader: Optional[Callable[..., Any]] = None,
) -> BoundContracts:
    """How a version's bound contracts stand, for the ``contract-tests`` signal (SCT-7.2, #7413).

    The contracts and runs are the Publish dialog's, whatever the workspace's ``gate_policy``. A
    draft's missing runs are queued; a published version's are not (a publish queues its own).

    Args:
        database: The database layer; every read is scoped to the tenant.
        tenant_id: The tenant.
        project_id: The project owning the version.
        version: The revision row (``id``, ``version_id``, ``published``).
        loader: Reads the version's document; :func:`load_spec` when ``None``.

    Returns:
        How each bound contract stands.

    Raises:
        CheckError: When the version's document cannot be checked.
        Exception: Any storage fault; the caller degrades its own signal.
    """
    settings = read_settings(database.execute_query, tenant_id)
    return _read_bound(database, tenant_id, project_id, version, settings, loader or load_spec)


def _assess(
    database: Any,
    tenant_id: str,
    project_id: str,
    version: Mapping[str, Any],
    settings: Any,
    loader: Callable[..., Any],
) -> ContractTestsAssessment:
    """Read the bound contracts' runs, queue the missing ones and judge (may raise)."""
    policy = settings.gate_policy
    bound = _read_bound(database, tenant_id, project_id, version, settings, loader)
    status = _status(policy, bound.counts)
    not_run, total = bound.counts.get(STATE_NOT_RUN, 0), sum(bound.counts.values())
    return ContractTestsAssessment(
        policy=policy,
        status=status,
        contracts=bound.contracts,
        counts=bound.counts,
        run_ids=bound.run_ids,
        reason=REASON_UNREADABLE if status == STATUS_UNAVAILABLE else None,
        detail=(
            f"{not_run} of {total} bound contracts could not be run. Publishing is not blocked by this check."
            if status == STATUS_UNAVAILABLE
            else None
        ),
    )


def assess_contract_tests_gate(
    *,
    database: Any,
    tenant_id: str,
    project_id: str,
    version: Mapping[str, Any],
    permitted: bool = False,
    loader: Optional[Callable[..., Any]] = None,
) -> ContractTestsAssessment:
    """Assess a candidate publish against its project's saved contracts. Never raises.

    Args:
        database: The database layer; every read is scoped to the tenant.
        tenant_id: Tenant context.
        project_id: Project owning the revision.
        version: The candidate revision row (``id``, ``version_id``, ``published``).
        permitted: Whether the caller holds ``contracts:view``. Without it nothing is read or queued
            and the answer is ``unavailable``, so a publish cannot disclose contracts the caller may
            not see, or be refused on them.
        loader: Reads the candidate's document; :func:`load_spec` when ``None``.

    Returns:
        The assessment.
    """
    policy = DEFAULT_GATE_POLICY
    try:
        settings = read_settings(database.execute_query, tenant_id)
        policy = settings.gate_policy
        if policy == "off":
            return ContractTestsAssessment(policy=policy, status=STATUS_DISABLED)
        if not permitted:
            return ContractTestsAssessment(
                policy=policy,
                status=STATUS_UNAVAILABLE,
                reason=REASON_FORBIDDEN,
                detail="You cannot read this workspace's contracts, so they were not checked.",
            )
        return _assess(database, tenant_id, project_id, version, settings, loader or load_spec)
    except CheckError as exc:
        return ContractTestsAssessment(
            policy=policy,
            status=STATUS_UNAVAILABLE,
            reason=REASON_UNREADABLE,
            detail=f"This version could not be checked: {exc.message}",
        )
    except Exception:  # noqa: BLE001 - a broken gate must not break publishing
        logger.warning(
            "Contracts publish gate could not be evaluated for revision %s; continuing without it",
            str(version.get("id") or "?"),
            exc_info=True,
        )
        return ContractTestsAssessment(policy=policy, status=STATUS_UNAVAILABLE, reason=REASON_UNREADABLE)


def reference_runs(database: Any, tenant_id: str, run_ids: Sequence[str]) -> None:
    """Keep the runs a publish was judged by out of run retention. Best-effort: never raises.

    Args:
        database: The database layer.
        tenant_id: The publishing tenant.
        run_ids: :attr:`ContractTestsAssessment.run_ids`.
    """
    try:
        for run_id in run_ids:
            mark_gate_referenced(database, tenant_id, run_id)
    except Exception:  # noqa: BLE001 - retention bookkeeping never fails a publish
        logger.warning("Could not mark contract runs as gate-referenced", exc_info=True)
