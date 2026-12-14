"""The data usage routes without a database — CAG-2.4 (#6984).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, the day range,
status codes and error shapes, paging, the audit rows and the alert emails.
``test_agreement_usage_store_db.py`` runs the real store.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_usage_routes as routes
from app import agreement_usage_email
from app.agreement_lifecycle_store import CODE_NOT_IN_EFFECT
from app.agreement_store import AgreementConflictError, AgreementNotFoundError
from app.agreement_usage_store import CODE_UNKNOWN_SHARED_CLASS, AgreementUsageError
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
CS = "c5000000-0000-4000-8000-000000000001"
EVENT = "e0000000-0000-4000-8000-000000000001"
BREACH = "b4ea0000-0000-4000-8000-000000000001"
BASE = f"/v1/tenants/acme/agreements/{ID}/usage"
AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
DAY = date(2026, 12, 4)
EVENTS = {"events": [{"class_schema_id": CS, "access_type": "read", "party": "Globex", "quantity": 120}]}


def _agreement(status: str = "active") -> Dict[str, Any]:
    """An agreement as ``read_agreement`` answers it."""
    return {
        "id": ID,
        "title": "Customer data sharing",
        "description": None,
        "status": status,
        "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        "terms": [],
        "effective_start": date(2026, 1, 1),
        "effective_end": date(2026, 12, 31),
        "renewal_date": None,
        "legal_text": None,
        "version": 3,
        "created_by": "ada@example.com",
        "updated_by": "ada@example.com",
        "created_at": AT,
        "updated_at": AT,
        "open_breaches": 0,
        "compliance_score": None,
        "health": "compliant",
    }


def _summary() -> Dict[str, Any]:
    zero = {"read": 0, "write": 0, "export": 0}
    return {
        "agreement_id": ID,
        "agreement_status": "active",
        "accepts_usage": True,
        "from": date(2026, 11, 5),
        "to": DAY,
        "as_of": DAY,
        "status": "yellow",
        "thresholds": {"warning_percent": 80, "exceeded_percent": 100},
        "totals": {**zero, "read": 3300},
        "classes": [
            {
                "class_schema_id": CS,
                "project_slug": "crm",
                "version_label": "1.0.0",
                "class_name": "Customer",
                "access_level": "read",
                "permitted_types": ["read", "export"],
                "usage_limits": {"reads_per_day": 4000, "writes_per_day": None, "exports_per_day": None},
                "limits": {"read": 4000, "write": 0, "export": None},
                "series": [{"day": DAY, "read": 3300, "write": 0, "export": 0}],
                "totals": {**zero, "read": 3300},
                "peaks": {**zero, "read": 3300},
                "levels": {"read": "yellow", "write": "green", "export": "green"},
                "status": "yellow",
            }
        ],
        "parties": ["Globex"],
    }


def _event(**extra: Any) -> Dict[str, Any]:
    return {
        "id": EVENT,
        "class_schema_id": CS,
        "class_name": "Customer",
        "access_type": "read",
        "party": "Globex",
        "quantity": 120,
        "detail": "GET /customers",
        "external_id": None,
        "occurred_at": AT,
        "reported_by": "gateway key",
        "reported_at": AT,
        **extra,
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
    monkeypatch.setattr(agreement_usage_email, "email_usage_alert", lambda _db, alert: record["emails"].append(alert) or 1)
    monkeypatch.setattr(routes, "db", SimpleNamespace(execute_query=no_sql))
    monkeypatch.setattr(routes, "utc_today", lambda: DAY)
    app.dependency_overrides[validate_authentication] = lambda: dict(AUTH)
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


def test_the_summary_defaults_to_the_last_30_days(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def summary(_q: Any, tenant: str, agreement: str, **kwargs: Any) -> Dict[str, Any]:
        seen.update(tenant=tenant, agreement=agreement, **kwargs)
        return _summary()

    monkeypatch.setattr(routes, "usage_summary", summary)
    response = client.get(BASE)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["from"] == "2026-11-05" and body["to"] == "2026-12-04"
    assert body["classes"][0]["limits"] == {"read": 4000, "write": 0, "export": None}
    assert seen["since"] == date(2026, 11, 5) and seen["until"] == DAY and seen["class_schema_id"] is None
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]


def test_the_range_is_checked(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "usage_summary", lambda *_a, **_k: pytest.fail("not reached"))
    monkeypatch.setattr(routes, "usage_compliance", lambda *_a, **_k: pytest.fail("not reached"))
    for path in (BASE, f"{BASE}/compliance"):
        response = client.get(path, params={"from": "2026-12-05", "to": "2026-12-01"})
        assert response.status_code == 422 and response.json()["detail"]["code"] == "invalid_range"
        response = client.get(path, params={"from": "2025-01-01", "to": "2026-12-01"})
        assert response.json()["detail"]["code"] == "invalid_range"
    assert client.get(f"{BASE}/logs", params={"from": "2026-12-05", "to": "2026-12-01"}).status_code == 422


def test_a_missing_agreement_is_404(calls, monkeypatch) -> None:
    def missing(*_a: Any, **_k: Any) -> Any:
        raise AgreementNotFoundError()

    for name in ("usage_summary", "usage_compliance", "list_usage_events", "read_usage_settings"):
        monkeypatch.setattr(routes, name, missing)
    for path in (BASE, f"{BASE}/compliance", f"{BASE}/logs", f"{BASE}/settings"):
        assert client.get(path).status_code == 404, path


def test_compliance_answers_the_levels(calls, monkeypatch) -> None:
    deviation = {
        "day": DAY,
        "class_schema_id": CS,
        "class_name": "Customer",
        "access_type": "read",
        "used": 4120,
        "limit": 4000,
        "percent": 103,
        "permitted": True,
        "level": "red",
    }
    monkeypatch.setattr(
        routes,
        "usage_compliance",
        lambda *_a, **_k: {
            "agreement_id": ID,
            "agreement_status": "violated",
            "from": date(2026, 11, 5),
            "to": DAY,
            "as_of": DAY,
            "status": "red",
            "today_status": "red",
            "thresholds": {"warning_percent": 80, "exceeded_percent": 100},
            "counts": {"yellow": 0, "red": 1},
            "open_usage_breaches": 1,
            "deviations": [deviation],
            "truncated": False,
        },
    )
    response = client.get(f"{BASE}/compliance")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "red" and response.json()["deviations"][0]["percent"] == 103


def test_the_log_pages_and_filters(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def listing(_q: Any, tenant: str, agreement: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs)
        return [_event(), _event(id="e0000000-0000-4000-8000-000000000002")]

    monkeypatch.setattr(routes, "list_usage_events", listing)
    params = {"limit": 1, "access_type": "export", "party": "Globex", "from": "2026-12-01", "to": "2026-12-04"}
    response = client.get(f"{BASE}/logs", params=params)
    assert response.status_code == 200, response.text
    page = response.json()
    assert [item["id"] for item in page["items"]] == [EVENT] and page["next_cursor"]
    assert seen["access_type"] == "export" and seen["party"] == "Globex" and seen["limit"] == 2
    assert seen["since"] == date(2026, 12, 1) and seen["until"] == DAY
    client.get(f"{BASE}/logs", params={"cursor": page["next_cursor"]})
    assert seen["after"][1] == EVENT
    assert client.get(f"{BASE}/logs", params={"access_type": "delete"}).status_code == 422
    assert client.get(f"{BASE}/logs", params={"cursor": "%%%"}).status_code == 400


def test_a_report_is_audited_and_emails_each_new_alert(calls, monkeypatch) -> None:
    alert = {
        "day": DAY,
        "class_schema_id": CS,
        "class_name": "Customer",
        "access_type": "read",
        "used": 4120,
        "limit": 4000,
        "percent": 103,
        "permitted": True,
        "level": "red",
        "alert_level": "exceeded",
        "breach_id": BREACH,
        "tenant_id": "tenant-1",
        "agreement_id": ID,
        "title": "Customer data sharing",
    }
    seen: Dict[str, Any] = {}

    def report(_db: Any, tenant: str, agreement: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(tenant=tenant, agreement=agreement, quantity=body.events[0].quantity, actor=actor.label)
        return {
            "accepted": 1,
            "duplicates": 0,
            "alerts": [alert],
            "breaches": [BREACH],
            "moved": "violate",
            "from_status": "active",
            "agreement": _agreement("violated"),
        }

    monkeypatch.setattr(routes, "report_usage", report)
    response = client.post(f"{BASE}/events", json=EVENTS)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["accepted"] == 1 and body["moved"] == "violate" and body["alerts"][0]["alert_level"] == "exceeded"
    assert seen == {"tenant": "tenant-1", "agreement": ID, "quantity": 120, "actor": "ada@example.com"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        (
            "agreements.usage.report",
            {
                "agreement_id": ID,
                "version": 3,
                "from_status": "active",
                "to_status": "violated",
                "events": 1,
                "breach_ids": [BREACH],
            },
        )
    ]
    assert [item["breach_id"] for item in calls["emails"]] == [BREACH]


def test_a_quiet_report_sends_nothing(calls, monkeypatch) -> None:
    monkeypatch.setattr(
        routes,
        "report_usage",
        lambda *_a, **_k: {
            "accepted": 0,
            "duplicates": 1,
            "alerts": [],
            "breaches": [],
            "moved": None,
            "agreement": _agreement(),
        },
    )
    response = client.post(f"{BASE}/events", json=EVENTS)
    assert response.status_code == 201 and response.json()["duplicates"] == 1
    assert calls["emails"] == []
    assert calls["audit"][0][1]["from_status"] is None


def test_a_bad_report_is_422_before_the_store(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "report_usage", lambda *_a, **_k: pytest.fail("not reached"))
    assert client.post(f"{BASE}/events", json={"events": []}).status_code == 422
    bad = {"events": [{**EVENTS["events"][0], "access_type": "delete"}]}
    assert client.post(f"{BASE}/events", json=bad).status_code == 422


@pytest.mark.parametrize(
    "error,status,code",
    [
        (AgreementNotFoundError(), 404, "agreement_not_found"),
        (AgreementConflictError("no", code=CODE_NOT_IN_EFFECT, status="draft"), 409, CODE_NOT_IN_EFFECT),
        (
            AgreementUsageError("no", code=CODE_UNKNOWN_SHARED_CLASS, details={"ids": [CS]}),
            422,
            CODE_UNKNOWN_SHARED_CLASS,
        ),
        (AgreementUsageError("no", code="occurred_in_future"), 422, "occurred_in_future"),
    ],
)
def test_report_errors(calls, monkeypatch, error: Exception, status: int, code: str) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "report_usage", fail)
    response = client.post(f"{BASE}/events", json=EVENTS)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert calls["audit"] == [] and calls["emails"] == []


def test_settings_read_and_set(calls, monkeypatch) -> None:
    settings = {
        "agreement_id": ID,
        "archive_days": 90,
        "is_default": False,
        "ended_on": None,
        "retained_until": None,
        "updated_by": "ada@example.com",
        "updated_at": AT,
    }
    seen: Dict[str, Any] = {}

    def save(_db: Any, tenant: str, agreement: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(days=body.archive_days, actor=actor.label)
        return settings

    monkeypatch.setattr(
        routes, "read_usage_settings", lambda *_a: {**settings, "archive_days": 365, "is_default": True}
    )
    monkeypatch.setattr(routes, "save_usage_settings", save)
    assert client.get(f"{BASE}/settings").json()["is_default"] is True
    response = client.put(f"{BASE}/settings", json={"archive_days": 90})
    assert response.status_code == 200, response.text
    assert response.json()["archive_days"] == 90 and seen == {"days": 90, "actor": "ada@example.com"}
    assert calls["audit"] == [("agreements.usage.configure", {"agreement_id": ID})]
    assert client.put(f"{BASE}/settings", json={"archive_days": 4000}).status_code == 422
