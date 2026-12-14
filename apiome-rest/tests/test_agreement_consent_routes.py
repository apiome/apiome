"""The consent routes without a database — CAG-2.2 (#6982).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, that ``status``
and ``export`` are not read as grant ids, status codes and error shapes, paging, the CSV / JSON
export and the audit rows. ``test_agreement_consent_store_db.py`` runs the real store.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_consent_routes as routes
from app import agreement_recall_email
from app.agreement_consent_store import (
    CODE_CONSENT_NOT_ACTIVE,
    CODE_NOT_OPEN_FOR_CONSENT,
    CODE_UNKNOWN_SHARED_CLASS,
    AgreementConsentError,
    ConsentNotFoundError,
)
from app.agreement_store import AgreementConflictError, AgreementNotFoundError
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
GRANT = "c0a50000-0000-4000-8000-000000000001"
CS = "c5000000-0000-4000-8000-000000000001"
BASE = f"/v1/tenants/acme/agreements/{ID}/consent"
AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
BODY = {
    "class_schema_id": CS,
    "granting_party": "Northwind",
    "granting_party_kind": "organization",
    "collection_method": "explicit_opt_in",
    "evidence_urls": ["https://docs.example.com/consent.pdf"],
}


def _grant(**extra: Any) -> Dict[str, Any]:
    """A grant as the store answers it."""
    return {
        "id": GRANT,
        "class_schema_id": CS,
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "granting_party": "Northwind",
        "granting_party_kind": "organization",
        "granting_party_reference": None,
        "collection_method": "explicit_opt_in",
        "granted_at": AT,
        "expires_at": None,
        "evidence_urls": ["https://docs.example.com/consent.pdf"],
        "note": None,
        "recorded_by": "ada@example.com",
        "recorded_at": AT,
        "status": "active",
        "expiring_soon": False,
        "ended_at": None,
        "ended_by": None,
        "ended_reason": None,
        **extra,
    }


def _entry(**extra: Any) -> Dict[str, Any]:
    """A log entry as the store answers it."""
    grant = _grant()
    keep = (
        "class_schema_id",
        "project_slug",
        "version_label",
        "class_name",
        "granting_party",
        "granting_party_kind",
        "granting_party_reference",
        "collection_method",
        "granted_at",
        "expires_at",
        "evidence_urls",
        "note",
        "recorded_by",
        "recorded_at",
    )
    return {"entry_id": GRANT, "grant_id": GRANT, "status": "active", **{k: grant[k] for k in keep}, **extra}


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


def test_recording_consent_needs_edit_and_is_audited(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def record(_db: Any, tenant: str, agreement: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(tenant=tenant, agreement=agreement, party=body.granting_party, actor=actor.label)
        return {**_grant(), "entries": [_entry()]}

    monkeypatch.setattr(routes, "record_consent", record)
    response = client.post(BASE, json=BODY)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "active"
    assert len(response.json()["entries"]) == 1
    assert seen == {"tenant": "tenant-1", "agreement": ID, "party": "Northwind", "actor": "ada@example.com"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [
        ("agreements.consent.record", {"agreement_id": ID, "consent_id": GRANT, "from_status": None, "to_status": None})
    ]


def test_recording_consent_that_reinstates_audits_the_move(calls, monkeypatch) -> None:
    def record(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        return {
            **_grant(),
            "entries": [_entry()],
            "moved": "reinstate",
            "from_status": "partially_active",
            "to_status": "active",
        }

    monkeypatch.setattr(routes, "record_consent", record)
    response = client.post(BASE, json=BODY)
    assert response.status_code == 201, response.text
    assert "moved" not in response.json()
    assert calls["audit"][0][1]["from_status"] == "partially_active"
    assert calls["audit"][0][1]["to_status"] == "active"


def test_a_bad_body_is_422_before_the_store(calls: Dict[str, List[Any]], monkeypatch) -> None:
    monkeypatch.setattr(routes, "record_consent", lambda *_a, **_k: pytest.fail("not reached"))
    assert client.post(BASE, json={**BODY, "evidence_urls": ["javascript:x"]}).status_code == 422
    assert client.post(BASE, json={**BODY, "collection_method": "verbal"}).status_code == 422


@pytest.mark.parametrize(
    "error,status,code",
    [
        (AgreementNotFoundError(), 404, "agreement_not_found"),
        (AgreementConflictError("no", code=CODE_NOT_OPEN_FOR_CONSENT, status="draft"), 409, CODE_NOT_OPEN_FOR_CONSENT),
        (
            AgreementConsentError("no", code=CODE_UNKNOWN_SHARED_CLASS, details={"class_schema_id": CS}),
            422,
            CODE_UNKNOWN_SHARED_CLASS,
        ),
        (AgreementConsentError("no", code="granted_in_future"), 422, "granted_in_future"),
    ],
)
def test_record_errors(calls, monkeypatch, error: Exception, status: int, code: str) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "record_consent", fail)
    response = client.post(BASE, json=BODY)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    assert calls["audit"] == []


def test_listing_pages_and_filters(calls: Dict[str, List[Any]], monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def listing(_q: Any, tenant: str, agreement: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs)
        return [_grant(), _grant(id="c0a50000-0000-4000-8000-000000000002")]

    monkeypatch.setattr(routes, "list_consent_grants", listing)
    response = client.get(BASE, params={"limit": 1, "status": "active", "class_schema_id": CS})
    assert response.status_code == 200, response.text
    page = response.json()
    assert [item["id"] for item in page["items"]] == [GRANT]
    assert page["next_cursor"]
    assert seen["status"] == "active" and seen["class_schema_id"] == CS and seen["limit"] == 2
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]

    client.get(BASE, params={"cursor": page["next_cursor"]})
    assert seen["after"][1] == GRANT


def test_listing_refuses_an_unknown_status(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "list_consent_grants", lambda *_a, **_k: [])
    assert client.get(BASE, params={"status": "pending"}).status_code == 422
    assert client.get(BASE, params={"cursor": "%%%"}).status_code == 400


def test_status_is_not_read_as_a_grant(calls, monkeypatch) -> None:
    summary = {
        "agreement_id": ID,
        "agreement_status": "active",
        "accepts_consent": True,
        "status": "partial",
        "classes_total": 2,
        "classes_consented": 1,
        "active_grants": 3,
        "expiring_soon": 1,
        "classes": [
            {
                "class_schema_id": CS,
                "project_slug": "crm",
                "version_label": "1.0.0",
                "class_name": "Customer",
                "consented": True,
                "active_grants": 3,
                "expiring_soon": 1,
                "next_expiry": AT,
            },
        ],
    }
    monkeypatch.setattr(routes, "consent_status", lambda *_a, **_k: summary)
    monkeypatch.setattr(routes, "read_consent_grant", lambda *_a, **_k: pytest.fail("status is not a grant"))
    response = client.get(f"{BASE}/status")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "partial"
    assert response.json()["classes"][0]["consented"] is True


def test_a_grant_reads_with_its_log(calls, monkeypatch) -> None:
    ended = _grant(status="revoked", ended_at=AT, ended_by="ada@example.com", ended_reason="withdrawn")
    detail = {**ended, "entries": [_entry(), _entry(entry_id="e2", status="revoked", note="withdrawn")]}
    monkeypatch.setattr(routes, "read_consent_grant", lambda _q, _t, _a, grant_id: {**detail, "id": grant_id})
    response = client.get(f"{BASE}/{GRANT}")
    assert response.status_code == 200, response.text
    assert [entry["status"] for entry in response.json()["entries"]] == ["active", "revoked"]

    def missing(*_args: Any, **_kwargs: Any) -> Any:
        raise ConsentNotFoundError()

    monkeypatch.setattr(routes, "read_consent_grant", missing)
    response = client.get(f"{BASE}/{GRANT}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_consent_not_found"


NOTICE = "70000000-0000-4000-8000-000000000001"


def _notice(**extra: Any) -> Dict[str, Any]:
    """A recall notice as the recall store answers it."""
    return {
        "id": NOTICE,
        "grant_id": GRANT,
        "revocation_id": "c0a50000-0000-4000-8000-000000000002",
        "class_schema_id": CS,
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "granting_party": "Northwind",
        "consumer_parties": ["Contoso"],
        "reason": "withdrawn by email",
        "deadline_days": 30,
        "deadline_at": AT,
        "sent_by": "ada@example.com",
        "sent_at": AT,
        "status": "pending",
        "late": False,
        **extra,
    }


def test_revoking_needs_a_reason_and_edit_runs_the_cascade_and_is_audited(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    emailed: List[Any] = []

    def revoke(_db: Any, _tenant: str, _agreement: str, grant_id: str, body: Any, *, actor: Any) -> Dict[str, Any]:
        seen.update(grant=grant_id, reason=body.reason, days=body.recall_deadline_days)
        return {
            **_grant(status="revoked", ended_reason=body.reason),
            "entries": [_entry()],
            "recall_notice": _notice(deadline_days=body.recall_deadline_days),
            "agreement_status": "partially_active",
            "from_status": "active",
            "moved": "suspend",
            "agreement_title": "Data share",
            "agreement_version": 3,
        }

    monkeypatch.setattr(routes, "revoke_with_recall", revoke)
    monkeypatch.setattr(agreement_recall_email, "email_recall_notice", lambda _db, notice: emailed.append(notice) or 1)
    assert client.post(f"{BASE}/{GRANT}/revoke", json={}).status_code == 422
    assert client.post(f"{BASE}/{GRANT}/revoke", json={"reason": "x", "recall_deadline_days": 0}).status_code == 422
    assert client.post(f"{BASE}/{GRANT}/revoke", json={"reason": "x", "recall_deadline_days": 366}).status_code == 422
    response = client.post(f"{BASE}/{GRANT}/revoke", json={"reason": "withdrawn by email", "recall_deadline_days": 14})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "revoked"
    assert body["recall_notice"]["deadline_days"] == 14
    assert body["agreement_status"] == "partially_active" and body["moved"] == "suspend"
    assert seen == {"grant": GRANT, "reason": "withdrawn by email", "days": 14}
    assert calls["permissions"][-1] == (Resource.AGREEMENTS, Action.EDIT)
    assert calls["audit"] == [
        (
            "agreements.consent.revoke",
            {
                "agreement_id": ID,
                "consent_id": GRANT,
                "recall_notice_id": NOTICE,
                "version": 3,
                "from_status": "active",
                "to_status": "partially_active",
            },
        )
    ]
    # The recall notice is emailed after the response, with what the email needs.
    assert emailed and emailed[0]["id"] == NOTICE and emailed[0]["title"] == "Data share"
    assert emailed[0]["tenant_id"] == "tenant-1" and emailed[0]["agreement_id"] == ID


def test_revoking_defaults_to_a_30_day_deadline(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def revoke(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        seen["days"] = _args[4].recall_deadline_days
        return {
            **_grant(status="revoked"),
            "entries": [_entry()],
            "recall_notice": _notice(),
            "agreement_status": "violated",
            "from_status": "violated",
            "moved": None,
            "agreement_title": "Data share",
            "agreement_version": 3,
        }

    monkeypatch.setattr(routes, "revoke_with_recall", revoke)
    monkeypatch.setattr(agreement_recall_email, "email_recall_notice", lambda *_a, **_k: 0)
    response = client.post(f"{BASE}/{GRANT}/revoke", json={"reason": "No"})
    assert response.status_code == 200, response.text
    assert seen == {"days": 30}
    assert response.json()["moved"] is None
    assert "from_status" not in calls["audit"][0][1] or calls["audit"][0][1]["from_status"] is None


def test_revoking_an_ended_grant_is_409(calls, monkeypatch) -> None:
    def ended(*_args: Any, **_kwargs: Any) -> Any:
        raise AgreementConflictError("ended", code=CODE_CONSENT_NOT_ACTIVE, status="expired")

    monkeypatch.setattr(routes, "revoke_with_recall", ended)
    response = client.post(f"{BASE}/{GRANT}/revoke", json={"reason": "x"})
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": CODE_CONSENT_NOT_ACTIVE,
        "message": "ended",
        "status": "expired",
    }
    assert calls["audit"] == []


def _log(truncated: bool = False) -> Dict[str, Any]:
    """The store's audit-trail answer."""
    return {
        "agreement": {"id": ID, "title": "Data share", "status": "active"},
        "entries": [_entry(), _entry(entry_id="e2", status="revoked", note="withdrawn")],
        "truncated": truncated,
    }


