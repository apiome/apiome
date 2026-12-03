"""Schema cases from a saved Test bench suite — SCT-9.9 (#7484). Pure.

A Test bench suite (IXH-5.7, :mod:`app.schema_suite_service`) holds payloads and whether each must
validate. ``POST …/cases/from?source=suite`` copies them into **candidate schema cases**
(:func:`candidates_from_suite`) and checks them as a saved run does
(:func:`review_schema_candidates`). The suite is only read: nothing is moved or deleted, and nothing
is saved until the caller sends the candidates it keeps to ``POST …/cases``.

* A payload's name is the case's name. A payload of class ``valid`` is expected to be ``valid``; one of
  any other class (``invalid``, ``adversarial``, ``scale``) ``invalid``, as a suite run reads them.
* A suite is attached to a project or a Catalog item, with or without a schema. A contract checks the
  schemas of its own project's versions, so what is attached to anything else is not brought. It is
  counted by reason (:data:`app.contract_seed.SKIP_REASONS`), never dropped silently.
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .contract_check_policy import CheckPolicy
from .contract_check_response import PROVIDER
from .contract_check_schema import SchemaChecker
from .contract_check_service import CODE_OVER_TIME_BUDGET, CheckError
from .contract_model import KIND_SCHEMA, ContractInvalidError, Redactor, StoredCase, prepare_case
from .contract_payload import FORMAT as PAYLOAD_FORMAT
from .contract_seed import REVIEW_FORMAT, SKIP_REASONS, Candidate, Harvest
from .schema_check_service import payload_entry

__all__ = [
    "SOURCE_SUITE",
    "candidates_from_suite",
    "review_schema_candidates",
    "suite_problem",
]

#: The source's name in ``?source=`` and in the review.
SOURCE_SUITE = "suite"

_MEDIA_XML = "application/xml"

Json = Dict[str, Any]


def suite_problem(suite: Mapping[str, Any], project: Mapping[str, Any]) -> Optional[str]:
    """Why a contract of ``project`` cannot hold any payload of a suite.

    Args:
        suite: The suite's row (``ref_kind``, ``ref_artifact``, ``ref_artifact_id``).
        project: The contract's project (``id`` and ``slug``).

    Returns:
        A :data:`app.contract_seed.SKIP_REASONS` code: ``registry-type`` for a suite on a type of the
        registry, ``other-artifact`` for one on a Catalog item or another project. ``None`` when the
        suite is on the contract's project.
    """
    kind = suite.get("ref_kind")
    if kind == "registry":
        return "registry-type"
    named = {str(value) for value in (project.get("id"), project.get("slug")) if value}
    attached = {str(value) for value in (suite.get("ref_artifact"), suite.get("ref_artifact_id")) if value}
    return None if kind == "project" and named & attached else "other-artifact"


def _refuse_constant(name: str) -> Any:
    """``NaN`` and ``Infinity`` are not JSON, though Python reads them."""
    raise ValueError(f"{name} is not JSON")


def _body(text: str) -> Tuple[Json, bool]:
    """A payload's text as a payload document's body.

    Args:
        text: The payload as the suite keeps it.

    Returns:
        ``({"json": …}, True)``, or ``({"text": …}, False)`` for text that is not JSON, kept as it is.
    """
    try:
        return {"json": json.loads(text, parse_constant=_refuse_constant)}, True
    except (ValueError, RecursionError):
        return {"text": text}, False


def candidates_from_suite(
    suite: Mapping[str, Any],
    payloads: Sequence[Mapping[str, Any]],
    *,
    project: Mapping[str, Any],
    schema: Optional[str],
) -> Harvest:
    """Turn a suite's payloads into candidate schema cases.

    Args:
        suite: The suite's row.
        payloads: Its payload rows, in order.
        project: The contract's project (``id`` and ``slug``).
        schema: The schema the cases name (a component schema's name or a JSON Pointer), or ``None``
            when the suite names none the bound version has and the caller picked none.

    Returns:
        The harvest. What cannot be brought is counted in ``skipped`` and explained in ``notes``.
    """
    name = str(suite.get("name") or "")
    on = "/".join(str(suite[key]) for key in ("ref_kind", "ref_artifact", "ref_type") if suite.get(key))
    harvest = Harvest(source=SOURCE_SUITE, read=len(payloads))
    harvest.notes.append(f"Payloads of the Test bench suite “{name}”, attached to {on}. The suite is not changed.")
    problem = suite_problem(suite, project) or ("no-schema" if schema is None else None)
    if problem is not None:
        harvest.skip(problem, len(payloads))
        return harvest
    not_json = 0
    noted = 0
    for payload in payloads:
        if payload.get("media_type") == _MEDIA_XML:
            harvest.skip("xml")
            continue
        body, is_json = _body(str(payload.get("payload_text") or ""))
        validity = str(payload.get("validity_class") or "valid")
        case = {
            "kind": KIND_SCHEMA,
            "payload": {
                "format": PAYLOAD_FORMAT,
                "name": payload.get("name"),
                "schema": schema,
                "body": body,
                "expect": "valid" if validity == "valid" else "invalid",
            },
        }
        origin = {
            "kind": SOURCE_SUITE,
            "suite": str(suite.get("id")),
            "payload": payload.get("name"),
            "validity_class": validity,
            "synthetic": bool(payload.get("synthetic")),
        }
        if harvest.offer(Candidate(exchange=case, origin=origin)):
            not_json += not is_json
            noted += bool(payload.get("notes"))
    if not_json:
        harvest.notes.append(f"Not JSON, so kept as text: {not_json}. A run leaves such a payload unchecked.")
    if noted:
        harvest.notes.append(f"Payloads with notes: {noted}. A contract case keeps no notes; they stay in the suite.")
    return harvest


def _key(payload: Mapping[str, Any]) -> str:
    """What makes two schema cases the same check: the schema, the body and the expectation."""
    return json.dumps([payload.get("schema"), payload.get("body"), payload.get("expect")], sort_keys=True)


def review_schema_candidates(
    harvest: Harvest,
    *,
    document: Mapping[str, Any],
    redact: Redactor,
    policy: CheckPolicy,
    mode: str = PROVIDER,
    existing: Sequence[Mapping[str, Any]] = (),
    time_budget_seconds: Optional[float] = None,
    clock: Callable[[], float] = time.monotonic,
) -> Json:
    """Redact and check a harvest's schema cases: what a person reviews before saving.

    Args:
        harvest: The candidates (:func:`candidates_from_suite`).
        document: The bound version's OpenAPI document, which need not have operations.
        redact: The SCT-3.7 redactor of the bound version. It runs first: the verdict is the verdict of
            the case as it would be stored.
        policy: The contract's profile and ignore rules.
        mode: The contract's reading.
        existing: The contract's stored cases, to flag a payload it already holds.
        time_budget_seconds: The wall-clock budget; ``None`` for none.
        clock: A monotonic clock (seconds), for tests.

    Returns:
        The review, shaped as :func:`app.contract_seed.review_candidates` returns it. Each candidate's
        ``check`` is a ``kind: schema`` report entry and its ``operation`` is ``None``.

    Raises:
        CheckError: 413 when the payloads are not checked within the budget.
    """
    started = clock()
    skipped = dict(harvest.skipped)
    notes = list(harvest.notes)
    have = {_key(case.get("payload") or {}) for case in existing if case.get("kind") == KIND_SCHEMA}
    checker = SchemaChecker(document)
    by_verdict: Dict[str, int] = {}
    candidates: List[Json] = []
    for position, candidate in enumerate(harvest.candidates):
        if time_budget_seconds is not None and clock() - started > time_budget_seconds:
            raise CheckError(
                413,
                CODE_OVER_TIME_BUDGET,
                f"The suite was not checked within {time_budget_seconds:g} seconds ({position:,} of "
                f"{len(harvest.candidates):,} payloads); nothing is answered. Split the suite.",
                checked=position,
            )
        try:
            case: StoredCase = prepare_case(candidate.exchange, redact=redact, index=position)
        except ContractInvalidError as exc:
            skipped["unstorable"] = skipped.get("unstorable", 0) + 1
            notes.append(f"“{candidate.origin.get('payload')}” could not be stored as a case: {exc}")
            continue
        payload = case.as_payload()
        index = len(candidates)
        entry = payload_entry(checker, document, payload, policy=policy, mode=mode, index=index)
        verdict = str(entry["verdict"])
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
        candidates.append(
            {
                "index": index,
                "case": case.as_input(),
                "redactions": list(case.redactions),
                "verdict": verdict,
                "operation": None,
                "check": entry,
                "calls": candidate.calls,
                "in_contract": _key(payload) in have,
                "origin": candidate.origin,
            }
        )
    return {
        "format": REVIEW_FORMAT,
        "source": harvest.source,
        "reading": {"mode": mode, "contract_mode": mode, "from_field_usage": False},
        "summary": {
            "read": harvest.read,
            "candidates": len(candidates),
            "by_verdict": by_verdict,
            "trimmed": 0,
            "skipped": [
                {"reason": reason, "count": skipped[reason], "message": SKIP_REASONS[reason]}
                for reason in SKIP_REASONS
                if skipped.get(reason)
            ],
        },
        "candidates": candidates,
        "notes": notes,
    }
