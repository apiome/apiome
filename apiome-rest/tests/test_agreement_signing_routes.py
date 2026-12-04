"""The signing routes without a database — CAG-1.5 (#6979).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, that no API key
signs, the signer's address, status codes and error shapes, the audit rows, and the PDF download.
``test_agreement_signing_store_db.py`` runs the real store.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_signing_routes as routes
from app.agreement_negotiation_store import CODE_NOT_IN_REVIEW, CODE_UNKNOWN_PARTY, AgreementNegotiationError
from app.agreement_signing_model import ACKNOWLEDGMENT_TEXT
from app.agreement_signing_store import (
    CODE_ALREADY_SIGNED,
    CODE_PARTY_DOES_NOT_SIGN,
    CODE_SIGNED_DOCUMENT_NOT_FOUND,
)
from app.agreement_store import (
    CODE_APPROVALS_INCOMPLETE,
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
)
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
BASE = f"/v1/tenants/acme/agreements/{ID}"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
SIGN = {"party": "Globex", "version": 2, "signer_name": "Ada Lovelace", "signer_title": "CTO", "acknowledged": True}


def _state(**overrides: Any) -> Dict[str, Any]:
    """A signing state as the store answers it: Globex signed, Acme has not."""
    state = {
        "status": "in_review",
        "version": 2,
        "can_sign": True,
        "approvals_missing": [],
        "complete": False,
        "missing": ["Acme"],
        "parties": [
            {
                "party": "Acme",
                "role": "provider",
                "required": True,
                "signed": False,
                "signer_name": None,
                "signer_title": None,
                "signed_at": None,
            },
            {
                "party": "Globex",
                "role": "consumer",
                "required": True,
                "signed": True,
                "signer_name": "Ada Lovelace",
                "signer_title": "CTO",
                "signed_at": NOW,
            },
        ],
        "signatures": [
            {
                "id": "7f3f0c06-51a5-4d8c-9d3c-0d0a3e6f1b11",
                "party": "Globex",
                "version": 2,
                "signer_name": "Ada Lovelace",
                "signer_title": "CTO",
                "signer": "ada@example.com",
                "signed_at": NOW,
                "ip_address": "203.0.113.7",
                "acknowledgment_text": ACKNOWLEDGMENT_TEXT,
            }
        ],
        "acknowledgment_text": ACKNOWLEDGMENT_TEXT,
        "signed_document": None,
    }
    state.update(overrides)
    return state


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Dict[str, List[Any]]:
    """Grant every permission, stub the database and record permission and audit calls."""
    record: Dict[str, List[Any]] = {"permissions": [], "audit": []}

    def grant(_db: Any, _auth: Any, resource: str, action: str) -> str:
        record["permissions"].append((resource, action))
        return "user-1"

    def audit(_db: Any, _auth: Any, action: str, **kwargs: Any) -> bool:
        record["audit"].append((action, kwargs))
        return True

    def no_sql(*_args: Any) -> Any:
        raise AssertionError("a route test must not reach the database")

    monkeypatch.setattr(routes, "enforce_permission", grant)
    monkeypatch.setattr(routes, "record_agreement_audit", audit)
    monkeypatch.setattr(routes, "db", SimpleNamespace(execute_query=no_sql))
    monkeypatch.setattr(routes.settings, "agreement_signature_trusted_proxy_hops", 1)
    app.dependency_overrides[validate_authentication] = lambda: dict(AUTH)
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


def _capture(monkeypatch: pytest.MonkeyPatch, answer: Dict[str, Any]) -> Dict[str, Any]:
    """Replace the store's sign with one that records what the route passed."""
    seen: Dict[str, Any] = {}

    def sign(_db: Any, tenant_id: str, agreement_id: str, body: Any, *, actor: Any, ip_address: Any):
        seen.update(tenant=tenant_id, id=agreement_id, body=body, actor=actor, ip=ip_address)
        return answer

    monkeypatch.setattr(routes, "sign_agreement", sign)
    return seen


