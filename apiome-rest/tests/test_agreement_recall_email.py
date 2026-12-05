"""Data recall emails and the engine's escalation step — CAG-2.5 (#6985)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from app import agreement_lifecycle as engine
from app import agreement_recall_email as email

ID = "00000000-0000-4000-8000-000000000001"
DEADLINE = datetime(2027, 1, 3, 12, 0, tzinfo=timezone.utc)
NOTICE: Dict[str, Any] = {
    "id": "70000000-0000-4000-8000-000000000001",
    "tenant_id": "tenant-1",
    "agreement_id": ID,
    "title": "Customer data sharing",
    "class_name": "Customer",
    "project_slug": "crm",
    "version_label": "1.0.0",
    "granting_party": "Northwind",
    "consumer_parties": ["Globex", "Initech"],
    "reason": "The subject withdrew consent.",
    "deadline_at": DEADLINE,
}
ESCALATION: Dict[str, Any] = {
    "notice_id": NOTICE["id"],
    "tenant_id": "tenant-1",
    "agreement_id": ID,
    "title": "Customer data sharing",
    "class_name": "Customer",
    "project_slug": "crm",
    "version_label": "1.0.0",
    "granting_party": "Northwind",
    "consumer_parties": ["Globex"],
    "deadline_at": DEADLINE,
    "acknowledged": True,
    "breach_id": "b4ea0000-0000-4000-8000-000000000001",
    "moved": "violate",
    "from_status": "partially_active",
}


def test_the_recall_notice_says_what_by_when_and_links_the_consent_tab() -> None:
    message = email.recall_notice_message(NOTICE, base_url="https://app.example.com")
    assert message.subject == "[Apiome] Data recall: delete Customer data by 2027-01-03 (Customer data sharing)"
    assert "Northwind revoked consent to share Customer (crm 1.0.0)" in message.text
    assert "Reason: The subject withdrew consent." in message.text
    assert "Globex and Initech must delete or return the data" in message.text
    assert f"https://app.example.com/ade/dashboard/agreements/{ID}/consent" in message.text
    assert "<p>" in message.html and "&lt;" not in message.html


def test_the_html_is_escaped() -> None:
    message = email.recall_notice_message({**NOTICE, "reason": "<script>x</script>"}, base_url="https://a.example")
    assert "<script>" not in message.html and "&lt;script&gt;" in message.html


def test_the_escalation_says_which_step_is_missing() -> None:
    acknowledged = email.recall_escalation_message(ESCALATION, base_url="https://a.example")
    assert acknowledged.subject == "[Apiome] Compliance violation: data recall overdue on Customer data sharing"
    assert "Globex acknowledged the recall but has not confirmed" in acknowledged.text
    silent = email.recall_escalation_message({**ESCALATION, "acknowledged": False, "consumer_parties": []})
    assert "the consumer has not acknowledged or confirmed" in silent.text
    assert "A breach was opened" in silent.text


def test_the_notice_goes_to_the_participants(monkeypatch) -> None:
    sent: List[str] = []
    monkeypatch.setattr(email, "participant_user_ids", lambda _q, tenant, agreement: ["u1", "u2"])
    monkeypatch.setattr(email, "user_emails", lambda _db, ids: [f"{uid}@example.com" for uid in ids])
    db = SimpleNamespace(execute_query=lambda *_a: [])
    count = email.email_recall_notice(db, NOTICE, send=lambda address, *_rest: sent.append(address) or True)
    assert count == 2 and sent == ["u1@example.com", "u2@example.com"]


def test_the_escalation_goes_to_the_admins(monkeypatch) -> None:
    sent: List[str] = []
    monkeypatch.setattr(email, "tenant_admin_ids", lambda _cursor, tenant: [f"{tenant}-admin"])
    monkeypatch.setattr(email, "user_emails", lambda _db, ids: [f"{uid}@example.com" for uid in ids])
    db = SimpleNamespace(_guarded_tx=lambda work: work(None))
    count = email.email_recall_escalation(db, ESCALATION, send=lambda address, *_rest: sent.append(address) or True)
    assert count == 1 and sent == ["tenant-1-admin@example.com"]


def test_no_mailer_sends_nothing_and_a_failure_never_raises(monkeypatch) -> None:
    monkeypatch.setattr(email.mailer, "is_configured", lambda: False)
    assert email.email_recall_notice(SimpleNamespace(), NOTICE) == 0
    assert email.email_recall_escalation(SimpleNamespace(), ESCALATION) == 0

    def boom(*_args: Any) -> Any:
        raise RuntimeError("db is away")

    monkeypatch.setattr(email, "participant_user_ids", boom)
    assert email.email_recall_notice(SimpleNamespace(execute_query=boom), NOTICE, send=lambda *_a: True) == 0
    assert email.email_recall_escalation(SimpleNamespace(_guarded_tx=boom), ESCALATION, send=lambda *_a: True) == 0


# ------------------------------------------------------------------------------- the engine's step


@pytest.fixture
def quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every other lifecycle step finds nothing."""
    for name in (
        "apply_due_renewals",
        "expire_due",
        "reconcile_due",
        "schedule_auto_renewals",
        "claim_renewal_notices",
        "expire_due_consent",
        "claim_consent_expiry_notices",
        "purge_expired_usage",
    ):
        monkeypatch.setattr(engine, name, lambda *_a, **_k: [])


