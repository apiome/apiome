"""Read what a pact is generated from, then generate it — PFX-9.2 (#7320).

``POST …/pact-broker/pacts/generate`` (:mod:`app.pact_generate_routes`) names a capture session
(PFX-9.1). This module reads, inside the caller's tenant only:

* the session and every live call in it (expired captures are never read);
* the mocked spec revision — the version the calls were made against — rendered as OpenAPI;
* the provider: the one the request names, else the pacticipant bound to the mocked project;
* the consumer's previous pact with that provider, for the diff.

It then runs the pure engine (:func:`app.pact_generate.generate_pact`), compares the result with
the mocked spec revision (:func:`app.pact_oas_compare.compare_pact_to_oas`) so the report says
whether the pact is compatible with it, and diffs it against the previous pact. Nothing is
written: publishing is the existing publish route's job.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .pact_capture_store import CALLS_ORDER, CaptureNotFoundError, list_calls, read_session
from .pact_generate import GenerateOptions, Generation, generate_pact
from .pact_generate_diff import diff_pacts, response_fields
from .pact_generate_spec import SpecView
from .pact_oas_compare import compare_pact_to_oas
from .pact_oas_result import PactOasCompareError
from .pact_publication import PactPublicationError, pact_content_sha
from .pact_publication_store import get_latest_pact, get_pact
from .pacticipant import PacticipantValidationError
from .rendered_documents import KIND_OPENAPI, rendered_document

__all__ = [
    "CODE_PROVIDER_UNKNOWN",
    "PREVIOUS_LATEST",
    "PREVIOUS_NONE",
    "GenerateError",
    "GenerateRequest",
    "run_generation",
]

#: The provider could not be told from the mocked project; the request must name it.
CODE_PROVIDER_UNKNOWN = "pact-generate-provider-unknown"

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
class GenerateRequest:
    """A validated generation request.

    Attributes:
        session_id: The capture session.
        provider: The provider's name, or ``None`` to take the one bound to the mocked project.
        options: Matching mode and overrides.
        previous: :data:`PREVIOUS_LATEST`, :data:`PREVIOUS_NONE`, or a consumer version number.
    """

    session_id: str
    provider: Optional[str]
    options: GenerateOptions
    previous: str = PREVIOUS_LATEST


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


def _spec_document(db: Any, tenant_id: str, version_id: str) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """The mocked spec revision as OpenAPI, or why it could not be rendered."""
    try:
        document = rendered_document(version_id, KIND_OPENAPI, tenant_id=tenant_id, database=db)
    except Exception as exc:  # noqa: BLE001 — a revision that cannot be rendered degrades, never crashes
        return None, f"The mocked spec revision could not be rendered ({type(exc).__name__})."
    if document is None:
        return None, "The mocked spec revision could not be rendered."
    parsed = document.json()
    return (parsed, None) if isinstance(parsed, dict) else (None, "The mocked spec revision is not a JSON object.")


def _spec_check(pact: Dict[str, Any], document: Optional[Dict[str, Any]], reason: Optional[str]) -> Dict[str, Any]:
    """Whether the pact is compatible with the mocked spec revision."""
    if document is None:
        return {"verdict": None, "success": None, "failures": [], "reason": reason}
    try:
        result = compare_pact_to_oas(pact, document)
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
    used_operations = {row["operation"] for row in generation.interactions}
    fields_used = fields_total = 0
    for row, interaction in zip(generation.interactions, generation.pact["interactions"]):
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


def run_generation(db: Any, tenant_id: str, request: GenerateRequest) -> Dict[str, Any]:
    """Generate a pact from one capture session.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        request: The validated request.

    Returns:
        ``{"pact": <Pact v4 document or null>, "report": {...}}``; see the route for the report.

    Raises:
        CaptureNotFoundError: ``capture-session-not-found`` for an unknown, expired or other
            workspace's session.
        GenerateError: ``pact-generate-provider-unknown`` when the provider cannot be told.
    """
    session = read_session(db.execute_query, tenant_id, request.session_id)
    version = _version_row(db.execute_query, tenant_id, request.session_id)
    provider = request.provider or _bound_provider(db.execute_query, tenant_id, version["project_id"])
    calls = _all_calls(db.execute_query, tenant_id, request.session_id)
    document, spec_reason = _spec_document(db, tenant_id, version["version_id"])
    spec = SpecView(document)
    generation: Generation = generate_pact(
        calls,
        spec=spec,
        consumer=session["consumer"],
        provider=provider,
        options=request.options,
        metadata={
            "generatedFrom": {
                "captureSession": session["id"],
                "project": session["project"],
                "version": session["version"],
                "matching": request.options.matching,
            }
        },
    )
    report: Dict[str, Any] = {
        "session": session,
        "consumer": session["consumer"],
        "consumer_version": session["consumer_version"],
        "provider": provider,
        "matching": request.options.matching,
        "fields": "all",
        "summary": {
            "calls": len(calls),
            "included": sum(row["calls"] for row in generation.interactions),
            "excluded": len(generation.excluded),
            "left_out": sum(row["calls"] for row in generation.left_out_interactions),
            "refused_at_capture": session["refused_count"],
            "interactions": len(generation.interactions),
            "overrides_applied": sum(1 for row in generation.overrides if row["applied_to"]),
            "overrides_not_applied": sum(1 for row in generation.overrides if not row["applied_to"]),
            "left_out_interactions": sum(1 for row in generation.left_out_interactions if row["calls"]),
        },
        "empty_reason": generation.empty_reason,
        "spec_reason": spec_reason,
        "interactions": generation.interactions,
        "excluded": generation.excluded,
        "overrides": generation.overrides,
        "left_out_interactions": generation.left_out_interactions,
        "spec_usage": _spec_usage(spec, generation),
        "spec_check": None,
        "previous": None,
        "sha": None,
        "bytes": 0,
    }
    if generation.pact is not None:
        report["spec_check"] = _spec_check(generation.pact, document, spec_reason)
        report["previous"] = _previous(
            db, tenant_id, provider, session["consumer"], request.previous, generation.pact, spec
        )
        report["sha"] = pact_content_sha(generation.pact)
        report["bytes"] = len(json.dumps(generation.pact, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    return {"pact": generation.pact, "report": report}