# ------------------------------------------------------------------------------------------ sign


def test_signing_records_who_and_from_where_and_answers_the_checklist(calls, monkeypatch) -> None:
    seen = _capture(monkeypatch, _state())
    response = client.post(f"{BASE}/sign", json=SIGN, headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.7"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "in_review" and body["missing"] == ["Acme"] and body["signed_document"] is None
    assert body["signatures"][0]["ip_address"] == "203.0.113.7"
    assert body["acknowledgment_text"] == ACKNOWLEDGMENT_TEXT

    assert (seen["tenant"], seen["id"], seen["ip"]) == ("tenant-1", ID, "203.0.113.7")
    assert (seen["body"].party, seen["body"].version, seen["body"].signer_title) == ("Globex", 2, "CTO")
    assert (seen["actor"].user_id, seen["actor"].label, seen["actor"].kind) == ("user-1", "ada@example.com", "user")
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.agreement.sign", {"agreement_id": ID, "version": 2, "party": "Globex"})]


def test_the_last_signature_is_audited_as_a_signature_and_an_activation(calls, monkeypatch) -> None:
    document = {"version": 2, "sha256": "ab" * 32, "bytes": 31000, "created_at": NOW}
    _capture(monkeypatch, _state(status="active", can_sign=False, complete=True, missing=[], signed_document=document))
    response = client.post(f"{BASE}/sign", json={**SIGN, "party": " Acme "})
    assert response.status_code == 200, response.text
    assert response.json()["signed_document"]["sha256"] == "ab" * 32
    assert calls["audit"] == [
        ("agreements.agreement.sign", {"agreement_id": ID, "version": 2, "party": "Acme"}),
        (
            "agreements.agreement.activate",
            {"agreement_id": ID, "version": 2, "from_status": "in_review", "to_status": "active"},
        ),
    ]


@pytest.mark.parametrize(
    "hops, header, expected",
    [
        (1, "198.51.100.9, 203.0.113.7", "203.0.113.7"),
        (2, "198.51.100.9, 203.0.113.7", "198.51.100.9"),
        (0, "203.0.113.7", "testclient-peer"),
        (1, None, "testclient-peer"),
        (2, "203.0.113.7", "testclient-peer"),
        (1, "not-an-address", "testclient-peer"),
    ],
)
def test_the_signers_address_is_the_trusted_forwarded_entry_or_the_peer(
    calls, monkeypatch, hops: int, header: Any, expected: str
) -> None:
    """Fewer entries than the trusted hops, or none, fall back to the socket peer (no address under the test client)."""
    monkeypatch.setattr(routes.settings, "agreement_signature_trusted_proxy_hops", hops)
    seen = _capture(monkeypatch, _state())
    headers = {"X-Forwarded-For": header} if header else {}
    assert client.post(f"{BASE}/sign", json=SIGN, headers=headers).status_code == 200
    # The test client's peer is the name "testclient", which is not an address: the fallback is None.
    assert seen["ip"] == (None if expected == "testclient-peer" else expected)


def test_no_api_key_signs(calls, monkeypatch) -> None:
    seen = _capture(monkeypatch, _state())
    app.dependency_overrides[validate_authentication] = lambda: {**AUTH, "auth_method": "api_key", "scopes": ["*"]}
    response = client.post(f"{BASE}/sign", json=SIGN)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "signature_needs_user"
    assert seen == {} and calls["audit"] == []
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]


