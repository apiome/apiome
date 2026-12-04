"""The agreement content model — CAG-1.1 (#6975); the term shape of CAG-1.2 (#6976)."""

from __future__ import annotations

from typing import Any, Dict

import pytest
from pydantic import ValidationError

from app.agreement_model import (
    TRANSITIONS,
    AgreementContent,
    AgreementPatchBody,
    CreditBreach,
    DataRetentionTerm,
    ErrorRateTerm,
    LatencyTerm,
    NotificationBreach,
    RateLimitTerm,
    TerminationBreach,
    UptimeTerm,
    content_hash,
)


def _term(kind: str, metric: str, target: float, **extra: Any) -> Dict[str, Any]:
    """A valid term of ``kind``: measured monthly, a breach notifies."""
    term: Dict[str, Any] = {
        "type": kind,
        "metric": metric,
        "target": target,
        "window": "monthly",
        "breach_consequence": {"type": "notification"},
    }
    term.update(extra)
    return term


def _body(**overrides: Any) -> Dict[str, Any]:
    """A valid agreement body with ``overrides`` applied."""
    body: Dict[str, Any] = {
        "title": "Orders API SLA",
        "parties": [
            {"name": "Acme", "role": "provider"},
            {"name": "Globex", "role": "consumer"},
        ],
        "terms": [
            _term("uptime", "uptime_percent", 99.9),
            _term("latency", "p95", 300),
            _term("error_rate", "server_error_percent", 0.5),
            _term("rate_limit", "requests_per_minute", 1000),
            _term("data_retention", "retention_days", 30),
        ],
        "effective_start": "2027-01-01",
        "effective_end": "2027-12-31",
    }
    body.update(overrides)
    return body


def test_each_term_type_parses_to_its_model() -> None:
    content = AgreementContent.model_validate(_body())
    assert [type(term) for term in content.terms] == [
        UptimeTerm,
        LatencyTerm,
        ErrorRateTerm,
        RateLimitTerm,
        DataRetentionTerm,
    ]
    assert content.terms[0].window == "monthly"
    assert content.terms[4].delete_on_termination is True


def test_each_breach_consequence_parses_to_its_model() -> None:
    terms = [
        _term("uptime", "uptime_percent", 99.95, breach_consequence={"type": "credit", "credit_percent": 15}),
        _term("uptime", "uptime_percent", 99, id="u2", breach_consequence={"type": "notification"}),
        _term("uptime", "uptime_percent", 98, id="u3", breach_consequence={"type": "termination"}),
    ]
    content = AgreementContent.model_validate(_body(terms=terms))
    kinds = [type(term.breach_consequence) for term in content.terms]
    assert kinds == [CreditBreach, NotificationBreach, TerminationBreach]
    assert content.terms[0].breach_consequence.credit_percent == 15


def test_optional_wording_is_kept_in_the_snapshot() -> None:
    term = _term(
        "uptime",
        "uptime_percent",
        99.95,
        title="Uptime Guarantee",
        exclusions="Scheduled maintenance (up to 4h/month)",
        scope="All endpoints",
    )
    snapshot = AgreementContent.model_validate(_body(terms=[term])).snapshot()
    assert snapshot["terms"] == [{**term, "id": "term-1"}]


@pytest.mark.parametrize(
    "term",
    [
        {"type": "throughput", "metric": "x", "target": 1},
        # Uptime and error rates are percentages.
        _term("uptime", "uptime_percent", 101),
        _term("uptime", "uptime_percent", 0),
        _term("error_rate", "error_percent", 100),
        _term("error_rate", "error_percent", -0.1),
        # A metric of another type.
        _term("uptime", "p95", 99),
        _term("latency", "p75", 10),
        _term("latency", "p99", 0),
        _term("rate_limit", "requests_per_week", 10),
        _term("rate_limit", "requests_per_minute", 10.5),
        _term("data_retention", "retention_days", -1),
        # Windows and consequences.
        _term("uptime", "uptime_percent", 99, window="weekly"),
        _term("uptime", "uptime_percent", 99, breach_consequence={"type": "credit"}),
        _term("uptime", "uptime_percent", 99, breach_consequence={"type": "credit", "credit_percent": 0}),
        _term("uptime", "uptime_percent", 99, breach_consequence={"type": "credit", "credit_percent": 101}),
        _term("uptime", "uptime_percent", 99, breach_consequence={"type": "refund"}),
        _term("uptime", "uptime_percent", 99, breach_consequence={"type": "notification", "credit_percent": 5}),
        # Missing required fields and unknown ones.
        {k: v for k, v in _term("uptime", "uptime_percent", 99).items() if k != "window"},
        {k: v for k, v in _term("uptime", "uptime_percent", 99).items() if k != "breach_consequence"},
        {k: v for k, v in _term("uptime", "uptime_percent", 99).items() if k != "metric"},
        _term("uptime", "uptime_percent", 99, extra=True),
        # The CAG-1.1 shape is gone.
        {"type": "uptime", "target_percent": 99},
    ],
)
def test_a_bad_term_is_refused(term: Dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgreementContent.model_validate(_body(terms=[term]))


def test_a_patch_needs_a_field_and_refuses_null_for_required_ones() -> None:
    assert AgreementPatchBody.model_validate({"terms": []}).model_fields_set == {"terms"}
    assert AgreementPatchBody.model_validate({"description": None}).description is None
    for body in ({}, {"title": None}, {"parties": None}, {"terms": None}, {"status": "active"}):
        with pytest.raises(ValidationError):
            AgreementPatchBody.model_validate(body)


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
        _term("uptime", "uptime_percent", 99, id="sla-1"),
        _term("latency", "p50", 50, id="sla-1"),
    ]
    with pytest.raises(ValidationError, match="term ids"):
        AgreementContent.model_validate(_body(terms=terms))


def test_snapshot_is_json_ready_and_the_hash_is_stable() -> None:
    content = AgreementContent.model_validate(_body())
    snap = content.snapshot()
    assert snap["effective_start"] == "2027-01-01"
    assert snap["renewal_date"] is None
    assert snap["terms"][0] == {**_term("uptime", "uptime_percent", 99.9), "id": "term-1"}
    first = content_hash(snap)
    assert len(first) == 64 and first == content_hash(AgreementContent.model_validate(_body()).snapshot())
    assert first != content_hash(AgreementContent.model_validate(_body(title="Other")).snapshot())


def test_the_transition_table_is_the_issue_lifecycle() -> None:
    assert TRANSITIONS == {
        "submit": ("draft", "in_review"),
        "activate": ("in_review", "active"),
        "terminate": ("active", "terminated"),
    }


def test_terms_without_an_id_get_the_next_free_one() -> None:
    """CAG-1.4: a comment names its clause by id, so every term has one; existing ids are kept."""
    terms = [
        _term("uptime", "uptime_percent", 99.9),
        _term("latency", "p95", 200, id="term-4"),
        _term("error_rate", "error_percent", 1),
        _term("rate_limit", "requests_per_minute", 600, id="throughput"),
    ]
    content = AgreementContent.model_validate(_body(terms=terms))
    assert [term.id for term in content.terms] == ["term-5", "term-4", "term-6", "throughput"]
    # Writing the answer back changes nothing: the ids are stable.
    again = AgreementContent.model_validate(_body(terms=content.snapshot()["terms"]))
    assert again.snapshot() == content.snapshot()
