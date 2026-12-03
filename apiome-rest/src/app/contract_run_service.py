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
* **Checking** (:func:`check_cases`): in chunks, so a large run can record progress. An exchange case
  goes through the check engine; a **trace case** (SCT-4.3) through the trace engine
  (:func:`app.contract_trace_check.check_trace`) against the same version, with the stored Arazzo
  workflow it names, and its entry keeps every step's result. A **schema case** (SCT-9.6) is a
  payload checked against a schema of the version (:class:`app.contract_check_schema.SchemaChecker`),
  under the contract's own profile, mode and ignore rules; its entry has ``kind: schema`` and the
  resolved ``target``. A schema the version no longer has **fails** the case with ``payload.target``:
  a removed schema is a break. A version with nothing to call can still be run against for its
  schemas; its exchange and trace cases are then ``unchecked``, with the reason. The same
  revision against the same stamp with the same policy on the same day gives the same verdicts and
  findings: the engine is deterministic and the day (for ignore-rule expiry) is the run's.
* **Live runs** (SCT-8.4, #7421): a plan with ``live`` set sends each exchange case's stored request
  to a verification target and checks the answer instead of the stored response
  (:mod:`app.contract_run_live`). Such a run is not deterministic — it says what the target answers
  today — and is kept apart: it never stands for the version's verdict. When the target does not
  answer the first request, the run ends in ``error`` with ``live.outcome: could-not-connect``.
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

from .contract_check_findings import SEVERITY_ERROR, VERDICTS, Unchecked
from .contract_check_grpc import GrpcSource
from .contract_check_policy import (
    EXPECT_INVALID,
    EXPECT_VALID,
    CheckPolicy,
    ExchangeVerdict,
    PolicyError,
    judge_schema,
    parse_ignore_rules,
)
from .contract_check_schema import SchemaChecker
from .contract_check_service import (
    REPORT_FORMAT,
    CheckError,
    CheckSpec,
    check_exchanges,
    load_spec,
    report_coverage,
)
from .contract_consumer_sync import declare_run_surface
from .contract_model import CASE_KINDS, KIND_EXCHANGE, KIND_SCHEMA, KIND_TRACE, ContractInvalidError
from .contract_payload import FORMAT as PAYLOAD_FORMAT
from .contract_payload import payload_instance
from .contract_run_live import (
    LIVE_OUTCOME_COULD_NOT_CONNECT,
    LiveNoAnswerError,
    LivePlan,
    check_live_cases,
    trace_entry,
)
from .contract_run_live import (
    OUTCOME_NOT_SENT as LIVE_OUTCOME_NOT_SENT,
)
from .contract_run_store import fail_run, finish_run, record_run_cases, record_run_completed, record_verdict_change
from .contract_service import policy_reference
from .contract_trace_check import check_trace
from .contract_trace_report import trace_findings
from .contract_trace_service import LoadedWorkflow, WorkflowLoader, load_workflow
from .schema_check_service import schema_entry

__all__ = [
    "CHUNK_SIZE",
    "CODE_RUN_INVALID",
    "CODE_RUN_PROJECT_DELETED",
    "RunCase",
    "RunPlan",
    "RunRefusedError",
    "build_policy",
    "check_cases",
    "database_workflow_loader",
    "execute_run",
    "has_schema_cases",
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
        exchange: The exchange the engine reads (name, expect and operation put back) — or, for a
            trace case, its trace document — or, for a schema case, its payload document.
        kind: ``exchange``, ``trace`` or ``schema``.
    """

    position: int
    index: int
    case_id: Optional[str]
    name: str
    exchange: Json
    kind: str = KIND_EXCHANGE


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
        workflows: Reads the stored workflow a trace case names (:func:`database_workflow_loader`
            when ``None``, which needs the database :func:`execute_run` is given).
        live: For a live run (SCT-8.4), the resolved target and its opt-ins: each exchange case's
            request is sent and the answer checked. ``None`` checks the stored cases.
    """

    spec: CheckSpec
    target: Json
    policy: CheckPolicy
    policy_out: Json
    cases: Tuple[RunCase, ...]
    disabled: int
    today: date = field(default_factory=lambda: datetime.now(timezone.utc).date())
    workflows: Optional[WorkflowLoader] = None
    live: Optional[LivePlan] = None
    _schemas: List[SchemaChecker] = field(default_factory=list, compare=False, repr=False)

    def schema_checker(self) -> SchemaChecker:
        """The checker of the version's schemas, for the run's schema cases; built once."""
        if not self._schemas:
            self._schemas.append(SchemaChecker(self.spec.document))
        return self._schemas[0]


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
    schema_cases: bool = False,
) -> Tuple[CheckSpec, Json]:
    """The version a run checks against.

    Args:
        contract: The contract (see :func:`app.contract_store.read_contract`).
        tenant_id: The caller's tenant.
        database: The database layer.
        version: An override: a version label, a revision id, ``latest`` or ``latest-published``.
        loader: Reads the version; :func:`load_spec` when ``None``.
        schema_cases: Whether the run checks a schema case (:func:`has_schema_cases`). A version with
            nothing to check an exchange against is then read all the same, for its schemas: the
            spec's ``unreadable`` says why its exchange and trace cases are unchecked.

    Returns:
        ``(spec, target)``; ``target`` is ``{version_id, version_label, spec_ref, spec_sha256}``.

    Raises:
        RunRefusedError: 409 when the contract's project is deleted.
        CheckError: When the version cannot be read (404 not found; 422 no operations, unless
            ``schema_cases``; …).
    """
    reference = policy_reference(contract)
    if reference is None:
        raise RunRefusedError(
            409, CODE_RUN_PROJECT_DELETED, "The contract's project was deleted; bind it to another project first."
        )
    if version is not None:
        reference = f"project/{contract['project']['slug']}/{version.strip()}"
    options: Json = {"require_operations": False} if schema_cases else {}
    spec = (loader or load_spec)(reference, tenant_id=tenant_id, database=database, **options)
    target = {
        "version_id": spec.coordinates.get("revisionId"),
        "version_label": spec.coordinates.get("versionLabel"),
        "spec_ref": reference,
        "spec_sha256": spec_stamp(spec),
    }
    return spec, target


def build_policy(
    contract: Mapping[str, Any],
    *,
    profile: Optional[str] = None,
    workspace_ignore: Optional[List[Json]] = None,
) -> Tuple[CheckPolicy, Json]:
    """The engine policy of a run: the contract's ignore rules, then the workspace's, with its (or the run's) profile.

    Args:
        contract: The contract.
        profile: A profile override.
        workspace_ignore: The workspace-wide ignore rules (SCT-6.8), applied after the contract's own.

    Returns:
        ``(policy, stored)``: ``stored`` is ``{profile, mode, ignore}``.

    Raises:
        RunRefusedError: 422 for an unknown profile or ignore rules the engine refuses.
    """
    chosen = profile or contract.get("profile") or "balanced"
    ignore = list(contract.get("ignore") or []) + list(workspace_ignore or [])
    try:
        policy = CheckPolicy(profile=chosen, ignore=parse_ignore_rules(ignore))
    except PolicyError as exc:
        raise RunRefusedError(422, CODE_RUN_INVALID, str(exc), location="profile" if profile else "ignore") from exc
    return policy, {"profile": chosen, "mode": contract.get("mode") or "provider", "ignore": ignore}


def has_schema_cases(cases: Sequence[RunCase]) -> bool:
    """Whether a run checks a schema case (see ``schema_cases`` of :func:`resolve_target`).

    Args:
        cases: The run's cases.

    Returns:
        True when one of them is a payload checked against a schema.
    """
    return any(case.kind == KIND_SCHEMA for case in cases)


def _snapshot_exchange(case: Mapping[str, Any]) -> Json:
    """A revision snapshot case as one SCT-1.3 exchange (what the engine reads), its trace, or — for a
    schema case — its payload document with the name and expectation put back."""
    exchange = dict(case.get("exchange") or {})
    if case.get("kind") == KIND_TRACE:
        return exchange
    if case.get("kind") == KIND_SCHEMA:
        return {
            "format": PAYLOAD_FORMAT,
            "name": case.get("name"),
            "schema": exchange.get("schema"),
            "body": exchange.get("body") or {},
            "expect": case.get("expect") or EXPECT_VALID,
        }
    out: Json = {"name": case.get("name"), "protocol": exchange.get("protocol", "http")}
    if case.get("operation") is not None:
        out["operation"] = case["operation"]
    out["expect"] = case.get("expect") or "valid"
    for side in ("request", "response", "message"):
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
                kind=str(case["kind"]) if case.get("kind") in CASE_KINDS else KIND_EXCHANGE,
            )
        )
    return cases, disabled


