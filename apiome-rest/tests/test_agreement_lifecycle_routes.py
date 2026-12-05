"""The dashboard and breach routes without a database — CAG-1.6 (#6980).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, that
``dashboard`` is not read as an agreement id, status codes and error shapes, paging, and the audit
rows. ``test_agreement_lifecycle_store_db.py`` runs the real store.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_lifecycle_routes as routes
from app.agreement_lifecycle_store import (
    CODE_BREACH_ALREADY_RESOLVED,
    CODE_BREACH_NOT_FOUND,
    CODE_NOT_IN_EFFECT,
    CODE_OCCURRED_IN_FUTURE,
)
from app.agreement_negotiation_store import CODE_UNKNOWN_TERM, AgreementNegotiationError
from app.agreement_store import AgreementConflictError, AgreementNotFoundError
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
BREACH = "b4ea0000-0000-4000-8000-000000000001"
ROOT = "/v1/tenants/acme/agreements"
BASE = f"{ROOT}/{ID}/breaches"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def _breach(**overrides: Any) -> Dict[str, Any]:
    """A breach as the store answers it."""
    row = {
        "id": BREACH,
        "term_id": "term-1",
        "observed": 97.5,
        "note": "Outage of 5h 40m.",
        "occurred_at": NOW,
        "reported_by": "ada@example.com",
        "reported_at": NOW,
        "open": True,
        "resolved_at": None,
        "resolved_by": None,
        "resolution": None,
    }
    row.update(overrides)
    return row


def _result(moved: Any, status: str, **breach: Any) -> Dict[str, Any]:
    """What ``report_breach`` / ``resolve_breach`` answer."""
    before = {"violate": "active", "restore": "violated"}.get(moved, status)
    return {
        "breach": _breach(**breach),
        "agreement": {"id": ID, "version": 3, "status": status},
        "moved": moved,
        "from_status": before,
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


# ------------------------------------------------------------------------------------- dashboard


def test_the_dashboard_answers_the_counts_and_is_not_read_as_an_agreement(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def summary(_q: Any, tenant_id: str) -> Dict[str, Any]:
        seen["tenant"] = tenant_id
        return {
            "total": 12,
            "active": 7,
            "expiring_this_month": 2,
            "expiring_soon": 4,
            "violations": 1,
            "as_of": date(2026, 12, 4),
        }

    monkeypatch.setattr(routes, "dashboard_summary", summary)
    response = client.get(f"{ROOT}/dashboard")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "total": 12,
        "active": 7,
        "expiring_this_month": 2,
        "expiring_soon": 4,
        "violations": 1,
        "as_of": "2026-12-04",
    }
    assert seen == {"tenant": "tenant-1"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)] and calls["audit"] == []


def test_the_dashboard_needs_a_tenant(calls, monkeypatch) -> None:
    app.dependency_overrides[validate_authentication] = lambda: {"auth_method": "jwt"}
    assert client.get(f"{ROOT}/dashboard").status_code == 403


# ---------------------------------------------------------------------------------------- report


def test_reporting_a_breach_answers_it_with_the_move_and_audits_it(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def report(_db: Any, tenant_id: str, agreement_id: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(tenant=tenant_id, id=agreement_id, body=body, actor=actor)
        return _result("violate", "violated")

    monkeypatch.setattr(routes, "report_breach", report)
    response = client.post(
        BASE,
        json={
            "term_id": "term-1",
            "observed": 97.5,
            "note": " Outage of 5h 40m. ",
            "occurred_at": "2026-12-03T08:30:00Z",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["id"], body["term_id"], body["open"]) == (BREACH, "term-1", True)
    assert (body["agreement_status"], body["moved"]) == ("violated", "violate")
    assert "agreement" not in body and "breach" not in body

    assert (seen["tenant"], seen["id"]) == ("tenant-1", ID)
    assert (seen["body"].term_id, seen["body"].observed, seen["body"].note) == ("term-1", 97.5, "Outage of 5h 40m.")
    assert seen["body"].occurred_at == datetime(2026, 12, 3, 8, 30, tzinfo=timezone.utc)
    assert (seen["actor"].user_id, seen["actor"].label, seen["actor"].kind) == ("user-1", "ada@example.com", "user")
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        (
            "agreements.breach.report",
            {
                "agreement_id": ID,
                "version": 3,
                "from_status": "active",
                "to_status": "violated",
                "breach_id": BREACH,
            },
        )
    ]


def test_a_second_breach_moves_nothing_and_a_key_may_report(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def report(_db: Any, _tenant: str, _id: str, _body: Any, *, actor: Any) -> Dict[str, Any]:
        seen["actor"] = actor
        return _result(None, "violated")

    monkeypatch.setattr(routes, "report_breach", report)
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": "tenant-1",
        "auth_method": "api_key",
        "user_name": "uptime-monitor",
        "scopes": ["agreements:write"],
    }
    response = client.post(BASE, json={"term_id": "term-1"})
    assert response.status_code == 201, response.text
    assert response.json()["moved"] is None
    assert seen["actor"].kind == "api_key" and seen["actor"].label == "uptime-monitor"
    assert calls["audit"][0][1]["from_status"] is None and calls["audit"][0][1]["to_status"] is None


@pytest.mark.parametrize(
    "body",
    [{}, {"term_id": " "}, {"term_id": "term-1", "note": "x" * 1001}, {"term_id": "term-1", "severity": "high"}],
)
def test_a_malformed_breach_is_422_before_the_store(calls, monkeypatch, body: Dict[str, Any]) -> None:
    monkeypatch.setattr(routes, "report_breach", lambda *_a, **_k: pytest.fail("the store must not be called"))
    assert client.post(BASE, json=body).status_code == 422
    assert calls["audit"] == []


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementNotFoundError(), 404, "agreement_not_found"),
        (AgreementConflictError("Not in effect.", code=CODE_NOT_IN_EFFECT, status="draft"), 409, CODE_NOT_IN_EFFECT),
        (AgreementNegotiationError("No such clause.", code=CODE_UNKNOWN_TERM), 422, CODE_UNKNOWN_TERM),
        (AgreementNegotiationError("Not yet.", code=CODE_OCCURRED_IN_FUTURE), 422, CODE_OCCURRED_IN_FUTURE),
    ],
)
def test_reporting_errors_keep_their_codes_and_audit_nothing(calls, monkeypatch, error, status, code) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "report_breach", refuse)
    response = client.post(BASE, json={"term_id": "term-1"})
    assert response.status_code == status
    detail = response.json()["detail"]
    assert detail["code"] == code
    if status == 409:
        assert detail["status"] == "draft"
    assert calls["audit"] == []


# --------------------------------------------------------------------------------------- resolve


def test_resolving_the_last_breach_restores_and_audits(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def resolve(_db: Any, tenant_id: str, agreement_id: str, breach_id: str, *, actor: Any, note: Any):
        seen.update(tenant=tenant_id, id=agreement_id, breach=breach_id, note=note, actor=actor)
        return _result(
            "restore", "active", open=False, resolved_at=NOW, resolved_by="ada@example.com", resolution="Credit issued."
        )

    monkeypatch.setattr(routes, "resolve_breach", resolve)
    response = client.post(f"{BASE}/{BREACH}/resolve", json={"note": " Credit issued. "})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["open"], body["resolution"], body["agreement_status"], body["moved"]) == (
        False,
        "Credit issued.",
        "active",
        "restore",
    )
    assert (seen["tenant"], seen["id"], seen["breach"], seen["note"]) == ("tenant-1", ID, BREACH, "Credit issued.")
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        (
            "agreements.breach.resolve",
            {
                "agreement_id": ID,
                "version": 3,
                "from_status": "violated",
                "to_status": "active",
                "breach_id": BREACH,
            },
        )
    ]


def test_resolving_takes_no_body(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def resolve(_db: Any, _tenant: str, _id: str, _breach: str, *, actor: Any, note: Any):
        seen["note"] = note
        return _result(None, "violated", open=False, resolved_at=NOW)

    monkeypatch.setattr(routes, "resolve_breach", resolve)
    response = client.post(f"{BASE}/{BREACH}/resolve")
    assert response.status_code == 200, response.text
    assert seen == {"note": None} and response.json()["moved"] is None


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementNotFoundError("Breach not found.", code=CODE_BREACH_NOT_FOUND), 404, CODE_BREACH_NOT_FOUND),
        (
            AgreementConflictError("Already resolved.", code=CODE_BREACH_ALREADY_RESOLVED, status="active"),
            409,
            CODE_BREACH_ALREADY_RESOLVED,
        ),
    ],
)
def test_resolving_errors_keep_their_codes_and_audit_nothing(calls, monkeypatch, error, status, code) -> None:
    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "resolve_breach", refuse)
    response = client.post(f"{BASE}/{BREACH}/resolve", json={})
    assert response.status_code == status and response.json()["detail"]["code"] == code
    assert calls["audit"] == []


# ------------------------------------------------------------------------------------------ list


def test_breaches_are_listed_in_pages_by_state(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def breaches(_q: Any, tenant_id: str, agreement_id: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs, tenant=tenant_id, id=agreement_id)
        return [_breach(), _breach(id="b4ea0000-0000-4000-8000-000000000002")]

    monkeypatch.setattr(routes, "list_breaches", breaches)
    response = client.get(BASE, params={"state": "open", "limit": 1})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [BREACH] and body["next_cursor"]
    assert "agreement_status" not in body["items"][0]
    assert (seen["tenant"], seen["id"], seen["state"], seen["limit"], seen["after"]) == (
        "tenant-1",
        ID,
        "open",
        2,
        None,
    )
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]

    client.get(BASE, params={"cursor": body["next_cursor"]})
    assert seen["after"] == (NOW, BREACH) and seen["state"] is None


def test_listing_refuses_a_bad_state_or_cursor_and_an_unknown_agreement_is_404(calls, monkeypatch) -> None:
    assert client.get(BASE, params={"state": "closed"}).status_code == 422
    assert client.get(BASE, params={"cursor": "nonsense"}).status_code == 400

    def missing(*_args: Any, **_kwargs: Any) -> Any:
        raise AgreementNotFoundError()

    monkeypatch.setattr(routes, "list_breaches", missing)
    response = client.get(BASE)
    assert response.status_code == 404 and response.json()["detail"]["code"] == "agreement_not_found"
