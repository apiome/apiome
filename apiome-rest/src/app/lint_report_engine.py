"""The whole-document lint report: read the stored one, or lint the revision (JOB-1.15, #7998).

Scoring a revision lints its whole document — the rebuilt OpenAPI (or the native canonical model)
under the resolved style guide, plus the external validation pack — and grows with the document.
It runs in the worker, as the ``lint.revision`` job kind (:mod:`app.lint_jobs`). A request only
*reads*:

* :func:`stored_lint_report` — the report stored on the revision record, when it is still current
  (#5259). Reads and the document's fingerprint, never the linter. Safe in a request.
* :func:`build_lint_report` — the engine entry point: the stored report when current, else a fresh
  lint, persisted back onto the revision. Only the job handler (and the moves still pending in
  :mod:`app.job_request_boundary`) call it.

Running twice is harmless: a second base-less run finds the first run's report stored and current
and returns it; persisting a report overwrites the same row with the same values; evidence runs are
de-duplicated by the evidence store.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

from fastapi.concurrency import run_in_threadpool

from .axis_score import catalog_axis_evaluation
from .compatibility_engine import CompatibilityCheckEngine, openapi_for_revision
from .database import db
from .import_routing import PUBLISHABLE_FORMATS
from .models import (
    LintCategoryScoreOut,
    LintFindingOut,
    LintReportResponse,
    lint_axis_fields_from_evaluation,
    security_headline_fields,
)
from .schema_lint import merge_compatibility_findings
from .style_guide_engine import guided_lint_openapi_spec
from .quality_snapshots import SOURCE_EDIT
from .style_guide_revisions import pin_guide_revision_id
from .version_quality_capture import (
    SOURCE_FINGERPRINT_KEY,
    persist_version_lint_report,
    stored_report_is_current,
)

__all__ = [
    "build_lint_report",
    "lint_report_response_from_persisted_dict",
    "stored_lint_report",
]


def _coerce_quality_report(raw: Any) -> Dict[str, Any]:
    """Normalize ``quality_report`` from the DB (dict or JSON string) to a dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        import json

        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def lint_report_response_from_persisted_dict(
    *,
    version: Dict[str, Any],
    project_id: str,
    report: Dict[str, Any],
    captured: Optional[Dict[str, Any]] = None,
    base_revision_id: Optional[str] = None,
    compatibility_overall: Optional[str] = None,
    guide: Optional[Any] = None,
) -> LintReportResponse:
    """Build a :class:`LintReportResponse` from a persisted ``quality_report`` dict.

    The import-time report and the MCP ``mcp_version_scores.report`` JSONB share the same key
    set (score/grade/fingerprint/tallies/findings/categories), so stored reports flow through
    one shaping path.
    """
    findings_out = [
        LintFindingOut(
            id=str(f.get("id") or ""),
            path=str(f.get("path") or ""),
            category=str(f.get("category") or ""),
            rule=str(f.get("rule") or ""),
            severity=str(f.get("severity") or "info"),
            message=str(f.get("message") or ""),
        )
        for f in (report.get("findings") or [])
        if isinstance(f, dict)
    ]
    fingerprint = str(report.get("report_fingerprint") or "")
    score = int(report.get("score") or 0)
    grade = str(report.get("grade") or "F")
    captured = captured or {}
    captured_score = captured.get("quality_score")
    captured_grade = captured.get("quality_grade")
    captured_fingerprint = captured.get("quality_report_fingerprint")

    # Merge compatibility context into the report for axis evaluation when available.
    axis_report = dict(report)
    if base_revision_id and "base_revision_id" not in axis_report:
        axis_report["base_revision_id"] = base_revision_id
    if compatibility_overall and "compatibility_overall" not in axis_report:
        axis_report["compatibility_overall"] = compatibility_overall
    axis_eval = catalog_axis_evaluation(axis_report).as_dict()
    return LintReportResponse(
        project_id=project_id,
        version_record_id=version["id"],
        version_id=version["version_id"],
        score=score,
        grade=grade,
        findings=findings_out,
        rule_hits=dict(report.get("rule_hits") or {}),
        severity_counts=dict(report.get("severity_counts") or {}),
        categories=[
            LintCategoryScoreOut(name=str(c["name"]), score=int(c["score"]))
            for c in (report.get("categories") or [])
            if isinstance(c, dict) and "name" in c and "score" in c
        ],
        report_fingerprint=fingerprint,
        base_revision_id=base_revision_id,
        compatibility_overall=compatibility_overall,
        captured_score=captured_score if captured_score is not None else score,
        captured_grade=captured_grade if captured_grade is not None else grade,
        captured_report_fingerprint=(
            captured_fingerprint if captured_fingerprint is not None else fingerprint
        ),
        score_is_stale=False,
        # Guide context: the caller's resolved guide when it has one, else whatever the
        # capture site stored alongside the report (#5259), else null (legacy reports).
        guide_id=(
            getattr(guide, "guide_id", None) if guide is not None else report.get("guide_id")
        ),
        guide_name=(
            getattr(guide, "name", None) if guide is not None else report.get("guide_name")
        ),
        guide_source=(
            getattr(guide, "source", None) if guide is not None else report.get("guide_source")
        ),
        **lint_axis_fields_from_evaluation(axis_eval),
        **security_headline_fields(axis_eval),
    )


