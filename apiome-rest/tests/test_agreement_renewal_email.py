"""Renewal emails and the lifecycle engine's pass — CAG-1.6 (#6980), CAG-2.3 (#6983).

The wording of a notice and of the auto-renewal emails, who is emailed, and that one pass runs the
steps in order, counts what they did and survives a step or an email failing. The steps themselves run
against a real database in ``test_agreement_lifecycle_store_db.py`` and ``test_agreement_renewal_store_db.py``.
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


def test_a_notice_says_when_the_agreement_ends_and_links_to_its_renewal_tab() -> None:
    message = email.renewal_message(NOTICE, base_url=BASE)
    assert message.subject == "[Apiome] Orders API SLA ends in 90 days"
    assert "Orders API SLA ends in 90 days, on 2027-03-04. This is its 90-day renewal notice." in message.text
    assert "Renew it from the Renewal tab" in message.text
    assert "or the agreement expires the day after" in message.text
    link = f"https://app.example.com/ade/dashboard/agreements/{ID}/renewal"
    assert message.text.endswith(f"Open the renewal settings: {link}")
    assert f'<a href="{link}">Open the renewal settings</a>' in message.html


def test_a_notice_of_an_auto_renewing_agreement_says_it_renews_on_its_own() -> None:
    message = email.renewal_message({**NOTICE, "mode": "auto"}, base_url=BASE)
    assert "set to renew automatically with the same terms" in message.text
    assert "opt out for 14 days" in message.text
    assert "expires the day after" not in message.text


AUTO: Dict[str, Any] = {
    "id": ID,
    "tenant_id": "tenant-1",
    "title": "Orders API SLA",
    "effective_end": date(2027, 3, 4),
    "new_effective_start": date(2027, 3, 5),
    "new_effective_end": date(2028, 3, 4),
    "opt_out_until": date(2027, 2, 15),
}


def test_a_scheduled_auto_renewal_names_the_period_and_the_opt_out_deadline() -> None:
    message = email.auto_renewal_message("scheduled", AUTO, base_url=BASE)
    assert message.subject == "[Apiome] Orders API SLA renews automatically — opt out by 2027-02-15"
    assert "for 2027-03-05 to 2028-03-04" in message.text
    assert "Any provider or consumer can opt out until 2027-02-15." in message.text
    assert "the agreement ends on 2027-03-04" in message.text
    assert message.text.endswith(f"/ade/dashboard/agreements/{ID}/renewal")


def test_an_applied_auto_renewal_says_it_is_a_new_version() -> None:
    message = email.auto_renewal_message("renewed", AUTO, base_url=BASE)
    assert message.subject == "[Apiome] Orders API SLA renewed for 2027-03-05 to 2028-03-04"
    assert "The renewal is a new version of the agreement." in message.text


def test_an_opt_out_names_the_party_the_reason_and_the_end() -> None:
    info = {**AUTO, "party": "Globex", "reason": "Moving to v2."}
    message = email.auto_renewal_message("opted_out", info, base_url=BASE)
    assert message.subject == "[Apiome] Globex opted out of renewing Orders API SLA"
    assert "Reason: Moving to v2." in message.text
    assert "it ends on 2027-03-04" in message.text
    without = email.auto_renewal_message("opted_out", {**AUTO, "party": "Globex"}, base_url=BASE)
    assert "Reason:" not in without.text


def test_an_auto_renewal_email_goes_to_every_participant(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: List[Any] = []
    monkeypatch.setattr(email, "participant_user_ids", lambda _q, tenant, agreement: ["u1", "u2"])
    monkeypatch.setattr(email, "user_emails", lambda _db, ids: [f"{user}@example.com" for user in ids])
    count = email.email_auto_renewal(
        _Db(), "renewed", AUTO, send=lambda to, subject, text, html: sent.append(to) or True
    )
    assert count == 2 and sent == ["u1@example.com", "u2@example.com"]
    monkeypatch.setattr(email.mailer, "is_configured", lambda: False)
    assert email.email_auto_renewal(_Db(), "renewed", AUTO) == 0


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
    """Replace the store steps with fakes that record their calls."""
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

    def apply(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
        calls.append(("apply", today, limit))
        return [{"id": "r1", "outcome": "renewed"}, {"id": "r2", "outcome": "cancelled"}]

    def schedule(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
        calls.append(("schedule", today, limit))
        return [{"id": "s1"}]

    monkeypatch.setattr(engine, "apply_due_renewals", apply)
    monkeypatch.setattr(engine, "expire_due", expire)
    monkeypatch.setattr(engine, "reconcile_due", reconcile)
    monkeypatch.setattr(engine, "schedule_auto_renewals", schedule)
    monkeypatch.setattr(engine, "claim_renewal_notices", claim)
    # The consent steps (CAG-2.2) find nothing here; tests/test_agreement_consent_email.py covers them.
    monkeypatch.setattr(engine, "expire_due_consent", lambda db, **_kwargs: [])
    monkeypatch.setattr(engine, "claim_consent_expiry_notices", lambda db, **_kwargs: [])

    def purge(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
        calls.append(("purge", today, limit))
        return [{"agreement_id": "p1", "events": 3, "alerts": 1}]

    # The usage retention step (CAG-2.4) purges one agreement's log.
    monkeypatch.setattr(engine, "purge_expired_usage", purge)
    # The recall escalation step (CAG-2.5) finds nothing here; tests/test_agreement_recall_engine.py covers it.
    monkeypatch.setattr(engine, "escalate_overdue_recalls", lambda db, **_kwargs: [])
    return calls


def test_a_pass_renews_then_expires_then_checks_compliance_then_schedules_and_notifies(steps: List[Any]) -> None:
    today = date(2026, 12, 4)
    notified: List[str] = []
    told: List[Any] = []
    result = engine.process_agreement_lifecycle(
        _Db(),
        today=today,
        limit=25,
        notify=lambda _db, notice: notified.append(notice["id"]) or 2,
        notify_renewal=lambda _db, event, row: told.append((event, row["id"])) or 1,
    )
    assert steps == [
        ("apply", today, 25),
        ("expire", today, 25),
        ("reconcile", 25),
        ("schedule", today, 25),
        ("claim", today, 25),
        ("purge", today, 25),
    ]
    assert notified == [ID, "a6"]
    # Only a renewal that was applied is announced; a cancelled one is not.
    assert told == [("renewed", "r1"), ("scheduled", "s1")]
    assert result == {
        "renewed": 1,
        "renewals_cancelled": 1,
        "expired": 2,
        "violated": 2,
        "restored": 1,
        "suspended": 0,
        "reinstated": 0,
        "terminated": 0,
        "renewals_scheduled": 1,
        "renewal_notices": 2,
        "consent_expired": 0,
        "consent_notices": 0,
        "usage_purged": 1,
        "recalls_escalated": 0,
        "emails": 6,
    }


def test_a_pass_counts_from_the_utc_day_by_default(steps: List[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine, "utc_today", lambda: date(2027, 1, 1))
    engine.process_agreement_lifecycle(_Db(), notify=lambda *_: 0, notify_renewal=lambda *_: 0)
    assert steps[0] == ("apply", date(2027, 1, 1), engine.BATCH_LIMIT)


def test_a_failing_step_does_not_stop_the_others(steps: List[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(db: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("deadlock")

    monkeypatch.setattr(engine, "expire_due", boom)
    monkeypatch.setattr(engine, "apply_due_renewals", boom)
    result = engine.process_agreement_lifecycle(
        _Db(), today=date(2026, 12, 4), notify=lambda *_: 1, notify_renewal=lambda *_: 0
    )
    assert result == {
        "renewed": 0,
        "renewals_cancelled": 0,
        "expired": 0,
        "violated": 2,
        "restored": 1,
        "suspended": 0,
        "reinstated": 0,
        "terminated": 0,
        "renewals_scheduled": 1,
        "renewal_notices": 2,
        "consent_expired": 0,
        "consent_notices": 0,
        "usage_purged": 1,
        "recalls_escalated": 0,
        "emails": 2,
    }


def test_a_failing_notice_does_not_stop_the_next(steps: List[Any]) -> None:
    def notify(_db: Any, notice: Dict[str, Any]) -> int:
        if notice["id"] == ID:
            raise RuntimeError("smtp is away")
        return 3

    def tell(_db: Any, event: str, row: Dict[str, Any]) -> int:
        raise RuntimeError("smtp is away")

    result = engine.process_agreement_lifecycle(_Db(), today=date(2026, 12, 4), notify=notify, notify_renewal=tell)
    assert result["renewal_notices"] == 2 and result["emails"] == 3
    assert result["renewed"] == 1 and result["renewals_scheduled"] == 1
