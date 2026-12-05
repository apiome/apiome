"""The data recall routes without a database — CAG-2.5 (#6985).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, status codes and
error shapes, paging and the audit rows. ``test_agreement_recall_store_db.py`` runs the real store;
the revocation route itself is in ``test_agreement_consent_routes.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_recall_routes as routes
from app.agreement_recall_store import (
    CODE_RECALL_ALREADY_ACKNOWLEDGED,
    CODE_RECALL_ALREADY_COMPLETED,
    CODE_UNKNOWN_CONSUMER_PARTY,
    AgreementRecallError,
    RecallNotFoundError,
)
from app.agreement_store import AgreementConflictError
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
GRANT = "c0a50000-0000-4000-8000-000000000001"
NOTICE = "70000000-0000-4000-8000-000000000001"
BASE = f"/v1/tenants/acme/agreements/{ID}"
AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def _notice(**extra: Any) -> Dict[str, Any]:
    """A notice as the store answers it."""
    return {
        "id": NOTICE,
        "grant_id": GRANT,
        "revocation_id": "c0a50000-0000-4000-8000-000000000002",
        "class_schema_id": "c5000000-0000-4000-8000-000000000001",
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "granting_party": "Northwind",
        "consumer_parties": ["Globex"],
        "reason": "Withdrawn",
        "deadline_days": 30,
        "deadline_at": AT,
        "sent_by": "ada@example.com",
        "sent_at": AT,
        "status": "pending",
        "late": False,
        **extra,
    }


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
    app.dependency_overrides[validate_authentication] = lambda: dict(AUTH)
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


def test_listing_is_open_by_default_pages_and_needs_view(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def listing(_q: Any, tenant: str, agreement: str, *, state: str, limit: int, after: Any) -> List[Any]:
        seen.update(tenant=tenant, agreement=agreement, state=state, limit=limit, after=after)
        return [_notice(), _notice(id="70000000-0000-4000-8000-000000000002")]

    monkeypatch.setattr(routes, "list_recall_notices", listing)
    response = client.get(f"{BASE}/recall-notices", params={"limit": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [NOTICE] and body["next_cursor"]
    assert seen == {"tenant": "tenant-1", "agreement": ID, "state": "open", "limit": 2, "after": None}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]

    client.get(f"{BASE}/recall-notices", params={"state": "all", "cursor": body["next_cursor"]})
    assert seen["state"] == "all" and seen["after"] is not None
    assert client.get(f"{BASE}/recall-notices", params={"state": "late"}).status_code == 422


def test_a_notice_reads_and_a_missing_one_is_404(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_recall_notice", lambda _q, _t, _a, notice_id: _notice(id=notice_id))
    response = client.get(f"{BASE}/recall-notices/{NOTICE}")
    assert response.status_code == 200 and response.json()["status"] == "pending"

    def missing(*_args: Any) -> Any:
        raise RecallNotFoundError()

    monkeypatch.setattr(routes, "read_recall_notice", missing)
    response = client.get(f"{BASE}/recall-notices/{NOTICE}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_recall_notice_not_found"


def test_acknowledging_needs_edit_and_a_party_and_is_audited(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def acknowledge(_db: Any, tenant: str, agreement: str, notice_id: str, body: Any, *, actor: Any) -> Any:
        seen.update(notice=notice_id, party=body.party, note=body.note, actor=actor.label)
        return _notice(status="acknowledged", acknowledged_party="Globex", acknowledged_at=AT)

    monkeypatch.setattr(routes, "acknowledge_recall", acknowledge)
    assert client.post(f"{BASE}/recall-notices/{NOTICE}/acknowledge", json={}).status_code == 422
    response = client.post(f"{BASE}/recall-notices/{NOTICE}/acknowledge", json={"party": "globex", "note": "Got it"})
    assert response.status_code == 200, response.text
    assert response.json()["acknowledged_party"] == "Globex"
    assert seen == {"notice": NOTICE, "party": "globex", "note": "Got it", "actor": "ada@example.com"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        (
            "agreements.recall.acknowledge",
            {"agreement_id": ID, "consent_id": GRANT, "recall_notice_id": NOTICE, "party": "Globex"},
        )
    ]


def test_confirming_the_deletion_is_audited(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def confirm(_db: Any, tenant: str, agreement: str, grant_id: str, body: Any, *, actor: Any) -> Any:
        seen.update(grant=grant_id, party=body.party, evidence=body.evidence_url)
        return _notice(status="completed", deletion_party="Globex", deletion_confirmed_at=AT, acknowledged_at=AT)

    monkeypatch.setattr(routes, "confirm_recall_deletion", confirm)
    body = {"party": "Globex", "evidence_url": "https://tickets.example.com/DPO-311"}
    assert (
        client.post(
            f"{BASE}/consent/{GRANT}/confirm-deletion", json={"party": "Globex", "evidence_url": "x"}
        ).status_code
        == 422
    )
    response = client.post(f"{BASE}/consent/{GRANT}/confirm-deletion", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "completed"
    assert seen == {"grant": GRANT, "party": "Globex", "evidence": "https://tickets.example.com/DPO-311"}
    assert calls["audit"][0][0] == "agreements.recall.confirm_deletion"
    assert calls["audit"][0][1]["party"] == "Globex" and calls["audit"][0][1]["recall_notice_id"] == NOTICE


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (
            AgreementRecallError("no", code=CODE_UNKNOWN_CONSUMER_PARTY, details={"consumer_parties": ["Globex"]}),
            422,
            CODE_UNKNOWN_CONSUMER_PARTY,
        ),
        (
            AgreementConflictError("again", code=CODE_RECALL_ALREADY_ACKNOWLEDGED, status="active"),
            409,
            CODE_RECALL_ALREADY_ACKNOWLEDGED,
        ),
        (
            AgreementConflictError("again", code=CODE_RECALL_ALREADY_COMPLETED, status="active"),
            409,
            CODE_RECALL_ALREADY_COMPLETED,
        ),
        (RecallNotFoundError(), 404, "agreement_recall_notice_not_found"),
    ],
)
def test_step_errors(calls, monkeypatch, error: Exception, status: int, code: str) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "acknowledge_recall", fail)
    monkeypatch.setattr(routes, "confirm_recall_deletion", fail)
    for path in (f"{BASE}/recall-notices/{NOTICE}/acknowledge", f"{BASE}/consent/{GRANT}/confirm-deletion"):
        response = client.post(path, json={"party": "Acme"})
        assert response.status_code == status
        assert response.json()["detail"]["code"] == code
    unknown = client.post(f"{BASE}/recall-notices/{NOTICE}/acknowledge", json={"party": "Acme"}).json()["detail"]
    if code == CODE_UNKNOWN_CONSUMER_PARTY:
        assert unknown["consumer_parties"] == ["Globex"]
    assert calls["audit"] == []
