"""The agreement content model — CAG-1.1 (#6975)."""

from __future__ import annotations

from typing import Any, Dict

import pytest
from pydantic import ValidationError

from app.agreement_model import (
    TRANSITIONS,
    AgreementContent,
    DataRetentionTerm,
    LatencyTerm,
    RateLimitTerm,
    UptimeTerm,
    content_hash,
)


def _body(**overrides: Any) -> Dict[str, Any]:
    """A valid agreement body with ``overrides`` applied."""
    body: Dict[str, Any] = {
        "title": "Orders API SLA",
        "parties": [
            {"name": "Acme", "role": "provider"},
            {"name": "Globex", "role": "consumer"},
        ],
        "terms": [
            {"type": "uptime", "target_percent": 99.9},
            {"type": "latency", "percentile": "p95", "threshold_ms": 300},
            {"type": "rate_limit", "requests": 1000, "per": "minute"},
            {"type": "data_retention", "max_days": 30},
        ],
        "effective_start": "2027-01-01",
        "effective_end": "2027-12-31",
    }
    body.update(overrides)
    return body


def test_each_term_type_parses_to_its_model() -> None:
    content = AgreementContent.model_validate(_body())
    assert [type(term) for term in content.terms] == [UptimeTerm, LatencyTerm, RateLimitTerm, DataRetentionTerm]
    assert content.terms[0].window == "monthly"
    assert content.terms[3].delete_on_termination is True


@pytest.mark.parametrize(
    "term",
    [
        {"type": "throughput", "value": 1},
        {"type": "uptime", "target_percent": 101},
        {"type": "uptime", "target_percent": 0},
        {"type": "latency", "percentile": "p75", "threshold_ms": 10},
        {"type": "latency", "percentile": "p99", "threshold_ms": 0},
        {"type": "rate_limit", "requests": 10, "per": "week"},
        {"type": "data_retention", "max_days": -1},
        {"type": "uptime", "target_percent": 99, "extra": True},
        {"target_percent": 99},
    ],
)
def test_a_bad_term_is_refused(term: Dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgreementContent.model_validate(_body(terms=[term]))


def test_more_than_two_parties_with_observers_are_allowed() -> None:
    content = AgreementContent.model_validate(
        _body(
            parties=[
                {"name": "Acme", "role": "provider"},
                {"name": "Globex", "role": "consumer"},
                {"name": "Initech", "role": "consumer"},
                {"name": "Auditor LLP", "role": "observer", "metadata": {"contact": "audit@example.com"}},
            ]
        )
    )
    assert [party.role for party in content.parties] == ["provider", "consumer", "consumer", "observer"]


@pytest.mark.parametrize(
    "parties, message",
    [
        ([{"name": "Acme", "role": "provider"}, {"name": "Auditor", "role": "observer"}], "provider and one consumer"),
        ([{"name": "Acme", "role": "consumer"}, {"name": "Globex", "role": "consumer"}], "provider and one consumer"),
        ([{"name": "Acme", "role": "provider"}, {"name": "acme", "role": "consumer"}], "unique"),
        ([{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "partner"}], "role"),
        ([{"name": "Acme", "role": "provider"}], "at least 2"),
    ],
)
def test_bad_parties_are_refused(parties: Any, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        AgreementContent.model_validate(_body(parties=parties))


def test_dates_must_be_in_order_and_the_title_not_blank() -> None:
    with pytest.raises(ValidationError, match="effective_end"):
        AgreementContent.model_validate(_body(effective_start="2027-02-01", effective_end="2027-01-31"))
    with pytest.raises(ValidationError, match="blank"):
        AgreementContent.model_validate(_body(title="   "))


def test_term_ids_are_unique() -> None:
    terms = [
        {"type": "uptime", "id": "sla-1", "target_percent": 99},
        {"type": "latency", "id": "sla-1", "percentile": "p50", "threshold_ms": 50},
    ]
    with pytest.raises(ValidationError, match="term ids"):
        AgreementContent.model_validate(_body(terms=terms))


def test_snapshot_is_json_ready_and_the_hash_is_stable() -> None:
    content = AgreementContent.model_validate(_body())
    snap = content.snapshot()
    assert snap["effective_start"] == "2027-01-01"
    assert snap["renewal_date"] is None
    assert snap["terms"][0] == {"type": "uptime", "target_percent": 99.9, "window": "monthly"}
    first = content_hash(snap)
    assert len(first) == 64 and first == content_hash(AgreementContent.model_validate(_body()).snapshot())
    assert first != content_hash(AgreementContent.model_validate(_body(title="Other")).snapshot())


def test_the_transition_table_is_the_issue_lifecycle() -> None:
    assert TRANSITIONS == {
        "submit": ("draft", "in_review"),
        "activate": ("in_review", "active"),
        "terminate": ("active", "terminated"),
    }
