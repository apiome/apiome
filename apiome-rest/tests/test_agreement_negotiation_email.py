"""Negotiation emails — CAG-1.4 (#6978): the wording, who is emailed, and that nothing can fail."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import pytest

from app import agreement_negotiation_email as email
from app.agreement_store import AgreementNotFoundError

ID = "00000000-0000-4000-8000-000000000001"
AGREEMENT: Dict[str, Any] = {
    "id": ID,
    "title": "Orders API SLA",
    "version": 3,
    "terms": [{"id": "term-1", "type": "uptime", "title": "Uptime Guarantee"}, {"id": "term-2", "type": "error_rate"}],
}
BASE = "https://app.example.com/"


def test_an_approval_request_names_the_version_and_links_to_negotiate() -> None:
    message = email.negotiation_message("approval", AGREEMENT, actor="ada@example.com", base_url=BASE)
    assert message.subject == "[Apiome] Approval requested: Orders API SLA"
    assert "ada@example.com submitted Orders API SLA for review" in message.text
    assert "Version 3 is waiting for each party's approval" in message.text
    link = f"https://app.example.com/ade/dashboard/agreements/{ID}/negotiate"
    assert message.text.endswith(f"Review and approve: {link}")
    assert f'<a href="{link}">Review and approve</a>' in message.html


def test_a_comment_email_quotes_the_comment_and_names_the_clause() -> None:
    message = email.negotiation_message(
        "comment",
        AGREEMENT,
        actor="bo@example.com",
        text="  Can we do <99.95%>?  ",
        clause="Uptime Guarantee",
        base_url=BASE,
    )
    assert message.subject == "[Apiome] New comment on Orders API SLA"
    assert "bo@example.com commented on the clause Uptime Guarantee in Orders API SLA (version 3)." in message.text
    assert "\nCan we do <99.95%>?\n" in message.text
    assert "<blockquote>Can we do &lt;99.95%&gt;?</blockquote>" in message.html
    whole = email.negotiation_message("comment", AGREEMENT, base_url=BASE)
    assert "Someone commented on the agreement in Orders API SLA" in whole.text and "<blockquote>" not in whole.html


def test_a_proposal_email_says_approvals_start_again_and_cuts_a_long_summary() -> None:
    message = email.negotiation_message("proposal", AGREEMENT, actor="ada@example.com", text="x" * 900, base_url=BASE)
    assert message.subject == "[Apiome] Changes proposed to Orders API SLA"
    assert "now at version 3, and every party is asked to approve again" in message.text
    quoted = message.text.split("\n")[2]
    assert len(quoted) == 500 and quoted.endswith("…")


def test_an_unknown_kind_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        email.negotiation_message("approved", AGREEMENT)


class _Db:
    """Answers the two reads of an email: the participants, then their addresses."""

    def __init__(self, participants: List[str], addresses: Dict[str, str]) -> None:
        self.participants = participants
        self.addresses = addresses

    def execute_query(self, sql: str, params: Tuple[Any, ...]) -> List[Dict[str, Any]]:
        if "apiome.tenant_users" in sql:
            assert "tu.status = 'active'" in sql
            return [{"user_id": user} for user in self.participants]
        assert "FROM apiome.users" in sql
        return [{"id": user, "email": self.addresses[user]} for user in params[0] if user in self.addresses]


@pytest.fixture
def agreement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email, "read_agreement", lambda _q, _t, _id: AGREEMENT)


def test_participants_are_emailed_and_the_actor_is_not(agreement: None) -> None:
    db = _Db(["u-ada", "u-bo", "u-cy"], {"u-ada": "ada@example.com", "u-bo": "bo@example.com"})
    sent: List[Tuple[str, str]] = []

    def send(to: str, subject: str, text: str, html: str) -> bool:
        sent.append((to, text))
        return True

    count = email.email_negotiation(
        db, "comment", tenant_id="t", agreement_id=ID, actor_id="u-ada", actor="ada@example.com",
        text="Raise it?", term_id="term-2", send=send,
    )  # fmt: skip
    # Ada acted; Cy has no address.
    assert count == 1 and [to for to, _ in sent] == ["bo@example.com"]
    assert "commented on the clause error rate in Orders API SLA" in sent[0][1]


def test_a_refused_send_is_not_counted(agreement: None) -> None:
    db = _Db(["u-bo"], {"u-bo": "bo@example.com"})
    assert email.email_negotiation(db, "proposal", tenant_id="t", agreement_id=ID, send=lambda *_a: False) == 0


def test_without_a_mailer_nothing_is_read_or_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(email.mailer, "is_configured", lambda: False)

    class NoDb:
        def execute_query(self, *_args: Any) -> Any:
            raise AssertionError("no mailer: the database must not be read")

    assert email.email_negotiation(NoDb(), "approval", tenant_id="t", agreement_id=ID) == 0


def test_a_failure_never_escapes(monkeypatch: pytest.MonkeyPatch) -> None:
    def gone(*_args: Any) -> Any:
        raise AgreementNotFoundError()

    monkeypatch.setattr(email, "read_agreement", gone)
    assert email.email_negotiation(object(), "comment", tenant_id="t", agreement_id=ID, send=lambda *_a: True) == 0