def test_export_is_a_csv_download_by_default(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "list_consent_log", lambda *_a, **_k: _log())
    response = client.get(f"{BASE}/export")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == f'attachment; filename="agreement-{ID}-consent.csv"'
    assert response.headers["x-apiome-truncated"] == "false"
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0][:3] == ["entry_id", "grant_id", "status"]
    assert [row[2] for row in rows[1:]] == ["active", "revoked"]
    assert calls["audit"] == []


def test_export_as_json_says_when_it_was_cut(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "list_consent_log", lambda *_a, **_k: _log(truncated=True))
    response = client.get(f"{BASE}/export", params={"format": "json"})
    assert response.status_code == 200, response.text
    assert response.headers["x-apiome-truncated"] == "true"
    document = json.loads(response.text)
    assert document["format"] == "apiome.agreement-consent-log/v1"
    assert document["truncated"] is True
    assert document["agreement"]["title"] == "Data share"
    assert len(document["entries"]) == 2
    assert client.get(f"{BASE}/export", params={"format": "xml"}).status_code == 422


def test_a_consent_audit_row_names_the_grant_and_nothing_personal() -> None:
    from app.agreements_audit import record_agreement_audit

    rows: List[Dict[str, Any]] = []
    fake = SimpleNamespace(write_access_audit=lambda **row: rows.append(row) or True)
    assert record_agreement_audit(fake, AUTH, "agreements.consent.revoke", agreement_id=ID, consent_id=GRANT)
    assert rows[0]["action"] == "agreements.consent.revoke"
    assert rows[0]["detail"] == {"agreement_id": ID, "consent_id": GRANT}
