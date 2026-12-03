"""The Contracts report of the schema validate route — SCT-9.3 (#7478).

``POST /v1/tenants/{tenant}/schemas/{ref}/validate`` answers whether a payload satisfies a schema
(IXH-5.1, :mod:`app.schema_instance_service`). With ``profile``, ``mode`` or ``ignore`` it answers
the way a contract check does as well: this module adds ``report``, judged by the engine of SCT-9.2
(:class:`app.contract_check_schema.SchemaChecker`, :func:`app.contract_check_policy.judge_schema`).

* ``report`` is one entry of an ``apiome.contract.check-report/v1`` document, with ``kind: schema``
  and ``target`` in place of an operation (:func:`schema_entry`). :func:`schema_report` wraps it into
  a whole document, which :func:`app.contract_check_report.render_report` writes as JUnit, Markdown
  or SARIF.
* The workspace's ignore rules apply after the request's own, as in every contract check.
* A payload or a schema that could not be checked is ``unchecked`` with the reason, never passed.
* A schema that is not OpenAPI — a registry type, an Avro, Protobuf, GraphQL or XSD type — is checked
  by :mod:`app.schema_check_formats` (SCT-9.10), in the way that loses nothing of what its author
  wrote. Where part of such a schema constrained nothing, the payload is ``unchecked``, not passed.

With ``detect`` (SCT-9.12) no schema is named: :mod:`app.schema_detect` tries them all and ranks them, and the
report is ``unchecked``.

The rest of the response is what it is without a report: plain JSON Schema, whatever the options.
Nothing is stored.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

from starlette.concurrency import run_in_threadpool

from .config import settings
from .contract_check_findings import (
    DEFAULT_PROFILE,
    SEVERITY_ERROR,
    VERDICT_PASSED,
    VERDICT_UNCHECKED,
    VERDICTS,
    Finding,
    Unchecked,
    render_value,
)
from .contract_check_policy import (
    EXPECT_INVALID,
    EXPECT_VALID,
    CheckPolicy,
    ExchangeVerdict,
    PolicyError,
    judge_schema,
    parse_ignore_rules,
)
from .contract_check_response import PROVIDER
from .contract_check_schema import SchemaChecker
from .contract_check_service import CODE_POLICY_INVALID, REPORT_FORMAT, CheckError
from .contract_payload import payload_instance
from .contract_settings_service import with_workspace_ignore
from .contracts_limits import enforce_contract_check_budget
from .openapi_document_walk import is_missing, resolve_pointer
from .schema_check_formats import check_in_format
from .schema_detect import MAX_SUGGESTIONS, detection_reason, read_version_schemas, suggest_schemas
from .schema_instance_service import (
    MEDIA_TYPE_XML,
    RequestFaultError,
    SchemaInstanceValidationRequest,
    SchemaInstanceValidationResponse,
    SchemaSuggestions,
    json_instance,
    not_serviceable,
    resolve_instance_schema,
    validate_resolved_instance,
)
from .schema_reference import ResolvedSchema

__all__ = [
    "KIND_SCHEMA",
    "check_schema_instance",
    "payload_entry",
    "schema_entry",
    "schema_report",
    "spec_fragment",
    "unchecked_payload_entry",
]

#: The ``kind`` of a report entry that checks a payload against a schema.
KIND_SCHEMA = "schema"


def spec_fragment(document: Mapping[str, Any], pointer: str) -> Any:
    """The part of the spec a finding points at, as the app shows it under **Spec expects**.

    Args:
        document: The document the pointer is into.
        pointer: The finding's ``specPointer``.

    Returns:
        The object at the pointer or — for a keyword's own value, or a keyword the document does not
        write — the object that holds it, cut to 200 characters of JSON. ``None`` when the document
        has neither.
    """
    for candidate in (pointer, pointer.rpartition("/")[0]):
        node = resolve_pointer(document, candidate)
        if candidate and not is_missing(node) and isinstance(node, Mapping):
            return render_value(node)
    return None


def _counts(findings: List[Finding]) -> Dict[str, Any]:
    """How many findings an entry has.

    Args:
        findings: The judged findings.

    Returns:
        ``findings`` (all of them), ``errors``, ``warnings`` and ``info`` (those that count),
        ``ignored``, and ``byCode``: ``code``, ``count``, ``errors`` and ``ignored`` per rule code,
        as the summary of a check report has it.
    """
    counting = [finding.severity for finding in findings if finding.ignored is None]
    by_code: Dict[str, Dict[str, Any]] = {}
    for finding in findings:
        row = by_code.setdefault(finding.code, {"code": finding.code, "count": 0, "errors": 0, "ignored": 0})
        row["count"] += 1
        if finding.ignored is not None:
            row["ignored"] += 1
        elif finding.severity == SEVERITY_ERROR:
            row["errors"] += 1
    return {
        "findings": len(findings),
        "errors": counting.count(SEVERITY_ERROR),
        "warnings": counting.count("warning"),
        "info": counting.count("info"),
        "ignored": len(findings) - len(counting),
        "byCode": [by_code[code] for code in sorted(by_code)],
    }


def schema_entry(
    verdict: ExchangeVerdict,
    *,
    mode: str,
    target: Mapping[str, Any],
    document: Optional[Mapping[str, Any]] = None,
    index: int = 0,
) -> Dict[str, Any]:
    """The report entry of one payload checked against a schema.

    Args:
        verdict: The judged check.
        mode: The reading used.
        target: The schema: ``name`` (or ``None``) and ``pointer``.
        document: The OpenAPI document findings point into, for their ``specFragment``.
        index: The payload's 0-based position in the report.

    Returns:
        The entry. ``verdict``, ``expect``, ``profile``, ``findings``, ``unchecked``,
        ``expiredIgnores`` and ``reason`` are those of an exchange's entry.
    """
    entry: Dict[str, Any] = {"index": index, "kind": KIND_SCHEMA, "target": dict(target), "mode": mode}
    entry.update(verdict.to_dict())
    for finding in entry["findings"] if document is not None else []:
        fragment = spec_fragment(document or {}, finding["specPointer"])
        if fragment is not None:
            finding["specFragment"] = fragment
    entry["counts"] = _counts(verdict.findings)
    return entry


def unchecked_payload_entry(
    payload: Mapping[str, Any], reason: str, *, policy: CheckPolicy, mode: str, index: int = 0
) -> Dict[str, Any]:
    """The report entry of a payload document that could not be checked.

    Args:
        payload: The canonical payload document (:func:`app.contract_payload.parse_payload`).
        reason: One sentence saying why.
        policy: The policy of the check.
        mode: The reading.
        index: The payload's 0-based position in the report.

    Returns:
        The ``unchecked`` entry; ``target`` is the name or pointer the document holds.
    """
    schema = str(payload.get("schema") or "")
    pointer = schema.startswith("/")
    verdict = ExchangeVerdict(
        verdict=VERDICT_UNCHECKED,
        expect=EXPECT_INVALID if payload.get("expect") == EXPECT_INVALID else EXPECT_VALID,
        profile=policy.profile,
        findings=[],
        unchecked=[Unchecked("body", "", reason)],
        expired_ignores=[],
        rejected_by=[],
        reason=reason,
    )
    target = {"name": None if pointer else schema, "pointer": schema if pointer else None}
    return schema_entry(verdict, mode=mode, target=target, index=index)


def payload_entry(
    checker: SchemaChecker,
    document: Mapping[str, Any],
    payload: Mapping[str, Any],
    *,
    policy: CheckPolicy,
    mode: str,
    today: Optional[date] = None,
    index: int = 0,
) -> Dict[str, Any]:
    """Check one payload document and build its report entry.

    A saved run (SCT-9.6) and a check of a contract file's schema cases (SCT-9.7) both judge with
    this, so they agree.

    Args:
        checker: The checker of ``document``'s schemas.
        document: The OpenAPI document.
        payload: The canonical payload document (:func:`app.contract_payload.parse_payload`).
        policy: The profile and ignore rules.
        mode: The reading.
        today: The day of the check, for ignore-rule expiry (default: today in UTC).
        index: The payload's 0-based position in the report.

    Returns:
        The entry (:func:`schema_entry`). A schema the document does not have **fails** with
        ``payload.target``; a body that is not JSON is ``unchecked``.
    """
    instance, problem = payload_instance(payload.get("body") or {})
    if problem is not None:
        return unchecked_payload_entry(payload, problem, policy=policy, mode=mode, index=index)
    check = checker.check(str(payload.get("schema") or ""), instance, mode=mode)
    verdict = judge_schema(check, policy, expect=str(payload.get("expect") or EXPECT_VALID), today=today)
    target = {"name": check.schema.name, "pointer": check.schema.pointer}
    return schema_entry(verdict, mode=mode, target=target, document=document, index=index)


def schema_report(
    schema_ref: str,
    entry: Mapping[str, Any],
    coordinates: Mapping[str, Any],
    policy: CheckPolicy,
    *,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Wrap one schema entry into an ``apiome.contract.check-report/v1`` document, to render it.

    Args:
        schema_ref: The reference as requested.
        entry: The entry (:func:`schema_entry`).
        coordinates: What the reference resolved to.
        policy: The policy the entry was judged under.
        today: The day of the check (default: today in UTC).

    Returns:
        The report. It has no ``coverage``: a payload reaches no operation.
    """
    day = today or datetime.now(timezone.utc).date()
    return {
        "format": REPORT_FORMAT,
        "spec": {
            "ref": schema_ref,
            "kind": coordinates.get("kind"),
            "artifactId": coordinates.get("artifact_id"),
            "artifactSlug": coordinates.get("artifact_slug"),
            "revisionId": coordinates.get("revision_id"),
            "versionLabel": coordinates.get("version_label"),
        },
        "profile": policy.profile,
        "mode": entry["mode"],
        "verdict": entry["verdict"],
        "summary": {
            "exchanges": 1,
            "byVerdict": {name: int(name == entry["verdict"]) for name in VERDICTS},
            "byCode": entry["counts"]["byCode"],
        },
        "expiredIgnores": [rule.to_dict() for rule in policy.expired_rules(day)],
        "exchanges": [entry],
    }