def _try_relint_canonical_source(
    version: Dict[str, Any],
    *,
    catalog_item: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Re-lint from the native canonical model when no stored report exists (legacy imports).

    Native catalog imports capture score/grade from the canonical-model linter at import time,
    but pre-V160 rows lack persisted findings. Reconstruct the canonical model from the stored
    source and re-run the adapter lint so GET lint returns the same findings the card score
    reflects — without requiring a re-import.
    """
    from .catalog_parsed_model import reconstruct_catalog_api
    from .import_source import get_import_source

    item: Dict[str, Any] = dict(catalog_item) if catalog_item else {}
    source_format = (
        item.get("source_format") or version.get("source_format") or ""
    ).strip().lower()
    if not source_format or source_format in PUBLISHABLE_FORMATS:
        return None
    if source_format.startswith("openapi") or source_format in ("swagger", "swagger-2.0"):
        return None

    item.setdefault("id", item.get("id") or version.get("project_id") or "catalog-item")
    if not item.get("format_metadata"):
        item.setdefault("source_format", version.get("source_format"))
        item.setdefault("format_metadata", version.get("format_metadata") or {})
    if not item.get("source_format"):
        item["source_format"] = version.get("source_format")

    api = reconstruct_catalog_api(item)
    if api is None:
        return None

    adapter = get_import_source(source_format) or get_import_source(api.format)
    if adapter is None:
        return None

    lint_report = adapter.lint(api)
    if lint_report.score is None or lint_report.grade is None:
        return None
    return lint_report.to_persisted_dict()


def _persist_canonical_report(
    version: Dict[str, Any], tenant_id: str, report: Dict[str, Any]
) -> bool:
    """Best-effort: store a canonical-model re-lint (native import) on the revision (#5259).

    ``_try_relint_canonical_source`` reconstructs the report for native imports that predate
    full report persistence; storing it makes the next open a plain read. Carries no content
    fingerprint (a catalog item's canonical model is not edited in place), so it is served
    as-is until a re-import re-captures it. Never raises.

    Args:
        version: The linted ``versions`` row.
        tenant_id: The tenant owning the revision.
        report: The ``to_persisted_dict()`` shape returned by the adapter lint.

    Returns:
        True when the revision row was updated.
    """
    try:
        return bool(
            db.set_version_quality_score(
                str(version["id"]),
                tenant_id,
                int(report.get("score") or 0),
                str(report.get("grade") or "F"),
                str(report.get("report_fingerprint") or "") or None,
                quality_report=report,
                source=SOURCE_EDIT,
            )
        )
    except Exception:  # noqa: BLE001 - persistence is best-effort
        return False


def _captured_scores(version: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
    """The score, grade and report stored on the revision record (``{}`` when unreadable)."""
    try:
        return db.get_version_quality_score(version["id"], tenant_id) or {}
    except Exception:  # pragma: no cover - defensive; surfacing must not break the live report
        return {}


def stored_lint_report(
    version: Dict[str, Any],
    project_id: str,
    tenant_slug: str,
    tenant_id: str,
    *,
    captured: Optional[Dict[str, Any]] = None,
) -> Optional[LintReportResponse]:
    """The report stored on the revision record, when it is still current (#5259).

    A report carrying a ``source_fingerprint`` is current when the rebuilt OpenAPI document still
    hashes to it; a report without one (pre-#5259 or canonical-model) is served as-is. Never lints:
    a request may call this.

    Args:
        version: The resolved ``versions`` row (``id``, ``project_id``, ``version_id``).
        project_id: The owning project id (a catalog item's id is a project id).
        tenant_slug: The tenant slug, used to rebuild the OpenAPI document for the freshness check.
        tenant_id: The authenticated tenant id.
        captured: The revision's stored scores when the caller already read them.

    Returns:
        The stored report, or ``None`` when there is none or the content changed since it was
        captured — the revision then needs a lint run.
    """
    report, _head_spec = _stored_report_and_spec(
        version, project_id, tenant_slug, tenant_id, captured=captured
    )
    return report


def _stored_report_and_spec(
    version: Dict[str, Any],
    project_id: str,
    tenant_slug: str,
    tenant_id: str,
    *,
    captured: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[LintReportResponse], Optional[Dict[str, Any]]]:
    """:func:`stored_lint_report`, plus the OpenAPI document the freshness check rebuilt.

    Returns:
        ``(report, head_spec)``: the current stored report or ``None``, and the rebuilt document
        when the check built one (so a lint run that follows does not build it again).
    """
    if captured is None:
        captured = _captured_scores(version, tenant_id)
    stored_report = _coerce_quality_report(captured.get("quality_report"))
    if not stored_report.get("report_fingerprint"):
        return None, None
    head_spec: Optional[Dict[str, Any]] = None
    if stored_report.get(SOURCE_FINGERPRINT_KEY):
        try:
            head_spec = openapi_for_revision(version, tenant_slug, tenant_id)
        except Exception:  # noqa: BLE001 - a freshness probe must never break a stored read
            head_spec = None
        if head_spec is not None and not stored_report_is_current(stored_report, head_spec):
            return None, head_spec
    report = lint_report_response_from_persisted_dict(
        version=version,
        project_id=project_id,
        report=stored_report,
        captured=captured,
    )
    return report, head_spec


def _stored_or_canonical_report(
    version: Dict[str, Any],
    project_id: str,
    tenant_slug: str,
    tenant_id: str,
    *,
    resolved_base_id: Optional[str],
    catalog_item: Optional[Dict[str, Any]],
) -> Tuple[Optional[LintReportResponse], Dict[str, Any], Optional[Dict[str, Any]]]:
    """The report :func:`build_lint_report` can answer without linting the OpenAPI document.

    Synchronous and blocking (DB reads, the freshness rebuild, a canonical re-lint and its
    write-back): the async caller runs it in a worker thread.

    Args:
        version: The resolved ``versions`` row.
        project_id: The owning project id.
        tenant_slug: The tenant slug, used to rebuild the OpenAPI document.
        tenant_id: The tenant id.
        resolved_base_id: The base revision's id; with one, nothing stored applies.
        catalog_item: Optional catalog item row for the canonical-model re-lint.

    Returns:
        ``(report, captured, head_spec)``: the stored or canonical report, or ``None`` when the
        revision needs a lint; the revision's stored scores; and the OpenAPI document the freshness
        check rebuilt, if it built one (so the lint does not build it again).
    """
    captured = _captured_scores(version, tenant_id)
    if resolved_base_id is not None:
        return None, captured, None
    stored, head_spec = _stored_report_and_spec(
        version, project_id, tenant_slug, tenant_id, captured=captured
    )
    if stored is not None:
        return stored, captured, head_spec
    canonical_report = _try_relint_canonical_source(version, catalog_item=catalog_item)
    if canonical_report and canonical_report.get("report_fingerprint"):
        # Persist the reconstructed native report so this legacy import is not re-linted
        # on every open (best-effort; the report is returned either way).
        _persist_canonical_report(version, tenant_id, canonical_report)
        report = lint_report_response_from_persisted_dict(
            version=version,
            project_id=project_id,
            report=canonical_report,
            captured=captured,
        )
        return report, captured, head_spec
    return None, captured, head_spec


async def build_lint_report(
    version: Dict[str, Any],
    project_id: str,
    tenant_slug: str,
    tenant_id: str,
    base_version: Optional[Dict[str, Any]] = None,
    resolved_base_id: Optional[str] = None,
    catalog_item: Optional[Dict[str, Any]] = None,
) -> LintReportResponse:
    """Return the lint report for a resolved revision, linting it only when needed (engine entry point).

    Shared by the ``lint.revision`` job handler (the per-version and catalog lint routes submit
    it) and the API check suite's lint component. The caller resolves and authorizes ``version``
    (and ``base_version``) first.

    A base-less report is served from the revision record when current
    (:func:`stored_lint_report`); otherwise the revision is linted and the result persisted back,
    so later reads — and the versions list — come from the record. A ``base_version`` comparison
    is always computed and never persisted (its findings depend on the chosen base).

    Args:
        version: The resolved ``versions`` row.
        project_id: The owning project id (a catalog item's id is a project id).
        tenant_slug: The tenant slug, used to rebuild the OpenAPI document.
        tenant_id: The authenticated tenant id.
        base_version: An optional resolved base revision row; when given, breaking/unknown
            compatibility findings relative to it are folded into the report.
        resolved_base_id: The base revision's ``versions.id`` echoed back on the response.
        catalog_item: Optional catalog item row for the canonical-model re-lint of native imports
            that predate full report persistence.

    Returns:
        The quality score, grade and itemized findings for ``version``.

    Every blocking step (DB reads and writes, the OpenAPI rebuild, the lint) runs in a worker
    thread, so the calling event loop keeps serving other requests (RCH-40, #7563).
    """
    stored, captured, head_spec = await run_in_threadpool(
        _stored_or_canonical_report,
        version,
        project_id,
        tenant_slug,
        tenant_id,
        resolved_base_id=resolved_base_id,
        catalog_item=catalog_item,
    )
    if stored is not None:
        return stored
    return await _lint_revision(
        version,
        project_id,
        tenant_slug,
        tenant_id,
        captured=captured,
        head_spec=head_spec,
        base_version=base_version,
        resolved_base_id=resolved_base_id,
    )


async def _lint_revision(
    version: Dict[str, Any],
    project_id: str,
    tenant_slug: str,
    tenant_id: str,
    *,
    captured: Dict[str, Any],
    head_spec: Optional[Dict[str, Any]],
    base_version: Optional[Dict[str, Any]],
    resolved_base_id: Optional[str],
) -> LintReportResponse:
    """Lint the revision's rebuilt OpenAPI document under its style guide and shape the report.

    The rebuild, compatibility run and lint (:func:`_score_revision`) and the pin, persistence and
    shaping (:func:`_finish_lint_report`) are blocking, so each runs in a worker thread; only the
    evidence captures, which are coroutines, run on the event loop (RCH-40, #7563).

    Args:
        version: The resolved ``versions`` row.
        project_id: The owning project id.
        tenant_slug: The tenant slug.
        tenant_id: The tenant id.
        captured: The revision's stored scores (surfaced next to the fresh ones).
        head_spec: The rebuilt OpenAPI document when the freshness check already built it.
        base_version: Optional base revision row for the compatibility findings.
        resolved_base_id: The base revision's id, or ``None``.

    Returns:
        The fresh report. A base-less one is also persisted onto the revision (best-effort).
    """
    run = await run_in_threadpool(
        _score_revision,
        version,
        project_id,
        tenant_slug,
        tenant_id,
        captured=captured,
        head_spec=head_spec,
        base_version=base_version,
        resolved_base_id=resolved_base_id,
    )
    await _capture_lint_evidence(run)
    return await run_in_threadpool(_finish_lint_report, run)


@dataclass
class _ScoredRevision:
    """One revision's fresh lint, between scoring and the stored, shaped report.

    Attributes:
        version: The resolved ``versions`` row.
        project_id: The owning project id.
        tenant_id: The tenant id.
        captured: The revision's stored scores.
        head_spec: The revision's rebuilt OpenAPI document.
        base_version: The base revision row, or ``None``.
        base_spec: The base revision's rebuilt OpenAPI document, or ``None``.
        resolved_base_id: The base revision's id, or ``None``.
        compatibility_overall: The compatibility verdict against the base, or ``None``.
        result: The guided lint result.
        guide: The style guide that scored it.
    """

    version: Dict[str, Any]
    project_id: str
    tenant_id: str
    captured: Dict[str, Any]
    head_spec: Dict[str, Any]
    base_version: Optional[Dict[str, Any]]
    base_spec: Optional[Dict[str, Any]]
    resolved_base_id: Optional[str]
    compatibility_overall: Optional[str]
    result: Any
    guide: Any


def _score_revision(
    version: Dict[str, Any],
    project_id: str,
    tenant_slug: str,
    tenant_id: str,
    *,
    captured: Dict[str, Any],
    head_spec: Optional[Dict[str, Any]],
    base_version: Optional[Dict[str, Any]],
    resolved_base_id: Optional[str],
) -> _ScoredRevision:
    """Rebuild the document (and base), run the compatibility check, and lint under the style guide.

    Synchronous and blocking: :func:`_lint_revision` runs it in a worker thread.

    Args:
        version: The resolved ``versions`` row.
        project_id: The owning project id.
        tenant_slug: The tenant slug.
        tenant_id: The tenant id.
        captured: The revision's stored scores.
        head_spec: The rebuilt OpenAPI document when the freshness check already built it.
        base_version: Optional base revision row for the compatibility findings.
        resolved_base_id: The base revision's id, or ``None``.

    Returns:
        The scored revision, ready for the evidence captures and :func:`_finish_lint_report`.
    """
    if head_spec is None:
        head_spec = openapi_for_revision(version, tenant_slug, tenant_id)

    extra_findings = []
    compatibility_overall: Optional[str] = None
    base_spec: Optional[Dict[str, Any]] = None
    if base_version is not None:
        base_spec = openapi_for_revision(base_version, tenant_slug, tenant_id)
        compat = CompatibilityCheckEngine.run(base_spec, head_spec)
        compatibility_overall = compat.overall
        extra_findings = merge_compatibility_findings(compat.findings)

    # GOV-1.4: score under the resolved style guide (project → tenant → default). A catalog
    # item id passed as ``project_id`` simply misses the project tier and resolves onward.
    result, guide = guided_lint_openapi_spec(
        head_spec, tenant_id, project_id=project_id, extra_findings=extra_findings
    )
    return _ScoredRevision(
        version=version,
        project_id=project_id,
        tenant_id=tenant_id,
        captured=captured,
        head_spec=head_spec,
        base_version=base_version,
        base_spec=base_spec,
        resolved_base_id=resolved_base_id,
        compatibility_overall=compatibility_overall,
        result=result,
        guide=guide,
    )


async def _capture_lint_evidence(run: _ScoredRevision) -> None:
    """Record the external validation evidence and, with a base, the oasdiff evidence. Never raises.

    Args:
        run: The scored revision.
    """
    version = run.version
    # CLX-2.2: run default bulk external validation pack → evidence (native score unchanged).
    try:
        from .openapi_validation_evidence import capture_openapi_external_validation_evidence

        await capture_openapi_external_validation_evidence(
            run.head_spec,
            version_record_id=str(version["id"]),
            tenant_id=run.tenant_id,
            project_id=run.project_id,
        )
    except Exception:  # noqa: BLE001 — evidence must never break lint
        pass

    # CLX-2.3: when a base revision is supplied, capture independent oasdiff evidence.
    if run.base_version is not None:
        try:
            from .openapi_compatibility_evidence import (
                capture_oasdiff_compatibility_evidence,
            )

            await capture_oasdiff_compatibility_evidence(
                base_document=run.base_spec,
                head_document=run.head_spec,
                version_record_id=str(version["id"]),
                base_revision_id=str(run.base_version["id"]),
                head_revision_id=str(version["id"]),
            )
        except Exception:  # noqa: BLE001
            pass


def _finish_lint_report(run: _ScoredRevision) -> LintReportResponse:
    """Pin the guide revision, store a base-less report on the revision, and shape the response.

    Synchronous and blocking (DB reads and writes): :func:`_lint_revision` runs it in a worker
    thread.

    Args:
        run: The scored revision.

    Returns:
        The fresh report.
    """
    version = run.version
    tenant_id = run.tenant_id
    result = run.result
    guide = run.guide
    resolved_base_id = run.resolved_base_id
    captured = run.captured
    findings_out = [
        LintFindingOut(
            id=f.id,
            path=f.path,
            category=f.category,
            rule=f.rule,
            severity=f.severity,
            message=f.message,
        )
        for f in result.findings
    ]

    # GOV-1.6: pin the report to the immutable revision of the guide that scored it, so
    # the result stays explainable after the guide is edited.
    guide_revision_id = pin_guide_revision_id(guide, tenant_id)

    # #5259: a base-less report is the revision's authoritative report — store it on the
    # version record (with the content fingerprint) so later reads come from the record.
    # Best-effort; a failed write leaves the previously captured values in place.
    if resolved_base_id is None and persist_version_lint_report(
        str(version["id"]),
        tenant_id,
        result,
        run.head_spec,
        guide=guide,
        guide_revision_id=guide_revision_id,
    ):
        captured = {
            "quality_score": result.score,
            "quality_grade": result.grade,
            "quality_report_fingerprint": result.report_fingerprint,
        }

    # MFI-4.4: surface the captured score alongside the live recompute. When the captured
    # fingerprint differs from this live report's, the stored score is stale. A base-revision
    # comparison folds in extra findings, so its fingerprint legitimately differs from the
    # (base-less) captured one — never flag staleness in that case.
    captured_fingerprint = captured.get("quality_report_fingerprint")
    score_is_stale = (
        resolved_base_id is None
        and captured_fingerprint is not None
        and captured_fingerprint != result.report_fingerprint
    )

    axis_report = result.report_dict()
    if resolved_base_id:
        axis_report["base_revision_id"] = resolved_base_id
    if run.compatibility_overall:
        axis_report["compatibility_overall"] = run.compatibility_overall
    axis_eval = catalog_axis_evaluation(axis_report).as_dict()

    return LintReportResponse(
        project_id=run.project_id,
        version_record_id=version["id"],
        version_id=version["version_id"],
        score=result.score,
        grade=result.grade,
        findings=findings_out,
        rule_hits=dict(result.rule_hits),
        severity_counts=dict(result.severity_counts),
        categories=[
            LintCategoryScoreOut(name=c.name, score=c.score) for c in result.categories
        ],
        report_fingerprint=result.report_fingerprint,
        base_revision_id=resolved_base_id,
        compatibility_overall=run.compatibility_overall,
        captured_score=captured.get("quality_score"),
        captured_grade=captured.get("quality_grade"),
        captured_report_fingerprint=captured_fingerprint,
        score_is_stale=score_is_stale,
        guide_id=guide.guide_id,
        guide_name=guide.name,
        guide_source=guide.source,
        guide_revision_id=guide_revision_id,
        **lint_axis_fields_from_evaluation(axis_eval),
        **security_headline_fields(axis_eval),
    )
