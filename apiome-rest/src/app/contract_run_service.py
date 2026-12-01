"""Running a saved contract — SCT-3.3 (#7387).

A run checks every enabled case of a contract's current revision against one version with the check
engine of SCT-EPIC-2 (:func:`app.contract_check_service.check_exchanges`) and keeps the result in
:mod:`app.contract_run_store`. This module decides what a run checks and turns the engine's report
into stored rows, and stored rows back into a report:

* **The target** (:func:`resolve_target`): the version the contract's policy names today
  (:func:`app.contract_service.policy_reference`), or the run's ``version`` override, read with
  :func:`app.contract_check_service.load_spec`. The run keeps the version's id and label and the
  spec's **content stamp** (the SHA-256 of the rendered document).
* **The cases** (:func:`select_cases`): the revision's snapshot, exactly as it was saved, so a run
  names the cases it checked; an optional filter by case id or name; disabled cases are counted
  and not checked.
* **Checking** (:func:`check_cases`): in chunks, so a large run can record progress. The same
  revision against the same stamp with the same policy on the same day gives the same verdicts and
  findings: the engine is deterministic and the day (for ignore-rule expiry) is the run's.
* **The report** (:func:`run_report`): rebuilt from the stored run and its cases — never recomputed —
  and rendered as JSON, JUnit, Markdown or SARIF by :func:`app.contract_check_report.render_report`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .contract_check_findings import SEVERITY_ERROR, VERDICTS
from .contract_check_policy import CheckPolicy, PolicyError, parse_ignore_rules
from .contract_check_service import (
    REPORT_FORMAT,
    CheckError,
    CheckSpec,
    check_exchanges,
    load_spec,
    report_coverage,
)
from .contract_model import ContractInvalidError
from .contract_run_store import fail_run, finish_run, record_run_cases, record_verdict_change
from .contract_service import policy_reference

__all__ = [
    "CHUNK_SIZE",
    "CODE_RUN_INVALID",
    "CODE_RUN_PROJECT_DELETED",
    "RunCase",
    "RunPlan",
    "RunRefusedError",
    "build_policy",
    "check_cases",
    "execute_run",
    "overall_verdict",
    "resolve_target",
    "run_jobs",
    "run_report",
    "select_cases",
    "spec_stamp",
    "summary_of",
]

log = logging.getLogger(__name__)

#: Cases checked (and recorded) at a time.
CHUNK_SIZE = 25

#: ``contracts-run-invalid``: the run asked for something it cannot check.
CODE_RUN_INVALID = "contracts-run-invalid"
#: ``contracts-run-project-deleted``: the contract's project is deleted, so there is no version.
CODE_RUN_PROJECT_DELETED = "contracts-run-project-deleted"

Json = Dict[str, Any]


class RunRefusedError(Exception):
    """A run that cannot start.

    Attributes:
        status_code: 409 (project deleted) or 422 (a filter or override that names nothing).
        code: :data:`CODE_RUN_INVALID` or :data:`CODE_RUN_PROJECT_DELETED`.
        location: The request field, when one is at fault.
    """

    def __init__(self, status_code: int, code: str, message: str, *, location: Optional[str] = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.location = location

    def detail(self) -> Json:
        """The HTTP error detail: ``code``, ``message`` and ``location``."""
        return {"code": self.code, "message": str(self), "location": self.location}


@dataclass(frozen=True)
class RunCase:
    """One case a run checks.

    Attributes:
        position: Its 0-based position among the run's checked cases.
        index: Its 0-based position in the revision.
        case_id: The case's id when the run started (``None`` when it cannot be matched).
        name: The case's name.
        exchange: The exchange the engine reads (name, expect and operation put back).
    """

    position: int
    index: int
    case_id: Optional[str]
    name: str
    exchange: Json


@dataclass(frozen=True)
class RunPlan:
    """Everything a run needs before it starts.

    Attributes:
        spec: The version checked.
        target: ``{version_id, version_label, spec_ref, spec_sha256}``.
        policy: The engine policy (profile and ignore rules).
        policy_out: ``{profile, mode, ignore}`` as the run stores it.
        cases: The cases to check, in order.
        disabled: How many selected cases are disabled.
        today: The day ignore-rule expiry is judged on.
    """

    spec: CheckSpec
    target: Json
    policy: CheckPolicy
    policy_out: Json
    cases: Tuple[RunCase, ...]
    disabled: int
    today: date = field(default_factory=lambda: datetime.now(timezone.utc).date())


# ----------------------------------------------------------------------------------- planning


def spec_stamp(spec: CheckSpec) -> str:
    """The spec content stamp: the rendered document's SHA-256.

    Args:
        spec: The loaded version.

    Returns:
        64 lowercase hex characters; computed from the canonical JSON of the document when the
        renderer gave no hash.
    """
    stamp = spec.coordinates.get("sha256")
    if isinstance(stamp, str) and len(stamp.strip()) == 64:
        return stamp.strip().lower()
    canonical = json.dumps(spec.document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def resolve_target(
    contract: Mapping[str, Any],
    tenant_id: str,
    database: Any,
    *,
    version: Optional[str] = None,
    loader: Optional[Callable[..., CheckSpec]] = None,
) -> Tuple[CheckSpec, Json]:
    """The version a run checks against.

    Args:
        contract: The contract (see :func:`app.contract_store.read_contract`).
        tenant_id: The caller's tenant.
        database: The database layer.
        version: An override: a version label, a revision id, ``latest`` or ``latest-published``.
        loader: Reads the version; :func:`load_spec` when ``None``.

    Returns:
        ``(spec, target)``; ``target`` is ``{version_id, version_label, spec_ref, spec_sha256}``.

    Raises:
        RunRefusedError: 409 when the contract's project is deleted.
        CheckError: When the version cannot be read (404 not found, 422 no operations, …).
    """
    reference = policy_reference(contract)
    if reference is None:
        raise RunRefusedError(
            409, CODE_RUN_PROJECT_DELETED, "The contract's project was deleted; bind it to another project first."
        )
    if version is not None:
        reference = f"project/{contract['project']['slug']}/{version.strip()}"
    spec = (loader or load_spec)(reference, tenant_id=tenant_id, database=database)
    target = {
        "version_id": spec.coordinates.get("revisionId"),
        "version_label": spec.coordinates.get("versionLabel"),
        "spec_ref": reference,
        "spec_sha256": spec_stamp(spec),
    }
    return spec, target


def build_policy(contract: Mapping[str, Any], *, profile: Optional[str] = None) -> Tuple[CheckPolicy, Json]:
    """The engine policy of a run: the contract's ignore rules with its (or the run's) profile.

    Args:
        contract: The contract.
        profile: A profile override.

    Returns:
        ``(policy, stored)``: ``stored`` is ``{profile, mode, ignore}``.

    Raises:
        RunRefusedError: 422 for an unknown profile or ignore rules the engine refuses.
    """
    chosen = profile or contract.get("profile") or "balanced"
    ignore = list(contract.get("ignore") or [])
    try:
        policy = CheckPolicy(profile=chosen, ignore=parse_ignore_rules(ignore))
    except PolicyError as exc:
        raise RunRefusedError(422, CODE_RUN_INVALID, str(exc), location="profile" if profile else "ignore") from exc
    return policy, {"profile": chosen, "mode": contract.get("mode") or "provider", "ignore": ignore}


def _snapshot_exchange(case: Mapping[str, Any]) -> Json:
    """A revision snapshot case as one SCT-1.3 exchange (what the engine reads)."""
    exchange = dict(case.get("exchange") or {})
    out: Json = {"name": case.get("name"), "protocol": exchange.get("protocol", "http")}
    if case.get("operation") is not None:
        out["operation"] = case["operation"]
    out["expect"] = case.get("expect") or "valid"
    for side in ("request", "response"):
        if side in exchange:
            out[side] = exchange[side]
    return out


def select_cases(
    snapshot: Sequence[Mapping[str, Any]],
    current: Sequence[Mapping[str, Any]],
    wanted: Optional[Sequence[str]] = None,
) -> Tuple[List[RunCase], int]:
    """The cases of a revision a run checks.

    Args:
        snapshot: The revision's cases, exactly as saved.
        current: The contract's case rows (for their ids; they match the snapshot when the revision
            is the latest, which it is when a run starts).
        wanted: Case ids or names to check; every case when ``None``.

    Returns:
        ``(cases, disabled)``: the enabled cases selected, and how many selected ones are disabled.

    Raises:
        RunRefusedError: 422 when ``wanted`` names a case the revision does not have, or is empty.
    """
    ids: List[Optional[str]] = [None] * len(snapshot)
    if len(current) == len(snapshot):
        for index, (row, case) in enumerate(zip(current, snapshot)):
            if row.get("name") == case.get("name"):
                ids[index] = row.get("id")
    selected = list(range(len(snapshot)))
    if wanted is not None:
        if not wanted:
            raise RunRefusedError(422, CODE_RUN_INVALID, "name at least one case", location="cases")
        by_key: Dict[str, List[int]] = {}
        for index, case in enumerate(snapshot):
            if ids[index]:
                by_key.setdefault(str(ids[index]), []).append(index)
            by_key.setdefault(str(case.get("name")), []).append(index)
        chosen: List[int] = []
        for key in wanted:
            if key not in by_key:
                raise RunRefusedError(422, CODE_RUN_INVALID, f"no case '{key}' in this contract", location="cases")
            chosen.extend(index for index in by_key[key] if index not in chosen)
        selected = sorted(chosen)
    cases: List[RunCase] = []
    disabled = 0
    for index in selected:
        case = snapshot[index]
        if not case.get("enabled", True):
            disabled += 1
            continue
        cases.append(
            RunCase(
                position=len(cases),
                index=index,
                case_id=ids[index],
                name=str(case.get("name") or f"Case {index + 1}"),
                exchange=_snapshot_exchange(case),
            )
        )
    return cases, disabled


# ----------------------------------------------------------------------------------- checking


def check_cases(plan: RunPlan, cases: Sequence[RunCase]) -> List[Json]:
    """Check some of a run's cases and return their stored rows.

    Args:
        plan: The run's plan.
        cases: The cases to check (a chunk).

    Returns:
        ``{position, case_id, name, verdict, operation, entry}`` per case; ``entry`` is the report
        entry with ``index`` set to the case's position in the run and ``caseIndex`` to its
        position in the revision.
    """
    if not cases:
        return []
    report = check_exchanges(
        plan.spec,
        [case.exchange for case in cases],
        policy=plan.policy,
        mode=plan.policy_out["mode"],
        today=plan.today,
    )
    rows: List[Json] = []
    for case, entry in zip(cases, report["exchanges"]):
        entry = {**entry, "index": case.position, "caseIndex": case.index}
        if case.case_id:
            entry["caseId"] = case.case_id
        rows.append(
            {
                "position": case.position,
                "case_id": case.case_id,
                "name": case.name,
                "verdict": entry["verdict"],
                "operation": (entry.get("resolution") or {}).get("operation"),
                "entry": entry,
            }
        )
    return rows


def overall_verdict(counts: Mapping[str, int]) -> str:
    """The run's verdict: failed when a case failed, passed when one passed, else unchecked."""
    if counts.get("failed"):
        return "failed"
    return "passed" if counts.get("passed") else "unchecked"


