"""Read what a pact is generated from, then generate it — PFX-9.2 (#7320), PFX-9.5 (#7323).

``POST …/pact-broker/pacts/generate`` (:mod:`app.pact_generate_routes`) names one source: a
capture session (PFX-9.1), past traffic (the capture history of one mock version and consumer,
narrowed to a window and a caller), or operations × mock scenarios with no traffic at all
(:mod:`app.pact_generate_scenarios`). This module reads, inside the caller's tenant only:

* the calls: the session's live calls, the history's (:mod:`app.pact_generate_sources_store`),
  or one synthetic call per servable scenario pair (expired captures are never read);
* the mocked spec revision — the version the calls were made against — rendered as OpenAPI;
* the provider: the one the request names, else the pacticipant bound to the mocked project;
* the consumer's previous pact with that provider, for the diff.

Field usage (PFX-9.8): for ``fields: read`` the source's field-usage reports are read too — the
session's, or every session the traffic's calls came from — and a source with none is refused
with ``pact-generate-field-usage-unavailable``. A source with gRPC calls also reads the mocked
version's canonical model to build its protobuf descriptors; one with event messages compares the
pact with the AsyncAPI document emitted from it instead of OpenAPI.

It then runs the pure engine (:func:`app.pact_generate.generate_pact`), compares the result with
the mocked spec revision (:func:`app.pact_oas_compare.compare_pact_to_oas`) so the report says
whether the pact is compatible with it, and diffs it against the previous pact. Nothing is
written: publishing is the existing publish route's job.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

import structlog

from .pact_asyncapi_compare import compare_pact_to_asyncapi
from .pact_capture_store import CALLS_ORDER, CaptureNotFoundError, list_calls, list_field_usage, read_session
from .pact_field_usage import read_steps
from .pact_generate import GenerateOptions, Generation, generate_pact
from .pact_generate_diff import diff_pacts, response_fields
from .pact_generate_grpc import GrpcDescriptors
from .pact_generate_scenarios import scenario_calls
from .pact_generate_sources_store import TrafficFilter, find_version, traffic_calls
from .pact_generate_spec import SpecView
from .pact_oas_compare import compare_pact_to_oas
from .pact_oas_result import PactOasCompareError
from .pact_publication import PactPublicationError, pact_content_sha
from .pact_publication_store import get_latest_pact, get_pact
from .pacticipant import PacticipantValidationError
from .rendered_documents import KIND_OPENAPI, rendered_document

__all__ = [
    "CODE_FIELD_USAGE_UNAVAILABLE",
    "CODE_PROVIDER_UNKNOWN",
    "CODE_SCENARIOS_SPEC_UNAVAILABLE",
    "PREVIOUS_LATEST",
    "PREVIOUS_NONE",
    "GenerateError",
    "GenerateRequest",
    "ScenarioSource",
    "TrafficSource",
    "run_generation",
    "spec_document",
]

#: The provider could not be told from the mocked project; the request must name it.
CODE_PROVIDER_UNKNOWN = "pact-generate-provider-unknown"

#: ``fields: read`` needs field-usage reports from the SDK hook or the browser recorder (PFX-9.8).
CODE_FIELD_USAGE_UNAVAILABLE = "pact-generate-field-usage-unavailable"

_log = structlog.get_logger(__name__)

#: Scenarios are answered from the spec; without one there is nothing to answer with.
CODE_SCENARIOS_SPEC_UNAVAILABLE = "pact-generate-scenarios-spec-unavailable"

#: ``previous``: diff against the newest pact the consumer published for the provider, or not at all.
PREVIOUS_LATEST = "latest"
PREVIOUS_NONE = "none"

#: Calls read per page while loading a session (a session holds at most 5,000).
_PAGE = 500

#: Most spec-check failures listed.
_MAX_FAILURES = 50


class GenerateError(ValueError):
    """The request cannot be answered with a pact.

    Attributes:
        code: Stable error code.
        status: The HTTP status to answer with.
    """

    def __init__(self, code: str, message: str, *, status: int = 422) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class TrafficSource:
    """Past traffic: the capture history of one mock version, for one consumer.

    Attributes:
        project: The mocked project's slug.
        version: The mocked version's label.
        consumer: The consumer the calls were tagged for, and the pact's consumer.
        consumer_version: The version the pact is generated for.
        since: Only calls captured at or after this instant.
        until: Only calls captured before this instant.
        caller: ``None`` for any caller, ``"none"`` for calls without an API key, else a key id.
    """

    project: str
    version: str
    consumer: str
    consumer_version: str
    since: Optional[datetime] = None
    until: Optional[datetime] = None
    caller: Optional[str] = None


@dataclass(frozen=True)
class ScenarioSource:
    """Operations × mock scenarios, with no traffic at all.

    Attributes:
        project: The mocked project's slug.
        version: The mocked version's label.
        consumer: The pact's consumer.
        consumer_version: The version the pact is generated for.
        pairs: ``(operation, scenario)`` pairs, each ``<METHOD> <spec path>`` and a scenario name.
    """

    project: str
    version: str
    consumer: str
    consumer_version: str
    pairs: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class GenerateRequest:
    """A validated generation request: exactly one of ``session_id``, ``traffic`` and ``scenarios``.

    Attributes:
        session_id: The capture session, or ``None`` for another source.
        provider: The provider's name, or ``None`` to take the one bound to the mocked project.
        options: Matching mode and overrides.
        previous: :data:`PREVIOUS_LATEST`, :data:`PREVIOUS_NONE`, or a consumer version number.
        traffic: Past traffic, or ``None``.
        scenarios: Operations × scenarios, or ``None``.
    """

    session_id: Optional[str]
    provider: Optional[str]
    options: GenerateOptions
    previous: str = PREVIOUS_LATEST
    traffic: Optional[TrafficSource] = None
    scenarios: Optional[ScenarioSource] = None


@dataclass
class _Loaded:
    """What one source gives the engine, and how to describe it in the report."""

    calls: List[Dict[str, Any]]
    consumer: str
    consumer_version: str
    version_id: str
    project_id: str
    project: str
    version: str
    session: Optional[Dict[str, Any]]
    source: Dict[str, Any]
    generated_from: Dict[str, Any]
    document: Optional[Dict[str, Any]] = None
    spec_reason: Optional[str] = None
    refused: int = 0
    excluded: List[Dict[str, Any]] = field(default_factory=list)
    notes: Dict[Tuple[str, str], str] = field(default_factory=dict)
    empty_reason: Optional[str] = None
    session_ids: List[str] = field(default_factory=list)


def _version_row(execute_query: Any, tenant_id: str, session_id: str) -> Dict[str, Any]:
    """The mocked version and project behind a session (already known to be the tenant's)."""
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
    return dict(rows[0])


def _all_calls(execute_query: Any, tenant_id: str, session_id: str) -> List[Dict[str, Any]]:
    """Every live call of the session, in the order made, read a page at a time."""
    calls: List[Dict[str, Any]] = []
    cursor = None
    while True:
        rows = list_calls(execute_query, tenant_id, session_id, limit=_PAGE + 1, cursor=cursor)
        page = CALLS_ORDER.page(rows, _PAGE)
        calls.extend(page.items)
        if not page.has_more or not page.next_cursor:
            return calls
        cursor = CALLS_ORDER.parse(page.next_cursor)


def _bound_provider(execute_query: Any, tenant_id: str, project_id: str) -> str:
    """The provider pacticipant bound to the mocked project.

    Raises:
        GenerateError: ``pact-generate-provider-unknown`` when none, or more than one, is bound.
    """
    rows = (
        execute_query(
            """
        SELECT name FROM apiome.pacticipant
        WHERE tenant_id = %s::uuid AND project_id = %s::uuid AND deleted_at IS NULL
        ORDER BY created_at, name
        LIMIT 2
        """,
            (tenant_id, project_id),
        )
        or []
    )
    if len(rows) == 1:
        return str(dict(rows[0])["name"])
    why = "No pacticipant is bound to the mocked project" if not rows else "Several pacticipants are bound to it"
    raise GenerateError(CODE_PROVIDER_UNKNOWN, f"{why}; name the provider with 'provider'.")


def spec_document(db: Any, tenant_id: str, version_id: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """The mocked spec revision as OpenAPI, or why it could not be rendered.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        version_id: The mocked version.

    Returns:
        ``(document, None)``, or ``(None, reason)``.
    """
    try:
        document = rendered_document(version_id, KIND_OPENAPI, tenant_id=tenant_id, database=db)
    except Exception as exc:  # noqa: BLE001 — a revision that cannot be rendered degrades, never crashes
        return None, f"The mocked spec revision could not be rendered ({type(exc).__name__})."
    if document is None:
        return None, "The mocked spec revision could not be rendered."
    parsed = document.json()
    return (parsed, None) if isinstance(parsed, dict) else (None, "The mocked spec revision is not a JSON object.")


#: Why a GraphQL or gRPC pact is not compared with a document (it is verified by replay, PFX-3.7).
REPLAY_ONLY_REASON = (
    "GraphQL and gRPC interactions are checked by replaying them against the provider (verification), "
    "not by comparing them with a document."
)


def _spec_check(
    pact: Dict[str, Any],
    document: Optional[Dict[str, Any]],
    reason: Optional[str],
    *,
    protocols: FrozenSet[str] = frozenset({"http"}),
    asyncapi: Optional[Dict[str, Any]] = None,
    asyncapi_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Whether the pact is compatible with the mocked spec revision.

    REST interactions are compared with the OpenAPI rendering; event messages with the AsyncAPI
    document emitted from the version's canonical model (PFX-9.8); GraphQL and gRPC pacts are not
    compared (``reason`` says so).
    """
    if protocols & {"graphql", "grpc"}:
        return {"verdict": None, "success": None, "failures": [], "reason": REPLAY_ONLY_REASON}
    if "message" in protocols:
        if asyncapi is None:
            return {"verdict": None, "success": None, "failures": [], "reason": asyncapi_reason}
        compare, document = compare_pact_to_asyncapi, asyncapi
    else:
        if document is None:
            return {"verdict": None, "success": None, "failures": [], "reason": reason}
        compare = compare_pact_to_oas
    try:
        result = compare(pact, document)
    except PactOasCompareError as exc:
        return {"verdict": None, "success": None, "failures": [], "reason": str(exc)}
    failures = [
        {"interaction": item.description, "code": finding.code, "message": finding.message}
        for item in result.interactions
        for finding in item.failures
    ]
    return {"verdict": result.verdict, "success": result.success, "failures": failures[:_MAX_FAILURES], "reason": None}


def _previous(
    db: Any, tenant_id: str, provider: str, consumer: str, which: str, pact: Dict[str, Any], spec: SpecView
) -> Dict[str, Any]:
    """The diff against the consumer's previous pact, or why there is none."""
    if which == PREVIOUS_NONE:
        return {"compared": False, "reason": "Not asked for."}
    try:
        if which == PREVIOUS_LATEST:
            record = get_latest_pact(db, tenant_id, provider, consumer)
        else:
            record = get_pact(db, tenant_id, provider, consumer, which)
    except (PacticipantValidationError, PactPublicationError) as exc:
        return {"compared": False, "reason": f"No previous pact to compare with: {exc}."}
    diff = diff_pacts(pact, record.content, spec)
    return {
        "compared": True,
        "reason": None,
        "consumer_version": record.consumer_version,
        "sha": record.sha,
        "same": record.sha == pact_content_sha(pact),
        **diff,
    }


def _spec_usage(spec: SpecView, generation: Generation) -> Optional[Dict[str, int]]:
    """How much of the mocked spec the pact uses.

    Args:
        spec: The mocked spec revision.
        generation: The generation.

    Returns:
        ``operations_used`` of ``operations_total`` (the spec's operations), and
        ``response_fields_used`` of ``response_fields_total``: over the pact's interactions, the
        fields each response's schema declares and how many of them the pact expects. ``None``
        when the spec could not be read or there is no pact.
    """
    if generation.pact is None or not spec.available:
        return None
    rest = [
        (row, interaction)
        for row, interaction in zip(generation.interactions, generation.pact["interactions"])
        if row.get("protocol", "http") == "http"
    ]
    if not rest:
        return None
    used_operations = {row["operation"] for row, _ in rest}
    fields_used = fields_total = 0
    for row, interaction in rest:
        method, _, template = row["operation"].partition(" ")
        declared = spec.schema_fields(spec.response_schema(method, template, row["status"], None))
        body = (interaction.get("response") or {}).get("body")
        content = body.get("content") if isinstance(body, dict) else None
        fields_total += len(declared)
        fields_used += len(declared & response_fields(content))
    return {
        "operations_used": len(used_operations),
        "operations_total": len(spec.operations()),
        "response_fields_used": fields_used,
        "response_fields_total": fields_total,
    }


def _load_session(db: Any, tenant_id: str, request: GenerateRequest) -> _Loaded:
    """A recorded capture session (PFX-9.2)."""
    session_id = str(request.session_id)
    session = read_session(db.execute_query, tenant_id, session_id)
    version = _version_row(db.execute_query, tenant_id, session_id)
    loaded = _Loaded(
        calls=_all_calls(db.execute_query, tenant_id, session_id),
        consumer=session["consumer"],
        consumer_version=session["consumer_version"],
        version_id=version["version_id"],
        project_id=version["project_id"],
        project=session["project"],
        version=session["version"],
        session=session,
        source={"kind": "session", "session": session["id"]},
        generated_from={"captureSession": session["id"]},
        refused=session["refused_count"],
        session_ids=[session["id"]],
    )
    loaded.document, loaded.spec_reason = spec_document(db, tenant_id, loaded.version_id)
    return loaded


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _load_traffic(db: Any, tenant_id: str, traffic: TrafficSource) -> _Loaded:
    """Past traffic: the history's calls for the consumer, the window and the caller."""
    version = find_version(db.execute_query, tenant_id, traffic.project, traffic.version)
    calls, total = traffic_calls(
        db.execute_query,
        tenant_id,
        TrafficFilter(version["version_id"], traffic.consumer, traffic.since, traffic.until, traffic.caller),
    )
    window = {"since": _iso(traffic.since), "until": _iso(traffic.until), "caller": traffic.caller}
    truncated = total > len(calls)
    source: Dict[str, Any] = {
        "kind": "traffic",
        **window,
        "calls_in_range": total,
        "calls_read": len(calls),
        "sessions": len({str(call.get("session_id")) for call in calls if call.get("session_id")}),
        "truncated": truncated,
        "reason": (
            f"Only the newest {len(calls):,} of the {total:,} calls in range were read; narrow the window or "
            "choose a caller to use the rest."
            if truncated
            else None
        ),
    }
    loaded = _Loaded(
        calls=calls,
        consumer=traffic.consumer,
        consumer_version=traffic.consumer_version,
        version_id=version["version_id"],
        project_id=version["project_id"],
        project=traffic.project,
        version=traffic.version,
        session=None,
        source=source,
        generated_from={"captureHistory": window},
        session_ids=sorted({str(call["session_id"]) for call in calls if call.get("session_id")}),
        empty_reason=None
        if calls
        else "No captured calls for this consumer in the range: widen it, or record a session.",
    )
    loaded.document, loaded.spec_reason = spec_document(db, tenant_id, loaded.version_id)
    return loaded


def _load_scenarios(db: Any, tenant_id: str, scenarios: ScenarioSource) -> _Loaded:
    """Operations × scenarios: one synthetic call per servable pair, the rest excluded with why."""
    version = find_version(db.execute_query, tenant_id, scenarios.project, scenarios.version)
    document, spec_reason = spec_document(db, tenant_id, version["version_id"])
    if document is None:
        raise GenerateError(
            CODE_SCENARIOS_SPEC_UNAVAILABLE,
            f"{spec_reason} Scenarios are answered from the spec, so no pact can be built from them.",
        )
    calls, excluded, notes = scenario_calls(SpecView(document), version["mock_settings"], scenarios.pairs)
    return _Loaded(
        calls=calls,
        consumer=scenarios.consumer,
        consumer_version=scenarios.consumer_version,
        version_id=version["version_id"],
        project_id=version["project_id"],
        project=scenarios.project,
        version=scenarios.version,
        session=None,
        source={"kind": "scenarios", "pairs": len(scenarios.pairs), "servable": len(calls)},
        generated_from={"mockScenarios": [f"{operation} given {scenario}" for operation, scenario in scenarios.pairs]},
        document=document,
        spec_reason=spec_reason,
        excluded=excluded,
        notes=notes,
        empty_reason=None
        if calls
        else "None of the ticked pairs can be served by the mock, so there is nothing to put in a pact.",
    )


def _load(db: Any, tenant_id: str, request: GenerateRequest) -> _Loaded:
    if request.traffic is not None:
        return _load_traffic(db, tenant_id, request.traffic)
    if request.scenarios is not None:
        return _load_scenarios(db, tenant_id, request.scenarios)
    return _load_session(db, tenant_id, request)


def _add_notes(generation: Generation, notes: Dict[Tuple[str, str], str]) -> None:
    """Add each scenario answer's note to the interaction it became."""
    for row in [*generation.interactions, *generation.left_out_interactions]:
        note = notes.get((row.get("operation", ""), row.get("state") or ""))
        if note and note not in row.get("notes", []):
            row.setdefault("notes", []).append(note)


def _field_usage(db: Any, tenant_id: str, loaded: _Loaded) -> Tuple[Dict[str, FrozenSet], Dict[str, Any]]:
    """The source's field usage, by operation, and its summary for the report.

    Returns:
        ``(usage, summary)``: ``usage`` maps operation keys to read steps (merged across sessions);
        ``summary`` is ``{"available", "operations", "reports", "sources"}``.
    """
    rows = list_field_usage(db.execute_query, tenant_id, loaded.session_ids)
    paths: Dict[str, set] = {}
    for row in rows:
        paths.setdefault(row["operation"], set()).update(row["paths"])
    usage = {operation: read_steps(found) for operation, found in paths.items()}
    summary = {
        "available": bool(rows),
        "operations": len(usage),
        "reports": sum(int(row["reports"]) for row in rows),
        "sources": sorted({str(row["source"]) for row in rows}),
    }
    return usage, summary


def _canonical(db: Any, tenant_id: str, version_id: str) -> Tuple[Any, Optional[str]]:
    """The mocked version's canonical model, or why it could not be read."""
    try:
        api = db.load_canonical_api(tenant_id=tenant_id, version_id=version_id)
    except Exception as exc:  # noqa: BLE001 - degrades to a reason, never a 500
        _log.warning("pact_generate_canonical_failed", version_id=version_id, error=type(exc).__name__)
        return None, f"The mocked version's model could not be read ({type(exc).__name__})."
    if api is None:
        return None, "The mocked version has no model to read."
    return api, None


def _grpc_descriptors(api: Any) -> Optional[GrpcDescriptors]:
    """The version's protobuf descriptors, or ``None`` (the engine then excludes gRPC calls with why)."""
    from .canonical_proto_descriptors import build_descriptor_set  # noqa: PLC0415 - only for gRPC

    if api is None:
        return None
    try:
        return GrpcDescriptors(build_descriptor_set(api))
    except Exception as exc:  # noqa: BLE001 - surfaced as excluded calls
        _log.warning("pact_generate_grpc_descriptors_failed", error=type(exc).__name__)
        return None


def _asyncapi(api: Any, reason: Optional[str]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """The AsyncAPI document emitted from the version's model, or why there is none."""
    from .asyncapi_emitter import AsyncApiEmitter  # noqa: PLC0415 - only for message pacts

    if api is None:
        return None, reason
    try:
        document = AsyncApiEmitter().emit(api).document
    except Exception as exc:  # noqa: BLE001 - degrades to a reason
        return None, f"The mocked version could not be written as AsyncAPI ({type(exc).__name__})."
    return (document, None) if isinstance(document, dict) else (None, "The mocked version has no AsyncAPI form.")


def run_generation(db: Any, tenant_id: str, request: GenerateRequest) -> Dict[str, Any]:
    """Generate a pact from one source: a capture session, past traffic, or operations × scenarios.

    Every source gives the same report shape; ``report.source`` says which it was (``kind``:
    ``session``, ``traffic`` or ``scenarios``) and ``report.session`` is the session, or ``None``.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        request: The validated request.

    Returns:
        ``{"pact": <Pact v4 document or null>, "report": {...}}``; see the route for the report.

    Raises:
        CaptureNotFoundError: ``capture-session-not-found`` for an unknown, expired or other
            workspace's session; ``capture-version-not-found`` for a mock version that is not the
            workspace's.
        GenerateError: ``pact-generate-provider-unknown`` when the provider cannot be told;
            ``pact-generate-scenarios-spec-unavailable`` when the spec cannot be read for scenarios;
            ``pact-generate-field-usage-unavailable`` for ``fields: read`` without field-usage reports.
    """
    loaded = _load(db, tenant_id, request)
    options = request.options
    usage_summary: Dict[str, Any] = {"available": False, "operations": 0, "reports": 0, "sources": []}
    if loaded.session_ids:
        usage, usage_summary = _field_usage(db, tenant_id, loaded)
        options = replace(options, field_usage=usage)
    if options.fields == "read" and not usage_summary["available"]:
        raise GenerateError(
            CODE_FIELD_USAGE_UNAVAILABLE,
            "'Only what was read' needs field-usage reports from the SDK's fieldUsage hook or the mock's browser "
            "recorder, and these calls have none; record with one of them, or use fields 'all'.",
        )
    protocols = frozenset(str(call.get("protocol") or "http") for call in loaded.calls)
    api, api_reason = (None, None)
    if protocols & {"grpc", "message"}:
        api, api_reason = _canonical(db, tenant_id, loaded.version_id)
    provider = request.provider or _bound_provider(db.execute_query, tenant_id, loaded.project_id)
    spec = SpecView(loaded.document)
    generation: Generation = generate_pact(
        loaded.calls,
        spec=spec,
        consumer=loaded.consumer,
        provider=provider,
        options=options,
        grpc=_grpc_descriptors(api) if "grpc" in protocols else None,
        metadata={
            "generatedFrom": {
                **loaded.generated_from,
                "project": loaded.project,
                "version": loaded.version,
                "matching": request.options.matching,
                **({"fields": "read"} if options.fields == "read" else {}),
            }
        },
    )
    _add_notes(generation, loaded.notes)
    excluded = [*loaded.excluded, *generation.excluded]
    empty_reason = generation.empty_reason
    if generation.pact is None and not loaded.calls and loaded.empty_reason:
        empty_reason = loaded.empty_reason
    report: Dict[str, Any] = {
        "source": loaded.source,
        "session": loaded.session,
        "consumer": loaded.consumer,
        "consumer_version": loaded.consumer_version,
        "provider": provider,
        "matching": request.options.matching,
        "fields": options.fields,
        "field_usage": {
            **usage_summary,
            "unmatched": sorted(set(options.field_usage) - {row["operation"] for row in generation.interactions}),
        },
        "summary": {
            "calls": len(loaded.calls) + len(loaded.excluded),
            "included": sum(row["calls"] for row in generation.interactions),
            "excluded": len(excluded),
            "left_out": sum(row["calls"] for row in generation.left_out_interactions),
            "refused_at_capture": loaded.refused,
            "interactions": len(generation.interactions),
            "overrides_applied": sum(1 for row in generation.overrides if row["applied_to"]),
            "overrides_not_applied": sum(1 for row in generation.overrides if not row["applied_to"]),
            "left_out_interactions": sum(1 for row in generation.left_out_interactions if row["calls"]),
        },
        "empty_reason": empty_reason,
        "spec_reason": loaded.spec_reason,
        "interactions": generation.interactions,
        "excluded": excluded,
        "overrides": generation.overrides,
        "left_out_interactions": generation.left_out_interactions,
        "spec_usage": _spec_usage(spec, generation),
        "spec_check": None,
        "previous": None,
        "sha": None,
        "bytes": 0,
    }
    if generation.pact is not None:
        pact_protocols = frozenset(row.get("protocol", "http") for row in generation.interactions)
        asyncapi, asyncapi_reason = _asyncapi(api, api_reason) if "message" in pact_protocols else (None, None)
        report["spec_check"] = _spec_check(
            generation.pact,
            loaded.document,
            loaded.spec_reason,
            protocols=pact_protocols,
            asyncapi=asyncapi,
            asyncapi_reason=asyncapi_reason,
        )
        report["previous"] = _previous(
            db, tenant_id, provider, loaded.consumer, request.previous, generation.pact, spec
        )
        report["sha"] = pact_content_sha(generation.pact)
        report["bytes"] = len(json.dumps(generation.pact, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    return {"pact": generation.pact, "report": report}