# ----------------------------------------------------------------------------------- checking


def database_workflow_loader(database: Any, tenant_id: str) -> WorkflowLoader:
    """A workflow reader for a run's trace cases: the COA-1.5 reads, each workflow read once.

    Args:
        database: The database layer.
        tenant_id: The run's tenant.

    Returns:
        ``(version reference, workflow id) -> LoadedWorkflow``; a refusal is a
        :class:`~app.contract_check_service.CheckError` (and is remembered, so a run with many trace
        cases of one missing workflow asks once).
    """
    cache: Dict[Tuple[str, str], Any] = {}

    def load(ref: str, workflow_id: str) -> LoadedWorkflow:
        key = (ref, workflow_id)
        if key not in cache:
            try:
                cache[key] = load_workflow(ref, workflow_id, tenant_id=tenant_id, database=database)
            except CheckError as exc:
                cache[key] = exc
        found = cache[key]
        if isinstance(found, CheckError):
            raise found
        return found

    return load


def _workflow_ref(plan: RunPlan, trace: Mapping[str, Any]) -> str:
    """Where a trace case's workflow is stored: the trace's ``workflow.revision``, else the run's version."""
    revision = (trace.get("workflow") or {}).get("revision")
    return str(revision) if revision else str(plan.target.get("spec_ref"))