@pytest.mark.parametrize(
    "body",
    [
        {**SIGN, "acknowledged": False},
        {key: value for key, value in SIGN.items() if key != "acknowledged"},
        {key: value for key, value in SIGN.items() if key != "version"},
        {**SIGN, "signer_name": "  "},
        {**SIGN, "ip_address": "203.0.113.7"},
    ],
)
def test_a_signature_without_the_acknowledgment_or_a_field_is_refused_before_the_store(
    calls, monkeypatch, body: Dict[str, Any]
) -> None:
    seen = _capture(monkeypatch, _state())
    assert client.post(f"{BASE}/sign", json=body).status_code == 422
    assert seen == {} and calls["audit"] == []


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementNotFoundError(), 404, "agreement_not_found"),
        (AgreementConflictError("no", code=CODE_NOT_IN_REVIEW, status="draft"), 409, CODE_NOT_IN_REVIEW),
        (AgreementConflictError("no", code=CODE_ALREADY_SIGNED, status="in_review"), 409, CODE_ALREADY_SIGNED),
        (
            AgreementConflictError(
                "no", code=CODE_APPROVALS_INCOMPLETE, status="in_review", details={"missing": ["Acme"], "version": 2}
            ),
            409,
            CODE_APPROVALS_INCOMPLETE,
        ),
        (AgreementPreconditionError(3), 412, "precondition_failed"),
        (AgreementNegotiationError("no", code=CODE_UNKNOWN_PARTY), 422, CODE_UNKNOWN_PARTY),
        (AgreementNegotiationError("no", code=CODE_PARTY_DOES_NOT_SIGN), 422, CODE_PARTY_DOES_NOT_SIGN),
    ],
)
def test_a_refused_signature_keeps_its_code(calls, monkeypatch, error: Exception, status: int, code: str) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "sign_agreement", refuse)
    response = client.post(f"{BASE}/sign", json=SIGN)
    assert response.status_code == status
    detail = response.json()["detail"]
    assert detail["code"] == code
    if code == CODE_APPROVALS_INCOMPLETE:
        assert detail["missing"] == ["Acme"] and detail["status"] == "in_review"
    if status == 412:
        assert detail["current_version"] == 3
    assert calls["audit"] == []


# ----------------------------------------------------------------------------------------- reads


def test_the_signatures_are_read_with_the_view_permission(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_signatures", lambda _q, _t, _id: _state())
    response = client.get(f"{BASE}/signatures")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["can_sign"] is True and body["version"] == 2
    assert [row["signed"] for row in body["parties"]] == [False, True]
    assert body["signatures"][0]["signer"] == "ada@example.com"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)] and calls["audit"] == []

    def missing(*_args: Any) -> Any:
        raise AgreementNotFoundError()

    monkeypatch.setattr(routes, "read_signatures", missing)
    assert client.get(f"{BASE}/signatures").status_code == 404


def test_the_signed_pdf_downloads_with_its_hash_and_a_safe_name(calls, monkeypatch) -> None:
    document = {
        "title": 'Orders "API" SLA / 2027',
        "version": 2,
        "content": b"%PDF-1.4 signed",
        "sha256": "cd" * 32,
        "created_at": NOW,
    }
    monkeypatch.setattr(routes, "read_signed_document", lambda _q, _t, _id: document)
    response = client.get(f"{BASE}/signed-document")
    assert response.status_code == 200
    assert response.content == b"%PDF-1.4 signed"
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["x-content-sha256"] == "cd" * 32
    assert response.headers["content-disposition"] == 'attachment; filename="Orders-API-SLA-2027-v2-signed.pdf"'
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)] and calls["audit"] == []


def test_an_agreement_without_a_signed_pdf_is_a_404_with_its_code(calls, monkeypatch) -> None:
    def missing(*_args: Any) -> Any:
        raise AgreementNotFoundError("none", code=CODE_SIGNED_DOCUMENT_NOT_FOUND)

    monkeypatch.setattr(routes, "read_signed_document", missing)
    response = client.get(f"{BASE}/signed-document")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == CODE_SIGNED_DOCUMENT_NOT_FOUND


def test_a_title_with_no_safe_character_still_names_the_file() -> None:
    assert routes._document_filename("契約", 4) == "agreement-v4-signed.pdf"
    assert routes._document_filename("a" * 200, 1) == "a" * 80 + "-v1-signed.pdf"
