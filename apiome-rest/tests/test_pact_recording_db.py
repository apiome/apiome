"""Standing CI recording against a live Postgres — PFX-9.6 (#7324).

What only the real schema (apiome-db V463) and the real SQL prove:

* a policy defaults to *tests pass* / *publish and tell*, saves per mocked version and consumer with
  an audit row, and a run's outcome is kept without turning the defaults into a saved policy;
* a looser pact under ``hold`` is **not published and not lost**: the latest pact stays the
  previous one, the held row keeps the exact text, and approving publishes exactly that document;
  a second approval is refused;
* a discarded pact is kept, marked discarded, and audited; deleting the mocked version keeps a held
  pact;
* nothing crosses a workspace: another tenant's version, held pact or session is a 404.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V463 is
not applied.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator
from unittest.mock import patch

import pytest

from app import pact_recording_service as service
from app.consumer_contract_store import ConsumerActor
from app.pact_capture_store import CaptureNotFoundError
from app.pact_publication_store import get_latest_pact
from app.pact_recording import IF_LOOSER_HOLD, PUBLISH_WHEN_TESTS_PASS, Policy
from app.pact_recording_store import (
    HeldPactError,
    count_held,
    discard_held,
    list_held,
    mock_version,
    read_held,
    read_setting,
    record_run,
    save_setting,
)
from tests import test_pact_capture_db as capture_db

tx = capture_db.tx
stack = capture_db.stack

pytestmark = pytest.mark.requires_db

ACTOR = ConsumerActor(user_id=None, label="ada@example.com")
CONSUMER = "orders-ui"


@pytest.fixture
def env(stack: Dict[str, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants, each with a mocked version 2.7.0 (as the capture suite seeds them)."""
    stack["cursor"].execute("SELECT to_regclass('apiome.pact_held_pact') AS t")
    if not stack["cursor"].fetchone()["t"]:
        pytest.skip("V463 not applied")
    for which in ("seed", "other"):
        stack[which]["version"] = capture_db._version(stack, which)
        stack["cursor"].execute(
            "SELECT p.slug AS project, t.slug AS tenant FROM apiome.projects p "
            "JOIN apiome.tenants t ON t.id = p.tenant_id WHERE p.id = %s::uuid",
            (stack[which]["project"],),
        )
        stack[which].update({f"{key}_slug": value for key, value in stack["cursor"].fetchone().items()})
    # The publish follow-ups (webhooks, statuses, comparisons, the consumer surface) have suites of
    # their own; here only the publication and the held rows matter.
    with (
        patch.object(service, "fire_publish_events"),
        patch.object(service, "post_publish_statuses"),
        patch.object(service, "compare_published_pacts", return_value=None),
        patch.object(service, "refresh_consumer_contracts", return_value=None),
        patch.object(service, "notify_looser_pact", return_value={"provider": "unowned"}) as notify,
    ):
        stack["notify"] = notify
        yield stack


def _pact(fields: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "consumer": {"name": CONSUMER},
        "provider": {"name": "Billing API"},
        "interactions": [
            {
                "description": "a request for an invoice",
                "request": {"method": "GET", "path": "/invoices/42"},
                "response": {"status": 200, "body": fields},
            }
        ],
        "metadata": {"pactSpecification": {"version": "2.0.0"}},
    }


def _session(env: Dict[str, Any], consumer_version: str) -> str:
    """A capture session of ``consumer_version`` (the runtime writes 3.4.0; others are renamed)."""
    session = capture_db._session(env, consumer=CONSUMER)
    env["cursor"].execute(
        "UPDATE apiome.mock_consumer_capture_session SET consumer_version = %s WHERE id = %s::uuid",
        (consumer_version, session),
    )
    return session


def _run(env: Dict[str, Any], session: str, pact: Dict[str, Any], *, tests_passed: bool = True) -> Dict[str, Any]:
    return service.run_recording(
        env["db"],
        env["seed"]["tenant"],
        env["seed"]["tenant_slug"],
        "https://api.example/v1/tenants/acme/pact-broker",
        session_id=session,
        pact=pact,
        tests_passed=tests_passed,
        test_exit_code=None if tests_passed else 1,
        branch="main",
        tags=["ci"],
        build_url=None,
        actor=ACTOR,
    )


def _mock(env: Dict[str, Any], which: str = "seed") -> Any:
    return mock_version(env["db"].execute_query, env[which]["tenant"], env[which]["project_slug"], "2.7.0")