def _policy(request: SchemaInstanceValidationRequest) -> CheckPolicy:
    """The request's strictness profile and ignore rules.

    Args:
        request: The request.

    Returns:
        The policy.

    Raises:
        CheckError: 422 ``contracts-check-policy-invalid`` naming the ignore rule to fix.
    """
    try:
        return CheckPolicy(profile=request.profile or DEFAULT_PROFILE, ignore=parse_ignore_rules(request.ignore))
    except PolicyError as exc:
        raise CheckError(422, CODE_POLICY_INVALID, str(exc)) from exc


def _why_unchecked(
    request: SchemaInstanceValidationRequest,
    resolved: ResolvedSchema,
    response: SchemaInstanceValidationResponse,
) -> Optional[str]:
    """Why a payload cannot be judged by the contract rules.

    Args:
        request: The request.
        resolved: The schema.
        response: The validate route's own answer.

    Returns:
        One sentence, or ``None`` when it can be.
    """
    if not response.ok:
        return response.error.message if response.error is not None else "The payload could not be read."
    return None


def _unchecked_entry(reason: str, target: Mapping[str, Any], policy: CheckPolicy, mode: str) -> Dict[str, Any]:
    """The entry of a payload nothing was checked of.

    Args:
        reason: One sentence saying why.
        target: The schema: ``name`` and ``pointer``, each ``None`` when unknown.
        policy: The policy of the check.
        mode: The reading.

    Returns:
        The ``unchecked`` entry.
    """
    verdict = ExchangeVerdict(
        verdict=VERDICT_UNCHECKED,
        expect=EXPECT_VALID,
        profile=policy.profile,
        findings=[],
        unchecked=[Unchecked("body", "", reason)],
        expired_ignores=[],
        rejected_by=[],
        reason=reason,
    )
    return schema_entry(verdict, mode=mode, target=target)


