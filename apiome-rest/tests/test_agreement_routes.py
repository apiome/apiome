"""The agreements routes without a database — CAG-1.1 (#6975), PATCH from CAG-1.2 (#6976).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, status codes,
error shapes, ETags, cursors and audit calls. ``test_agreement_store_db.py`` runs the real store.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_negotiation_email, agreement_routes
from app.agreement_store import (
    CODE_INVALID_TRANSITION,
    CODE_NOT_A_DRAFT,
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
)
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "dev@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
BASE = "/v1/tenants/acme/agreements"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

BODY = {
    "title": "Orders API SLA",
    "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
    "terms": [
        {
            "type": "uptime",
            "metric": "uptime_percent",
            "target": 99.9,
            "window": "monthly",
            "breach_consequence": {"type": "credit", "credit_percent": 10},
        }
    ],
}


def _agreement(**overrides: Any) -> Dict[str, Any]:
    """An agreement as the store answers it."""
    row = {
        "id": ID,
        "title": "Orders API SLA",
        "description": None,
        "status": "draft",
        "parties": BODY["parties"],
        "terms": BODY["terms"],
        "effective_start": date(2027, 1, 1),
        "effective_end": None,
        "renewal_date": None,
        "version": 1,
        "created_by": "dev@example.com",
        "updated_by": "dev@example.com",
        "created_at": NOW,
        "updated_at": NOW,
    }
    row.update(overrides)
    return row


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

    monkeypatch.setattr(agreement_routes, "enforce_permission", grant)
    monkeypatch.setattr(agreement_routes, "record_agreement_audit", audit)

    def no_sql(*_args: Any) -> Any:
        raise AssertionError("a route test must not reach the database")

    monkeypatch.setattr(agreement_routes, "db", SimpleNamespace(execute_query=no_sql))
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


def test_create_answers_201_with_an_etag_and_audits(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def create(_db: Any, tenant_id: str, content: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(tenant_id=tenant_id, content=content, actor=actor)
        return _agreement()

    monkeypatch.setattr(agreement_routes, "create_agreement", create)
    response = client.post(BASE, json=BODY)
    assert response.status_code == 201, response.text
    assert response.headers["ETag"] == '"v1"'
    assert response.json()["status"] == "draft"
    assert seen["tenant_id"] == "tenant-1" and seen["actor"].label == "dev@example.com"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.CREATE)]
    assert calls["audit"] == [("agreements.agreement.create", {"agreement_id": ID, "version": 1})]


def test_create_refuses_a_bad_body_with_422(calls: Dict[str, List[Any]]) -> None:
    bad = dict(BODY, terms=[dict(BODY["terms"][0], target=150)])
    assert client.post(BASE, json=bad).status_code == 422
    only_consumers = dict(BODY, parties=[{"name": "A", "role": "consumer"}, {"name": "B", "role": "consumer"}])
    assert client.post(BASE, json=only_consumers).status_code == 422
    assert calls["audit"] == []


def test_read_answers_404_with_a_code(calls: Dict[str, List[Any]], monkeypatch) -> None:
    def missing(*_args: Any) -> Dict[str, Any]:
        raise AgreementNotFoundError()

    monkeypatch.setattr(agreement_routes, "read_agreement", missing)
    response = client.get(f"{BASE}/{ID}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_not_found"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]


def test_update_passes_if_match_and_maps_412(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def stale(_db: Any, _t: str, _id: str, _content: Any, *, actor: Any, expected_version: Any) -> Dict[str, Any]:
        seen["expected"] = expected_version
        raise AgreementPreconditionError(4)

    monkeypatch.setattr(agreement_routes, "update_agreement", stale)
    response = client.put(f"{BASE}/{ID}", json=BODY, headers={"If-Match": '"v3"'})
    assert response.status_code == 412
    assert response.json()["detail"] == {
        "code": "precondition_failed",
        "message": "The agreement is at version 4; reload it and edit again.",
        "current_version": 4,
    }
    assert seen["expected"] == 3
    assert calls["audit"] == []


def test_update_refuses_a_malformed_if_match(calls: Dict[str, List[Any]]) -> None:
    response = client.put(f"{BASE}/{ID}", json=BODY, headers={"If-Match": "abc"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_if_match"


def test_update_of_a_non_draft_is_409(calls: Dict[str, List[Any]], monkeypatch) -> None:
    def not_draft(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        raise AgreementConflictError("Only a draft agreement can be edited.", code=CODE_NOT_A_DRAFT, status="active")

    monkeypatch.setattr(agreement_routes, "update_agreement", not_draft)
    response = client.put(f"{BASE}/{ID}", json=BODY)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == CODE_NOT_A_DRAFT
    assert response.json()["detail"]["status"] == "active"


def test_update_answers_the_new_version(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(agreement_routes, "update_agreement", lambda *a, **k: _agreement(version=2))
    response = client.put(f"{BASE}/{ID}", json=BODY)
    assert response.status_code == 200
    assert response.headers["ETag"] == '"v2"'
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.agreement.update", {"agreement_id": ID, "version": 2})]


@pytest.mark.parametrize(
    "action, from_status, to_status",
    [("submit", "draft", "in_review"), ("activate", "in_review", "active"), ("terminate", "active", "terminated")],
)
def test_each_move_calls_the_store_and_audits(
    calls: Dict[str, List[Any]], monkeypatch, action: str, from_status: str, to_status: str
) -> None:
    seen: Dict[str, Any] = {}

    def move(_db: Any, _t: str, _id: str, name: str, *, actor: Any, reason: Any) -> Dict[str, Any]:
        seen.update(action=name, reason=reason)
        return _agreement(status=to_status)

    monkeypatch.setattr(agreement_routes, "transition_agreement", move)
    response = client.post(f"{BASE}/{ID}/{action}", json={"reason": "signed off"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == to_status
    assert seen == {"action": action, "reason": "signed off"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        (
            f"agreements.agreement.{action}",
            {"agreement_id": ID, "version": 1, "from_status": from_status, "to_status": to_status},
        )
    ]


def test_a_move_needs_no_body(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(agreement_routes, "transition_agreement", lambda *a, **k: _agreement(status="in_review"))
    assert client.post(f"{BASE}/{ID}/submit").status_code == 200


def test_an_invalid_move_is_409(calls: Dict[str, List[Any]], monkeypatch) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        raise AgreementConflictError(
            "Cannot activate an agreement that is draft; it must be in_review.",
            code=CODE_INVALID_TRANSITION,
            status="draft",
        )

    monkeypatch.setattr(agreement_routes, "transition_agreement", refuse)
    response = client.post(f"{BASE}/{ID}/activate")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == CODE_INVALID_TRANSITION
    assert calls["audit"] == []


def test_activating_before_every_party_approved_is_409_with_the_missing_parties(
    calls: Dict[str, List[Any]], monkeypatch
) -> None:
    """CAG-1.4 (#6978): the activation gate names who has not approved the current version."""

    def refuse(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        raise AgreementConflictError(
            "Version 2 is not approved by every required party; waiting for Globex.",
            code="approvals_incomplete",
            status="in_review",
            details={"missing": ["Globex"], "version": 2},
        )

    monkeypatch.setattr(agreement_routes, "transition_agreement", refuse)
    response = client.post(f"{BASE}/{ID}/activate")
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "approvals_incomplete",
        "message": "Version 2 is not approved by every required party; waiting for Globex.",
        "status": "in_review",
        "missing": ["Globex"],
        "version": 2,
    }
    assert calls["audit"] == []


def test_submitting_emails_an_approval_request_after_the_response(calls: Dict[str, List[Any]], monkeypatch) -> None:
    """CAG-1.4 (#6978): only ``submit`` asks for approvals; the other moves send nothing."""
    sent: List[Any] = []
    monkeypatch.setattr(agreement_negotiation_email, "email_negotiation", lambda _db, kind, **kw: sent.append((kind, kw)))
    monkeypatch.setattr(agreement_routes, "transition_agreement", lambda *a, **k: _agreement(status="in_review"))
    assert client.post(f"{BASE}/{ID}/submit", json={"reason": "ready"}).status_code == 200
    assert sent == [
        (
            "approval",
            {
                "tenant_id": "tenant-1",
                "agreement_id": ID,
                "actor_id": "user-1",
                "actor": "dev@example.com",
                "text": "ready",
            },
        )
    ]
    monkeypatch.setattr(agreement_routes, "transition_agreement", lambda *a, **k: _agreement(status="active"))
    assert client.post(f"{BASE}/{ID}/activate").status_code == 200
    assert len(sent) == 1


def test_delete_needs_the_delete_permission_and_audits(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(agreement_routes, "delete_agreement", lambda *a: {"id": ID, "version": 2})
    response = client.delete(f"{BASE}/{ID}")
    assert response.status_code == 200
    assert response.json() == {"id": ID, "deleted": True}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.DELETE)]
    assert calls["audit"] == [("agreements.agreement.delete", {"agreement_id": ID, "version": 2})]


