"""The negotiation routes without a database — CAG-1.4 (#6978).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, status codes,
error shapes, the version preconditions, cursors, audit calls and the emails scheduled.
``test_agreement_negotiation_store_db.py`` runs the real store.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_negotiation_routes as routes
from app import agreement_negotiation_email
from app.agreement_negotiation_store import (
    CODE_ALREADY_APPROVED,
    CODE_COMMENT_NOT_FOUND,
    CODE_NO_CHANGES,
    CODE_NOT_IN_REVIEW,
    CODE_UNKNOWN_PARTY,
    CODE_UNKNOWN_TERM,
    AgreementNegotiationError,
)
from app.agreement_store import AgreementConflictError, AgreementNotFoundError, AgreementPreconditionError
from app.auth import validate_authentication
from app.keyset_pagination import encode_time_id_cursor
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "dev@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
COMMENT_ID = "7f3f0c06-51a5-4d8c-9d3c-0d0a3e6f1b11"
BASE = f"/v1/tenants/acme/agreements/{ID}"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
PARTIES = [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}]
TERM = {
    "id": "term-1",
    "type": "uptime",
    "metric": "uptime_percent",
    "target": 99.9,
    "window": "monthly",
    "breach_consequence": {"type": "credit", "credit_percent": 10},
}


def _agreement(**overrides: Any) -> Dict[str, Any]:
    """An agreement in review as the store answers it."""
    row = {
        "id": ID,
        "title": "Orders API SLA",
        "description": None,
        "status": "in_review",
        "parties": PARTIES,
        "terms": [TERM],
        "effective_start": None,
        "effective_end": None,
        "renewal_date": None,
        "legal_text": None,
        "version": 2,
        "created_by": "dev@example.com",
        "updated_by": "dev@example.com",
        "created_at": NOW,
        "updated_at": NOW,
    }
    row.update(overrides)
    return row


def _comment(**overrides: Any) -> Dict[str, Any]:
    row = {
        "id": COMMENT_ID,
        "term_id": "term-1",
        "parent_id": None,
        "version": 2,
        "body": "Can we raise it?",
        "author": "dev@example.com",
        "created_at": NOW,
    }
    row.update(overrides)
    return row


def _approvals(**overrides: Any) -> Dict[str, Any]:
    state = {
        "status": "in_review",
        "version": 2,
        "complete": False,
        "missing": ["Acme"],
        "parties": [
            {
                "party": "Acme",
                "role": "provider",
                "required": True,
                "approved": False,
                "approved_by": None,
                "approved_at": None,
                "note": None,
                "last_approved_version": 1,
            },
            {
                "party": "Globex",
                "role": "consumer",
                "required": True,
                "approved": True,
                "approved_by": "dev@example.com",
                "approved_at": NOW,
                "note": "ok",
                "last_approved_version": 2,
            },
        ],
        "history": [
            {"id": COMMENT_ID, "party": "Globex", "version": 2, "note": "ok", "actor": "dev@example.com", "at": NOW}
        ],
    }
    state.update(overrides)
    return state


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Dict[str, List[Any]]:
    """Grant every permission, stub the database and record permission, audit and email calls."""
    record: Dict[str, List[Any]] = {"permissions": [], "audit": [], "email": []}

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
    monkeypatch.setattr(agreement_negotiation_email, "email_negotiation", lambda _db, kind, **kw: record["email"].append((kind, kw)))
    monkeypatch.setattr(routes, "db", SimpleNamespace(execute_query=no_sql))
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


# ------------------------------------------------------------------------------------- comments


def test_comments_list_filters_by_clause_and_pages_oldest_first(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    rows = [_comment(id=f"7f3f0c06-51a5-4d8c-9d3c-0d0a3e6f1b1{n}") for n in range(3)]

    def listing(_q: Any, tenant_id: str, agreement_id: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(tenant_id=tenant_id, agreement_id=agreement_id, **kwargs)
        return rows

    monkeypatch.setattr(routes, "list_comments", listing)
    response = client.get(f"{BASE}/comments", params={"term_id": "term-1", "limit": 2})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [rows[0]["id"], rows[1]["id"]]
    assert body["next_cursor"] == encode_time_id_cursor(NOW, rows[1]["id"])
    assert seen == {"tenant_id": "tenant-1", "agreement_id": ID, "limit": 3, "after": None, "term_id": "term-1"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]

    client.get(f"{BASE}/comments", params={"cursor": body["next_cursor"]})
    assert seen["after"] == (NOW, rows[1]["id"]) and seen["term_id"] is None
    assert client.get(f"{BASE}/comments", params={"cursor": "nope"}).status_code == 400
    assert client.get(f"{BASE}/comments", params={"limit": 0}).status_code == 422


def test_commenting_answers_201_audits_without_the_text_and_emails(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def add(_db: Any, tenant_id: str, agreement_id: str, comment: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(tenant_id=tenant_id, agreement_id=agreement_id, comment=comment, actor=actor)
        return _comment()

    monkeypatch.setattr(routes, "add_comment", add)
    response = client.post(f"{BASE}/comments", json={"body": "Can we raise it?", "term_id": "term-1"})
    assert response.status_code == 201, response.text
    assert response.json()["term_id"] == "term-1" and response.json()["version"] == 2
    assert seen["comment"].term_id == "term-1" and seen["actor"].label == "dev@example.com"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        ("agreements.comment.create", {"agreement_id": ID, "version": 2, "comment_id": COMMENT_ID})
    ]
    assert calls["email"] == [
        (
            "comment",
            {
                "tenant_id": "tenant-1",
                "agreement_id": ID,
                "actor_id": "user-1",
                "actor": "dev@example.com",
                "text": "Can we raise it?",
                "term_id": "term-1",
            },
        )
    ]


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementNotFoundError(), 404, "agreement_not_found"),
        (AgreementNotFoundError("Comment not found.", code=CODE_COMMENT_NOT_FOUND), 404, CODE_COMMENT_NOT_FOUND),
        (AgreementConflictError("no", code=CODE_NOT_IN_REVIEW, status="draft"), 409, CODE_NOT_IN_REVIEW),
        (AgreementNegotiationError("no", code=CODE_UNKNOWN_TERM), 422, CODE_UNKNOWN_TERM),
    ],
)
def test_a_refused_comment_keeps_its_code_and_is_not_audited_or_emailed(
    calls: Dict[str, List[Any]], monkeypatch, error: Exception, status: int, code: str
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "add_comment", refuse)
    response = client.post(f"{BASE}/comments", json={"body": "Hello"})
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert calls["audit"] == [] and calls["email"] == []


def test_a_bad_comment_body_is_422_before_the_store(calls: Dict[str, List[Any]]) -> None:
    for body in ({"body": " "}, {"body": "x", "parent_id": "nope"}, {"term_id": "term-1"}):
        assert client.post(f"{BASE}/comments", json=body).status_code == 422
    assert calls["audit"] == []


# ------------------------------------------------------------------------------------- proposals


def test_proposing_merges_the_fields_sent_and_answers_the_new_version(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def propose(_db: Any, _t: str, _id: str, content: Any, *, actor: Any, expected_version: Any, summary: Any):
        seen.update(content=content, expected=expected_version, summary=summary)
        return _agreement(version=3, terms=content.snapshot()["terms"])

    monkeypatch.setattr(routes, "read_agreement", lambda _q, _t, _id: _agreement())
    monkeypatch.setattr(routes, "propose_revision", propose)
    response = client.post(
        f"{BASE}/propose",
        json={"terms": [dict(TERM, target=99.95)], "summary": "Raise uptime"},
        headers={"If-Match": '"v2"'},
    )
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == '"v3"'
    assert response.json()["terms"][0]["target"] == 99.95
    # Only the terms changed: the title and parties are the current ones; the summary is not content.
    assert seen["content"].title == "Orders API SLA" and len(seen["content"].parties) == 2
    assert seen["expected"] == 2 and seen["summary"] == "Raise uptime"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.agreement.propose", {"agreement_id": ID, "version": 3})]
    assert calls["email"][0][0] == "proposal" and calls["email"][0][1]["text"] == "Raise uptime"


def test_a_proposal_without_if_match_is_based_on_the_version_it_read(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def propose(*_args: Any, expected_version: Any, **_kwargs: Any) -> Dict[str, Any]:
        seen["expected"] = expected_version
        return _agreement(version=3)

    monkeypatch.setattr(routes, "read_agreement", lambda _q, _t, _id: _agreement())
    monkeypatch.setattr(routes, "propose_revision", propose)
    assert client.post(f"{BASE}/propose", json={"title": "Orders API SLA v2"}).status_code == 200
    assert seen["expected"] == 2


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementConflictError("no", code=CODE_NOT_IN_REVIEW, status="active"), 409, CODE_NOT_IN_REVIEW),
        (AgreementPreconditionError(5), 412, "precondition_failed"),
        (AgreementNegotiationError("The proposal changes nothing.", code=CODE_NO_CHANGES), 422, CODE_NO_CHANGES),
    ],
)
def test_a_refused_proposal_keeps_its_code(
    calls: Dict[str, List[Any]], monkeypatch, error: Exception, status: int, code: str
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "read_agreement", lambda _q, _t, _id: _agreement())
    monkeypatch.setattr(routes, "propose_revision", refuse)
    response = client.post(f"{BASE}/propose", json={"title": "New title"})
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert calls["audit"] == [] and calls["email"] == []


def test_a_proposal_that_breaks_the_agreement_is_422(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_agreement", lambda _q, _t, _id: _agreement())
    only_consumers = [{"name": "A", "role": "consumer"}, {"name": "B", "role": "consumer"}]
    assert client.post(f"{BASE}/propose", json={"parties": only_consumers}).status_code == 422
    assert client.post(f"{BASE}/propose", json={"summary": "nothing to change"}).status_code == 422
    assert client.post(f"{BASE}/propose", json={"title": "T"}, headers={"If-Match": "three"}).status_code == 422
    assert calls["audit"] == []


# ------------------------------------------------------------------------------------- approvals


def test_approving_passes_the_version_and_answers_the_checklist(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def approve(_db: Any, _t: str, _id: str, party: str, *, actor: Any, expected_version: Any, note: Any):
        seen.update(party=party, expected=expected_version, note=note, actor=actor.label)
        return _approvals(complete=True, missing=[])

    monkeypatch.setattr(routes, "approve_agreement", approve)
    response = client.post(f"{BASE}/approve", json={"party": " Globex ", "version": 2, "note": "ok"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["complete"] is True and body["version"] == 2
    assert [row["party"] for row in body["parties"]] == ["Acme", "Globex"]
    assert seen == {"party": " Globex ", "expected": 2, "note": "ok", "actor": "dev@example.com"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.agreement.approve", {"agreement_id": ID, "version": 2, "party": "Globex"})]
    assert calls["email"] == []


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementConflictError("no", code=CODE_ALREADY_APPROVED, status="in_review"), 409, CODE_ALREADY_APPROVED),
        (AgreementConflictError("no", code=CODE_NOT_IN_REVIEW, status="draft"), 409, CODE_NOT_IN_REVIEW),
        (AgreementPreconditionError(3), 412, "precondition_failed"),
        (AgreementNegotiationError("no", code=CODE_UNKNOWN_PARTY), 422, CODE_UNKNOWN_PARTY),
    ],
)
def test_a_refused_approval_keeps_its_code(
    calls: Dict[str, List[Any]], monkeypatch, error: Exception, status: int, code: str
) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "approve_agreement", refuse)
    response = client.post(f"{BASE}/approve", json={"party": "Globex", "version": 2})
    assert response.status_code == status
    detail = response.json()["detail"]
    assert detail["code"] == code
    if status == 412:
        assert detail["current_version"] == 3
    assert calls["audit"] == []


def test_the_approval_state_is_read_with_the_view_permission(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_approvals", lambda _q, _t, _id: _approvals())
    response = client.get(f"{BASE}/approvals")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["missing"] == ["Acme"] and body["status"] == "in_review"
    assert body["parties"][0]["last_approved_version"] == 1
    assert body["history"][0]["party"] == "Globex"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]

    def missing(*_args: Any) -> Any:
        raise AgreementNotFoundError()

    monkeypatch.setattr(routes, "read_approvals", missing)
    assert client.get(f"{BASE}/approvals").status_code == 404
