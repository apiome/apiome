"""Contract notifications and webhooks — SCT-7.3 (#7414).

Without a database: the owner fallbacks, the webhook payload goldens, the sentences and the email, who
hears about what, and the outbox loop. ``UPDATE_CONTRACT_EVENT_GOLDENS=1`` rewrites the goldens.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from app import contract_events as events
from app import contract_run_service
from app.contract_store import ContractNotFoundError
from app.owner_routing import OwnerRecipients, OwnerTeam, RoutingOutcome

GOLDENS = Path(__file__).parent / "fixtures" / "contract_events"

CONTRACT: Dict[str, Any] = {
    "id": "00000000-0000-4000-8000-0000000000c1",
    "slug": "mobile-checkout",
    "name": "Mobile checkout",
    "project": {
        "id": "00000000-0000-4000-8000-0000000000a1",
        "slug": "payments-api",
        "name": "Payments API",
        "deleted": False,
    },
    "owner_team": {"id": "team-own", "slug": "mobile", "name": "Mobile", "deleted": False},
    "consumer": {"id": "consumer-1", "slug": "app", "name": "App", "deleted": False},
}

COMPLETED: Dict[str, Any] = {
    "policy_target": "latest-published",
    "verdict": "failed",
    "run": 148,
    "revision": 3,
    "trigger": "publish",
    "version_id": "00000000-0000-4000-8000-0000000000b2",
    "version_label": "2.0.0",
    "spec_sha256": "ab" * 32,
    "counts": {"passed": 12, "failed": 2, "unchecked": 0, "disabled": 1},
}
CHANGED = {**COMPLETED, "previous_verdict": "passed", "previous_run": 147, "previous_version_label": "1.9.0"}
FAILING = [
    {"name": "Create a card payment", "schema": None, "code": "response.body.undeclared"},
    {"name": "Refund twice", "schema": None, "code": None},
]
ORDER_SCHEMA = {"name": "Order", "pointer": "/components/schemas/Order"}


def _event(event_type: str = "contract.verdict.changed", **extra: Any) -> Dict[str, Any]:
    return {
        "id": "00000000-0000-4000-8000-0000000000e1",
        "tenant_id": "00000000-0000-4000-8000-0000000000f1",
        "contract_id": CONTRACT["id"],
        "run_id": "00000000-0000-4000-8000-0000000000d1",
        "actor_id": None,
        "event_type": event_type,
        "payload": CHANGED if event_type == "contract.verdict.changed" else COMPLETED,
        "created_at": datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc),
        **extra,
    }


def _team(team_id: str) -> OwnerRecipients:
    return OwnerRecipients(team=OwnerTeam(id=team_id, slug=team_id, name=team_id), user_ids=["u1"])


# ---------------------------------------------------------------------------------- the owner


@pytest.fixture
def owners(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Optional[OwnerRecipients]]:
    """Who owns what; tests remove entries to walk the fallbacks."""
    owned: Dict[str, Optional[OwnerRecipients]] = {
        "team-own": _team("team-own"),
        "consumer": _team("team-consumer"),
        "project": _team("team-project"),
    }
    monkeypatch.setattr(events, "team_recipients", lambda db, t, team_id, exclude=(): owned.get(team_id))
    monkeypatch.setattr(events, "owner_recipients", lambda db, t, kind, entity_id, exclude=(): owned.get(kind))
    return owned


def _resolve(contract: Dict[str, Any]) -> Any:
    source, owner = events.resolve_contract_owner(None, "t", contract)
    return source, owner and owner.team.id


def test_the_contracts_own_team_comes_first(owners: Dict[str, Any]) -> None:
    assert _resolve(CONTRACT) == ("contract", "team-own")


def test_then_the_consumers_owner(owners: Dict[str, Any]) -> None:
    assert _resolve({**CONTRACT, "owner_team": None}) == ("consumer", "team-consumer")
    # A deleted owner team hears nothing.
    deleted = {**CONTRACT["owner_team"], "deleted": True}
    assert _resolve({**CONTRACT, "owner_team": deleted}) == ("consumer", "team-consumer")


def test_then_the_projects_owner(owners: Dict[str, Any]) -> None:
    no_team = {**CONTRACT, "owner_team": None}
    assert _resolve({**no_team, "consumer": None}) == ("project", "team-project")
    assert _resolve({**no_team, "consumer": {**CONTRACT["consumer"], "deleted": True}}) == ("project", "team-project")
    owners["consumer"] = None  # the consumer has no confirmed owner
    assert _resolve(no_team) == ("project", "team-project")


def test_then_nobody(owners: Dict[str, Any]) -> None:
    owners.clear()
    assert _resolve(CONTRACT) == (None, None)


# ---------------------------------------------------------------------------------- payloads


@pytest.mark.parametrize("event_type", ["contract.run.completed", "contract.verdict.changed"])
def test_webhook_payload_goldens(event_type: str) -> None:
    body = events.event_payload(_event(event_type), CONTRACT, FAILING, base_url="https://app.example.com")
    path = GOLDENS / f"{event_type}.json"
    if os.environ.get("UPDATE_CONTRACT_EVENT_GOLDENS"):
        path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    assert json.loads(json.dumps(body)) == json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("change", "sentence"),
    [
        ({}, "Mobile checkout now fails on Payments API 2.0.0 (2 failing cases; it passed before)"),
        (
            {"verdict": "passed", "previous_verdict": "failed"},
            "Mobile checkout now passes on Payments API 2.0.0 (it failed before)",
        ),
        (
            {"verdict": "unchecked", "version_label": None},
            "Mobile checkout now could not be fully checked on Payments API (it passed before)",
        ),
        (
            {"counts": {"failed": 1}, "previous_verdict": "unchecked"},
            "Mobile checkout now fails on Payments API 2.0.0 (1 failing case; it could not be fully checked before)",
        ),
    ],
)
def test_the_sentence(change: Dict[str, Any], sentence: str) -> None:
    assert events.change_summary(CONTRACT, {**CHANGED, **change}) == sentence


def test_the_email_names_the_version_the_cases_and_the_link() -> None:
    contract = {**CONTRACT, "name": "Mobile <b>\r\nBcc: x"}
    data = {**CHANGED, "counts": {"failed": 5}}
    message = events.change_email(contract, data, FAILING, base_url="https://app.example.com")
    assert "\n" not in message.subject and "\r" not in message.subject
    for text in (message.text, message.html):
        assert "Version: 2.0.0" in text and "Create a card payment — response.body.undeclared" in text
        assert "Refund twice" in text and "and 3 more" in text
        assert "https://app.example.com/ade/dashboard/contracts/runs/mobile-checkout/148" in text
    assert "<b>" not in message.html


# ---------------------------------------------------------------------------------- handling


#: Every read is patched; only the attribute is looked up.
_DB = SimpleNamespace(execute_query=None)


class _Seen:
    """What one handled event produced."""

    def __init__(self) -> None:
        self.webhooks: List[Dict[str, Any]] = []
        self.findings: List[Any] = []
        self.mails: List[str] = []


@pytest.fixture
def seen(owners: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> _Seen:
    record = _Seen()
    monkeypatch.setattr(events, "read_contract", lambda *a, **k: CONTRACT)
    monkeypatch.setattr(events, "_failing_cases", lambda db, event: FAILING)
    monkeypatch.setattr(events, "enqueue_event", lambda db, **kw: record.webhooks.append(kw) or ["d1"])
    monkeypatch.setattr(events, "user_emails", lambda db, ids: [f"{i}@example.com" for i in ids])

    def route(db: Any, finding: Any, owner: Any) -> RoutingOutcome:
        record.findings.append((finding, owner))
        return RoutingOutcome(status="routed" if owner else "unowned")

    monkeypatch.setattr(events, "route_contract_finding", route)
    return record


def _send(record: _Seen) -> Any:
    return lambda to, *_: record.mails.append(to) or True


def test_a_changed_verdict_reaches_the_owner_by_inbox_email_and_webhook(seen: _Seen) -> None:
    assert events.handle_event(_DB, _event(), send=_send(seen))
    (finding, owner) = seen.findings[0]
    assert owner.team.id == "team-own" and finding.entity_kind == "contract" and finding.entity_id == CONTRACT["id"]
    assert finding.link == "/ade/dashboard/contracts/runs/mobile-checkout/148"
    assert finding.details["ownerSource"] == "contract" and finding.details["failingCases"] == FAILING
    assert finding.throttled is False
    assert seen.mails == ["u1@example.com"]
    assert [hook["event_type"] for hook in seen.webhooks] == ["contract.verdict.changed"]


def test_an_unchanged_verdict_notifies_nobody(seen: _Seen) -> None:
    """A finished run whose verdict did not change raises only ``contract.run.completed``: a webhook."""
    assert events.handle_event(_DB, _event("contract.run.completed"), send=_send(seen))
    assert seen.findings == [] and seen.mails == []
    assert [hook["event_type"] for hook in seen.webhooks] == ["contract.run.completed"]


def test_an_unowned_contract_is_recorded_and_emailed_to_nobody(seen: _Seen, owners: Dict[str, Any]) -> None:
    owners.clear()
    assert events.handle_event(_DB, _event(), send=_send(seen))
    (finding, owner) = seen.findings[0]
    assert owner is None and finding.entity_kind == "contract" and finding.details["ownerSource"] is None
    assert seen.mails == [] and len(seen.webhooks) == 1


def test_a_contract_deleted_since_is_not_announced(seen: _Seen, monkeypatch: pytest.MonkeyPatch) -> None:
    def gone(*_: Any, **__: Any) -> None:
        raise ContractNotFoundError("gone")

    monkeypatch.setattr(events, "read_contract", gone)
    assert events.handle_event(_DB, _event(), send=_send(seen)) is False
    assert seen.webhooks == [] and seen.findings == []


def test_a_failed_routing_queues_no_webhook_so_the_retry_repeats_nothing(
    seen: _Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(events, "route_contract_finding", broken)
    with pytest.raises(RuntimeError):
        events.handle_event(_DB, _event(), send=_send(seen))
    assert seen.webhooks == [] and seen.mails == []


def test_email_stops_when_the_provider_keeps_failing(seen: _Seen, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events, "user_emails", lambda db, ids: [f"{n}@example.com" for n in range(50)])
    tried: List[str] = []
    assert events.handle_event(_DB, _event(), send=lambda to, *_: tried.append(to))
    assert len(tried) == 3


def test_failing_cases_name_the_first_error_that_counts() -> None:
    class _Db:
        def execute_query(self, sql: str, params: Any) -> List[Dict[str, Any]]:
            findings = [
                {"severity": "warning", "code": "a"},
                {"severity": "error", "code": "b", "ignored": {"reason": "known"}},
                {"severity": "error", "code": "c", "message": "secret-value"},
            ]
            about = {"kind": "schema", "target": ORDER_SCHEMA}
            return [
                {"name": "One", "findings": json.dumps(findings), "about": json.dumps(about)},
                {"name": "Two", "findings": None, "about": {"kind": None, "target": None}},
            ]

    expected = [{"name": "One", "schema": ORDER_SCHEMA, "code": "c"}, {"name": "Two", "schema": None, "code": None}]
    assert events._failing_cases(_Db(), _event()) == expected
    assert events._failing_cases(_Db(), _event(run_id=None)) == []


def test_the_sentence_and_the_email_name_the_schemas_that_fail() -> None:
    """SCT-9.11: schema cases name their schema; without one the sentence is what it was."""
    plain = events.change_summary(CONTRACT, CHANGED, FAILING)
    assert plain == events.change_summary(CONTRACT, CHANGED) and "schema" not in plain
    inline = {"name": None, "pointer": "/paths/~1orders/post/requestBody/content/application~1json/schema"}
    one = [{"name": "One order", "schema": ORDER_SCHEMA, "code": "payload.schema"}]
    assert "(2 failing cases; schema Order; it passed before)" in events.change_summary(CONTRACT, CHANGED, one * 2)
    many = [{"name": n, "schema": {"name": n, "pointer": None}, "code": None} for n in "ABCD"]
    assert "; schemas A, B, C and 1 more; " in events.change_summary(CONTRACT, CHANGED, many)
    mail = events.change_email(CONTRACT, CHANGED, [*one, {"name": "Body", "schema": inline, "code": None}])
    assert "- One order (schema Order) — payload.schema" in mail.text
    assert f"- Body (schema {inline['pointer']})" in mail.text
    assert "schemas Order, /paths" in mail.subject


class _Outbox:
    """A database that hands out waiting events and records which were marked handled."""

    def __init__(self, waiting: List[Dict[str, Any]]) -> None:
        self.waiting, self.delivered = waiting, []

    def execute_query(self, sql: str, params: Any) -> List[Dict[str, Any]]:
        if "claimed_at = CURRENT_TIMESTAMP" in sql:
            return [self.waiting.pop(0)] if self.waiting else []
        self.delivered.append(params[0])
        return [{"id": params[0]}]


def test_one_failed_event_stays_for_a_retry_and_never_stops_the_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    outbox = _Outbox([_event(id="bad"), _event(id="good", payload=json.dumps(CHANGED))])

    def handle(db: Any, event: Dict[str, Any], send: Any = None) -> bool:
        assert isinstance(event["payload"], dict)
        if event["id"] == "bad":
            raise RuntimeError("no")
        return True

    monkeypatch.setattr(events, "handle_event", handle)
    assert events.process_contract_events(outbox) == 1
    assert outbox.delivered == ["good"]


def test_a_finished_run_records_both_events_and_one_fault_does_not_stop_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_contract_automation import _plan

    order: List[str] = []

    def completed(*_: Any) -> None:
        order.append("completed")
        raise RuntimeError("no outbox")

    monkeypatch.setattr(contract_run_service, "record_run_cases", lambda *a, **k: None)
    monkeypatch.setattr(contract_run_service, "finish_run", lambda *a, **k: None)
    monkeypatch.setattr(contract_run_service, "record_run_completed", completed)
    monkeypatch.setattr(contract_run_service, "record_verdict_change", lambda *a: order.append("changed"))
    contract_run_service.execute_run(object(), "t", "run", _plan())
    assert order == ["completed", "changed"]
