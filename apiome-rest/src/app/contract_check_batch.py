"""Check exchanges and bare payloads in one request — SCT-9.7 (#7482).

``POST …/contracts/check`` takes ``payloads`` beside its exchanges: ``apiome.contract.payload/v1``
documents, each checked against a schema of the version. ``apiome contract test`` sends the schema
cases of a contract file this way, so an API key that may check exchanges may check them too.

:func:`check_batch` checks the exchanges as :func:`app.contract_check_service.check_exchanges` does
and each payload as a saved run does (:func:`app.schema_check_service.payload_entry`). Its report
lists the exchanges first, then the payloads (``kind: schema``), in input order. Payloads count in
the summary's ``byVerdict`` and ``byCode``; they reach no operation, so they are in neither
``byOperation``, ``unresolved`` nor the coverage, as in a run's report.
"""

from __future__ import annotations

import time
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .contract_check_policy import CheckPolicy
from .contract_check_response import PROVIDER
from .contract_check_schema import SchemaChecker
from .contract_check_service import (
    CODE_LIMIT_EXCEEDED,
    CODE_OVER_TIME_BUDGET,
    CheckError,
    CheckSpec,
    check_exchanges,
)
from .contract_exchange import MAX_EXCHANGES
from .contract_run_service import overall_verdict, summary_of
from .schema_check_service import payload_entry

__all__ = ["check_batch"]


def check_batch(
    spec: CheckSpec,
    exchanges: Sequence[Mapping[str, Any]],
    payloads: Sequence[Mapping[str, Any]] = (),
    *,
    policy: CheckPolicy,
    mode: str = PROVIDER,
    base_path: Optional[str] = None,
    time_budget_seconds: Optional[float] = None,
    today: Optional[date] = None,
    clock: Any = time.monotonic,
) -> Dict[str, Any]:
    """Check exchanges and payloads against a spec and build one report.

    Args:
        spec: The spec. With payloads, read it with ``require_operations=False``.
        exchanges: Canonical exchanges (may be empty when there are payloads).
        payloads: Canonical payload documents (:func:`app.contract_payload.parse_payload`).
        policy: The profile and ignore rules.
        mode: ``provider`` or ``consumer``.
        base_path: A base path replacing the spec's servers.
        time_budget_seconds: The wall-clock budget of the whole batch; ``None`` for none.
        today: The day of the check, for ignore-rule expiry (default: today in UTC).
        clock: A monotonic clock (seconds), for tests.

    Returns:
        The ``apiome.contract.check-report/v1`` document.

    Raises:
        CheckError: 413 ``contracts-check-limit-exceeded`` over 5,000 exchanges and payloads
            together; 413 ``contracts-check-over-time-budget`` when the batch is not checked within
            the budget — nothing of it is answered.
    """
    total = len(exchanges) + len(payloads)
    if total > MAX_EXCHANGES:
        raise CheckError(
            413,
            CODE_LIMIT_EXCEEDED,
            f"The batch holds {total:,} exchanges and payloads; at most {MAX_EXCHANGES:,} are checked at once.",
        )
    started = clock()
    report = check_exchanges(
        spec,
        exchanges,
        policy=policy,
        mode=mode,
        base_path=base_path,
        time_budget_seconds=time_budget_seconds,
        today=today,
        clock=clock,
    )
    if not payloads:
        return report
    checker = SchemaChecker(spec.document)
    entries: List[Dict[str, Any]] = list(report["exchanges"])
    for payload in payloads:
        if time_budget_seconds is not None and clock() - started > time_budget_seconds:
            raise CheckError(
                413,
                CODE_OVER_TIME_BUDGET,
                f"The batch was not checked within {time_budget_seconds:g} seconds "
                f"({len(entries):,} of {total:,} exchanges and payloads); nothing is answered. "
                "Split it into smaller batches.",
                checked=len(entries),
                exchanges=total,
            )
        entry = payload_entry(
            checker, spec.document, payload, policy=policy, mode=mode, today=today, index=len(entries)
        )
        named = {"name": payload["name"]} if payload.get("name") else {}
        entries.append({"index": entry["index"], **named, **entry})
    summary = summary_of(entries)
    return {
        **report,
        "verdict": overall_verdict(summary["byVerdict"]),
        "summary": summary,
        "exchanges": entries,
    }