def test_a_pass_escalates_audits_and_emails_each_overdue_recall(quiet, monkeypatch) -> None:
    now = datetime(2027, 1, 4, tzinfo=timezone.utc)
    seen: Dict[str, Any] = {}
    audits: List[Any] = []

    def escalate(_db: Any, *, now: datetime, limit: int) -> List[Dict[str, Any]]:
        seen.update(now=now, limit=limit)
        return [dict(ESCALATION), {**ESCALATION, "notice_id": "n2", "moved": None}]

    monkeypatch.setattr(engine, "escalate_overdue_recalls", escalate)
    monkeypatch.setattr(engine, "record_engine_agreement_audit", lambda *args, **kwargs: audits.append((args, kwargs)))
    told: List[str] = []
    result = engine.process_agreement_lifecycle(
        SimpleNamespace(),
        today=date(2027, 1, 4),
        now=now,
        limit=7,
        notify=lambda *_a: 0,
        notify_renewal=lambda *_a: 0,
        notify_recall=lambda _db, row: told.append(row["notice_id"]) or 2,
    )
    assert seen == {"now": now, "limit": 7}
    assert told == [NOTICE["id"], "n2"]
    assert (result["recalls_escalated"], result["violated"], result["emails"]) == (2, 1, 4)
    assert [args[2] for args, _ in audits] == ["agreements.recall.escalate"] * 2
    first = audits[0][1]
    assert first["agreement_id"] == ID
    assert first["detail"]["recall_notice_id"] == NOTICE["id"]
    assert first["detail"]["breach_id"] == ESCALATION["breach_id"]
    assert (first["detail"]["from_status"], first["detail"]["to_status"]) == ("partially_active", "violated")
    assert audits[1][1]["detail"]["to_status"] is None


def test_a_failing_escalation_email_does_not_stop_the_next(quiet, monkeypatch) -> None:
    monkeypatch.setattr(
        engine, "escalate_overdue_recalls", lambda *_a, **_k: [dict(ESCALATION), {**ESCALATION, "notice_id": "n2"}]
    )
    monkeypatch.setattr(engine, "record_engine_agreement_audit", lambda *_a, **_k: True)

    def notify(_db: Any, row: Dict[str, Any]) -> int:
        if row["notice_id"] == NOTICE["id"]:
            raise RuntimeError("smtp is away")
        return 1

    result = engine.process_agreement_lifecycle(
        SimpleNamespace(),
        today=date(2027, 1, 4),
        notify=lambda *_a: 0,
        notify_renewal=lambda *_a: 0,
        notify_recall=notify,
    )
    assert result["recalls_escalated"] == 2 and result["emails"] == 1


def test_the_engine_audit_row_is_the_engine() -> None:
    from app.agreements_audit import record_engine_agreement_audit

    rows: List[Dict[str, Any]] = []
    fake = SimpleNamespace(write_access_audit=lambda **row: rows.append(row))
    assert record_engine_agreement_audit(
        fake, "tenant-1", "agreements.recall.escalate", agreement_id=ID, detail={"breach_id": "b1", "to_status": None}
    )
    assert rows[0]["actor_id"] is None and rows[0]["actor_label"] == "Lifecycle engine"
    assert rows[0]["source"] == "system" and rows[0]["target"] == f"agreement/{ID}"
    assert rows[0]["detail"] == {"agreement_id": ID, "breach_id": "b1"}
    with pytest.raises(ValueError):
        record_engine_agreement_audit(fake, "tenant-1", "agreements.consent.revoke", agreement_id=ID, detail={})
