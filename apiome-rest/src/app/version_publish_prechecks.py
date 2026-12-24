"""Pre-publish validation shared by POST …/publish (#3212; guide-aware since GOV-1.4)."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional

from fastapi import HTTPException

from .api_check_suite_gate import assess_check_suite_gate
from .approval_publish_gate import assess_approval_gate
from .breaking_publish_guardrail import assess_breaking_publish
from .compatibility_engine import CompatibilityCheckEngine, openapi_for_revision
from .contract_tests_publish_gate import assess_contract_tests_gate, reference_runs
from .database import db
from .maturity_publish_gate import assess_maturity_gate
from .models import VersionPublishRequest
from .pacts_publish_gate import assess_pacts_publish_gate
from .provenance_publish_gate import converted_source_provenance_violation
from .publication_change_report import resolve_baseline_revision_id_for_change_report
from .schema_compatibility import CompatibilityRules
from .verification_policy_routes import decision_payload_for_http
from .verification_policy_store import evaluate_and_record
from .quality_snapshots import SOURCE_PUBLISH
from .version_quality_capture import persist_version_lint_report

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishPrecheckOutcome:
    """What the publish prechecks observed (GOV-1.4, #4430; gate enforced GOV-2.5, #4437).

    Carries the style-guide lint signal computed at publish time so the publish flow can
    surface guide violations and enforce the error-severity gate. All fields are ``None`` when
    the checks were skipped (``skip_publish_checks``) or the lint step faulted.

    Attributes:
        lint_error_count: Number of **error**-severity violations under the resolved style
            guide, or ``None`` when not computed.
        guide_id: The applied guide's id (``None`` for the in-code fallback or when skipped).
        guide_name: The applied guide's display name, when computed.
        severity_counts: Per-severity violation counts when lint succeeded.
        error_findings: Error-severity findings (rule id + location) when lint succeeded.
        verification_decision: ECA-3.1 evidence-backed policy decision when evaluated.
        breaking_publish_guardrail: CTG-3.4 semver guardrail payload when assessed.
        approval_gate: COL-2.3 approval-policy verdict when assessed.
        check_suite_gate: GNC-3.1 API change check suite verdict when assessed.
        owner_gate: CDG-2.5 "require an owner to publish" verdict when assessed.
        maturity_gate: GVM-1.3 required-publish-level verdict when assessed.
        pacts_gate: PFX-7.3 pact verdict (``off`` / ``warn`` / ``block``) when assessed.
        contract_tests_gate: SCT-7.1 saved-contracts verdict (``off`` / ``warn`` / ``block``) when assessed.
    """

    lint_error_count: Optional[int] = None
    guide_id: Optional[str] = None
    guide_name: Optional[str] = None
    severity_counts: Optional[Dict[str, int]] = None
    error_findings: Optional[tuple[Dict[str, str], ...]] = None
    verification_decision: Optional[Dict[str, Any]] = None
    breaking_publish_guardrail: Optional[Dict[str, Any]] = None
    approval_gate: Optional[Dict[str, Any]] = None
    check_suite_gate: Optional[Dict[str, Any]] = None
    owner_gate: Optional[Dict[str, Any]] = None
    maturity_gate: Optional[Dict[str, Any]] = None
    pacts_gate: Optional[Dict[str, Any]] = None
    contract_tests_gate: Optional[Dict[str, Any]] = None


def enforce_publish_prechecks(
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    existing: Dict[str, Any],
    request: VersionPublishRequest,
    pacts_permitted: bool = False,
    contracts_permitted: bool = False,
    consumers_permitted: bool = False,
) -> PublishPrecheckOutcome:
    """
    Ensure draft revisions satisfy publication gates unless ``skip_publish_checks`` is set.

    Since GOV-1.4 the prechecks lint the revision under its resolved style guide
    (project → tenant → default) and report the violation counts on the returned
    :class:`PublishPrecheckOutcome`. Since GOV-2.5 (#4437) **error**-severity violations
    block publish (422) unless ``skip_publish_checks`` is set with a force-publish reason.
    Since ECA-3.1 (#4734) the evidence-backed verification policy is evaluated with
    ``purpose=publish``; when enforcement is ``block`` and the decision fails, publish is
    refused with the same decision payload the dashboard renders.
    Since CTG-3.4 (#4478) the semver guardrail is assessed against the previous *published*
    revision; under the ``block`` policy level a breaking change without a major-version bump
    is refused, and under ``warn`` it is only reported on the outcome.
    Since GNC-3.1 (#4740) a suite policy with ``requiredForPublish`` refuses a draft whose
    current content has no passing API change check suite evaluation.
    Since COL-2.3 (#4519) the tenant's approval policy is applied: a draft that has not
    collected the required review approvals is refused with the same 422 contract.
    Since GVM-1.3 (#5856) the maturity gate runs just before the approval gate: a draft below
    its guide's ``required_publish_level`` is refused with the blockers to its next level.
    Since PFX-7.3 (#6963) the pacts gate runs right after the maturity gate: under the
    ``block`` policy a revision whose Pact can-i-deploy verdict is "not deployable" is refused;
    ``pacts_permitted`` (the caller's ``pacts:view``) lets it read the verdict at all.
    Since SCT-7.1 (#7412) the contract tests gate follows it: under the ``block`` policy a revision
    a bound saved contract fails on is refused; ``contracts_permitted`` is the caller's
    ``contracts:view``.
    Since SCT-7.4 (#7415) the breaking-publish guardrail names the consumers a break touches when
    ``consumers_permitted`` (the caller's ``consumer_contracts:view``), and their saved contracts when
    ``contracts_permitted``.
    Since CDG-2.5 (#5964) the owner gate is applied last: with ``require_owner_to_publish`` on, a
    project with no confirmed owner team is refused with reason ``no-owner``.

    Returns:
        The observed :class:`PublishPrecheckOutcome`.

    Raises:
        HTTPException: 422 for documentation gaps, style-guide errors, a blocking
            verification-policy decision, a blocked breaking publish, a required API change
            check suite that has not passed, a draft below the required maturity level, or
            unmet approvals.
        HTTPException: 409 when compatibility is breaking and ``allow_breaking`` is false.
    """
    if bool(request.skip_publish_checks):
        return PublishPrecheckOutcome()

    version_record_id = str(existing["id"])

    try:
        head_spec = openapi_for_revision(existing, tenant_slug, tenant_id)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Could not build OpenAPI for this revision (schema validation): {exc}",
        ) from exc

    # GOV-1.4 / GOV-2.5: lint the materialized head under the resolved style guide. A lint
    # fault degrades to "no signal" so other gates still run; error-level violations block.
    outcome = PublishPrecheckOutcome()
    resolved_guide = None
    try:
        from .style_guide_engine import guided_lint_openapi_spec

        result, guide = guided_lint_openapi_spec(head_spec, tenant_id, project_id=project_id)
        resolved_guide = guide
        # #5259: publishing is a version change — store the report just computed on the
        # revision (with its content fingerprint) so the versions list and later report
        # opens read it back instead of re-linting. Best-effort; never blocks publish.
        persist_version_lint_report(
            version_record_id, tenant_id, result, head_spec, guide=guide, source=SOURCE_PUBLISH
        )
        error_findings = tuple(
            {
                "rule": str(f.rule),
                "path": str(f.path),
                "message": str(f.message),
            }
            for f in result.findings
            if str(f.severity) == "error"
        )
        outcome = PublishPrecheckOutcome(
            lint_error_count=int(result.severity_counts.get("error", 0)),
            guide_id=guide.guide_id,
            guide_name=guide.name,
            severity_counts=dict(result.severity_counts),
            error_findings=error_findings,
        )
        logger.info(
            "Publish precheck lint for revision %s: %d error-level violation(s) under "
            "style guide %r",
            version_record_id,
            outcome.lint_error_count,
            guide.name,
        )
    except Exception:  # noqa: BLE001 - lint faults must not block publishing
        logger.warning(
            "Publish precheck lint failed for revision %s; continuing without the "
            "style-guide signal",
            version_record_id,
            exc_info=True,
        )

    if outcome.lint_error_count and outcome.lint_error_count > 0:
        guide_label = outcome.guide_name or "style guide"
        first = (outcome.error_findings or ())[0] if outcome.error_findings else None
        first_hint = ""
        if first:
            first_hint = (
                f" (first: rule {first['rule']!r} at {first['path']!r})"
            )
        raise HTTPException(
            status_code=422,
            detail=(
                f"{outcome.lint_error_count} style-guide error violation(s) under "
                f"{guide_label!r}{first_hint}. Fix the violations or force-publish with a "
                "reason."
            ),
        )

    # FMT-8.6: a guide that sets `provenance.inferred-construct-ratio` to error keeps a Project
    # converted from an inferred catalog source (a Postman collection, a route table) from
    # publishing. The OpenAPI document cannot say what was inferred, so the gate reads the
    # source item's model. Never blocks under the default guide (the rule ships at info).
    violation = converted_source_provenance_violation(
        db=db, tenant_id=tenant_id, project_id=project_id, guide=resolved_guide
    )
    if violation is not None:
        guide_label = outcome.guide_name or "style guide"
        source_label = violation.source_item_name or violation.source_item_id
        raise HTTPException(
            status_code=422,
            detail=(
                f"1 style-guide error violation under {guide_label!r} (rule "
                f"{violation.rule!r}): this Project was converted from library item "
                f"{source_label!r}, and {violation.message} Import a declared source or "
                "force-publish with a reason."
            ),
        )

    classes = db.get_classes_for_version(version_record_id)
    missing = [c for c in classes if not str(c.get("description") or "").strip()]
    if missing:
        first = str(missing[0].get("name") or missing[0].get("id") or "?")
        raise HTTPException(
            status_code=422,
            detail=(
                f"{len(missing)} class(es) are missing required descriptions "
                f"(first: {first!r})."
            ),
        )

    baseline_revision_id = resolve_baseline_revision_id_for_change_report(
        project_id=project_id,
        tenant_id=tenant_id,
        candidate_revision_id=version_record_id,
        mode=request.change_report_baseline_mode,
        manual_baseline_revision_id=request.change_report_baseline_revision_id,
    )
    if baseline_revision_id:
        base_row = db.get_version_by_id(str(baseline_revision_id), tenant_id)
        if base_row and base_row.get("published"):
            rules = CompatibilityRules()
            base_spec = openapi_for_revision(base_row, tenant_slug, tenant_id)
            result = CompatibilityCheckEngine.run(base_spec, head_spec, rules)

            if result.overall == "breaking" and not bool(request.allow_breaking):
                proj = db.get_project_core(project_id, tenant_id)
                proj_slug = str((proj or {}).get("slug") or project_id)
                from_label = str(base_row.get("version_id") or baseline_revision_id)
                to_label = str(existing.get("version_id") or version_record_id)
                report_hint = f"/{tenant_slug}/{proj_slug}/changes/{from_label}...{to_label}"

                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Breaking schema changes detected versus the published baseline "
                        f"({from_label} → {to_label}). "
                        "Review the change report or pass allowBreaking=true on the publish "
                        f"request. Change report path: {report_hint}"
                    ),
                )

    outcome = _with_breaking_publish_guardrail(
        outcome,
        tenant_slug=tenant_slug,
        tenant_id=tenant_id,
        project_id=project_id,
        head_version=existing,
        head_spec=head_spec,
        name_consumers=consumers_permitted,
        name_contracts=contracts_permitted,
    )

    outcome = _with_verification_policy(
        outcome,
        tenant_id=tenant_id,
        project_id=project_id,
        version_record_id=version_record_id,
    )

    outcome = _with_check_suite_gate(
        outcome,
        tenant_id=tenant_id,
        project_id=project_id,
        version=existing,
    )

    outcome = _with_maturity_gate(
        outcome,
        tenant_id=tenant_id,
        project_id=project_id,
        version=existing,
    )

    outcome = _with_pacts_gate(
        outcome,
        tenant_id=tenant_id,
        project_id=project_id,
        version=existing,
        pacts_permitted=pacts_permitted,
    )

    outcome = _with_contract_tests_gate(
        outcome,
        tenant_id=tenant_id,
        project_id=project_id,
        version=existing,
        contracts_permitted=contracts_permitted,
    )

    outcome = _with_approval_gate(
        outcome,
        tenant_id=tenant_id,
        project_id=project_id,
        version=existing,
    )

    return _with_owner_gate(outcome, tenant_id=tenant_id, project_id=project_id)


def _with_owner_gate(
    outcome: PublishPrecheckOutcome, *, tenant_id: str, project_id: str
) -> PublishPrecheckOutcome:
    """Attach the CDG-2.5 owner-gate verdict and refuse publish when the project has no owner.

    Runs after the COL-2.3 approval gate. The verdict is always attached — ``disabled`` included —
    so the publish response never implies a check ran that did not.

    Raises:
        HTTPException: 422 with ``reason: no-owner`` when ``require_owner_to_publish`` is on and the
            project has no confirmed owner team.
    """
    from .ownership_policy import assess_owner_gate

    assessment = assess_owner_gate(tenant_id=tenant_id, project_id=project_id)
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Assign or confirm an owner team, turn off "
                    "\"Require an owner to publish\", or force-publish with a reason."
                ),
                "reason": payload["reason"],
                "ownerGate": payload,
            },
        )
    return replace(outcome, owner_gate=payload)


def _with_maturity_gate(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_id: str,
    project_id: str,
    version: Dict[str, Any],
) -> PublishPrecheckOutcome:
    """Attach the GVM-1.3 verdict and refuse publish when the draft is below the required level.

    Runs after every automated gate and before the COL-2.3 approval gate: a level is climbed by
    fixing the specification (or producing the evidence a level asks for), which a publisher
    should do before collecting approvals for a revision they are about to edit.

    Args:
        outcome: The precheck outcome so far.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        version: The candidate revision row.

    Returns:
        ``outcome`` with ``maturity_gate`` set — always a payload, including the ``disabled``
        and ``unavailable`` cases, so a caller can tell "checked and clean" from "not checked".

    Raises:
        HTTPException: 422 when the guide requires a level the draft has not reached.
    """
    assessment = assess_maturity_gate(
        tenant_id=tenant_id, project_id=project_id, version=version
    )
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Clear the blockers, lower the guide's required "
                    "publish level, or force-publish with a reason."
                ),
                "maturityGate": payload,
            },
        )
    return replace(outcome, maturity_gate=payload)


def _with_pacts_gate(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_id: str,
    project_id: str,
    version: Dict[str, Any],
    pacts_permitted: bool,
) -> PublishPrecheckOutcome:
    """Attach the PFX-7.3 verdict and refuse publish when failing pacts block.

    Runs after the maturity gate and before the approval gate, for the same reason as the other
    automated gates: a failing pact is fixed by a provider verification, which a publisher
    should do before collecting approvals.

    Args:
        outcome: The precheck outcome so far.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        version: The candidate revision row.
        pacts_permitted: Whether the caller holds ``pacts:view``.

    Returns:
        ``outcome`` with ``pacts_gate`` set — always a payload, including ``disabled`` and
        ``unavailable``, so a caller can tell "checked and clean" from "not checked".

    Raises:
        HTTPException: 422 when the policy is ``block`` and the verdict is "not deployable".
    """
    assessment = assess_pacts_publish_gate(
        tenant_id=tenant_id,
        project_id=project_id,
        version=version,
        permitted=pacts_permitted,
    )
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Get the pacts verified (a provider "
                    "verification result), relax the pacts publish policy, or "
                    "force-publish with a reason."
                ),
                "pactsPublishGate": payload,
                # Deprecated spelling, kept for one release (SCT-1.1, #7374).
                "contractsPublishGate": payload,
            },
        )
    return replace(outcome, pacts_gate=payload)


def _with_contract_tests_gate(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_id: str,
    project_id: str,
    version: Dict[str, Any],
    contracts_permitted: bool,
) -> PublishPrecheckOutcome:
    """Attach the SCT-7.1 verdict and refuse publish when failing contracts block.

    Runs beside the pacts gate and never merges with it: the two areas are judged, refused and
    audited apart.

    Args:
        outcome: The precheck outcome so far.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        version: The candidate revision row.
        contracts_permitted: Whether the caller holds ``contracts:view``.

    Returns:
        ``outcome`` with ``contract_tests_gate`` set — always a payload, so a caller can tell
        "checked and clean" from "not checked".

    Raises:
        HTTPException: 422 when the policy is ``block`` and a bound contract fails.
    """
    assessment = assess_contract_tests_gate(
        database=db,
        tenant_id=tenant_id,
        project_id=project_id,
        version=version,
        permitted=contracts_permitted,
    )
    reference_runs(db, tenant_id, assessment.run_ids)
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Fix the specification, change the Contracts "
                    "publish policy, or force-publish with a reason."
                ),
                "contractTestsPublishGate": payload,
            },
        )
    return replace(outcome, contract_tests_gate=payload)


def _with_approval_gate(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_id: str,
    project_id: str,
    version: Dict[str, Any],
) -> PublishPrecheckOutcome:
    """Attach the COL-2.3 verdict and refuse publish when the approval policy is unmet.

    Runs last of the gates on purpose: it is the only one whose answer a *person* has to
    change, so a publisher who has already been told about a lint error or a missing major
    bump fixes those first rather than collecting approvals for a revision they are about to
    edit — which would invalidate the approvals anyway.

    Args:
        outcome: The precheck outcome so far.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        version: The candidate revision row.

    Returns:
        ``outcome`` with ``approval_gate`` set — always a payload, including the ``disabled``
        and ``unavailable`` cases, so a caller can tell "checked and clean" from "not checked".

    Raises:
        HTTPException: 422 when the policy is armed and the version does not meet it.
    """
    assessment = assess_approval_gate(
        tenant_id=tenant_id, project_id=project_id, version=version
    )
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Collect the required approvals, relax the "
                    "tenant approval policy, or force-publish with a reason."
                ),
                "approvalGate": payload,
            },
        )
    return replace(outcome, approval_gate=payload)


def _with_check_suite_gate(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_id: str,
    project_id: str,
    version: Dict[str, Any],
) -> PublishPrecheckOutcome:
    """Attach the GNC-3.1 verdict and refuse publish when a required suite has not passed.

    Runs after the automated gates and before the approval gate: its answer changes by fixing the
    specification (or producing the evidence) and re-running the suite, which a publisher should
    do before collecting approvals for a revision they are about to edit.

    Args:
        outcome: The precheck outcome so far.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        version: The candidate revision row.

    Returns:
        ``outcome`` with ``check_suite_gate`` set — always a payload, including the ``disabled``
        and ``unavailable`` cases, so a caller can tell "checked and clean" from "not checked".

    Raises:
        HTTPException: 422 when the suite policy requires a passing evaluation of this content
            and there is none.
    """
    assessment = assess_check_suite_gate(
        tenant_id=tenant_id, project_id=project_id, version=version
    )
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Run the API change check suite for this content "
                    "(POST …/check-suite or `apiome checks run`), relax the check-suite policy, "
                    "or force-publish with a reason."
                ),
                "apiCheckSuiteGate": payload,
            },
        )
    return replace(outcome, check_suite_gate=payload)


def _with_breaking_publish_guardrail(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    head_version: Dict[str, Any],
    head_spec: Dict[str, Any],
    name_consumers: bool = False,
    name_contracts: bool = False,
) -> PublishPrecheckOutcome:
    """Attach the CTG-3.4 assessment and refuse publish when the policy blocks.

    The guardrail runs *after* the ``allow_breaking`` compatibility gate on purpose: a
    publisher who has opted into shipping breaking changes is exactly the one the semver
    guardrail exists for, and that gate would otherwise short-circuit it.

    Args:
        outcome: The precheck outcome so far.
        tenant_slug: Tenant slug, for materializing the baseline OpenAPI.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        head_version: The candidate revision row.
        head_spec: The head OpenAPI the prechecks already built.
        name_consumers: Whether the caller may see the consumers a break touches.
        name_contracts: Whether the caller may see their saved contracts.

    Returns:
        ``outcome`` with ``breaking_publish_guardrail`` set — always a payload, including the
        ``disabled`` / ``unavailable`` cases, so a caller can tell "checked and clean" from
        "not checked".

    Raises:
        HTTPException: 422 when the policy level is ``block`` and the head is breaking
            without a major-version bump.
    """
    assessment = assess_breaking_publish(
        tenant_slug=tenant_slug,
        tenant_id=tenant_id,
        project_id=project_id,
        head_version=head_version,
        head_spec=head_spec,
        openapi_loader=openapi_for_revision,
        name_consumers=name_consumers,
        name_contracts=name_contracts,
    )
    payload = assessment.as_payload()
    if assessment.blocked:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    f"{assessment.message()} Bump the major version, relax the tenant "
                    "breaking-publish policy, or force-publish with a reason."
                ),
                "breakingPublishGuardrail": payload,
            },
        )
    if assessment.triggered:
        logger.info(
            "Breaking-publish guardrail warned on revision %s: %s",
            str(head_version.get("id") or "?"),
            assessment.message(),
        )
    return replace(outcome, breaking_publish_guardrail=payload)


def _with_verification_policy(
    outcome: PublishPrecheckOutcome,
    *,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
) -> PublishPrecheckOutcome:
    """Attach the ECA-3.1 decision and refuse publish when enforcement blocks.

    Args:
        outcome: The lint/compat outcome so far.
        tenant_id: Tenant context.
        project_id: Project of the revision being published.
        version_record_id: Catalog revision id.

    Returns:
        ``outcome`` with ``verification_decision`` set.

    Raises:
        HTTPException: 422 when policy ``enforcement=block`` and the decision failed.
    """
    try:
        decision, evaluation_id = evaluate_and_record(
            tenant_id=tenant_id,
            purpose="publish",
            project_id=project_id,
            version_record_id=version_record_id,
            actor_kind="system",
            actor_label="publish-precheck",
        )
        payload = decision_payload_for_http(decision, evaluation_id)
    except Exception:  # noqa: BLE001 - policy faults must not invent a silent block
        logger.warning(
            "Verification policy evaluate failed for revision %s; continuing without "
            "the ECA-3.1 signal",
            version_record_id,
            exc_info=True,
        )
        return outcome

    enriched = replace(outcome, verification_decision=payload)
    if decision.enforcement == "block" and not decision.passed:
        raise HTTPException(
            status_code=422,
            detail={
                "message": (
                    "Evidence-backed verification policy blocked publish. "
                    "Fix the failed gates, update the policy, or force-publish with a reason."
                ),
                "verificationPolicyDecision": payload,
            },
        )
    return enriched