def _trace_entry(plan: RunPlan, case: RunCase, workflows: Optional[WorkflowLoader]) -> Json:
    """Check one trace case and build its report entry.

    Args:
        plan: The run's plan.
        case: The trace case.
        workflows: Reads the stored workflow.

    Returns:
        ``{name, kind: "trace", verdict, workflow, summary, steps, order, findings}`` — ``findings``
        every counting step and order finding in one list (``exchangePointer`` into the trace), so
        a run's summary and exports read a trace case as they read an exchange. A workflow that
        cannot be read makes the case ``unchecked`` with ``reason``.
    """
    trace = case.exchange
    workflow_id = str((trace.get("workflow") or {}).get("id"))
    ref = _workflow_ref(plan, trace)
    entry: Json = {"name": case.name, "kind": KIND_TRACE, "workflow": {"id": workflow_id, "ref": ref}}
    try:
        if plan.spec.unreadable is not None:
            # The version was read for its schemas only: there is no operation a call could land on.
            raise CheckError(422, CODE_RUN_INVALID, plan.spec.unreadable)
        if workflows is None:
            raise CheckError(422, CODE_RUN_INVALID, "No workflow reader was given for this run's trace cases.")
        loaded = workflows(ref, workflow_id)
    except CheckError as exc:
        entry.update(
            {"verdict": "unchecked", "reason": exc.message, "steps": [], "order": {}, "findings": [], "summary": {}}
        )
        return entry
    report = check_trace(
        trace,
        loaded.workflow,
        plan.spec.document,
        components=loaded.components,
        policy=plan.policy,
        mode=plan.policy_out["mode"],
        today=plan.today,
        xml_schema=plan.spec.xml_schema,
    )
    entry["workflow"]["revisionId"] = loaded.revision_id
    entry.update(
        {
            "verdict": report["verdict"],
            "summary": report["summary"],
            "steps": report["steps"],
            "order": report["order"],
            "findings": trace_findings(report),
        }
    )
    return entry


def _unchecked_schema(plan: RunPlan, expect: str, reason: str) -> ExchangeVerdict:
    """The verdict of a schema case that could not be checked."""
    return ExchangeVerdict(
        verdict="unchecked",
        expect=expect,
        profile=plan.policy.profile,
        findings=[],
        unchecked=[Unchecked("body", "", reason)],
        expired_ignores=[],
        rejected_by=[],
        reason=reason,
    )


def _schema_entry(plan: RunPlan, case: RunCase) -> Json:
    """Check one schema case and build its report entry.

    The payload is validated against the schema the case names in the run's version, in the
    contract's mode, and judged under its profile and ignore rules
    (:func:`app.contract_check_policy.judge_schema`).

    Args:
        plan: The run's plan.
        case: The schema case (its ``exchange`` is the payload document).

    Returns:
        ``{name, kind: "schema", target: {name, pointer}, mode, verdict, expect, profile, findings,
        unchecked, expiredIgnores, counts}`` (:func:`app.schema_check_service.schema_entry`), with
        ``reason`` when there is one. A schema the version does not have **fails** with
        ``payload.target`` (``target`` is then the name or pointer the case holds). A body that is
        not JSON is ``unchecked``. In a live run the case is ``unchecked``: a payload has no request
        to send.
    """
    payload = case.exchange
    schema = str(payload.get("schema") or "")
    expect = EXPECT_INVALID if payload.get("expect") == EXPECT_INVALID else EXPECT_VALID
    mode = plan.policy_out["mode"]
    named = {"name": None if schema.startswith("/") else schema, "pointer": schema if schema.startswith("/") else None}
    if plan.live is not None:
        reason = "Not sent: a schema case is a payload, with no request to send to the target."
        entry = schema_entry(_unchecked_schema(plan, expect, reason), mode=mode, target=named)
        entry["live"] = {"sent": False, "outcome": LIVE_OUTCOME_NOT_SENT, "reason": reason}
        return {"name": case.name, **entry}
    instance, problem = payload_instance(payload.get("body") or {})
    if problem is not None:
        return {"name": case.name, **schema_entry(_unchecked_schema(plan, expect, problem), mode=mode, target=named)}
    check = plan.schema_checker().check(schema, instance, mode=mode)
    verdict = judge_schema(check, plan.policy, expect=expect, today=plan.today)
    target = {"name": check.schema.name, "pointer": check.schema.pointer}
    return {"name": case.name, **schema_entry(verdict, mode=mode, target=target, document=plan.spec.document)}


