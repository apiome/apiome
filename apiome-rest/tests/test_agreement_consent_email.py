"""Consent expiry notices and the engine's consent steps — CAG-2.2 (#6982).

The wording of both notices, who is emailed, and that one lifecycle pass expires lapsed grants,
emails only the notices that should go out and survives a failing step or notice. The steps
themselves run against a real database in ``test_agreement_consent_store_db.py``.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, List

import pytest

from app import agreement_consent_email as email
from app import agreement_lifecycle as engine

ID = "00000000-0000-4000-8000-000000000001"
BASE = "https://app.example.com/"
NOTICE: Dict[str, Any] = {
    "grant_id": "c0a50000-0000-4000-8000-000000000001",
    "tenant_id": "tenant-1",
    "agreement_id": ID,
    "title": "Customer data sharing",
    "agreement_status": "active",
    "class_name": "Customer",
    "project_slug": "crm",
    "version_label": "1.0.0",
    "granting_party": "Northwind",
    "expires_at": datetime(2027, 1, 3, 23, 0, tzinfo=timezone.utc),
}
LINK = f"https://app.example.com/ade/dashboard/agreements/{ID}/consent"


class _Db:
    execute_query = None


def test_the_30_day_notice_names_the_party_the_class_and_the_day() -> None:
    message = email.consent_message(NOTICE, expired=False, base_url=BASE)
    assert message.subject == "[Apiome] Consent expires 2027-01-03: Northwind on Customer data sharing"
    assert (
        "Northwind's consent to share Customer (crm 1.0.0) under Customer data sharing expires on 2027-01-03."
        in message.text
    )
    assert "renew it" in message.text
    assert message.text.endswith(f"Open the agreement's consent: {LINK}")
    assert f'<a href="{LINK}">' in message.html


def test_the_expired_notice_says_it_lapsed() -> None:
    message = email.consent_message(NOTICE, expired=True, base_url=BASE)
    assert message.subject == "[Apiome] Consent expired: Northwind on Customer data sharing"
    assert "expired on 2027-01-03" in message.text


def test_names_are_escaped_in_the_html() -> None:
    message = email.consent_message({**NOTICE, "granting_party": "<i>Eve</i>"}, expired=False, base_url=BASE)
    assert "<i>Eve</i>" not in message.html and "&lt;i&gt;Eve&lt;/i&gt;" in message.html


def test_every_participant_is_emailed(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: List[Any] = []
    monkeypatch.setattr(email, "participant_user_ids", lambda _q, tenant, agreement: [f"{tenant}:{agreement}", "u2"])
    monkeypatch.setattr(email, "user_emails", lambda _db, ids: [f"{user}@example.com" for user in ids])
    count = email.email_consent_notice(
        _Db(), NOTICE, expired=True, send=lambda to, subject, text, html: sent.append(to) or True
    )
    assert count == 2
    assert sent == [f"tenant-1:{ID}@example.com", "u2@example.com"]


def test_nothing_is_sent_without_a_mailer_and_failures_never_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email.mailer, "is_configured", lambda: False)
    monkeypatch.setattr(email, "participant_user_ids", lambda *_: pytest.fail("no mailer, no lookup"))
    assert email.email_consent_notice(_Db(), NOTICE, expired=False) == 0

    def boom(*_args: Any) -> Any:
        raise RuntimeError("database is away")

    monkeypatch.setattr(email, "participant_user_ids", boom)
    assert email.email_consent_notice(_Db(), NOTICE, expired=False, send=lambda *_: True) == 0


# ------------------------------------------------------------------------------------- the pass

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> List[Any]:
    """Agreement steps find nothing; the consent steps answer two expiries and one 30-day notice."""
    calls: List[Any] = []
    monkeypatch.setattr(engine, "expire_due", lambda db, **_k: [])
    monkeypatch.setattr(engine, "reconcile_due", lambda db, **_k: [])
    monkeypatch.setattr(engine, "claim_renewal_notices", lambda db, **_k: [])
    monkeypatch.setattr(engine, "apply_due_renewals", lambda db, **_k: [])
    monkeypatch.setattr(engine, "schedule_auto_renewals", lambda db, **_k: [])
    monkeypatch.setattr(engine, "purge_expired_usage", lambda db, **_k: [])

    def expire(db: Any, *, now: datetime, limit: int) -> List[Dict[str, Any]]:
        calls.append(("expire", now, limit))
        return [{**NOTICE, "notify": True}, {**NOTICE, "grant_id": "quiet", "notify": False}]

    def claim(db: Any, *, now: datetime, limit: int) -> List[Dict[str, Any]]:
        calls.append(("claim", now, limit))
        return [{**NOTICE, "grant_id": "soon"}]

    monkeypatch.setattr(engine, "expire_due_consent", expire)
    monkeypatch.setattr(engine, "claim_consent_expiry_notices", claim)
    return calls


def test_a_pass_expires_grants_and_sends_only_the_due_notices(steps: List[Any]) -> None:
    sent: List[Any] = []

    def notify(_db: Any, notice: Dict[str, Any], *, expired: bool) -> int:
        sent.append((notice["grant_id"], expired))
        return 2

    result = engine.process_agreement_lifecycle(
        _Db(), today=date(2026, 12, 4), now=NOW, limit=25, notify=lambda *_: 0, notify_consent=notify
    )
    assert steps == [("expire", NOW, 25), ("claim", NOW, 25)]
    assert sent == [(NOTICE["grant_id"], True), ("soon", False)]
    assert result["consent_expired"] == 2 and result["consent_notices"] == 2 and result["emails"] == 4


def test_a_failing_consent_step_or_notice_does_not_stop_the_pass(steps: List[Any], monkeypatch) -> None:
    def boom(db: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("deadlock")

    monkeypatch.setattr(engine, "expire_due_consent", boom)

    def notify(_db: Any, notice: Dict[str, Any], *, expired: bool) -> int:
        raise RuntimeError("smtp is away")

    result = engine.process_agreement_lifecycle(_Db(), now=NOW, notify=lambda *_: 0, notify_consent=notify)
    assert result["consent_expired"] == 0 and result["consent_notices"] == 1 and result["emails"] == 0