def _entry(
    request: SchemaInstanceValidationRequest,
    resolved: ResolvedSchema,
    response: SchemaInstanceValidationResponse,
    policy: CheckPolicy,
) -> Dict[str, Any]:
    """Check the payload and build its entry.

    Args:
        request: The request.
        resolved: The schema.
        response: The validate route's own answer.
        policy: The policy, workspace rules included.

    Returns:
        The entry.
    """
    mode = request.mode or PROVIDER
    reason = _why_unchecked(request, resolved, response)
    xml = request.media_type == MEDIA_TYPE_XML
    document = None if xml else resolved.spec_document
    pointer = resolved.coordinates.get("schema_pointer")
    instance: Any = None
    if reason is None and not xml:
        try:
            instance = json_instance(request)
        except RequestFaultError as fault:  # pragma: no cover - the response would have said ok: false
            reason = str(fault)
    if reason is None and document is None:
        return _format_entry(resolved, instance, response if xml else None, policy, mode)
    if reason is not None or document is None:
        why = reason or "The payload could not be checked."
        name = resolved.coordinates.get("type_name") or resolved.coordinates.get("name")
        return _unchecked_entry(why, {"name": name, "pointer": pointer}, policy, mode)
    check = SchemaChecker(document).check(f"{resolved.pointer_prefix}{pointer}", instance, mode=mode)
    name = check.schema.name
    if name is None and resolved.pointer_prefix:
        name = resolved.coordinates.get("type_name")
    target = {"name": name, "pointer": check.schema.pointer}
    entry = schema_entry(judge_schema(check, policy), mode=mode, target=target, document=document)
    return _in_file(entry, resolved.pointer_prefix) if resolved.pointer_prefix else entry


