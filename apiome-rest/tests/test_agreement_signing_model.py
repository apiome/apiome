"""The signing rules without a database — CAG-1.5 (#6979): the request body and who has signed."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

import pytest
from pydantic import ValidationError

from app.agreement_signing_model import ACKNOWLEDGMENT_TEXT, AgreementSignBody, signature_status

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
PARTIES = [
    {"name": "Acme", "role": "provider"},
    {"name": "Globex", "role": "consumer"},
    {"name": "Auditor", "role": "observer"},
]


def _body(**overrides: Any) -> Dict[str, Any]:
    body = {"party": "Globex", "version": 2, "signer_name": "Ada Lovelace", "acknowledged": True}
    body.update(overrides)
    return body


def _signature(party: str, version: int, **fields: Any) -> Dict[str, Any]:
    return {"party": party, "version": version, "signer_name": "Ada", "signer_title": None, "signed_at": NOW, **fields}


def test_a_signature_block_needs_a_party_a_version_a_name_and_the_acknowledgment() -> None:
    body = AgreementSignBody.model_validate(_body(signer_title="VP Engineering"))
    assert (body.party, body.version, body.signer_name, body.signer_title) == (
        "Globex",
        2,
        "Ada Lovelace",
        "VP Engineering",
    )
    assert AgreementSignBody.model_validate(_body()).signer_title is None
    for missing in ("party", "version", "signer_name", "acknowledged"):
        incomplete = _body()
        del incomplete[missing]
        with pytest.raises(ValidationError):
            AgreementSignBody.model_validate(incomplete)


@pytest.mark.parametrize(
    "overrides",
    [
        {"acknowledged": False},
        {"signer_name": "   "},
        {"signer_name": "x" * 201},
        {"signer_title": "x" * 201},
        {"version": 0},
        {"party": ""},
        {"ip_address": "203.0.113.7"},  # the address is the server's to establish, never the caller's to send
    ],
)
def test_a_bad_signature_block_is_refused(overrides: Dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgreementSignBody.model_validate(_body(**overrides))


def test_the_acknowledgment_must_be_accepted_and_says_so() -> None:
    with pytest.raises(ValidationError) as refused:
        AgreementSignBody.model_validate(_body(acknowledged=False))
    assert "legal acknowledgment must be accepted" in str(refused.value)
    assert "authorized to sign" in ACKNOWLEDGMENT_TEXT and len(ACKNOWLEDGMENT_TEXT) <= 2000


def test_only_providers_and_consumers_are_waited_for() -> None:
    state = signature_status(PARTIES, [], 2)
    assert state == {
        "version": 2,
        "complete": False,
        "missing": ["Acme", "Globex"],
        "parties": [
            {**row, "signed": False, "signer_name": None, "signer_title": None, "signed_at": None}
            for row in (
                {"party": "Acme", "role": "provider", "required": True},
                {"party": "Globex", "role": "consumer", "required": True},
                {"party": "Auditor", "role": "observer", "required": False},
            )
        ],
    }


def test_a_signature_counts_for_its_version_only_and_names_match_loosely() -> None:
    signatures = [
        _signature("Acme", 1),
        _signature(" globex ", 2, signer_name="Bo Chen", signer_title="CTO"),
    ]
    state = signature_status(PARTIES, signatures, 2)
    assert state["missing"] == ["Acme"] and state["complete"] is False
    globex = state["parties"][1]
    assert globex["signed"] is True and (globex["signer_name"], globex["signer_title"]) == ("Bo Chen", "CTO")
    assert globex["signed_at"] == NOW
    assert state["parties"][0]["signed"] is False

    done = signature_status(PARTIES, signatures + [_signature("Acme", 2)], 2)
    assert done["complete"] is True and done["missing"] == []
    # A proposal moved the agreement to version 3: nobody has signed it.
    assert signature_status(PARTIES, signatures + [_signature("Acme", 2)], 3)["missing"] == ["Acme", "Globex"]
