"""The negotiation rules without a database — CAG-1.4 (#6978).

The request bodies and :func:`app.agreement_negotiation_model.approval_status`, the rule the
activation gate and the approval checklist share.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest
from pydantic import ValidationError

from app.agreement_negotiation_model import (
    AgreementApproveBody,
    AgreementCommentBody,
    AgreementProposeBody,
    approval_status,
    find_party,
    required_parties,
)

PARTIES: List[Dict[str, Any]] = [
    {"name": "Acme", "role": "provider"},
    {"name": "Globex", "role": "consumer"},
    {"name": "Initech", "role": "consumer"},
    {"name": "Auditor", "role": "observer"},
]
PARENT = "7f3f0c06-51a5-4d8c-9d3c-0d0a3e6f1b11"


def _approval(party: str, version: int, **extra: Any) -> Dict[str, Any]:
    return {"party": party, "version": version, "note": None, "actor": "ada@example.com", "at": "t", **extra}


def test_a_comment_is_on_a_clause_the_agreement_or_a_thread() -> None:
    assert AgreementCommentBody(body="Why 99.9?", term_id="term-1").term_id == "term-1"
    assert AgreementCommentBody(body="Looks good").term_id is None
    assert AgreementCommentBody(body="Agreed", parent_id=PARENT).parent_id == PARENT


@pytest.mark.parametrize(
    "body",
    [
        {"body": "   "},
        {"body": ""},
        {"body": "x" * 4001},
        {"body": "ok", "parent_id": "not-a-uuid"},
        {"body": "ok", "parent_id": PARENT, "term_id": "term-1"},
        {"body": "ok", "term_id": ""},
        {"body": "ok", "extra": 1},
    ],
)
def test_a_bad_comment_is_refused(body: Dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgreementCommentBody.model_validate(body)


def test_a_proposal_names_at_least_one_field_to_change() -> None:
    proposal = AgreementProposeBody.model_validate({"title": "Orders API SLA v2", "summary": "Rename"})
    assert proposal.model_fields_set == {"title", "summary"}
    for body in ({}, {"summary": "nothing else"}, {"terms": None}, {"summary": "x" * 1001, "title": "T"}):
        with pytest.raises(ValidationError):
            AgreementProposeBody.model_validate(body)


def test_an_approval_names_a_party_and_may_name_a_version() -> None:
    assert AgreementApproveBody(party="Globex").version is None
    assert AgreementApproveBody(party="Globex", version=3, note="ok").version == 3
    for body in ({}, {"party": ""}, {"party": "Globex", "version": 0}, {"party": "Globex", "who": "me"}):
        with pytest.raises(ValidationError):
            AgreementApproveBody.model_validate(body)


def test_providers_and_consumers_are_required_and_observers_are_not() -> None:
    assert required_parties(PARTIES) == ["Acme", "Globex", "Initech"]
    assert find_party(PARTIES, "  globex ") == PARTIES[1]
    assert find_party(PARTIES, "Nobody") is None


def test_nobody_has_approved_a_new_version() -> None:
    state = approval_status(PARTIES, [], 1)
    assert state["complete"] is False and state["missing"] == ["Acme", "Globex", "Initech"]
    assert [row["approved"] for row in state["parties"]] == [False] * 4
    assert [row["required"] for row in state["parties"]] == [True, True, True, False]


def test_the_checklist_is_about_the_current_version_and_remembers_the_last_one() -> None:
    approvals = [
        _approval("Acme", 2, note="fine"),
        _approval("globex", 1),
        _approval("Globex", 2),
        _approval("Initech", 1),
    ]
    state = approval_status(PARTIES, approvals, 2)
    by_party = {row["party"]: row for row in state["parties"]}
    assert state["version"] == 2 and state["missing"] == ["Initech"] and state["complete"] is False
    assert by_party["Acme"]["approved"] and by_party["Acme"]["note"] == "fine"
    assert by_party["Acme"]["approved_by"] == "ada@example.com"
    assert by_party["Globex"]["approved"] and by_party["Globex"]["last_approved_version"] == 2
    assert not by_party["Initech"]["approved"] and by_party["Initech"]["last_approved_version"] == 1
    assert by_party["Auditor"] == {
        "party": "Auditor",
        "role": "observer",
        "required": False,
        "approved": False,
        "approved_by": None,
        "approved_at": None,
        "note": None,
        "last_approved_version": None,
    }


def test_it_is_complete_only_when_every_required_party_approved_the_same_version() -> None:
    every = [_approval(name, 3) for name in ("Acme", "Globex", "Initech")]
    assert approval_status(PARTIES, every, 3)["complete"] is True
    # The same approvals say nothing about version 4, which a proposal created.
    reset = approval_status(PARTIES, every, 4)
    assert reset["complete"] is False and reset["missing"] == ["Acme", "Globex", "Initech"]
    assert {row["last_approved_version"] for row in reset["parties"] if row["required"]} == {3}
    # Approvals of different versions never add up.
    mixed = [_approval("Acme", 4), _approval("Globex", 3), _approval("Initech", 4)]
    assert approval_status(PARTIES, mixed, 4)["missing"] == ["Globex"]
