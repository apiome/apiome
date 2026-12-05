"""Data usage alert emails — CAG-2.4 (#6984)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from app import agreement_usage_email as email

ALERT: Dict[str, Any] = {
    "tenant_id": "tenant-1",
    "agreement_id": "a-1",
    "title": "Customer data sharing",
    "class_name": "Customer",
    "access_type": "read",
    "day": date(2026, 12, 4),
    "used": 3300,
    "limit": 4000,
    "percent": 82,
    "alert_level": "warning",
    "breach_id": None,
}


def test_the_link_opens_the_usage_tab() -> None:
    assert email.usage_link("a-1") == "/ade/dashboard/agreements/a-1/usage"


def test_a_warning_names_the_share_of_the_limit() -> None:
    message = email.usage_alert_message(ALERT, base_url="https://app.example.com")
    assert message.subject == "[Apiome] Usage at 82%: reads of Customer on Customer data sharing"
    assert "reached 3,300 of the 4,000 a day allowed on 2026-12-04 (82%)" in message.text
    assert "https://app.example.com/ade/dashboard/agreements/a-1/usage" in message.text
    assert "<a href=" in message.html


def test_an_exceeded_alert_says_whether_a_breach_was_opened() -> None:
    opened = email.usage_alert_message({**ALERT, "alert_level": "exceeded", "used": 4100, "breach_id": "b-1"})
    assert opened.subject.startswith("[Apiome] Usage limit exceeded: reads of Customer")
    assert "A breach of the data-sharing clause was opened." in opened.text
    already = email.usage_alert_message({**ALERT, "alert_level": "exceeded", "used": 4100})
    assert "already open" in already.text


def test_a_type_not_permitted_reads_as_such() -> None:
    message = email.usage_alert_message({**ALERT, "access_type": "export", "alert_level": "exceeded", "limit": 0})
    assert message.subject.startswith("[Apiome] Usage not permitted: exports of Customer")
    assert "are not permitted by the data sharing" in message.text


def test_it_mails_every_participant(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: List[str] = []
    monkeypatch.setattr(email, "participant_user_ids", lambda _q, tenant, agreement: [f"{tenant}:{agreement}", "u2"])
    monkeypatch.setattr(email, "user_emails", lambda _db, ids: [f"{i}@example.com" for i in ids])
    db = SimpleNamespace(execute_query=lambda *_a: [])
    count = email.email_usage_alert(db, ALERT, send=lambda address, *_rest: sent.append(address) or True)
    assert count == 2 and sent == ["tenant-1:a-1@example.com", "u2@example.com"]


def test_without_a_mailer_nothing_is_looked_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email.mailer, "is_configured", lambda: False)
    monkeypatch.setattr(email, "participant_user_ids", lambda *_: pytest.fail("no mailer, no lookup"))
    assert email.email_usage_alert(SimpleNamespace(), ALERT) == 0


def test_a_failure_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any) -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(email, "participant_user_ids", boom)
    assert email.email_usage_alert(SimpleNamespace(execute_query=None), ALERT, send=lambda *_a: True) == 0