def test_list_passes_filters_and_pages(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def page(_q: Any, tenant_id: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs)
        return [_agreement(id=ID), _agreement(id="00000000-0000-4000-8000-000000000002")]

    monkeypatch.setattr(agreement_routes, "list_agreements", page)
    response = client.get(
        BASE,
        params=[
            ("status", "draft"),
            ("status", "active"),
            ("party", " Globex "),
            ("effective_from", "2027-01-01"),
            ("effective_to", "2027-06-30"),
            ("limit", "1"),
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [ID]
    assert body["next_cursor"]
    assert seen["statuses"] == ["draft", "active"]
    assert seen["party"] == "Globex"
    assert seen["effective_from"] == date(2027, 1, 1) and seen["effective_to"] == date(2027, 6, 30)
    assert seen["limit"] == 2 and seen["after"] is None and seen["view"] == "all"
    # An agreement the store answers without the CAG-1.6 fields still has them.
    assert (body["items"][0]["open_breaches"], body["items"][0]["compliance_score"]) == (0, None)
    assert body["items"][0]["health"] is None

    client.get(BASE, params={"cursor": body["next_cursor"]})
    assert seen["after"] == (NOW, ID)


@pytest.mark.parametrize("view", ["all", "expiring", "violations"])
def test_list_takes_a_dashboard_view(calls: Dict[str, List[Any]], monkeypatch, view: str) -> None:
    """CAG-1.6: the view reaches the store, and the health fields reach the caller."""
    seen: Dict[str, Any] = {}

    def page(_q: Any, tenant_id: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs)
        return [_agreement(status="violated", open_breaches=2, compliance_score=50, health="violated")]

    monkeypatch.setattr(agreement_routes, "list_agreements", page)
    response = client.get(BASE, params={"view": view, "status": "violated"})
    assert response.status_code == 200, response.text
    assert seen["view"] == view and seen["statuses"] == ["violated"]
    (item,) = response.json()["items"]
    assert (item["open_breaches"], item["compliance_score"], item["health"]) == (2, 50, "violated")


def test_list_refuses_bad_filters(calls: Dict[str, List[Any]]) -> None:
    assert client.get(BASE, params={"status": "pending"}).status_code == 422
    assert client.get(BASE, params={"cursor": "nonsense"}).status_code == 400
    reversed_range = client.get(BASE, params={"effective_from": "2027-02-01", "effective_to": "2027-01-01"})
    assert reversed_range.status_code == 422
    assert client.get(BASE, params={"limit": 0}).status_code == 422
    assert client.get(BASE, params={"view": "drafts"}).status_code == 422


def test_versions_page_by_number(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def versions(_q: Any, _t: str, _id: str, *, limit: int, before: Any) -> List[Dict[str, Any]]:
        seen.update(limit=limit, before=before)
        snap = {
            "title": "T",
            "description": None,
            "parties": BODY["parties"],
            "terms": [],
            "effective_start": None,
            "effective_end": None,
            "renewal_date": None,
            "content_hash": "a" * 64,
            "author": "dev@example.com",
            "created_at": NOW,
        }
        return [dict(snap, number=3), dict(snap, number=2)]

    monkeypatch.setattr(agreement_routes, "list_versions", versions)
    first = client.get(f"{BASE}/{ID}/versions", params={"limit": 1}).json()
    assert [item["number"] for item in first["items"]] == [3]
    client.get(f"{BASE}/{ID}/versions", params={"cursor": first["next_cursor"]})
    assert seen["before"] == 3


def test_a_version_written_before_cag_1_2_reads_in_its_own_shape(calls: Dict[str, List[Any]], monkeypatch) -> None:
    old_terms = [{"type": "uptime", "target_percent": 99.9, "window": "monthly"}]
    snap = {
        "number": 1,
        "title": "T",
        "parties": BODY["parties"],
        "terms": old_terms,
        "content_hash": "a" * 64,
        "created_at": NOW,
    }
    monkeypatch.setattr(agreement_routes, "read_version", lambda *_args: snap)
    response = client.get(f"{BASE}/{ID}/versions/1")
    assert response.status_code == 200, response.text
    assert response.json()["terms"] == old_terms


def test_a_version_or_events_of_a_missing_agreement_is_404(calls: Dict[str, List[Any]], monkeypatch) -> None:
    def missing(*_args: Any, **_kwargs: Any) -> Any:
        raise AgreementNotFoundError("Version 9 not found.", code="agreement_version_not_found")

    monkeypatch.setattr(agreement_routes, "read_version", missing)
    monkeypatch.setattr(agreement_routes, "list_events", missing)
    response = client.get(f"{BASE}/{ID}/versions/9")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_version_not_found"
    assert client.get(f"{BASE}/{ID}/events").status_code == 404
    assert client.get(f"{BASE}/{ID}/versions/0").status_code == 422


def test_no_tenant_is_403(calls: Dict[str, List[Any]]) -> None:
    app.dependency_overrides[validate_authentication] = lambda: {"auth_method": "jwt"}
    assert client.post(BASE, json=BODY).status_code == 403


# ---------------------------------------------------------------------------- PATCH (CAG-1.2)

LATENCY = {
    "type": "latency",
    "metric": "p95",
    "target": 200,
    "window": "rolling_24h",
    "breach_consequence": {"type": "notification"},
    "scope": "GET endpoints only",
}


def _patch_store(monkeypatch: pytest.MonkeyPatch, current: Dict[str, Any], seen: Dict[str, Any]) -> None:
    """Fake the read and the write a PATCH makes, recording what the write was given."""
    monkeypatch.setattr(agreement_routes, "read_agreement", lambda *_args: current)

    def update(_db: Any, _t: str, _id: str, content: Any, *, actor: Any, expected_version: Any) -> Dict[str, Any]:
        seen.update(content=content, expected=expected_version)
        snapshot = content.snapshot()
        return _agreement(terms=snapshot["terms"], title=snapshot["title"], version=current["version"] + 1)

    monkeypatch.setattr(agreement_routes, "update_agreement", update)


def test_patch_replaces_only_the_terms_in_their_order(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    _patch_store(monkeypatch, _agreement(version=2), seen)
    terms = [LATENCY, BODY["terms"][0]]
    response = client.patch(f"{BASE}/{ID}", json={"terms": terms})
    assert response.status_code == 200, response.text
    assert response.headers["ETag"] == '"v3"'
    assert [term["type"] for term in response.json()["terms"]] == ["latency", "uptime"]
    content = seen["content"]
    assert content.title == "Orders API SLA" and [p.name for p in content.parties] == ["Acme", "Globex"]
    assert content.effective_start == date(2027, 1, 1)
    # Without If-Match the write is pinned to the version the route read.
    assert seen["expected"] == 2
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.agreement.update", {"agreement_id": ID, "version": 3})]


def test_patch_sends_if_match_through(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    _patch_store(monkeypatch, _agreement(version=5), seen)
    response = client.patch(f"{BASE}/{ID}", json={"terms": []}, headers={"If-Match": '"v4"'})
    assert response.status_code == 200, response.text
    assert seen["expected"] == 4


def test_patch_can_clear_the_description_but_not_the_title(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    _patch_store(monkeypatch, _agreement(description="Old"), seen)
    assert client.patch(f"{BASE}/{ID}", json={"description": None}).status_code == 200
    assert seen["content"].description is None
    assert client.patch(f"{BASE}/{ID}", json={"title": None}).status_code == 422
    assert client.patch(f"{BASE}/{ID}", json={}).status_code == 422
    assert client.patch(f"{BASE}/{ID}", json={"status": "active"}).status_code == 422


def test_patch_sets_and_keeps_the_legal_text(calls: Dict[str, List[Any]], monkeypatch) -> None:
    """CAG-1.3 (#6977): the legal text is patched alone, and a terms save keeps it."""
    seen: Dict[str, Any] = {}
    _patch_store(monkeypatch, _agreement(legal_text="1. Old."), seen)
    assert client.patch(f"{BASE}/{ID}", json={"legal_text": "1. Scope.\n\n2. Term."}).status_code == 200
    assert seen["content"].legal_text == "1. Scope.\n\n2. Term."
    assert seen["content"].terms[0].type == "uptime"
    assert client.patch(f"{BASE}/{ID}", json={"terms": []}).status_code == 200
    assert seen["content"].legal_text == "1. Old."
    assert client.patch(f"{BASE}/{ID}", json={"legal_text": None}).status_code == 200
    assert seen["content"].legal_text is None
    assert client.patch(f"{BASE}/{ID}", json={"legal_text": "x" * 100_001}).status_code == 422


def test_patch_checks_the_merged_content(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    _patch_store(monkeypatch, _agreement(), seen)
    # The end date alone is fine as a patch, but it is before the stored start.
    response = client.patch(f"{BASE}/{ID}", json={"effective_end": "2026-01-01"})
    assert response.status_code == 422
    assert "effective_end" in response.text
    assert "content" not in seen and calls["audit"] == []


@pytest.mark.parametrize(
    "term",
    [
        dict(LATENCY, metric="uptime_percent"),
        dict(LATENCY, target=0),
        dict(LATENCY, window="weekly"),
        dict(LATENCY, breach_consequence={"type": "credit"}),
        dict(LATENCY, breach_consequence={"type": "credit", "credit_percent": 120}),
        {k: v for k, v in LATENCY.items() if k != "breach_consequence"},
    ],
)
def test_patch_refuses_an_inconsistent_term(calls: Dict[str, List[Any]], monkeypatch, term: Dict[str, Any]) -> None:
    seen: Dict[str, Any] = {}
    _patch_store(monkeypatch, _agreement(), seen)
    assert client.patch(f"{BASE}/{ID}", json={"terms": [term]}).status_code == 422
    assert "content" not in seen


def test_patch_of_a_non_draft_is_409(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(agreement_routes, "read_agreement", lambda *_args: _agreement(status="active"))

    def refuse(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        raise AgreementConflictError("Only a draft can be edited.", code=CODE_NOT_A_DRAFT, status="active")

    monkeypatch.setattr(agreement_routes, "update_agreement", refuse)
    response = client.patch(f"{BASE}/{ID}", json={"terms": [LATENCY]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == CODE_NOT_A_DRAFT