def _format_entry(
    resolved: ResolvedSchema,
    instance: Any,
    xml: Optional[SchemaInstanceValidationResponse],
    policy: CheckPolicy,
    mode: str,
) -> Dict[str, Any]:
    """Check a payload against a schema that is not OpenAPI and build its entry — SCT-9.10 (#7485).

    Args:
        resolved: The schema.
        instance: The parsed JSON payload (not read for an XML one).
        xml: For an XML payload, the validate route's own answer.
        policy: The policy, workspace rules included.
        mode: The reading.

    Returns:
        The entry. When a part of the schema constrained nothing and no rule failed, the verdict is
        ``unchecked`` with that part as the reason: an unconstrained value never reads as passed.
    """
    found = check_in_format(resolved, instance, mode=mode, xml=xml)
    verdict = judge_schema(found.check, policy)
    if found.held_back is not None and verdict.verdict == VERDICT_PASSED:
        verdict = replace(verdict, verdict=VERDICT_UNCHECKED, reason=found.held_back)
    target = {"name": found.check.schema.name, "pointer": found.check.schema.pointer}
    entry = schema_entry(verdict, mode=mode, target=target, document=found.document)
    return _in_file(entry, found.prefix) if found.prefix else entry


def _in_file(entry: Dict[str, Any], prefix: str) -> Dict[str, Any]:
    """Tell an entry's pointers in the JSON Schema file it was checked against (SCT-9.4).

    Args:
        entry: The entry.
        prefix: Where the file starts in the document that was checked
            (:attr:`app.schema_reference.ResolvedSchema.pointer_prefix`).

    Returns:
        ``entry``, changed in place. A pointer into another file the schema reaches is kept: it starts
        with ``/components/schemas/`` and that file's path.
    """

    def told(pointer: Any) -> Any:
        """A pointer, without the prefix when it is inside the file."""
        inside = isinstance(pointer, str) and (pointer == prefix or pointer.startswith(f"{prefix}/"))
        return pointer[len(prefix) :] if inside else pointer

    entry["target"]["pointer"] = told(entry["target"]["pointer"])
    for item in [*entry["findings"], *entry["unchecked"]]:
        if "specPointer" in item:
            item["specPointer"] = told(item["specPointer"])
    return entry


