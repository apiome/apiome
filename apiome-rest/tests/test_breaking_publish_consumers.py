"""The breaking-publish guardrail names consumers and their saved contracts — SCT-7.4 (#7415)."""

from __future__ import annotations

import copy
from typing import Any, Dict, List
from unittest.mock import patch

from app.breaking_publish_guardrail import STATUS_WARNING, assess_breaking_publish
from app.consumer_contract import (
    ConsumerContractOperation,
    ConsumerContractRecord,
    ConsumerContractSurface,
    ConsumerRecord,
    ConsumerSummary,
    SavedContractUse,
)
from app.models import BreakingPublishGuardrailOut
from tests.test_breaking_publish_guardrail import (
    _BASE_SPEC,
    _baseline_row,
    _breaking_head_spec,
    _db_for,
    _head_row,
)

OWNERS = "/paths/~1owners/get"


def _summary(slug: str, path: str, pointer: str, *, contract: bool = True) -> ConsumerSummary:
    consumer = ConsumerRecord(id=slug, tenant_id="t1", project_id="pid-1", slug=slug, name=slug.title())
    record = ConsumerContractRecord(
        id=f"s-{slug}",
        consumer_id=slug,
        revision=1,
        source="contract",
        surface=ConsumerContractSurface(
            operations=[ConsumerContractOperation(method="get", path=path, pointer=pointer)]
        ),
    )
    if not contract:
        return ConsumerSummary(consumer=consumer, contract=record)
    use = SavedContractUse(slug=f"{slug}-contract", name="Its contract", surface=record)
    return ConsumerSummary(consumer=consumer, saved_contracts=[use])


def _assess(summaries: Any, **flags: bool) -> Dict[str, Any]:
    """The payload of a publish that removes ``/owners`` as 1.1.0, with the registry answering ``summaries``."""

    def registry(*_: Any, name_contracts: bool = False, **__: Any) -> List[ConsumerSummary]:
        if isinstance(summaries, Exception):
            raise summaries
        assert name_contracts is flags.get("name_contracts", False)
        return summaries

    with (
        patch("app.breaking_publish_guardrail.db", _db_for(_baseline_row())),
        patch("app.consumer_impact_service.list_consumer_summaries", registry),
        patch("app.consumer_impact_service.broker_backing_for", lambda *a: {}),
    ):
        assessment = assess_breaking_publish(
            tenant_slug="acme",
            tenant_id="t1",
            project_id="pid-1",
            head_version=_head_row(),
            head_spec=_breaking_head_spec(),
            policy="warn",
            openapi_loader=lambda *_a, **_k: copy.deepcopy(_BASE_SPEC),
            **flags,
        )
    assert assessment.status == STATUS_WARNING  # the names never change the verdict
    return BreakingPublishGuardrailOut.model_validate(assessment.as_payload()).model_dump(by_alias=True)


SUMMARIES = [
    _summary("checkout", "/owners", OWNERS),
    _summary("mobile", "/pets", "/paths/~1pets/get"),
    _summary("batch", "/owners", OWNERS, contract=False),
]


def test_the_broken_consumers_and_their_contracts_are_named() -> None:
    payload = _assess(SUMMARIES, name_consumers=True, name_contracts=True)
    assert payload["consumers"] == [
        {"slug": "batch", "name": "Batch", "contracts": []},
        {"slug": "checkout", "name": "Checkout", "contracts": [{"slug": "checkout-contract", "name": "Its contract"}]},
    ]
    (change,) = payload["breakingChanges"]
    assert change["consumers"] == ["batch", "checkout"] and change["contracts"] == ["checkout-contract"]
    assert payload["message"].endswith("Breaks consumer(s): batch; checkout (contract checkout-contract).")


def test_nobody_is_named_unless_the_reader_may_see_consumers() -> None:
    payload = _assess(SUMMARIES, name_contracts=False)
    assert payload["consumers"] is None and "consumers" not in payload["breakingChanges"][0]
    assert "Breaks consumer" not in payload["message"]


def test_no_consumer_broken_is_an_empty_list() -> None:
    payload = _assess([SUMMARIES[1]], name_consumers=True, name_contracts=True)
    assert payload["consumers"] == [] and payload["breakingChanges"][0]["consumers"] == []


def test_an_unreadable_registry_leaves_the_verdict() -> None:
    payload = _assess(RuntimeError("down"), name_consumers=True)
    assert payload["consumers"] is None and payload["breakingCount"] == 1
