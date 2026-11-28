"""Standing CI recording and the "pact got looser" policy — PFX-9.6 (#7324).

Unit tests without a database:

* the pure rules (:mod:`app.pact_recording`): every combination of *Publish when*, the test result
  and *If the pact got looser*, each with its reason;
* the service (:mod:`app.pact_recording_service`) with the store stubbed: a skipped run publishes
  and holds nothing; a held pact keeps exactly the text that approving publishes; a looser pact
  published under ``publish-notify`` tells the owners; a refused approval goes back on hold;
* the owner notification (:func:`app.pact_owner_routing.notify_looser_pact`);
* the routes: permissions checked first (``pacts:create`` / ``pacts:view`` / ``pacts:edit``), the
  tenant from the credential, every failure path mapped to its status and code, unknown fields
  refused.

``tests/test_pact_recording_db.py`` proves the SQL against a migrated database.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, get_args
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import pact_recording_service as service
from app.auth import validate_authentication
from app.consumer_contract_store import ConsumerActor
from app.main import app
from app.owner_routing import RoutingOutcome
from app.pact_broker_auth import validate_broker_authentication
from app.pact_capture_store import CaptureNotFoundError
from app.pact_owner_routing import OwnerTarget, notify_looser_pact
from app.pact_publication import PactPublicationError, pact_content_sha
from app.pact_recording import (
    IF_LOOSER,
    IF_LOOSER_HOLD,
    IF_LOOSER_PUBLISH_NOTIFY,
    OUTCOME_HELD,
    OUTCOME_PUBLISHED,
    OUTCOME_SKIPPED,
    PUBLISH_WHEN,
    PUBLISH_WHEN_ALWAYS,
    PUBLISH_WHEN_TESTS_PASS,
    Policy,
    change_label,
    decide,
)
from app.pact_recording_routes import IfLooser, PublishWhen
from app.pact_recording_store import CODE_HELD_DECIDED, CODE_HELD_NOT_FOUND, HeldPactError, MockVersion
from app.permissions import Action

TENANT = "11111111-1111-4111-8111-111111111111"
SESSION = "22222222-2222-4222-8222-222222222222"
HELD = "33333333-3333-4333-8333-333333333333"
ACTOR = ConsumerActor(user_id=None, label="orders-ui-ci", kind="api_key")
MOCK = MockVersion(
    "44444444-4444-4444-8444-444444444444", "55555555-5555-4555-8555-555555555555", "billing-api", "2.7.0"
)
SESSION_ROW = {
    "id": SESSION,
    "project": "billing-api",
    "version": "2.7.0",
    "consumer": "Orders UI",
    "consumer_version": "3.4.0",
}


def _pact(
    fields: Dict[str, Any] | None = None, *, provider: str | None = "Billing API", consumer: str = "Orders UI"
) -> Dict[str, Any]:
    """A small Pact v4 document with one HTTP interaction."""
    document: Dict[str, Any] = {
        "consumer": {"name": consumer},
        "interactions": [
            {
                "type": "Synchronous/HTTP",
                "description": "GET /invoices/{id}",
                "request": {"method": "GET", "path": "/invoices/7"},
                "response": {
                    "status": 200,
                    "headers": {"Content-Type": ["application/json"]},
                    "body": {
                        "contentType": "application/json",
                        "encoded": False,
                        "content": fields or {"id": 7, "amount": 12},
                    },
                },
            }
        ],
        "metadata": {"pactSpecification": {"version": "4.0"}},
    }
    if provider:
        document["provider"] = {"name": provider}
    return document


def _setting(publish_when: str = PUBLISH_WHEN_TESTS_PASS, if_looser: str = IF_LOOSER_PUBLISH_NOTIFY) -> Dict[str, Any]:
    return {
        "project": "billing-api",
        "version": "2.7.0",
        "consumer": "Orders UI",
        "publish_when": publish_when,
        "if_looser": if_looser,
        "saved": True,
        "saved_at": None,
        "updated_by_label": None,
        "last_run": None,
        "last_run_at": None,
    }


# --- the rules -------------------------------------------------------------------------------------


def test_the_route_types_are_the_rules_values() -> None:
    assert get_args(PublishWhen) == PUBLISH_WHEN
    assert get_args(IfLooser) == IF_LOOSER


def test_the_defaults_publish_when_the_tests_pass_and_tell_the_owners() -> None:
    policy = Policy()
    assert (policy.publish_when, policy.if_looser) == (PUBLISH_WHEN_TESTS_PASS, IF_LOOSER_PUBLISH_NOTIFY)


@pytest.mark.parametrize("field,value", [("publish_when", "sometimes"), ("if_looser", "ignore")])
def test_an_unknown_policy_value_is_refused(field: str, value: str) -> None:
    with pytest.raises(ValueError):
        Policy(**{field: value})


@pytest.mark.parametrize("looser", [False, True])
@pytest.mark.parametrize("if_looser", IF_LOOSER)
def test_failed_tests_publish_nothing_under_tests_pass(looser: bool, if_looser: str) -> None:
    decision = decide(Policy(PUBLISH_WHEN_TESTS_PASS, if_looser), tests_passed=False, looser=looser, test_exit_code=3)
    assert decision.outcome == OUTCOME_SKIPPED and not decision.notify
    assert "exit 3" in decision.reason and "only when they pass" in decision.reason


def test_failed_tests_publish_under_always_and_say_so() -> None:
    decision = decide(Policy(PUBLISH_WHEN_ALWAYS), tests_passed=False, looser=False, test_exit_code=1)
    assert decision.outcome == OUTCOME_PUBLISHED and not decision.notify
    assert "the tests failed (exit 1)" in decision.reason


@pytest.mark.parametrize("publish_when", PUBLISH_WHEN)
def test_a_looser_pact_is_held_under_hold(publish_when: str) -> None:
    decision = decide(Policy(publish_when, IF_LOOSER_HOLD), tests_passed=True, looser=True)
    assert decision.outcome == OUTCOME_HELD and not decision.notify
    assert decision.reason.startswith("Held for review")


def test_a_looser_pact_is_published_and_the_owners_told_under_publish_notify() -> None:
    decision = decide(Policy(), tests_passed=True, looser=True)
    assert decision.outcome == OUTCOME_PUBLISHED and decision.notify
    assert "owners were told" in decision.reason


@pytest.mark.parametrize("if_looser", IF_LOOSER)
def test_a_pact_that_did_not_get_looser_is_published(if_looser: str) -> None:
    decision = decide(Policy(if_looser=if_looser), tests_passed=True, looser=False)
    assert (decision.outcome, decision.notify, decision.reason) == (OUTCOME_PUBLISHED, False, "Published.")


@pytest.mark.parametrize(
    "changes,label",
    [
        (None, "first"),
        ({}, "first"),
        ({"added": [], "removed": [], "changed": [], "looser": False}, "unchanged"),
        ({"added": ["GET /a returns 200"], "removed": [], "changed": [], "looser": False}, "changed"),
        ({"added": [], "removed": ["GET /a returns 200"], "changed": [], "looser": True}, "looser"),
    ],
)
def test_the_change_label(changes: Any, label: str) -> None:
    assert change_label(changes) == label


# --- the service -----------------------------------------------------------------------------------


class _Record:
    """A stand-in for the previous :class:`~app.pact_publication.PactRecord`."""

    def __init__(self, content: Dict[str, Any], consumer_version: str = "3.3.0") -> None:
        self.content = content
        self.consumer_version = consumer_version


@pytest.fixture
def stubs() -> Iterator[Dict[str, MagicMock]]:
    """The store, publication and notification calls of the service, stubbed."""
    with (
        patch.object(service, "session_mock", return_value=(SESSION_ROW, MOCK)) as session_mock,
        patch.object(service, "read_setting", return_value=_setting()) as read_setting,
        patch.object(service, "get_latest_pact", return_value=_Record(_pact())) as latest,
        patch.object(service, "spec_document", return_value=(None, "no spec")) as spec,
        patch.object(service, "hold_pact", return_value={"id": HELD}) as hold,
        patch.object(service, "publish_document", return_value={"notices": []}) as publish,
        patch.object(service, "notify_looser_pact", return_value={"provider": "routed"}) as notify,
        patch.object(service, "record_run") as record_run,
    ):
        yield {
            "session_mock": session_mock,
            "read_setting": read_setting,
            "latest": latest,
            "spec": spec,
            "hold": hold,
            "publish": publish,
            "notify": notify,
            "record_run": record_run,
        }


def _run(pact: Dict[str, Any], *, tests_passed: bool = True, exit_code: int | None = None) -> Dict[str, Any]:
    return service.run_recording(
        MagicMock(),
        TENANT,
        "acme",
        "https://api.example/v1/tenants/acme/pact-broker",
        session_id=SESSION,
        pact=pact,
        tests_passed=tests_passed,
        test_exit_code=exit_code,
        branch="main",
        tags=["ci"],
        build_url="https://ci.example/1",
        actor=ACTOR,
    )


def test_an_unchanged_pact_is_published_for_the_sessions_consumer_version(stubs: Dict[str, MagicMock]) -> None:
    answer = _run(_pact())
    assert answer["outcome"] == OUTCOME_PUBLISHED and answer["change"] == "unchanged" and not answer["looser"]
    kwargs = stubs["publish"].call_args.kwargs
    assert kwargs["consumer"] == "Orders UI" and kwargs["consumer_version"] == "3.4.0"
    assert kwargs["branch"] == "main" and kwargs["tags"] == ["ci"] and kwargs["build_url"] == "https://ci.example/1"
    stubs["hold"].assert_not_called()
    stubs["notify"].assert_not_called()
    run = stubs["record_run"].call_args.args[4]
    assert run["outcome"] == OUTCOME_PUBLISHED and run["interactions"] == 1 and run["change"] == "unchanged"


def test_the_first_pact_is_published_without_a_comparison(stubs: Dict[str, MagicMock]) -> None:
    stubs["latest"].side_effect = PactPublicationError("pact-not-found", "none")
    answer = _run(_pact())
    assert answer["outcome"] == OUTCOME_PUBLISHED and answer["change"] == "first" and answer["changes"] is None


def test_a_skipped_run_publishes_and_holds_nothing_but_is_recorded(stubs: Dict[str, MagicMock]) -> None:
    answer = _run(_pact({"id": 7}), tests_passed=False, exit_code=2)
    assert answer["outcome"] == OUTCOME_SKIPPED and "exit 2" in answer["reason"]
    stubs["publish"].assert_not_called()
    stubs["hold"].assert_not_called()
    run = stubs["record_run"].call_args.args[4]
    assert run["outcome"] == OUTCOME_SKIPPED and run["tests_passed"] is False


def test_a_looser_pact_under_publish_notify_is_published_and_the_owners_told(stubs: Dict[str, MagicMock]) -> None:
    answer = _run(_pact({"id": 7}))
    assert answer["outcome"] == OUTCOME_PUBLISHED and answer["looser"] and answer["change"] == "looser"
    assert answer["notified"] == {"provider": "routed"}
    kwargs = stubs["notify"].call_args.kwargs
    assert kwargs["dropped"] == {"interactions": 0, "fields": 1}
    assert kwargs["consumer_version"] == "3.4.0" and kwargs["previous_consumer_version"] == "3.3.0"


def test_a_looser_pact_under_hold_keeps_exactly_the_text_approving_publishes(stubs: Dict[str, MagicMock]) -> None:
    stubs["read_setting"].return_value = _setting(if_looser=IF_LOOSER_HOLD)
    pact = _pact({"id": 7})
    answer = _run(pact)
    assert answer["outcome"] == OUTCOME_HELD and answer["held"] == {"id": HELD}
    stubs["publish"].assert_not_called()
    stubs["notify"].assert_not_called()
    kwargs = stubs["hold"].call_args.kwargs
    assert kwargs["content"] == service.pact_text(pact) and json.loads(kwargs["content"]) == pact
    assert kwargs["sha"] == pact_content_sha(pact) and kwargs["changes"]["looser"] is True
    assert stubs["record_run"].call_args.args[4]["held_id"] == HELD


def test_a_pact_without_a_provider_is_refused_with_a_reason(stubs: Dict[str, MagicMock]) -> None:
    with pytest.raises(service.RecordingError) as caught:
        _run(_pact(provider=None))
    assert caught.value.code == service.CODE_PROVIDER_MISSING
    stubs["record_run"].assert_not_called()


def test_a_pact_for_another_consumer_is_refused(stubs: Dict[str, MagicMock]) -> None:
    with pytest.raises(PactPublicationError) as caught:
        _run(_pact(consumer="Someone Else"))
    assert caught.value.code == "pact-invalid"
    stubs["publish"].assert_not_called()


def test_an_unknown_session_is_not_found(stubs: Dict[str, MagicMock]) -> None:
    stubs["session_mock"].side_effect = CaptureNotFoundError("capture-session-not-found", "gone")
    with pytest.raises(CaptureNotFoundError):
        _run(_pact())


def _held_row(pact: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": HELD,
        "consumer": "Orders UI",
        "provider": "Billing API",
        "consumer_version": "3.4.0",
        "branch": "main",
        "tags": ["ci"],
        "build_url": None,
        "content": service.pact_text(pact),
        "sha": pact_content_sha(pact),
        "status": "held",
    }


def test_approving_publishes_exactly_the_held_document() -> None:
    pact = _pact({"id": 7})
    with (
        patch.object(service, "claim_held", return_value=_held_row(pact)),
        patch.object(service, "publish_document", return_value={"notices": []}) as publish,
        patch.object(service, "read_held", return_value={**_held_row(pact), "status": "published"}),
        patch.object(service, "release_claim") as release,
    ):
        answer = service.approve_held(MagicMock(), TENANT, "acme", "base", HELD, actor=ACTOR)
    prepared = publish.call_args.kwargs["pact"]
    assert prepared.document == pact and prepared.sha == pact_content_sha(pact)
    assert publish.call_args.kwargs["consumer_version"] == "3.4.0" and publish.call_args.kwargs["tags"] == ["ci"]
    assert answer["held"]["status"] == "published" and "content" not in answer["held"]
    release.assert_not_called()


def test_a_refused_approval_puts_the_pact_back_on_hold() -> None:
    pact = _pact({"id": 7})
    with (
        patch.object(service, "claim_held", return_value=_held_row(pact)),
        patch.object(
            service, "publish_document", side_effect=PactPublicationError("pact-content-conflict", "different pact")
        ),
        patch.object(service, "release_claim") as release,
    ):
        with pytest.raises(PactPublicationError):
            service.approve_held(MagicMock(), TENANT, "acme", "base", HELD, actor=ACTOR)
    release.assert_called_once()


def test_an_already_decided_pact_is_not_published_twice() -> None:
    with (
        patch.object(service, "claim_held", side_effect=HeldPactError(CODE_HELD_DECIDED, "already published")),
        patch.object(service, "publish_document") as publish,
    ):
        with pytest.raises(HeldPactError):
            service.approve_held(MagicMock(), TENANT, "acme", "base", HELD, actor=ACTOR)
    publish.assert_not_called()


# --- the owner notification ------------------------------------------------------------------------


class _Party:
    def __init__(self, slug: str) -> None:
        self.slug = slug
        self.id = f"id-{slug}"
        self.name = slug.title()


def _notify(**overrides: Any) -> Dict[str, str]:
    return notify_looser_pact(
        MagicMock(),
        TENANT,
        consumer="Orders UI",
        provider="Billing API",
        consumer_version="3.4.0",
        previous_consumer_version="3.3.0",
        dropped={"interactions": 1, "fields": 2},
        sha="a" * 64,
        **overrides,
    )


def test_both_owners_are_told_once_with_the_pacts_page() -> None:
    parties = {"Billing API": _Party("billing-api"), "Orders UI": _Party("orders-ui")}
    with (
        patch("app.pact_owner_routing._party", side_effect=lambda _db, _t, ref: parties[ref]),
        patch(
            "app.pact_owner_routing.resolve_owner_target",
            side_effect=lambda _db, _t, party: OwnerTarget("pacticipant", party.id, f"team-{party.slug}"),
        ),
        patch(
            "app.pact_owner_routing.route_pacticipant_finding", return_value=RoutingOutcome(status="routed")
        ) as route,
    ):
        outcomes = _notify()
    assert outcomes == {"provider": "routed", "consumer": "routed"}
    first = route.call_args_list[0].kwargs
    assert first["link"] == "/ade/dashboard/pacts/pacticipants/orders-ui/pacts/billing-api?version=3.4.0"
    assert "1 interaction and 2 response fields no longer expected" in first["summary"]
    assert first["details"]["kind"] == "pact-got-looser" and first["details"]["previousConsumerVersion"] == "3.3.0"


def test_a_team_owning_both_parties_is_told_once() -> None:
    with (
        patch("app.pact_owner_routing._party", side_effect=lambda _db, _t, ref: _Party(ref.lower().replace(" ", "-"))),
        patch("app.pact_owner_routing.resolve_owner_target", return_value=OwnerTarget("project", "p", "team-1")),
        patch(
            "app.pact_owner_routing.route_pacticipant_finding", return_value=RoutingOutcome(status="routed")
        ) as route,
    ):
        assert _notify() == {"provider": "routed", "consumer": "same-team"}
    assert route.call_count == 1


def test_a_gone_pacticipant_is_skipped_and_nothing_raises() -> None:
    with (
        patch("app.pact_owner_routing._party", return_value=None),
        patch("app.pact_owner_routing.route_pacticipant_finding") as route,
    ):
        assert _notify() == {"provider": "skipped", "consumer": "skipped"}
    route.assert_not_called()
    with patch("app.pact_owner_routing._party", side_effect=RuntimeError("db down")):
        assert _notify() == {}


# --- the routes ------------------------------------------------------------------------------------

client = TestClient(app, raise_server_exceptions=False)
_AUTH = {"tenant_id": TENANT, "user_id": None, "auth_method": "api_key", "tenant_slug": "acme"}
_RECORD = "/v1/tenants/acme/pact-broker/pacts/record"
_SETTINGS = "/v1/tenants/other/pact-recording/settings"
_HELD = "/v1/tenants/acme/pact-recording/held"
_SETTING_QUERY = {"project": "billing-api", "version": "2.7.0", "consumer": "Orders UI"}


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    app.dependency_overrides[validate_broker_authentication] = lambda: _AUTH
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def allowed() -> Iterator[MagicMock]:
    with (
        patch("app.pact_recording_routes.enforce_permission", return_value="u") as enforce,
        patch("app.pact_recording_routes.has_permission", return_value=True),
        patch("app.pact_recording_routes._enforce_publish_budget"),
    ):
        yield enforce


def _refused(*_: Any, **__: Any) -> None:
    raise HTTPException(status_code=403, detail="Missing permission: pacts:create")


def _record_body(**overrides: Any) -> Dict[str, Any]:
    return {"session": SESSION, "pact": _pact(), "tests_passed": True, **overrides}


def test_the_record_route_needs_pacts_create_before_anything_else() -> None:
    with (
        patch("app.pact_recording_routes.enforce_permission", side_effect=_refused) as enforce,
        patch("app.pact_recording_routes.run_recording") as run,
    ):
        assert client.post(_RECORD, json=_record_body()).status_code == 403
    assert enforce.call_args.args[3] == Action.CREATE
    run.assert_not_called()


def test_the_record_route_runs_the_policy_for_the_credentials_tenant(allowed: MagicMock) -> None:
    answer = {"outcome": "held", "reason": "Held for review", "held": {"id": HELD}}
    with patch("app.pact_recording_routes.run_recording", return_value=answer) as run:
        response = client.post(_RECORD, json=_record_body(tests_passed=False, test_exit_code=1, tags=["ci"]))
    assert response.status_code == 200 and response.json()["outcome"] == "held"
    args, kwargs = run.call_args
    assert args[1] == TENANT and args[2] == "acme" and args[3].endswith("/v1/tenants/acme/pact-broker")
    assert kwargs["session_id"] == SESSION and kwargs["tests_passed"] is False and kwargs["test_exit_code"] == 1


@pytest.mark.parametrize(
    "body",
    [
        {"pact": {}, "tests_passed": True},
        {"session": SESSION, "tests_passed": True},
        {"session": SESSION, "pact": {}},
        {**_record_body(), "matching": "type"},
        _record_body(tags=["x" * 201]),
    ],
)
def test_an_invalid_record_body_is_refused_not_ignored(allowed: MagicMock, body: Dict[str, Any]) -> None:
    with patch("app.pact_recording_routes.run_recording") as run:
        assert client.post(_RECORD, json=body).status_code == 422
    run.assert_not_called()


@pytest.mark.parametrize(
    "error,status,code",
    [
        (CaptureNotFoundError("capture-session-not-found", "gone"), 404, "capture-session-not-found"),
        (
            service.RecordingError(service.CODE_PROVIDER_MISSING, "no provider", "/pact/provider/name"),
            422,
            "pact-record-provider-missing",
        ),
        (PactPublicationError("pact-invalid", "bad", pointer="/interactions/0"), 422, "pact-invalid"),
    ],
)
def test_every_record_failure_has_its_status_and_code(
    allowed: MagicMock, error: Exception, status: int, code: str
) -> None:
    with patch("app.pact_recording_routes.run_recording", side_effect=error):
        response = client.post(_RECORD, json=_record_body())
    assert response.status_code == status and response.json()["detail"]["code"] == code


def test_reading_a_setting_needs_pacts_view_and_reports_whether_it_may_be_edited(allowed: MagicMock) -> None:
    stored = {
        **_setting(),
        "saved": False,
        "last_run": {
            "outcome": "published",
            "reason": "Published.",
            "consumer_version": "3.4.0",
            "change": "unchanged",
        },
    }
    with (
        patch("app.pact_recording_routes.mock_version", return_value=MOCK) as find,
        patch("app.pact_recording_routes.read_setting", return_value=stored),
        patch("app.pact_recording_routes.has_permission", return_value=False),
    ):
        response = client.get(_SETTINGS, params=_SETTING_QUERY)
    assert response.status_code == 200
    body = response.json()
    assert body["can_edit"] is False and body["saved"] is False and body["last_run"]["change"] == "unchanged"
    assert allowed.call_args.args[3] == Action.VIEW
    assert find.call_args.args[1] == TENANT  # the credential's tenant, not the URL's "other"


def test_an_unknown_mock_version_is_not_found(allowed: MagicMock) -> None:
    with patch(
        "app.pact_recording_routes.mock_version",
        side_effect=CaptureNotFoundError("capture-version-not-found", "no version"),
    ):
        response = client.get(_SETTINGS, params=_SETTING_QUERY)
    assert response.status_code == 404 and response.json()["detail"]["code"] == "capture-version-not-found"


def test_a_bad_consumer_name_is_refused_with_its_reason(allowed: MagicMock) -> None:
    response = client.get(_SETTINGS, params={**_SETTING_QUERY, "consumer": " Orders UI"})
    assert response.status_code == 422 and response.json()["detail"]["code"] == "pact-record-consumer-invalid"


def test_saving_a_setting_needs_pacts_edit(allowed: MagicMock) -> None:
    body = {**_SETTING_QUERY, "publish_when": "always", "if_looser": "hold"}
    with (
        patch("app.pact_recording_routes.mock_version", return_value=MOCK),
        patch(
            "app.pact_recording_routes.save_setting",
            return_value={
                **_setting(PUBLISH_WHEN_ALWAYS, IF_LOOSER_HOLD),
                "saved_at": datetime(2026, 11, 28, tzinfo=timezone.utc),
            },
        ) as save,
    ):
        response = client.put(_SETTINGS, json=body)
    assert response.status_code == 200 and response.json()["if_looser"] == "hold"
    assert allowed.call_args.args[3] == Action.EDIT
    policy = save.call_args.args[4]
    assert (policy.publish_when, policy.if_looser) == ("always", "hold")


@pytest.mark.parametrize(
    "body",
    [
        {**_SETTING_QUERY, "publish_when": "sometimes", "if_looser": "hold"},
        {**_SETTING_QUERY, "publish_when": "always", "if_looser": "ignore"},
        {**_SETTING_QUERY, "publish_when": "always"},
        {**_SETTING_QUERY, "publish_when": "always", "if_looser": "hold", "notify": True},
    ],
)
def test_an_invalid_setting_is_refused_not_ignored(allowed: MagicMock, body: Dict[str, Any]) -> None:
    with patch("app.pact_recording_routes.save_setting") as save:
        assert client.put(_SETTINGS, json=body).status_code == 422
    save.assert_not_called()


def _held_summary(status: str = "held") -> Dict[str, Any]:
    row = _held_row(_pact())
    row.pop("content")
    return {
        **row,
        "project": "billing-api",
        "version": "2.7.0",
        "interaction_count": 1,
        "changes": {"looser": True, "removed": ["GET /a returns 200"]},
        "previous_consumer_version": "3.3.0",
        "status": status,
        "held_by_label": "orders-ui-ci",
        "held_at": datetime(2026, 11, 28, tzinfo=timezone.utc),
        "decided_by_label": None,
        "decided_at": None,
        "decision_note": None,
    }


def test_listing_held_pacts_counts_those_waiting(allowed: MagicMock) -> None:
    with (
        patch("app.pact_recording_routes.list_held", return_value=[_held_summary()]) as listed,
        patch("app.pact_recording_routes.count_held", return_value=4),
    ):
        response = client.get(_HELD, params={"status": "all"})
    assert response.status_code == 200 and response.json()["held_count"] == 4
    assert listed.call_args.kwargs["status"] is None
    assert client.get(_HELD, params={"status": "lost"}).status_code == 422


def test_reading_a_held_pact_returns_its_document(allowed: MagicMock) -> None:
    with patch("app.pact_recording_routes.held_detail", return_value={**_held_summary(), "pact": _pact()}):
        response = client.get(f"{_HELD}/{HELD}")
    assert response.status_code == 200 and response.json()["pact"]["provider"]["name"] == "Billing API"
    with patch("app.pact_recording_routes.held_detail", side_effect=HeldPactError(CODE_HELD_NOT_FOUND, "no")):
        assert client.get(f"{_HELD}/{HELD}").status_code == 404


def test_approving_needs_pacts_create_and_answers_the_publish(allowed: MagicMock) -> None:
    answer = {"held": _held_summary("published"), "publish": {"notices": [{"type": "success", "text": "ok"}]}}
    with patch("app.pact_recording_routes.approve_held", return_value=answer) as approve:
        response = client.post(f"{_HELD}/{HELD}/approve")
    assert response.status_code == 200 and response.json()["held"]["status"] == "published"
    assert allowed.call_args.args[3] == Action.CREATE and approve.call_args.args[4] == HELD


@pytest.mark.parametrize(
    "error,status",
    [
        (HeldPactError(CODE_HELD_NOT_FOUND, "no"), 404),
        (HeldPactError(CODE_HELD_DECIDED, "already"), 409),
        (PactPublicationError("pact-content-conflict", "different pact"), 409),
    ],
)
def test_every_approval_failure_has_its_status(allowed: MagicMock, error: Exception, status: int) -> None:
    with patch("app.pact_recording_routes.approve_held", side_effect=error):
        assert client.post(f"{_HELD}/{HELD}/approve").status_code == status


def test_discarding_needs_pacts_edit_and_keeps_the_note(allowed: MagicMock) -> None:
    with patch("app.pact_recording_routes.discard_held", return_value=_held_summary("discarded")) as discard:
        response = client.post(f"{_HELD}/{HELD}/discard", json={"note": "the field moved"})
    assert response.status_code == 200 and response.json()["status"] == "discarded"
    assert allowed.call_args.args[3] == Action.EDIT and discard.call_args.kwargs["note"] == "the field moved"
    with patch("app.pact_recording_routes.discard_held", side_effect=HeldPactError(CODE_HELD_DECIDED, "already")):
        assert client.post(f"{_HELD}/{HELD}/discard", json={}).status_code == 409
    assert client.post(f"{_HELD}/{HELD}/discard", json={"note": "x", "force": True}).status_code == 422