def _detect(
    schema_ref: str,
    request: SchemaInstanceValidationRequest,
    policy: CheckPolicy,
    *,
    tenant_id: str,
    database: Any,
) -> Tuple[SchemaInstanceValidationResponse, Dict[str, Any]]:
    """Answer a ``detect`` request — SCT-9.12 (#7487).

    Args:
        schema_ref: The reference from the URL path: a whole version, or ``local``.
        request: The request.
        policy: The request's policy; the workspace's ignore rules are added.
        tenant_id: The caller's tenant.
        database: The database layer.

    Returns:
        The response, with ``suggestions`` and an ``unchecked`` ``report``, and that report as a whole
        document. A payload that cannot be read is ``ok: false`` and has no ``suggestions``.

    Raises:
        SchemaReferenceError: As :func:`app.schema_detect.read_version_schemas`.
        CheckError: As :func:`app.schema_detect.suggest_schemas`.
    """
    schemas = read_version_schemas(schema_ref, request, tenant_id=tenant_id)
    policy = with_workspace_ignore(policy, database.execute_query, tenant_id)
    mode = request.mode or PROVIDER
    try:
        if request.media_type == MEDIA_TYPE_XML:
            raise RequestFaultError("FORMAT_MISMATCH", "`detect` reads JSON payloads; an XML one names its own schema.")
        instance = json_instance(request)
    except RequestFaultError as fault:
        response = not_serviceable(schema_ref, request, schemas.source, fault.code, str(fault))
        reason = response.error.message if response.error is not None else str(fault)
    else:
        found = suggest_schemas(
            schemas,
            schema_ref,
            instance,
            policy=policy,
            mode=mode,
            time_budget_seconds=settings.contracts_check_time_budget_seconds,
        )
        reason = detection_reason(found)
        response = SchemaInstanceValidationResponse(
            ok=True,
            validated=False,
            schema_ref=schema_ref,
            media_type=request.media_type,
            source=schemas.source,
            suggestions=SchemaSuggestions(tried=len(found), schemas=found[:MAX_SUGGESTIONS]),
        )
    response.report = _unchecked_entry(reason, {"name": None, "pointer": None}, policy, mode)
    return response, schema_report(schema_ref, response.report, schemas.source.coordinates, policy)


async def check_schema_instance(
    schema_ref: str,
    request: SchemaInstanceValidationRequest,
    *,
    tenant_id: str,
    database: Any,
) -> Tuple[SchemaInstanceValidationResponse, Optional[Dict[str, Any]]]:
    """Validate a payload, and report on it as a contract check when the request asks for that.

    Args:
        schema_ref: The reference from the URL path.
        request: The payload and options.
        tenant_id: The caller's authenticated tenant; every lookup is scoped to it.
        database: The database layer, for the workspace's ignore rules.

    Returns:
        The response — with ``report`` when the request has ``profile``, ``mode``, ``ignore`` or ``detect`` — and
        the same report as a whole document, for rendering (``None`` without one).

    Raises:
        SchemaReferenceError: As :func:`app.schema_instance_service.validate_schema_instance`.
        CheckError: 422 ``contracts-check-policy-invalid`` for an ignore rule that cannot be used; 413
            or 422 for a ``spec_document`` that is too large or cannot be read; 413 when ``detect`` does not
            try every schema in time.
        HTTPException: 429 when a request with a ``spec_document`` or ``detect`` is over the workspace's check
            budget.
    """
    policy = _policy(request) if request.wants_report else None
    if request.detect and policy is not None:
        # One request checks the payload against a whole version, so it counts as a check does.
        enforce_contract_check_budget(tenant_id, "check")
        return await run_in_threadpool(
            _detect, schema_ref, request, policy, tenant_id=tenant_id, database=database
        )
    if request.spec_document is not None:
        # Reading a sent document costs what a check of one costs, so it counts as one (SCT-5.7).
        enforce_contract_check_budget(tenant_id, "check")
        resolved = await run_in_threadpool(resolve_instance_schema, schema_ref, request, tenant_id=tenant_id)
    else:
        resolved = resolve_instance_schema(schema_ref, request, tenant_id=tenant_id)
    response = await validate_resolved_instance(schema_ref, request, resolved)
    if policy is None:
        return response, None
    policy = await run_in_threadpool(with_workspace_ignore, policy, database.execute_query, tenant_id)
    response.report = await run_in_threadpool(_entry, request, resolved, response, policy)
    return response, schema_report(schema_ref, response.report, resolved.coordinates, policy)