def summary_of(entries: Sequence[Mapping[str, Any]]) -> Json:
    """The report summary of a run, from its stored entries (the engine's ``summary`` shape).

    Args:
        entries: The report entries, in order.

    Returns:
        ``exchanges``, ``byVerdict``, ``unresolved``, ``byOperation`` and ``byCode``.
    """
    by_verdict = {name: 0 for name in VERDICTS}
    by_operation: Dict[Tuple[str, str], Json] = {}
    by_code: Dict[str, Json] = {}
    unresolved = 0
    for entry in entries:
        verdict = str(entry.get("verdict"))
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        operation = (entry.get("resolution") or {}).get("operation")
        if operation is None:
            unresolved += 1
        else:
            key = (str(operation.get("path")), str(operation.get("method")))
            row = by_operation.setdefault(
                key,
                {
                    "method": operation.get("method"),
                    "path": operation.get("path"),
                    "operationId": operation.get("operationId"),
                    **{name: 0 for name in VERDICTS},
                },
            )
            row[verdict] = row.get(verdict, 0) + 1
        for finding in entry.get("findings") or []:
            code = str(finding.get("code"))
            code_row = by_code.setdefault(code, {"code": code, "count": 0, "errors": 0, "ignored": 0})
            code_row["count"] += 1
            if finding.get("ignored") is not None:
                code_row["ignored"] += 1
            elif finding.get("severity") == SEVERITY_ERROR:
                code_row["errors"] += 1
    return {
        "exchanges": len(entries),
        "byVerdict": by_verdict,
        "unresolved": unresolved,
        "byOperation": [by_operation[key] for key in sorted(by_operation)],
        "byCode": [by_code[code] for code in sorted(by_code)],
    }


