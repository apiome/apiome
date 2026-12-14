"""The renewal routes without a database — CAG-2.3 (#6983).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, status codes and
error shapes, the body rules, paging, the audit rows and the opt-out email. API-key scopes are
checked against the allowlist. ``test_agreement_renewal_store_db.py`` runs the real store.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_renewal_routes as routes
from app import agreement_renewal_email
from app.agreement_renewal_store import (
    CODE_ALREADY_OPTED_OUT,
    CODE_NOT_AUTO_RENEWING,
    CODE_NOT_RENEWABLE,
    CODE_PARTY_CANNOT_OPT_OUT,
    CODE_RENEWAL_IN_PROGRESS,
    CODE_RENEWAL_NEEDS_DATES,
    CODE_WINDOW_TOO_SHORT,
    AgreementRenewalError,
)
from app.agreement_store import AgreementConflictError, AgreementNotFoundError
from app.auth import (
    _API_KEY_SCOPE_ALLOWLIST,
    API_KEY_SCOPE_AGREEMENTS_READ,
    API_KEY_SCOPE_AGREEMENTS_WRITE,
    validate_authentication,
)
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
NEXT = "00000000-0000-4000-8000-000000000002"
RENEWAL = "4e4e0000-0000-4000-8000-000000000001"
BASE = f"/v1/tenants/acme/agreements/{ID}"
AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def _renewal(**extra: Any) -> Dict[str, Any]:
    """A renewal row as the store answers it."""
    return {
        "id": RENEWAL,
        "agreement_id": ID,
        "agreement_title": "Orders API SLA",
        "new_agreement_id": None,
        "new_agreement_title": None,
        "new_agreement_status": None,
        "renewal_type": "auto",
        "status": "scheduled",
        "previous_end": date(2027, 6, 30),
        "old_version": 4,
        "new_effective_start": date(2027, 7, 1),
        "new_effective_end": date(2028, 6, 30),
        "new_version": None,
        "opt_out_until": date(2027, 6, 14),
        "requested_by": "Lifecycle engine",
        "created_at": AT,
        "renewed_at": None,
        "ended_at": None,
        "decided_by": None,
        "opted_out_party": None,
        "reason": None,
        **extra,
    }


def _state(**extra: Any) -> Dict[str, Any]:
    """A renewal state as the store answers it."""
    return {
        "agreement_id": ID,
        "title": "Orders API SLA",
        "status": "active",
        "version": 4,
        "mode": "auto",
        "notice_days": [90, 60, 30, 7],
        "decision_days": 30,
        "custom": True,
        "updated_by": "ada@example.com",
        "updated_at": AT,
        "effective_start": date(2026, 7, 1),
        "effective_end": date(2027, 6, 30),
        "days_left": 208,
        "decision_deadline": date(2027, 5, 31),
        "next_period": {"start": date(2027, 7, 1), "end": date(2028, 6, 30)},
        "opt_out_window_days": 14,
        "current": None,
        "decided": None,
        "renewed_from": None,
        "opt_out_parties": ["Acme", "Globex"],
        "can_configure": True,
        "can_renew": True,
        "can_opt_out": True,
        **extra,
    }


def _agreement() -> Dict[str, Any]:
    """The successor draft as ``read_agreement`` answers it."""
    return {
        "id": NEXT,
        "title": "Orders API SLA",
        "description": None,
        "status": "draft",
        "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        "terms": [],
        "effective_start": date(2027, 7, 1),
        "effective_end": date(2028, 6, 30),
        "renewal_date": None,
        "legal_text": None,
        "version": 1,
        "created_by": "ada@example.com",
        "updated_by": "ada@example.com",
        "created_at": AT,
        "updated_at": AT,
        "open_breaches": 0,
        "compliance_score": None,
        "health": None,
    }


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Dict[str, List[Any]]:
    """Grant every permission, stub the database and record permission, audit and email calls."""
    record: Dict[str, List[Any]] = {"permissions": [], "audit": [], "emails": []}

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
    monkeypatch.setattr(agreement_renewal_email, "email_auto_renewal", lambda _db, event, info: record["emails"].append((event, info)))
    monkeypatch.setattr(routes, "db", SimpleNamespace(execute_query=no_sql))
    app.dependency_overrides[validate_authentication] = lambda: dict(AUTH)
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


def _fail(error: Exception) -> Any:
    def raise_it(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    return raise_it


# ------------------------------------------------------------------------------------ settings


def test_reading_the_settings_needs_view(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_renewal", lambda _q, tenant, agreement: _state())
    response = client.get(f"{BASE}/renewal-config")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "auto" and body["decision_deadline"] == "2027-05-31"
    assert body["next_period"] == {"start": "2027-07-01", "end": "2028-06-30"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]
    monkeypatch.setattr(routes, "read_renewal", _fail(AgreementNotFoundError()))
    assert client.get(f"{BASE}/renewal-config").status_code == 404


def test_saving_the_settings_needs_edit_and_is_audited(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def save(_db: Any, tenant: str, agreement: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(tenant=tenant, mode=body.mode, notice_days=body.notice_days, actor=actor.label)
        return _state()

    monkeypatch.setattr(routes, "set_renewal_config", save)
    response = client.put(f"{BASE}/renewal-config", json={"mode": "auto", "notice_days": [7, 60], "decision_days": 21})
    assert response.status_code == 200, response.text
    assert seen == {"tenant": "tenant-1", "mode": "auto", "notice_days": [60, 7], "actor": "ada@example.com"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.renewal.configure", {"agreement_id": ID, "version": 4})]


@pytest.mark.parametrize(
    "payload",
    [{"mode": "auto", "decision_days": 10}, {"mode": "manual", "notice_days": [400]}, {"notice_days": [30]}],
)
def test_a_bad_settings_body_is_422_before_the_store(calls, monkeypatch, payload) -> None:
    monkeypatch.setattr(routes, "set_renewal_config", lambda *_a, **_k: pytest.fail("not reached"))
    assert client.put(f"{BASE}/renewal-config", json=payload).status_code == 422


@pytest.mark.parametrize("code", ["agreement_ended", CODE_RENEWAL_NEEDS_DATES, CODE_WINDOW_TOO_SHORT])
def test_settings_conflicts_are_409(calls, monkeypatch, code: str) -> None:
    monkeypatch.setattr(routes, "set_renewal_config", _fail(AgreementConflictError("no", code=code, status="active")))
    response = client.put(f"{BASE}/renewal-config", json={"mode": "auto"})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    assert calls["audit"] == []


# ------------------------------------------------------------------------------------ renewing


def test_renewing_creates_a_successor_and_is_audited(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def renew(_db: Any, tenant: str, agreement: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(agreement=agreement, reason=body.reason)
        row = _renewal(renewal_type="manual", status="pending", new_agreement_id=NEXT, opt_out_until=None)
        return {"renewal": row, "agreement": _agreement()}

    monkeypatch.setattr(routes, "request_renewal", renew)
    response = client.post(f"{BASE}/renew", json={"reason": "New year"})
    assert response.status_code == 201, response.text
    assert response.json()["agreement"]["id"] == NEXT
    assert response.json()["renewal"]["status"] == "pending"
    assert seen == {"agreement": ID, "reason": "New year"}
    assert calls["audit"] == [
        (
            "agreements.renewal.renew",
            {"agreement_id": ID, "version": 4, "renewal_id": RENEWAL, "successor_id": NEXT},
        )
    ]
    # The body is optional.
    assert client.post(f"{BASE}/renew").status_code == 201


@pytest.mark.parametrize("code", [CODE_NOT_RENEWABLE, CODE_RENEWAL_IN_PROGRESS])
def test_renew_conflicts_are_409(calls, monkeypatch, code: str) -> None:
    error = AgreementConflictError("no", code=code, status="draft", details={"renewal_id": RENEWAL})
    monkeypatch.setattr(routes, "request_renewal", _fail(error))
    response = client.post(f"{BASE}/renew")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    assert response.json()["detail"]["renewal_id"] == RENEWAL


# ----------------------------------------------------------------------------------- opting out


def test_opting_out_is_audited_and_emailed(calls, monkeypatch) -> None:
    def opt_out(_db: Any, tenant: str, agreement: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        renewal = _renewal(status="opted_out", opted_out_party=body.party, reason=body.reason)
        return {"state": _state(current=None, decided=renewal, can_opt_out=False), "renewal": renewal}

    monkeypatch.setattr(routes, "opt_out_renewal", opt_out)
    response = client.post(f"{BASE}/opt-out-renewal", json={"party": "Globex", "reason": "Moving to v2."})
    assert response.status_code == 200, response.text
    assert response.json()["decided"]["status"] == "opted_out"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        ("agreements.renewal.opt_out", {"agreement_id": ID, "version": 4, "party": "Globex", "renewal_id": RENEWAL})
    ]
    ((event, info),) = calls["emails"]
    assert event == "opted_out"
    assert info["party"] == "Globex" and info["reason"] == "Moving to v2." and info["tenant_id"] == "tenant-1"


@pytest.mark.parametrize(
    "error,status,code",
    [
        (
            AgreementRenewalError("no", code=CODE_PARTY_CANNOT_OPT_OUT, details={"parties": ["Acme"]}),
            422,
            CODE_PARTY_CANNOT_OPT_OUT,
        ),
        (AgreementConflictError("no", code=CODE_NOT_AUTO_RENEWING, status="active"), 409, CODE_NOT_AUTO_RENEWING),
        (AgreementConflictError("no", code=CODE_ALREADY_OPTED_OUT, status="active"), 409, CODE_ALREADY_OPTED_OUT),
        (AgreementNotFoundError(), 404, "agreement_not_found"),
    ],
)
def test_opt_out_errors(calls, monkeypatch, error: Exception, status: int, code: str) -> None:
    monkeypatch.setattr(routes, "opt_out_renewal", _fail(error))
    response = client.post(f"{BASE}/opt-out-renewal", json={"party": "Globex"})
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert calls["audit"] == [] and calls["emails"] == []


def test_an_opt_out_needs_a_party(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "opt_out_renewal", lambda *_a, **_k: pytest.fail("not reached"))
    assert client.post(f"{BASE}/opt-out-renewal", json={}).status_code == 422
    assert client.post(f"{BASE}/opt-out-renewal", json={"party": "  "}).status_code == 422


# -------------------------------------------------------------------------------------- history


def test_the_history_pages(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def listing(_q: Any, tenant: str, agreement: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs)
        return [_renewal(), _renewal(id="4e4e0000-0000-4000-8000-000000000002")]

    monkeypatch.setattr(routes, "list_renewals", listing)
    response = client.get(f"{BASE}/renewals", params={"limit": 1})
    assert response.status_code == 200, response.text
    page = response.json()
    assert [item["id"] for item in page["items"]] == [RENEWAL]
    assert page["next_cursor"] and seen["limit"] == 2
    client.get(f"{BASE}/renewals", params={"cursor": page["next_cursor"]})
    assert seen["after"][1] == RENEWAL
    assert client.get(f"{BASE}/renewals", params={"cursor": "%%%"}).status_code == 400


# -------------------------------------------------------------------------------- API-key scopes


@pytest.mark.parametrize(
    "method,suffix,scope",
    [
        ("GET", "/renewal-config", API_KEY_SCOPE_AGREEMENTS_READ),
        ("GET", "/renewals", API_KEY_SCOPE_AGREEMENTS_READ),
        ("PUT", "/renewal-config", API_KEY_SCOPE_AGREEMENTS_WRITE),
        ("POST", "/renew", API_KEY_SCOPE_AGREEMENTS_WRITE),
        ("POST", "/opt-out-renewal", API_KEY_SCOPE_AGREEMENTS_WRITE),
    ],
)
def test_api_keys_reach_the_routes_with_the_agreements_scopes(method: str, suffix: str, scope: str) -> None:
    path = f"/v1/tenants/acme/agreements/{ID}{suffix}"
    found = [granted for verb, pattern, granted in _API_KEY_SCOPE_ALLOWLIST if verb == method and pattern.match(path)]
    assert found == [scope]
