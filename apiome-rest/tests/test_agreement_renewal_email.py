"""Renewal notices and the lifecycle engine's pass — CAG-1.6 (#6980).

The wording of a notice, who is emailed, and that one pass runs the three steps in order, counts what
they did and survives a step or a notice failing. The steps themselves run against a real database
in ``test_agreement_lifecycle_store_db.py``.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List

import pytest

from app import agreement_lifecycle as engine
from app import agreement_renewal_email as email

ID = "00000000-0000-4000-8000-000000000001"
BASE = "https://app.example.com/"
NOTICE: Dict[str, Any] = {
    "id": ID,
    "tenant_id": "tenant-1",
    "title": "Orders API SLA",
    "effective_end": date(2027, 3, 4),
    "days_before": 90,
    "days_left": 90,
}


def test_a_notice_says_when_the_agreement_ends_and_links_to_it() -> None:
    message = email.renewal_message(NOTICE, base_url=BASE)
    assert message.subject == "[Apiome] Orders API SLA ends in 90 days"
    assert "Orders API SLA ends in 90 days, on 2027-03-04. This is its 90-day renewal notice." in message.text
    assert "or the agreement expires the day after" in message.text
    link = f"https://app.example.com/ade/dashboard/agreements/{ID}/terms"
    assert message.text.endswith(f"Open the agreement: {link}")
    assert f'<a href="{link}">Open the agreement</a>' in message.html


@pytest.mark.parametrize("days_left, words", [(1, "in 1 day"), (0, "today"), (17, "in 17 days")])
def test_a_late_notice_counts_the_days_actually_left(days_left: int, words: str) -> None:
    message = email.renewal_message({**NOTICE, "days_before": 30, "days_left": days_left}, base_url=BASE)
    assert message.subject == f"[Apiome] Orders API SLA ends {words}"
    assert "30-day renewal notice" in message.text


def test_a_title_is_escaped_in_the_html() -> None:
    message = email.renewal_message({**NOTICE, "title": "<b>SLA</b>"}, base_url=BASE)
    assert "<b>SLA</b>" not in message.html and "&lt;b&gt;SLA&lt;/b&gt;" in message.html


def test_every_participant_is_emailed(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: List[Any] = []
    monkeypatch.setattr(email, "participant_user_ids", lambda _q, tenant, agreement: [f"{tenant}:{agreement}", "u2"])
    monkeypatch.setattr(email, "user_emails", lambda _db, ids: [f"{user}@example.com" for user in ids])
    count = email.email_renewal(
        object.__new__(_Db), NOTICE, send=lambda to, subject, text, html: sent.append((to, subject)) or True
    )
    assert count == 2
    assert sent == [
        (f"tenant-1:{ID}@example.com", "[Apiome] Orders API SLA ends in 90 days"),
        ("u2@example.com", "[Apiome] Orders API SLA ends in 90 days"),
    ]


class _Db:
    execute_query = None


def test_nothing_is_sent_without_a_mailer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email.mailer, "is_configured", lambda: False)
    monkeypatch.setattr(email, "participant_user_ids", lambda *_: pytest.fail("no mailer, no lookup"))
    assert email.email_renewal(_Db(), NOTICE) == 0


def test_a_failing_lookup_or_sender_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: Any) -> Any:
        raise RuntimeError("database is away")

    monkeypatch.setattr(email, "participant_user_ids", boom)
    assert email.email_renewal(_Db(), NOTICE, send=lambda *_: True) == 0


# ------------------------------------------------------------------------------------- the pass


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> List[Any]:
    """Replace the three store steps with fakes that record their calls."""
    calls: List[Any] = []

    def expire(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
        calls.append(("expire", today, limit))
        return [{"id": "a1"}, {"id": "a2"}]

    def reconcile(db: Any, *, limit: int) -> List[Dict[str, Any]]:
        calls.append(("reconcile", limit))
        return [{"id": "a3", "moved": "violate"}, {"id": "a4", "moved": "restore"}, {"id": "a5", "moved": "violate"}]

    def claim(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
        calls.append(("claim", today, limit))
        return [dict(NOTICE), {**NOTICE, "id": "a6", "days_before": 30}]

    monkeypatch.setattr(engine, "expire_due", expire)
    monkeypatch.setattr(engine, "reconcile_due", reconcile)
    monkeypatch.setattr(engine, "claim_renewal_notices", claim)
    # The consent steps (CAG-2.2) find nothing here; tests/test_agreement_consent_email.py covers them.
    monkeypatch.setattr(engine, "expire_due_consent", lambda db, **_kwargs: [])
    monkeypatch.setattr(engine, "claim_consent_expiry_notices", lambda db, **_kwargs: [])
    return calls


def test_a_pass_expires_then_checks_compliance_then_sends_the_notices(steps: List[Any]) -> None:
    today = date(2026, 12, 4)
    notified: List[str] = []
    result = engine.process_agreement_lifecycle(
        _Db(), today=today, limit=25, notify=lambda _db, notice: notified.append(notice["id"]) or 2
    )
    assert steps == [("expire", today, 25), ("reconcile", 25), ("claim", today, 25)]
    assert notified == [ID, "a6"]
    assert result == {
        "expired": 2,
        "violated": 2,
        "restored": 1,
        "renewal_notices": 2,
        "consent_expired": 0,
        "consent_notices": 0,
        "emails": 4,
    }


def test_a_pass_counts_from_the_utc_day_by_default(steps: List[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "utc_today", lambda: date(2027, 1, 1))
    engine.process_agreement_lifecycle(_Db(), notify=lambda *_: 0)
    assert steps[0] == ("expire", date(2027, 1, 1), engine.BATCH_LIMIT)


def test_a_failing_step_does_not_stop_the_others(steps: List[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(db: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("deadlock")

    monkeypatch.setattr(engine, "expire_due", boom)
    result = engine.process_agreement_lifecycle(_Db(), today=date(2026, 12, 4), notify=lambda *_: 1)
    assert result == {
        "expired": 0,
        "violated": 2,
        "restored": 1,
        "renewal_notices": 2,
        "consent_expired": 0,
        "consent_notices": 0,
        "emails": 2,
    }


def test_a_failing_notice_does_not_stop_the_next(steps: List[Any]) -> None:
    def notify(_db: Any, notice: Dict[str, Any]) -> int:
        if notice["id"] == ID:
            raise RuntimeError("smtp is away")
        return 3

    result = engine.process_agreement_lifecycle(_Db(), today=date(2026, 12, 4), notify=notify)
    assert result["renewal_notices"] == 2 and result["emails"] == 3
