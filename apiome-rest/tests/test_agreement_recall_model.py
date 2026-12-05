"""The pure rules of consent revocation and data recall — CAG-2.5 (#6985)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.agreement_consent_model import ConsentRevokeBody
from app.agreement_recall_model import (
    DEFAULT_DEADLINE_DAYS,
    MAX_DEADLINE_DAYS,
    RecallAcknowledgeBody,
    RecallDeletionBody,
    consumer_parties,
    is_recall_term,
    match_consumer_party,
    move_action,
    move_reason,
    recall_status,
    recall_term_id,
    settled_status,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
PARTIES = [
    {"name": "Acme", "role": "provider"},
    {"name": "Globex", "role": "consumer"},
    {"name": "Initech", "role": "consumer"},
    {"name": "Auditor", "role": "observer"},
]


# ----------------------------------------------------------------------------------- the bodies


def test_a_revocation_needs_a_reason_and_defaults_to_a_30_day_deadline() -> None:
    body = ConsentRevokeBody(reason="  Withdrawn  ")
    assert body.reason == "Withdrawn" and body.recall_deadline_days == DEFAULT_DEADLINE_DAYS == 30
    assert ConsentRevokeBody(reason="x", recall_deadline_days=MAX_DEADLINE_DAYS).recall_deadline_days == 365
    for bad in (
        {"reason": "   "},
        {"reason": "x", "recall_deadline_days": 0},
        {"reason": "x", "recall_deadline_days": 366},
    ):
        with pytest.raises(ValidationError):
            ConsentRevokeBody(**bad)


def test_a_step_names_a_party_and_trims_its_note() -> None:
    body = RecallAcknowledgeBody(party=" Globex ", note="   ")
    assert (body.party, body.note) == ("Globex", None)
    with pytest.raises(ValidationError):
        RecallAcknowledgeBody(party="  ")
    with pytest.raises(ValidationError):
        RecallAcknowledgeBody(party="Globex", extra="no")


def test_a_deletion_takes_only_an_http_evidence_link() -> None:
    assert (
        RecallDeletionBody(party="Globex", evidence_url=" https://x.example/1 ").evidence_url == "https://x.example/1"
    )
    assert RecallDeletionBody(party="Globex", evidence_url="").evidence_url is None
    for bad in ("ftp://x.example/1", "javascript:alert(1)", "not a url"):
        with pytest.raises(ValidationError):
            RecallDeletionBody(party="Globex", evidence_url=bad)


# ------------------------------------------------------------------------------------ the notice


@pytest.mark.parametrize(
    ("acknowledged", "confirmed", "deadline", "expected"),
    [
        (None, None, NOW + timedelta(days=1), "pending"),
        (NOW, None, NOW + timedelta(days=1), "acknowledged"),
        (None, None, NOW, "overdue"),
        (NOW, None, NOW - timedelta(days=1), "overdue"),
        (NOW, NOW, NOW + timedelta(days=1), "completed"),
        (NOW, NOW + timedelta(days=5), NOW, "completed"),
    ],
)
def test_a_notice_reads_its_status(acknowledged, confirmed, deadline, expected) -> None:
    assert recall_status(acknowledged, confirmed, deadline, NOW) == expected


def test_a_naive_deadline_is_utc() -> None:
    assert recall_status(None, None, (NOW + timedelta(hours=1)).replace(tzinfo=None), NOW) == "pending"


def test_the_breach_of_a_recall_names_the_notice() -> None:
    term = recall_term_id("70000000-0000-4000-8000-000000000001")
    assert term == "consent-recall/70000000-0000-4000-8000-000000000001" and len(term) <= 100
    assert is_recall_term(term)
    assert not is_recall_term("term-1") and not is_recall_term("data-sharing/x") and not is_recall_term(None)


def test_only_consumer_parties_take_the_steps() -> None:
    assert consumer_parties(PARTIES) == ["Globex", "Initech"]
    assert consumer_parties([]) == []
    assert match_consumer_party(PARTIES, " initech ") == "Initech"
    assert match_consumer_party(PARTIES, "Acme") is None
    assert match_consumer_party(PARTIES, "Auditor") is None


# ------------------------------------------------------------------------------------ the status


@pytest.mark.parametrize(
    ("status", "standing", "expected"),
    [
        ("active", dict(open_breaches=0, suspended=0, shared=2, terms=0), "active"),
        ("active", dict(open_breaches=0, suspended=1, shared=2, terms=0), "partially_active"),
        ("partially_active", dict(open_breaches=0, suspended=0, shared=2, terms=0), "active"),
        ("active", dict(open_breaches=1, suspended=1, shared=2, terms=0), "violated"),
        ("violated", dict(open_breaches=0, suspended=1, shared=2, terms=1), "partially_active"),
        ("violated", dict(open_breaches=0, suspended=0, shared=2, terms=1), "active"),
        # Nothing valid left: every shared class suspended and no clause.
        ("partially_active", dict(open_breaches=0, suspended=2, shared=2, terms=0), "terminated"),
        ("violated", dict(open_breaches=3, suspended=1, shared=1, terms=0), "terminated"),
        # A clause keeps it in effect.
        ("active", dict(open_breaches=0, suspended=2, shared=2, terms=1), "partially_active"),
        # No data sharing: never suspended, never terminated by consent.
        ("active", dict(open_breaches=0, suspended=0, shared=0, terms=0), "active"),
        # Not in effect: unchanged.
        ("draft", dict(open_breaches=1, suspended=1, shared=1, terms=0), "draft"),
        ("expired", dict(open_breaches=0, suspended=1, shared=1, terms=0), "expired"),
        ("terminated", dict(open_breaches=0, suspended=0, shared=1, terms=0), "terminated"),
    ],
)
def test_the_settled_status(status, standing, expected) -> None:
    assert settled_status(status, **standing) == expected


@pytest.mark.parametrize(
    ("before", "after", "action"),
    [
        ("active", "partially_active", "suspend"),
        ("partially_active", "active", "reinstate"),
        ("active", "violated", "violate"),
        ("partially_active", "violated", "violate"),
        ("violated", "active", "restore"),
        ("violated", "partially_active", "restore"),
        ("partially_active", "terminated", "terminate"),
        ("violated", "terminated", "terminate"),
    ],
)
def test_each_move_has_its_event(before, after, action) -> None:
    assert move_action(before, after) == action


def test_each_move_says_why() -> None:
    assert move_reason("suspend", {"suspended": 1}) == "Consent was revoked; 1 shared class suspended."
    assert move_reason("restore", {"suspended": 2}) == "Every breach is resolved; 2 shared classes still suspended."
    assert move_reason("restore", {"suspended": 0}) == "Every breach is resolved."
    assert move_reason("reinstate", {}) == "Every shared class has consent again."
    assert move_reason("violate", {"open_breaches": 2}) == "2 open breaches."
    assert "no clause remains" in move_reason("terminate", {})