def test_a_policy_defaults_saves_per_mock_and_consumer_and_is_audited(env: Dict[str, Any]) -> None:
    db, seed = env["db"], env["seed"]["tenant"]
    mock = _mock(env)
    default = read_setting(db.execute_query, seed, mock, CONSUMER)
    assert (default["publish_when"], default["if_looser"], default["saved"]) == ("tests-pass", "publish-notify", False)
    record_run(
        db,
        seed,
        mock,
        CONSUMER,
        {"outcome": "published", "reason": "Published.", "consumer_version": "1", "change": "first"},
    )
    after_run = read_setting(db.execute_query, seed, mock, CONSUMER)
    assert after_run["saved"] is False and after_run["last_run"]["outcome"] == "published"
    saved = save_setting(db, seed, mock, CONSUMER, Policy("always", IF_LOOSER_HOLD), actor=ACTOR)
    assert (saved["publish_when"], saved["if_looser"], saved["saved"]) == ("always", "hold", True)
    assert saved["last_run"]["outcome"] == "published"  # saving keeps the last run
    assert read_setting(db.execute_query, seed, mock, "someone-else")["saved"] is False
    assert capture_db._audits(env, "pacts.recording.settings") == 1


def test_another_workspaces_version_is_not_found(env: Dict[str, Any]) -> None:
    with pytest.raises(CaptureNotFoundError):
        mock_version(env["db"].execute_query, env["other"]["tenant"], env["seed"]["project_slug"], "2.7.0")


def test_a_looser_pact_is_held_not_published_and_approving_publishes_exactly_it(env: Dict[str, Any]) -> None:
    db, seed = env["db"], env["seed"]["tenant"]
    first = _run(env, _session(env, "1.0.0"), _pact({"id": 42, "total": 1999}))
    assert first["outcome"] == "published" and first["change"] == "first"
    save_setting(db, seed, _mock(env), CONSUMER, Policy(PUBLISH_WHEN_TESTS_PASS, IF_LOOSER_HOLD), actor=ACTOR)

    looser_pact = _pact({"id": 42})
    held = _run(env, _session(env, "1.1.0"), looser_pact)
    assert held["outcome"] == "held" and held["looser"] and held["publish"] is None
    assert get_latest_pact(db, seed, "Billing API", CONSUMER).consumer_version == "1.0.0"  # not published
    stored = read_held(db.execute_query, seed, held["held"]["id"])
    assert stored["content"] == service.pact_text(looser_pact) and stored["status"] == "held"
    assert stored["previous_consumer_version"] == "1.0.0" and stored["tags"] == ["ci"]
    assert count_held(db.execute_query, seed) == 1 and count_held(db.execute_query, env["other"]["tenant"]) == 0
    assert read_setting(db.execute_query, seed, _mock(env), CONSUMER)["last_run"]["held_id"] == stored["id"]

    approved = service.approve_held(
        db, seed, env["seed"]["tenant_slug"], "https://api.example/b", stored["id"], actor=ACTOR
    )
    assert approved["held"]["status"] == "published" and approved["held"]["decided_by_label"] == "ada@example.com"
    latest = get_latest_pact(db, seed, "Billing API", CONSUMER)
    assert latest.consumer_version == "1.1.0" and latest.content == looser_pact
    with pytest.raises(HeldPactError) as caught:
        service.approve_held(db, seed, env["seed"]["tenant_slug"], "b", stored["id"], actor=ACTOR)
    assert caught.value.status == 409


def test_failed_tests_publish_nothing_under_tests_pass(env: Dict[str, Any]) -> None:
    db, seed = env["db"], env["seed"]["tenant"]
    skipped = _run(env, _session(env, "2.0.0"), _pact({"id": 42}), tests_passed=False)
    assert skipped["outcome"] == "skipped" and "only when they pass" in skipped["reason"]
    with pytest.raises(Exception):
        get_latest_pact(db, seed, "Billing API", CONSUMER)
    assert list_held(db.execute_query, seed, status=None) == []


def test_a_discarded_pact_is_kept_and_a_deleted_version_keeps_a_held_one(env: Dict[str, Any]) -> None:
    db, seed = env["db"], env["seed"]["tenant"]
    _run(env, _session(env, "1.0.0"), _pact({"id": 42, "total": 1}))
    save_setting(db, seed, _mock(env), CONSUMER, Policy(if_looser=IF_LOOSER_HOLD), actor=ACTOR)
    one = _run(env, _session(env, "1.1.0"), _pact({"id": 42}))["held"]["id"]
    two = _run(env, _session(env, "1.2.0"), _pact({"total": 1}))["held"]["id"]

    with pytest.raises(HeldPactError) as caught:
        discard_held(db, env["other"]["tenant"], one, note=None, actor=ACTOR)
    assert caught.value.status == 404
    discarded = discard_held(db, seed, one, note="moved to v2", actor=ACTOR)
    assert discarded["status"] == "discarded" and discarded["decision_note"] == "moved to v2"
    assert capture_db._audits(env, "pacts.held.discard") == 1
    with pytest.raises(HeldPactError):
        discard_held(db, seed, one, note=None, actor=ACTOR)
    assert [row["id"] for row in list_held(db.execute_query, seed, status="discarded")] == [one]

    env["cursor"].execute("DELETE FROM apiome.versions WHERE id = %s::uuid", (env["seed"]["version"],))
    kept = read_held(db.execute_query, seed, two)
    assert kept["status"] == "held" and kept["project"] == env["seed"]["project_slug"] and kept["version"] == "2.7.0"