def check_cases(plan: RunPlan, cases: Sequence[RunCase], *, workflows: Optional[WorkflowLoader] = None) -> List[Json]:
    """Check some of a run's cases and return their stored rows.

    Exchange cases are checked together by the check engine; each trace case by the trace engine;
    each schema case by the schema checker (:func:`_schema_entry`).
    In a live run (``plan.live``) each exchange case's request is sent to the target and the answer
    is checked (:func:`app.contract_run_live.check_live_cases`); a trace or schema case is not sent.

    Args:
        plan: The run's plan.
        cases: The cases to check (a chunk).
        workflows: Reads the workflow a trace case names (``plan.workflows`` when ``None``).

    Returns:
        ``{position, case_id, name, verdict, operation, entry}`` per case, in order; ``entry`` is the
        report entry with ``index`` set to the case's position in the run and ``caseIndex`` to its
        position in the revision. A trace or schema case's ``operation`` is ``None``.

    Raises:
        LiveNoAnswerError: In a live run, when the first request sent got no answer.
    """
    if not cases:
        return []
    exchanges = [case for case in cases if case.kind == KIND_EXCHANGE]
    checked: Dict[int, Json] = {}
    if exchanges and plan.live is not None:
        sent = check_live_cases(
            exchanges, plan.spec, plan.live, policy=plan.policy, mode=plan.policy_out["mode"], today=plan.today
        )
        for case, entry in zip(exchanges, sent):
            checked[case.position] = entry
    elif exchanges:
        report = check_exchanges(
            plan.spec,
            [case.exchange for case in exchanges],
            policy=plan.policy,
            mode=plan.policy_out["mode"],
            today=plan.today,
        )
        for case, entry in zip(exchanges, report["exchanges"]):
            checked[case.position] = entry
    reader = workflows or plan.workflows
    rows: List[Json] = []
    for case in cases:
        if case.kind == KIND_EXCHANGE:
            entry = checked[case.position]
        elif case.kind == KIND_SCHEMA:
            entry = _schema_entry(plan, case)
        elif plan.live is not None:
            entry = trace_entry(case)
        else:
            entry = _trace_entry(plan, case, reader)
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
        ``exchanges``, ``byVerdict``, ``unresolved``, ``byOperation`` and ``byCode``. A trace case
        counts in ``byVerdict`` and ``byCode`` (its steps' and order findings), not in
        ``unresolved`` or ``byOperation``; nor does a schema case, which names a schema and no
        operation.
    """
    by_verdict = {name: 0 for name in VERDICTS}
    by_operation: Dict[Tuple[str, str, str], Json] = {}
    by_code: Dict[str, Json] = {}
    unresolved = 0
    for entry in entries:
        verdict = str(entry.get("verdict"))
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        operation = (entry.get("resolution") or {}).get("operation")
        if entry.get("kind") in (KIND_TRACE, KIND_SCHEMA):
            # A trace case calls many operations: its steps carry them, so it is in neither count.
            # A schema case reaches none.
            operation = None
        elif operation is None:
            unresolved += 1
        if operation is not None:
            # The messages of one channel share a path and a method: their key tells them apart.
            message = str(operation.get("message") or "") if operation.get("protocol") == "message" else ""
            key = (str(operation.get("path")), str(operation.get("method")), message)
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
        "coverage": report_coverage(
            plan.spec.document,
            coverage_entries(entries),
            _run_asyncapi(plan, entries),
            _run_graphql(plan, entries),
            _run_grpc(plan, entries),
        ),
        "expiredIgnores": [rule.to_dict() for rule in plan.policy.expired_rules(plan.today)],
    }
    return overall_verdict(counts), counts, extra


def _run_asyncapi(plan: Any, entries: Sequence[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """The version's AsyncAPI document, when the run checked an event message (SCT-8.1).

    Args:
        plan: The run's plan (its ``spec``).
        entries: The run's report entries.

    Returns:
        The document, or ``None`` when no entry is a message (it is then never read) or the
        version has none.
    """
    if not any(entry.get("protocol") == "message" for entry in entries):
        return None
    return plan.spec.asyncapi_document()


def _run_graphql(plan: Any, entries: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """The version's GraphQL schema, when the run checked a GraphQL call (SCT-8.2).

    Args:
        plan: The run's plan (its ``spec``).
        entries: The run's report entries.

    Returns:
        The SDL, or ``None`` when no entry is a GraphQL call (it is then never read) or the version
        has none.
    """
    if not any(entry.get("protocol") == "graphql" for entry in entries):
        return None
    return plan.spec.graphql_sdl()


def _run_grpc(plan: Any, entries: Sequence[Mapping[str, Any]]) -> Optional[GrpcSource]:
    """The version's protobuf descriptors, when the run checked a gRPC call (SCT-8.3).

    Args:
        plan: The run's plan (its ``spec``).
        entries: The run's report entries.

    Returns:
        The descriptors, or ``None`` when no entry is a gRPC call (they are then never read) or the
        version is not protobuf.
    """
    if not any(entry.get("protocol") == "grpc" for entry in entries):
        return None
    return plan.spec.grpc_source()


def coverage_entries(entries: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The entries coverage counts: every exchange case, and every step of a trace case that counts.

    Args:
        entries: A run's report entries.

    Returns:
        Entries with a ``resolution`` (a trace case's superseded attempts are left out, and so is a
        schema case: a payload reaches no operation).
    """
    out: List[Mapping[str, Any]] = []
    for entry in entries:
        if entry.get("kind") == KIND_SCHEMA:
            continue
        if entry.get("kind") != KIND_TRACE:
            out.append(entry)
            continue
        out.extend(step for step in entry.get("steps") or [] if not step.get("superseded"))
    return out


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

    Never raises: a failure closes the run as ``error`` with the reason. A live run whose target
    does not answer the first request ends the same way, with ``live.outcome: could-not-connect`` —
    it could not be run, which is not a failed verdict.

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
    workflows = plan.workflows or database_workflow_loader(db, tenant_id)
    try:
        cases = list(plan.cases)
        for start in range(0, len(cases), max(1, chunk_size)):
            rows = check_cases(plan, cases[start : start + chunk_size], workflows=workflows)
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
    except LiveNoAnswerError as exc:
        log.warning("contract run %s: %s", run_id, exc)
        try:
            fail_run(
                db,
                tenant_id,
                run_id,
                str(exc),
                duration_ms=int((clock() - started) * 1000),
                live_outcome=LIVE_OUTCOME_COULD_NOT_CONNECT,
            )
        except Exception:  # noqa: BLE001 - the stale-run sweep closes it later
            log.exception("could not close contract run %s", run_id)
        return
    except Exception as exc:  # noqa: BLE001 - a run that cannot finish is closed, never left running
        _close_failed(db, tenant_id, run_id, exc, int((clock() - started) * 1000))
        return
    # Every finished run raises `contract.run.completed` (SCT-7.3, #7414), and a verdict that differs
    # from the previous one for the same policy target `contract.verdict.changed` (SCT-3.4, #7388).
    # The run is already stored; a fault here never undoes it, nor one event the other.
    for record in (record_run_completed, record_verdict_change):
        try:
            record(db, tenant_id, run_id)
        except Exception:  # noqa: BLE001 - the events are best-effort, the run is not
            log.exception("could not record an event of contract run %s", run_id)
    if plan.live is not None:
        # A live run says what a deployment answers, not what the consumer's stored cases use.
        return
    # A contract that names a consumer also says what the consumer uses (SCT-7.4, #7415).
    try:
        declare_run_surface(db, tenant_id, run_id, plan.spec.document, plan.cases, entries)
    except Exception:  # noqa: BLE001 - the registry follows the next run
        log.exception("could not declare the consumer surface of contract run %s", run_id)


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
        ``expiredIgnores``, ``exchanges``) plus ``run`` and ``contract`` — and, for a live run,
        ``live`` (the target the requests went to and the opt-in).
    """
    extra = run.get("report_extra") or {}
    entries = [case["entry"] for case in cases]
    report: Json = {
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
    if run.get("live"):
        report["live"] = run["live"]
    return report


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