def _result(plan: RunPlan, entries: Sequence[Mapping[str, Any]]) -> Tuple[str, Json, Json]:
    """The verdict, counts and report extras of a run once every case is checked."""
    counts: Json = {name: 0 for name in VERDICTS}
    for entry in entries:
        counts[str(entry.get("verdict"))] = counts.get(str(entry.get("verdict")), 0) + 1
    counts["disabled"] = plan.disabled
    extra = {
        "coverage": report_coverage(plan.spec.document, entries),
        "expiredIgnores": [rule.to_dict() for rule in plan.policy.expired_rules(plan.today)],
    }
    return overall_verdict(counts), counts, extra


def execute_run(
    db: Any,
    tenant_id: str,
    run_id: str,
    plan: RunPlan,
    *,
    chunk_size: int = CHUNK_SIZE,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Check a run's cases chunk by chunk, record them, and close the run.

    Never raises: a failure closes the run as ``error`` with the reason.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        run_id: The run (state ``running``).
        plan: What to check.
        chunk_size: Cases per chunk (progress is written after each).
        clock: A monotonic clock, for the duration.
    """
    started = clock()
    entries: List[Json] = []
    try:
        cases = list(plan.cases)
        for start in range(0, len(cases), max(1, chunk_size)):
            rows = check_cases(plan, cases[start : start + chunk_size])
            record_run_cases(db, tenant_id, run_id, rows)
            entries.extend(row["entry"] for row in rows)
        verdict, counts, extra = _result(plan, entries)
        finish_run(
            db,
            tenant_id,
            run_id,
            verdict=verdict,
            counts=counts,
            report_extra=extra,
            duration_ms=int((clock() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001 - a run that cannot finish is closed, never left running
        _close_failed(db, tenant_id, run_id, exc, int((clock() - started) * 1000))
        return
    # SCT-3.4 (#7388): a verdict that differs from the previous one for the same policy target raises
    # `contract.verdict.changed`. The run is already stored; a fault here never undoes it.
    try:
        record_verdict_change(db, tenant_id, run_id)
    except Exception:  # noqa: BLE001 - the event is best-effort, the run is not
        log.exception("could not record a verdict change for contract run %s", run_id)


def _close_failed(db: Any, tenant_id: str, run_id: str, exc: Exception, duration_ms: int) -> None:
    """Close a run that could not finish as ``error``, saying why when the reason is the user's."""
    log.error("contract run %s failed", run_id, exc_info=exc)
    message = str(exc) if isinstance(exc, (CheckError, ContractInvalidError)) else "The run failed unexpectedly."
    try:
        fail_run(db, tenant_id, run_id, message, duration_ms=duration_ms)
    except Exception:  # noqa: BLE001 - the stale-run sweep closes it later
        log.exception("could not close contract run %s", run_id)


# ------------------------------------------------------------------------------------ the report


def run_report(contract: Mapping[str, Any], run: Mapping[str, Any], cases: Sequence[Mapping[str, Any]]) -> Json:
    """A finished run as a check report, for the JSON answer and the exports.

    Args:
        contract: The contract.
        run: The stored run.
        cases: Its stored cases, in order.

    Returns:
        The report shape of :func:`app.contract_check_service.check_exchanges` (``format``, ``spec``,
        ``profile``, ``mode``, ``basePath``, ``verdict``, ``summary``, ``coverage``,
        ``expiredIgnores``, ``exchanges``) plus ``run`` and ``contract``.
    """
    extra = run.get("report_extra") or {}
    entries = [case["entry"] for case in cases]
    return {
        "format": REPORT_FORMAT,
        "spec": {
            "ref": run["spec_ref"],
            "kind": "project",
            "revisionId": run.get("version_id"),
            "versionLabel": run.get("version_label"),
            "sha256": run.get("spec_sha256"),
        },
        "profile": run["profile"],
        "mode": run["mode"],
        "basePath": None,
        "verdict": run.get("verdict") or "unchecked",
        "summary": summary_of(entries),
        "coverage": extra.get("coverage") or {"total": 0, "touched": 0, "ratio": 0.0, "operations": []},
        "expiredIgnores": extra.get("expiredIgnores") or [],
        "exchanges": entries,
        "contract": {"slug": contract.get("slug"), "name": contract.get("name")},
        "run": {
            "number": run["number"],
            "revision": run["revision_number"],
            "trigger": run["trigger"],
            "counts": run.get("counts") or {},
        },
    }


# ---------------------------------------------------------------------------------------- jobs


class RunJobs:
    """The runs this process checks in the background (a large contract runs as a job).

    Attributes:
        limit: Runs at once in this process; the route refuses a job with ``503`` beyond it.
    """

    def __init__(self, limit: int = 4) -> None:
        self.limit = limit
        self._lock = threading.Lock()
        self._active = 0

    def try_reserve(self) -> bool:
        """Take a slot for a job; ``False`` when every slot is taken."""
        with self._lock:
            if self._active >= self.limit:
                return False
            self._active += 1
            return True

    def release(self) -> None:
        """Give a reserved slot back without starting a job."""
        with self._lock:
            self._active = max(0, self._active - 1)

    def start(self, work: Callable[[], Any]) -> None:
        """Run ``work`` on a daemon thread in a slot taken with :meth:`try_reserve`.

        Args:
            work: The run (:func:`execute_run` never raises).
        """

        def target() -> None:
            try:
                work()
            finally:
                self.release()

        threading.Thread(target=target, name="contract-run", daemon=True).start()


#: The process-wide registry the routes use.
run_jobs = RunJobs()
