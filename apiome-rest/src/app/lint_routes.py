"""
Quality-scoring / linting API: deterministic score + itemized findings for a schema revision.

Replaces the old client-side (localStorage) quality score with a real service (#3609). The
generated OpenAPI document for a version is reconstructed via the shared
``openapi_for_revision`` helper and fed to the deterministic :mod:`app.schema_lint` engine.
Breaking-change risk can optionally be folded in by comparing against a base revision using the
existing :mod:`app.compatibility_engine`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool

from .auth import validate_authentication, validate_session_credentials
from .authoring_list_orders import LINT_DECISION_EVENTS_ORDER, LINT_DECISIONS_ORDER
from .axis_score import catalog_axis_evaluation
from .config import settings
from .custom_rule_dsl import CustomRuleValidationError, parse_style_guide_yaml
from .database import db
from .gate_report_emit import GATE_FORMAT_JSON, GATE_FORMAT_MARKDOWN, normalize_gate_format
from .job_api import (
    conditional_response,
    job_retry_after,
    prefer_header,
    status_read_responses,
    submit_responses,
)
from .job_contract import Job
from .job_submit import cancel_job, get_job
from .keyset_pagination import (
    MAX_PAGE_LIMIT,
    MAX_REVISION_PAGE_LIMIT,
    cursor_query,
    limit_query,
    set_page_headers,
)
from .lint_evidence import SUBJECT_CATALOG_REVISION
from .lint_gate import evaluate_lint_gate, gate_payload
from .lint_gate_emit import serialize_lint_gate
from .lint_jobs import (
    LINT_REVISION,
    LintRunAccepted,
    LintRunStatus,
    lint_run_status,
    read_or_submit_lint_report,
)
from .lint_policy_service import (
    evaluate_catalog_revision_level,
    evaluate_catalog_revision_policy,
)
from .lint_rule_registry import LINT_RULE_DOCS_PAGE, builtin_rule_descriptors, builtin_rule_ids
from .lint_workspace import (
    ACTION_PUBLISH,
    required_action_for_transition,
    transition_error,
)
from .models import (
    CustomRuleOut,
    CustomRulesValidateRequest,
    CustomRulesValidateResponse,
    CustomRuleThenOut,
    ExternalLintAdapterOut,
    ExternalLintAdaptersResponse,
    FormatLintCapabilitiesResponse,
    FormatLintCapabilityOut,
    LintAxesResponse,
    LintEvidenceResponse,
    LintFindingDecisionEventOut,
    LintFindingDecisionListResponse,
    LintFindingDecisionOut,
    LintFindingDecisionUpsertRequest,
    LintGateResponse,
    LintLevelResponse,
    LintPolicyResponse,
    LintReportResponse,
    LintRuleCatalogResponse,
    LintRuleOut,
    SchematronImportEntryOut,
    SchematronImportRequest,
    SchematronImportResponse,
    SpectralImportBuiltinRuleOut,
    SpectralImportEntryOut,
    SpectralImportExtendsOut,
    SpectralImportRequest,
    SpectralImportResponse,
    lint_axis_evaluation_out_from_row,
    lint_evidence_response_from_rows,
    lint_finding_decision_out_from_row,
)
from .permissions import Action, Resource, enforce_permission
from .policy_evaluate import match_decision_for_fingerprint
from .schematron_import import SchematronImportError, import_schematron_ruleset
from .spectral_import import (
    SpectralImportError,
    fetch_spectral_ruleset,
    import_spectral_ruleset,
)
from .workspace_activity import record as record_activity

router = APIRouter(prefix="/v1/versions", tags=["lint"])
decisions_router = APIRouter(prefix="/v1/lint/decisions", tags=["lint-decisions"])

# The rule-catalog registry (GOV-1.2) is not version-scoped, so it lives under its own prefix.
rules_router = APIRouter(prefix="/v1/lint", tags=["lint"])


@rules_router.get("/rules", response_model=LintRuleCatalogResponse)
def list_lint_rules(
    auth_data: Dict[str, Any] = Depends(validate_session_credentials),
) -> LintRuleCatalogResponse:
    """
    List every registered built-in lint rule (GOV-1.2, #4428).

    Returns the full rule-catalog registry: each rule's stable id (the exact string lint
    findings carry in their ``rule`` field), its pack, category, default severity, one-line
    rationale, and a docs anchor into the rule reference page. Sorted by rule id, so the
    payload is deterministic. The API Library is the same for every tenant — style guides
    (GOV-1.1/GOV-1.4) layer per-tenant enable/disable and severity overrides on top of it.

    Every rule also publishes the OWASP API Security Top 10 categories it cites (``owasp``)
    and, for ``security``-category rules, the ``weight`` the security score applies to its
    severity penalty (ASP-1.3, #5921) — the weights are public, not a server secret.

    Every rule also publishes its fix capability (GVM-3.1, #5869): ``fixable``, and for a
    fixable rule ``fixClass`` (structural / removal / fill-in / rename), ``wireVisible``,
    ``fixScope``, ``fixDefault`` and a one-line ``fixSummary``. ``fixOwner`` says who repairs
    the rule's findings: the deterministic ``engine``, the ``agent`` or a ``human``.

    A renamed rule lists its earlier ids in ``aliases`` (GVM-4.4, #5879): the Arazzo
    ``arazzo.unresolvable-operation-ref`` still answers to ``arzzo.unresolvable-operation-ref``.
    """
    descriptors = builtin_rule_descriptors()
    rules = []
    for d in descriptors:
        payload = d.as_dict()
        rules.append(
            LintRuleOut(
                rule_id=d.rule_id,
                pack=d.pack,
                category=d.category,
                default_severity=d.default_severity,
                rationale=d.rationale,
                docs_anchor=d.docs_anchor,
                reference=payload.get("reference"),
                remediation=payload.get("remediation"),
                false_positive_guidance=payload.get("false_positive_guidance"),
                fixture_id=payload.get("fixture_id"),
                scan_modes=payload.get("scan_modes"),
                weight=payload.get("weight"),
                owasp=payload.get("owasp"),
                fixable=d.fixable,
                fix_class=d.fix_class,
                wire_visible=d.wire_visible,
                fix_summary=d.fix_summary,
                fix_scope=d.fix_scope,
                fix_default=d.fix_default,
                fix_owner=d.fix_owner,
                aliases=list(d.aliases),
            )
        )
    return LintRuleCatalogResponse(rules=rules, count=len(rules), docs_page=LINT_RULE_DOCS_PAGE)


@rules_router.get("/external-adapters", response_model=ExternalLintAdaptersResponse)
def list_external_lint_adapters(
    auth_data: Dict[str, Any] = Depends(validate_session_credentials),
) -> ExternalLintAdaptersResponse:
    """Discover Spectral / Vacuum / Redocly OpenAPI validation packs (CLX-2.2 / #4852)."""
    _ = auth_data
    from .openapi_validation_pack import (
        DEFAULT_BULK_RUNNER,
        list_openapi_validation_adapters,
        parity_default_runner_rationale,
    )
    from .openapi_validation_profiles import VALIDATION_PROFILES

    adapters_raw = list_openapi_validation_adapters()
    adapters = [ExternalLintAdapterOut(**a) for a in adapters_raw]
    return ExternalLintAdaptersResponse(
        adapters=adapters,
        count=len(adapters),
        default_bulk_runner=DEFAULT_BULK_RUNNER,
        profiles=list(VALIDATION_PROFILES),
        rationale=parity_default_runner_rationale(),
    )


_FORMAT_CAPABILITIES_DOCS = "apiome-rest/docs/format_lint_capabilities.md"


@rules_router.get("/format-capabilities", response_model=FormatLintCapabilitiesResponse)
def list_format_lint_capabilities(
    auth_data: Dict[str, Any] = Depends(validate_session_credentials),
) -> FormatLintCapabilitiesResponse:
    """Publish the per-format lint capability matrix (CLX-2.4 / #4854).

    Every sniffed / importable format reports ``native``, ``adapted``, or
    ``unsupported``. Unsupported planned packs link their existing MFI issues
    rather than duplicating parser/normalizer work.
    """
    _ = auth_data
    from .format_lint_capabilities import capability_dicts

    rows = capability_dicts()
    formats = [FormatLintCapabilityOut(**row) for row in rows]
    return FormatLintCapabilitiesResponse(
        formats=formats,
        count=len(formats),
        docs_page=_FORMAT_CAPABILITIES_DOCS,
    )


@rules_router.post(
    "/custom-rules/validate",
    response_model=CustomRulesValidateResponse,
    responses={
        422: {
            "description": "Malformed guide: `detail.message` explains the problem and "
            "`detail.pointer` points at the offending YAML node (e.g. "
            "`rules.my-rule.then.functionOptions.match`)."
        }
    },
)
def validate_custom_rules(
    payload: CustomRulesValidateRequest,
    auth_data: Dict[str, Any] = Depends(validate_session_credentials),
) -> CustomRulesValidateResponse:
    """
    Strictly validate a custom-rule style guide (GOV-1.3, #4429).

    Accepts the Spectral-compatible subset DSL: a YAML document with `rules.<id>:
    {description, severity, given, then}` where `then` uses the core functions `pattern`,
    `casing`, `enumeration`, `truthy`, `defined`, `undefined`, and `length`. On success the
    parsed rules are echoed back (the shape stored in `style_guide_rules.custom_def`).
    A malformed guide returns HTTP 422 whose `detail` carries a `message` and a `pointer`
    to the offending definition. Custom rule ids may not shadow built-in rule ids.
    """
    try:
        ruleset = parse_style_guide_yaml(
            payload.yaml, reserved_rule_ids=frozenset(builtin_rule_ids())
        )
    except CustomRuleValidationError as exc:
        raise HTTPException(
            status_code=422,
            detail={"message": exc.message, "pointer": exc.pointer},
        ) from exc

    rules = [
        CustomRuleOut(
            rule_id=rule.rule_id,
            description=rule.description,
            severity=rule.severity,
            given=list(rule.given),
            then=[
                CustomRuleThenOut(
                    field=t.field,
                    function=t.function,
                    function_options=dict(t.function_options),
                )
                for t in rule.then
            ],
        )
        for rule in ruleset.rules
    ]
    return CustomRulesValidateResponse(valid=True, count=len(rules), rules=rules)


@rules_router.post(
    "/custom-rules/import",
    response_model=SpectralImportResponse,
    responses={
        400: {
            "description": "The ruleset could not be read: empty, invalid YAML, not a mapping, "
            "oversized, or (for `url`) unfetchable / blocked by the SSRF guard."
        }
    },
)
def import_spectral_ruleset_document(
    payload: SpectralImportRequest,
    auth_data: Dict[str, Any] = Depends(validate_session_credentials),
) -> SpectralImportResponse:
    """
    Import a Spectral ruleset (GOV-1.5, #4431).

    Accepts a `.spectral.yaml` document (`content` — a paste or an uploaded file's text) or a
    `url` to fetch one from, and translates it into Apiome governance state: `extends:
    spectral:oas` resolves onto the built-in rule list (GOV-1.2), custom rule definitions are
    translated into the custom-rule DSL (GOV-1.3), and everything the subset cannot express is
    listed in `entries` with a machine-readable `reason`. Lossy-but-successful translations
    carry `notes`, so coverage is transparent rather than silently partial.

    Nothing is persisted: `yaml` is ready for
    `PUT /v1/style-guides/{tenantSlug}/{guideId}/custom-rules` and `builtinRules` for
    `PUT /v1/style-guides/{tenantSlug}/{guideId}/rules`.
    """
    _ = auth_data
    text = payload.content or ""
    source_label = payload.source_label
    if payload.url:
        try:
            text, resolved = fetch_spectral_ruleset(payload.url.strip())
        except SpectralImportError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        source_label = source_label or resolved

    try:
        result = import_spectral_ruleset(
            text,
            source_label=source_label,
            reserved_rule_ids=frozenset(builtin_rule_ids()),
        )
    except SpectralImportError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc

    return SpectralImportResponse(
        source_label=result.source_label,
        rule_count=result.rule_count,
        mapped_count=result.mapped_count,
        unsupported_count=result.unsupported_count,
        coverage=result.coverage,
        custom_rule_count=len(result.custom_rules.rules),
        yaml=result.yaml,
        builtin_rules=[
            SpectralImportBuiltinRuleOut(
                rule_id=row.rule_id,
                enabled=row.enabled,
                severity=row.severity,
                source_rule_id=row.source_rule_id,
            )
            for row in result.builtin_rules
        ],
        entries=[
            SpectralImportEntryOut(
                source_rule_id=entry.source_rule_id,
                outcome=entry.outcome,
                rule_id=entry.rule_id,
                builtin_rule_ids=list(entry.builtin_rule_ids),
                severity=entry.severity,
                enabled=entry.enabled,
                reason=entry.reason,
                detail=entry.detail,
                pointer=entry.pointer,
                notes=list(entry.notes),
            )
            for entry in result.entries
        ],
        extends=[
            SpectralImportExtendsOut(
                target=item.target,
                supported=item.supported,
                modifier=item.modifier,
                mapped_rule_count=item.mapped_rule_count,
                reason=item.reason,
                detail=item.detail,
            )
            for item in result.extends
        ],
        notes=list(result.notes),
    )


@rules_router.post(
    "/schematron/import",
    response_model=SchematronImportResponse,
    responses={
        400: {
            "description": "The rule set could not be read: not XML, not Schematron, truncated, "
            "not UTF-8, an unresolvable `include`/`is-a`, or no assertion at all. `detail.code` "
            "carries the intake taxonomy code."
        }
    },
)
def import_schematron_document(
    payload: SchematronImportRequest,
    auth_data: Dict[str, Any] = Depends(validate_session_credentials),
) -> SchematronImportResponse:
    """
    Import a Schematron rule set as a style guide (FMT-4.3, #5436).

    Schematron is a rule language, not a schema language, so it lands on the governance engine
    rather than the canonical schema model: every `assert`/`report` becomes one rule, its `@id`
    the rule id, its `@role` the severity, its text the message, and its `@context` the target.

    Assertions about *shape* — a child or attribute must (or must not) be declared, a value must
    come from a fixed set — are imported as evaluable rules scored against the canonical model,
    so an imported Peppol-shaped profile re-scores any XSD- or UBL-derived library item.
    Assertions that need a document in hand (arithmetic, computed variables, string lengths, an
    instance-selecting context predicate) are imported as **declared-but-unevaluable** rules
    carrying a machine-readable `reason` — they are never dropped, and `entries` says exactly
    what happened to each one.

    Nothing is persisted: `yaml` is ready for
    `PUT /v1/style-guides/{tenantSlug}/{guideId}/custom-rules`.
    """
    _ = auth_data
    try:
        result = import_schematron_ruleset(
            payload.content,
            source_label=payload.source_label,
            members=payload.members,
            reserved_rule_ids=frozenset(builtin_rule_ids()),
        )
    except SchematronImportError as exc:
        raise HTTPException(
            status_code=400, detail={"message": exc.message, "code": exc.code}
        ) from exc

    return SchematronImportResponse(
        source_label=result.source_label,
        guide_name=result.guide_name,
        description=result.description,
        assertion_count=result.assertion_count,
        projected_count=result.projected_count,
        declared_count=result.declared_count,
        coverage=result.coverage,
        yaml=result.yaml,
        resolved_phase=result.resolved_phase,
        phases=list(result.phases),
        namespaces=dict(result.namespaces or {}),
        modules=list(result.modules),
        entries=[
            SchematronImportEntryOut(
                assertion_id=entry.assertion_id,
                kind=entry.kind,
                outcome=entry.outcome,
                rule_id=entry.rule_id,
                severity=entry.severity,
                role=entry.role,
                context=entry.context,
                test=entry.test,
                target=entry.target,
                pattern_id=entry.pattern_id,
                phases=list(entry.phases),
                active=entry.active,
                reason=entry.reason,
                detail=entry.detail,
                notes=list(entry.notes),
                stored=entry.stored,
            )
            for entry in result.entries
        ],
        notes=list(result.notes),
    )


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint",
    response_model=LintReportResponse,
    responses=submit_responses(LintReportResponse, LintRunAccepted),
)
async def lint_revision(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    base_revision_id: Optional[str] = Query(
        default=None,
        alias="baseRevisionId",
        description="Optional base revision (versions.id) to flag breaking changes against.",
    ),
    prefer: Optional[str] = prefer_header(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Any:
    """
    Score the quality of a schema revision and return itemized, deterministic lint findings.

    The score (0-100) and A-F grade are computed by the server from the reconstructed
    OpenAPI/JSON-Schema — no client-side scoring. When ``baseRevisionId`` is supplied, breaking
    and unknown compatibility findings relative to that revision are folded into the report.

    The report stored on the revision is served when it is current. Otherwise the revision is
    linted by a worker (job kind ``lint.revision``, JOB-1.15): the request waits briefly
    (``Prefer: wait=N``) and answers ``200`` with the report, or ``202`` with the run's ``job_id``
    and ``status_path`` to poll.
    """
    tenant_id = auth_data["tenant_id"]
    version, base_version = await _resolve_lint_revisions(
        project_id, version_record_id, base_revision_id, tenant_id
    )
    record_activity(auth_data, "quality_score")
    return await read_or_submit_lint_report(
        tenant_slug=tenant_slug,
        tenant_id=tenant_id,
        project_id=project_id,
        version=version,
        prefer=prefer,
        base_version=base_version,
    )


async def _resolve_lint_revisions(
    project_id: str,
    version_record_id: str,
    base_revision_id: Optional[str],
    tenant_id: str,
) -> tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Resolve and authorize the linted revision and its optional base.

    Args:
        project_id: The project in the path.
        version_record_id: The revision in the path.
        base_revision_id: The ``baseRevisionId`` query parameter, if any.
        tenant_id: The caller's tenant.

    Returns:
        ``(version, base_version)``; ``base_version`` is ``None`` without a base.

    Raises:
        HTTPException: ``404`` for an unknown project, revision or base; ``400`` for a revision or
            base of another project, or a base equal to the revision.
    """
    project = await run_in_threadpool(db.get_project_core, project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    version = await run_in_threadpool(db.get_version_by_id, version_record_id, tenant_id)
    if not version:
        raise HTTPException(status_code=404, detail=f"Revision not found: {version_record_id}")
    if version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Revision does not belong to the specified project",
        )

    base_id = (base_revision_id or "").strip()
    if not base_id:
        return version, None
    if base_id == version_record_id:
        raise HTTPException(
            status_code=400,
            detail="baseRevisionId must differ from the linted revision",
        )
    base_version = await run_in_threadpool(db.get_version_by_id, base_id, tenant_id)
    if not base_version:
        raise HTTPException(status_code=404, detail=f"Base revision not found: {base_id}")
    if base_version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Base revision must belong to the specified project",
        )
    return version, base_version


async def _lint_run_or_404(job_id: str, version_record_id: str, tenant_id: str) -> Job:
    """The lint run ``job_id`` of this revision and tenant.

    Raises:
        HTTPException: ``404`` when there is no such run, or it is another kind, tenant or revision.
    """
    job = await asyncio.to_thread(get_job, job_id)
    if (
        job is None
        or job.kind != LINT_REVISION.name
        or str(job.tenant_id or "") != str(tenant_id)
        or str((job.payload or {}).get("version_record_id") or "") != str(version_record_id)
    ):
        raise HTTPException(status_code=404, detail=f"Lint run not found: {job_id}")
    return job


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}",
    response_model=LintRunStatus,
    responses=status_read_responses(),
)
async def get_lint_run(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    job_id: str,
    request: Request,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Read one lint run (JOB-1.15): its state and, once it succeeded, the report.

    Carries ``ETag`` (send it back in ``If-None-Match`` for ``304``) and, while the run is
    unfinished, ``Retry-After``.
    """
    _ = (tenant_slug, project_id)
    job = await _lint_run_or_404(job_id, version_record_id, auth_data["tenant_id"])
    status = await asyncio.to_thread(lint_run_status, job)
    return conditional_response(request, status, retry_after=job_retry_after(job), by_alias=True)


@router.delete(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}",
    response_model=LintRunStatus,
)
async def cancel_lint_run(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    job_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintRunStatus:
    """Cancel a lint run (JOB-1.15): a queued run at once, a running one when its worker stops it.

    A finished run is returned unchanged. A run is shared by everyone who opened the same report
    (it is keyed on the content), so a cancel ends it for every waiter: each then gets ``409`` and
    opens the report again. That is why a cancel needs the permission cancelling a ``lint.*`` job
    through ``/v1/jobs`` needs (``projects:edit``), not only access to the tenant.
    """
    from .job_routes import cancel_permission

    _ = (tenant_slug, project_id)
    job = await _lint_run_or_404(job_id, version_record_id, auth_data["tenant_id"])
    resource, action = cancel_permission(job.kind)
    await run_in_threadpool(enforce_permission, db, auth_data, resource, action)
    job = await asyncio.to_thread(cancel_job, job.id) or job
    return await asyncio.to_thread(lint_run_status, job)


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/evidence",
    response_model=LintEvidenceResponse,
)
async def lint_revision_evidence(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    limit: int = limit_query(MAX_PAGE_LIMIT),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintEvidenceResponse:
    """
    Return the immutable lint evidence recorded for a schema revision (CLX-1.1, #4848).

    Lists the newest ``limit`` evidence runs captured for the revision (200 at most, #7196) —
    provenance (scanner, adapter, profile, fingerprints), outcome, normalized findings, and
    coverage — plus a per-scanner coverage summary, computed over those runs, in which a
    scanner that never ran reads as ``not_run`` (never as clean).
    Raw output artifacts are access-controlled: responses expose only their availability,
    never the storage reference or command metadata. Evidence is read-only by design; rows
    are written at score-capture time and are immutable.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    project = await run_in_threadpool(db.get_project_core, project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    version = await run_in_threadpool(db.get_version_core, version_record_id, tenant_id)
    if not version:
        raise HTTPException(status_code=404, detail=f"Revision not found: {version_record_id}")
    if version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Revision does not belong to the specified project",
        )

    source_projection = await run_in_threadpool(db.get_version_source_projection, version_record_id, tenant_id)
    raw_format = (
        source_projection.get("source_format")
        if isinstance(source_projection, dict)
        else None
    )
    source_format = raw_format if isinstance(raw_format, str) else None
    # CLX-2.4: ensure Buf / GraphQL ESLint evidence exists when viewing coverage.
    try:
        from .format_adapter_evidence import capture_format_adapters_for_revision

        await capture_format_adapters_for_revision(
            version_record_id=version_record_id,
            tenant_id=tenant_id,
            source_format=source_format,
        )
    except Exception:  # noqa: BLE001 — evidence must never break the read path
        pass

    rows = await run_in_threadpool(
        db.list_lint_evidence_runs_for_version, version_record_id, tenant_id, limit=limit
    )
    return lint_evidence_response_from_rows(
        SUBJECT_CATALOG_REVISION,
        version_record_id,
        rows,
        source_format=source_format,
    )


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/axes",
    response_model=LintAxesResponse,
)
def lint_revision_axes(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintAxesResponse:
    """
    Return the multi-axis score and coverage evaluation for a schema revision (CLX-1.2, #4849).

    Prefers the latest stored ``lint_axis_evaluations`` row for algorithm ``clx-axis-v1``.
    When no evaluation has been persisted yet, computes one from the revision's captured
    quality report (and optionally records it). Legacy ``qualityScore`` / ``qualityGrade``
    list fields are unchanged — quality remains the backwards-compatible axis.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    project = db.get_project_core(project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    version = db.get_version_core(version_record_id, tenant_id)
    if not version:
        raise HTTPException(status_code=404, detail=f"Revision not found: {version_record_id}")
    if version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Revision does not belong to the specified project",
        )

    stored = db.get_latest_axis_evaluation_for_version(version_record_id, tenant_id)
    if stored:
        return LintAxesResponse(
            evaluation=lint_axis_evaluation_out_from_row(
                stored,
                subject_type=SUBJECT_CATALOG_REVISION,
                subject_id=version_record_id,
            )
        )

    captured = db.get_version_quality_score(version_record_id, tenant_id) or {}
    report = (
        captured.get("quality_report")
        if isinstance(captured.get("quality_report"), dict)
        else {}
    )
    if not report and captured.get("quality_score") is not None:
        report = {
            "score": captured.get("quality_score"),
            "grade": captured.get("quality_grade"),
            "findings": [],
            "severity_counts": {"error": 0, "warning": 0, "info": 0},
            "report_fingerprint": captured.get("quality_report_fingerprint"),
        }
    evaluation = catalog_axis_evaluation(report or {})
    try:
        from .axis_score import evaluation_row

        db.record_axis_evaluation(
            evaluation_row(
                evaluation,
                subject_type=SUBJECT_CATALOG_REVISION,
                subject_id=version_record_id,
            )
        )
    except Exception:  # noqa: BLE001 - persistence is best-effort on read path
        pass

    payload = evaluation.as_dict()
    payload["subject_type"] = SUBJECT_CATALOG_REVISION
    payload["version_record_id"] = version_record_id
    return LintAxesResponse(
        evaluation=lint_axis_evaluation_out_from_row(
            payload,
            subject_type=SUBJECT_CATALOG_REVISION,
            subject_id=version_record_id,
        )
    )


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/policy",
    response_model=LintPolicyResponse,
)
def lint_revision_policy(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    policy_version_id: Optional[str] = Query(
        default=None,
        alias="policyVersionId",
        description="Optional historical policy pack id; defaults to the latest for the assigned guide.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintPolicyResponse:
    """
    Evaluate the assigned style-guide policy pack against revision evidence (CLX-1.3, #4850).

    Separates raw findings from policy decisions. Waivers require rationale + expiry and reopen
    when expired. Persists an append-only ``lint_policy_evaluations`` row for reproducibility.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    project = db.get_project_core(project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    version = db.get_version_core(version_record_id, tenant_id)
    if not version:
        raise HTTPException(status_code=404, detail=f"Revision not found: {version_record_id}")
    if version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Revision does not belong to the specified project",
        )

    try:
        return evaluate_catalog_revision_policy(
            tenant_id=tenant_id,
            project_id=project_id,
            version_record_id=version_record_id,
            policy_version_id=policy_version_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/level",
    response_model=LintLevelResponse,
)
def lint_revision_level(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    policy_version_id: Optional[str] = Query(
        default=None,
        alias="policyVersionId",
        description="Optional historical policy pack id; defaults to the latest for the assigned guide.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintLevelResponse:
    """
    The revision's maturity level under its style guide's ladder (GVM-1.2, #5855).

    Returns the highest level satisfied, the next level and what blocks it. The result is the
    revision's policy evaluation (``gate_results.maturity``): unchanged inputs return the stored
    evaluation and its id, a changed input records a new one. A guide without a ladder answers
    ``level: null, reason: no-ladder``.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    project = db.get_project_core(project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    version = db.get_version_core(version_record_id, tenant_id)
    if not version:
        raise HTTPException(status_code=404, detail=f"Revision not found: {version_record_id}")
    if version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Revision does not belong to the specified project",
        )

    try:
        return evaluate_catalog_revision_level(
            tenant_id=tenant_id,
            project_id=project_id,
            version_record_id=version_record_id,
            policy_version_id=policy_version_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get(
    "/{tenant_slug}/{project_id}/{version_record_id}/lint/gate",
    response_model=None,
)
async def lint_revision_gate(
    tenant_slug: str,
    project_id: str,
    version_record_id: str,
    request: Request,
    format: Optional[str] = Query(
        default=None,
        description=(
            "Artifact format: json (default) | sarif | junit | markdown | attestation. "
            "The Accept header is honored when the query parameter is absent."
        ),
    ),
    baseline_revision_id: Optional[str] = Query(
        default=None,
        alias="baselineRevisionId",
        description=(
            "Optional baseline revision (versions.id) to diff regressions against; must "
            "belong to the same project. Without it, regressions compare each scanner's "
            "latest run to its own previous run."
        ),
    ),
    new_only: bool = Query(
        default=False,
        alias="newOnly",
        description=(
            "Scope the CI verdict's unwaived-errors gate to newly introduced findings, so "
            "pre-existing debt does not block. Coverage and axis gates always evaluate the "
            "full head revision."
        ),
    ),
    policy_version_id: Optional[str] = Query(
        default=None,
        alias="policyVersionId",
        description="Optional historical policy pack id; defaults to the latest for the assigned guide.",
    ),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Any:
    """
    Evaluate the lint CI gate for a revision and emit a machine-readable artifact (CLX-4.2).

    Runs the pinned policy pack over the revision's current evidence (persisting a
    reproducible ``lint_policy_evaluations`` row), optionally compares against a baseline
    revision for regressions, and serializes the verdict as JSON, SARIF 2.1.0, JUnit XML,
    Markdown, or a signed in-toto attestation. The HTTP status is always 200 — the pass/fail
    verdict lives in the body (``gate.passed``), so CI exit codes stay under the CLI's
    control and reflect only configured policy failures.
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    project = await run_in_threadpool(db.get_project_core, project_id, tenant_id)
    if not project:
        raise HTTPException(status_code=404, detail=f"Project not found: {project_id}")

    version = await run_in_threadpool(db.get_version_by_id, version_record_id, tenant_id)
    if not version:
        raise HTTPException(status_code=404, detail=f"Revision not found: {version_record_id}")
    if version["project_id"] != project_id:
        raise HTTPException(
            status_code=400,
            detail="Revision does not belong to the specified project",
        )

    baseline_id = (baseline_revision_id or "").strip() or None
    if baseline_id:
        if baseline_id == version_record_id:
            raise HTTPException(
                status_code=400,
                detail="baselineRevisionId must differ from the gated revision",
            )
        baseline = await run_in_threadpool(db.get_version_core, baseline_id, tenant_id)
        if not baseline:
            raise HTTPException(
                status_code=404, detail=f"Baseline revision not found: {baseline_id}"
            )
        if baseline["project_id"] != project_id:
            raise HTTPException(
                status_code=400,
                detail="Baseline revision must belong to the specified project",
            )

    try:
        gate = evaluate_lint_gate(
            tenant_id=tenant_id,
            subject_type=SUBJECT_CATALOG_REVISION,
            subject_id=version_record_id,
            project_id=project_id,
            tenant_slug=tenant_slug,
            baseline_subject_id=baseline_id,
            policy_version_id=policy_version_id,
            new_only=new_only,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    payload = gate_payload(gate)
    fmt = normalize_gate_format(format or request.headers.get("accept"))
    if fmt == GATE_FORMAT_JSON:
        return LintGateResponse.model_validate(payload)
    fix_suggestions = None
    fix_links = None
    if fmt == GATE_FORMAT_MARKDOWN:
        # GVM-3.4 (#5872): the Markdown summary names the mechanical fixes a reviewer can apply.
        from .lint_fix_routes import fix_plan_links, suggest_revision_fixes

        fix_suggestions = await asyncio.to_thread(
            suggest_revision_fixes,
            version,
            tenant_slug=tenant_slug,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        fix_links = fix_plan_links(tenant_slug, project_id, version_record_id)
    body, media = serialize_lint_gate(
        fmt,
        payload,
        secret=settings.lint_attestation_signing_secret,
        fix_suggestions=fix_suggestions,
        fix_links=fix_links,
    )
    return Response(content=body, media_type=media)


@decisions_router.get("", response_model=LintFindingDecisionListResponse)
def list_lint_finding_decisions(
    project_id: Optional[str] = Query(default=None, alias="projectId"),
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintFindingDecisionListResponse:
    """List finding remediation / waiver decisions for the tenant (CLX-1.3, #4850).

    Most recently changed first, one page of at most ``limit`` decisions (1,000 at most); pass
    the page's ``nextCursor`` as ``cursor`` while ``hasMore`` is true (#7196).

    Args:
        project_id: Narrow to one project's decisions plus the tenant-wide ones.
        limit: Page size.
        cursor: Where the page starts (``nextCursor`` of the previous page).
        auth_data: The authenticated principal.

    Returns:
        The page of decisions and whether another follows.

    Raises:
        HTTPException: 400 for a malformed cursor.
    """
    tenant_id = auth_data["tenant_id"]
    rows = db.list_lint_finding_decisions(
        tenant_id,
        project_id=project_id,
        limit=limit + 1,
        cursor=LINT_DECISIONS_ORDER.parse(cursor),
    )
    page = LINT_DECISIONS_ORDER.page(rows, limit)
    decisions = [lint_finding_decision_out_from_row(r) for r in page.items]
    return LintFindingDecisionListResponse(
        decisions=decisions,
        count=len(decisions),
        has_more=page.has_more,
        next_cursor=page.next_cursor,
    )


@decisions_router.get("/{decision_id}", response_model=LintFindingDecisionOut)
def get_lint_finding_decision(
    decision_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintFindingDecisionOut:
    """Fetch one finding decision by id (CLX-1.3, #4850)."""
    tenant_id = auth_data["tenant_id"]
    row = db.get_lint_finding_decision(decision_id, tenant_id)
    if not row:
        raise HTTPException(status_code=404, detail="Decision not found")
    return lint_finding_decision_out_from_row(row)


@decisions_router.post("", response_model=LintFindingDecisionOut, status_code=201)
def upsert_lint_finding_decision(
    body: LintFindingDecisionUpsertRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> LintFindingDecisionOut:
    """Create or update a finding decision / waiver (CLX-1.3, #4850; guarded by CLX-4.1, #4859).

    Waived state requires non-empty rationale and an expiry timestamp. The transition is
    RBAC-guarded on the ``lint_findings`` resource: triage transitions need ``edit``;
    approval-tier transitions (entering/leaving ``waived``, resolving a ``waiver_requested``
    row) need ``publish`` — the same rules the workspace bulk endpoint enforces, so bulk
    authorization can never be bypassed one decision at a time.
    """
    tenant_id = auth_data["tenant_id"]
    state = (body.state or "").strip().lower()
    error = transition_error(
        state, rationale=body.rationale, expires_at=body.expires_at
    )
    if error:
        raise HTTPException(status_code=400, detail=error)

    if body.project_id:
        project = db.get_project_core(body.project_id, tenant_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")

    current_rows = db.list_lint_finding_decisions(
        tenant_id, fingerprints=[body.source_fingerprint.strip()]
    )
    current = match_decision_for_fingerprint(
        current_rows, body.source_fingerprint.strip(), project_id=body.project_id
    )
    before_state = str(current["state"]) if current else None
    required_action = required_action_for_transition(before_state, state)
    actor = enforce_permission(
        db,
        auth_data,
        Resource.LINT_FINDINGS,
        Action.PUBLISH if required_action == ACTION_PUBLISH else Action.EDIT,
        target=f"lint-decision:{body.source_fingerprint.strip()}",
    )
    row = db.upsert_lint_finding_decision(
        tenant_id=tenant_id,
        source_fingerprint=body.source_fingerprint.strip(),
        state=state,
        project_id=body.project_id,
        rule_id=body.rule_id,
        owner_user_id=body.owner_user_id,
        rationale=(body.rationale or "").strip() or None,
        linked_ticket=body.linked_ticket,
        expires_at=body.expires_at,
        policy_version_id=body.policy_version_id,
        evidence_fingerprint_at_decision=body.source_fingerprint.strip(),
        actor_user_id=actor,
        actor_label=actor,
    )
    return lint_finding_decision_out_from_row(row)


@decisions_router.get(
    "/{decision_id}/events",
    response_model=list[LintFindingDecisionEventOut],
)
def list_lint_finding_decision_events(
    decision_id: str,
    response: Response,
    limit: int = limit_query(MAX_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> list[LintFindingDecisionEventOut]:
    """Audit history for a finding decision, oldest first (CLX-1.3, #4850).

    The body is a JSON array of at most ``limit`` events (200 at most). The ``X-Has-More``
    response header says whether more exist and ``X-Next-Cursor`` carries the ``cursor`` of the
    next page (#7196).

    Args:
        decision_id: The decision whose history is read.
        response: The outgoing response (paging headers are set on it).
        limit: Page size.
        cursor: Where the page starts (the previous page's ``X-Next-Cursor``).
        auth_data: The authenticated principal.

    Returns:
        One page of events.

    Raises:
        HTTPException: 400 for a malformed cursor; 404 when the decision is unknown.
    """
    tenant_id = auth_data["tenant_id"]
    after = LINT_DECISION_EVENTS_ORDER.parse(cursor)
    decision = db.get_lint_finding_decision(decision_id, tenant_id)
    if not decision:
        raise HTTPException(status_code=404, detail="Decision not found")
    rows = db.list_lint_finding_decision_events(
        decision_id, tenant_id, limit=limit + 1, cursor=after
    )
    page = LINT_DECISION_EVENTS_ORDER.page(rows, limit)
    set_page_headers(response, page)
    out: list[LintFindingDecisionEventOut] = []
    for row in page.items:
        out.append(
            LintFindingDecisionEventOut(
                id=str(row["id"]),
                decision_id=str(row["decision_id"]),
                before_state=row.get("before_state"),
                after_state=str(row["after_state"]),
                rationale=row.get("rationale"),
                expires_at=str(row["expires_at"]) if row.get("expires_at") else None,
                linked_ticket=row.get("linked_ticket"),
                policy_version_id=(
                    str(row["policy_version_id"]) if row.get("policy_version_id") else None
                ),
                actor_user_id=(
                    str(row["actor_user_id"]) if row.get("actor_user_id") else None
                ),
                actor_label=row.get("actor_label"),
                created_at=str(row["created_at"]) if row.get("created_at") else None,
            )
        )
    return out
