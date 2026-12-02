"""The Contracts publish gate against a live Postgres — SCT-7.1 (#7412).

Over the real schema, inside one always-rolled-back transaction: a missing run is queued once and reads
``checking``, the sweep's run answers it, and only a run of the whole contract, with its current policy,
against the draft as it is counts. Skipped without a database or V474.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import pytest

from app import contract_run_service
from app.contract_automation import claim_queued, enqueue_on_publish, process_queue_item
from app.contract_tests_publish_gate import assess_contract_tests_gate, read_contract_tests, reference_runs
from tests.test_contract_automation_db import auto  # noqa: F401 - the SCT-3.4 fixture, reused
from tests.test_contract_runs_db import _case, _contract, client
from tests.test_contract_runs_db import env  # noqa: F401 - the SCT-3.3 fixture, reused
from tests.test_usage_index_db import tx  # noqa: F401 - the transaction fixture

pytestmark = pytest.mark.requires_db


def _policy(env: Dict[str, Any], policy: str, ignore: Any = ()) -> None:  # noqa: F811
    env["cursor"].execute(
        """INSERT INTO apiome.contract_settings (tenant_id, gate_policy, ignore_rules) VALUES (%s, %s, %s)
           ON CONFLICT (tenant_id) DO UPDATE SET gate_policy = EXCLUDED.gate_policy,
                                                 ignore_rules = EXCLUDED.ignore_rules""",
        (env["tenant"]["tenant"], policy, json.dumps(list(ignore))),
    )


def _assess(env: Dict[str, Any], label: str = "2.0.0", published: bool = False):  # noqa: F811
    return assess_contract_tests_gate(
        database=env["db"],
        tenant_id=env["tenant"]["tenant"],
        project_id=env["tenant"]["project"],
        version={"id": env["versions"][label], "version_id": label, "published": published},
        permitted=True,
        loader=contract_run_service.load_spec,
    )


def _queued(env: Dict[str, Any]) -> int:  # noqa: F811
    env["cursor"].execute(
        "SELECT count(*) AS n FROM apiome.contract_run_queue WHERE tenant_id = %s AND state = 'queued'",
        (env["tenant"]["tenant"],),
    )
    return int(env["cursor"].fetchone()["n"])


def _drain(env: Dict[str, Any]) -> List[str]:  # noqa: F811
    return [process_queue_item(env["db"], row) for row in claim_queued(env["db"], limit=50)]


def test_no_contract_means_nothing_to_say(auto):  # noqa: F811
    assert _assess(auto).status == "no-contracts"


def test_a_missing_run_is_started_once_then_warns_or_blocks(auto):  # noqa: F811
    _contract(auto, slug="checkout", cases=[_case("pet")])
    first = _assess(auto)
    assert (first.status, first.policy, first.total) == ("checking", "warn", 1)
    assert _assess(auto).status == "checking"
    assert _queued(auto) == 1
    assert _drain(auto) == ["done"]

    warned = _assess(auto)
    assert warned.status == "warning" and not warned.blocked
    [contract] = warned.as_payload()["contracts"]
    assert contract["state"] == "failed" and contract["run"] == 1 and contract["owner"] is None
    assert contract["finding"]["case"] == "pet" and contract["finding"]["message"]
    assert _queued(auto) == 0

    _policy(auto, "block")
    assert _assess(auto).blocked
    _policy(auto, "off")
    assert _assess(auto).status == "disabled"


def test_a_passing_contract_is_ok(auto):  # noqa: F811
    _contract(auto, slug="strings", cases=[_case("pet", pet_id="a")])
    _assess(auto)
    _drain(auto)
    result = _assess(auto)
    assert (result.status, result.counts) == ("ok", {"passed": 1})
    reference_runs(auto["db"], auto["tenant"]["tenant"], result.run_ids)
    auto["cursor"].execute("SELECT gate_referenced_at FROM apiome.contract_run WHERE id = %s", (result.run_ids[0],))
    assert auto["cursor"].fetchone()["gate_referenced_at"] is not None


def test_the_version_policy_must_include_the_candidate(auto):  # noqa: F811
    _contract(auto, slug="elsewhere", cases=[_case("pet")], version_policy="pinned:1.0.0")
    assert _assess(auto).status == "no-contracts"
    _contract(auto, slug="here", cases=[_case("pet")], version_policy="pinned:2.0.0")
    assert _assess(auto).total == 1
    assert _drain(auto) == ["done"]
    assert _assess(auto).status == "warning"


def test_a_run_of_some_cases_or_another_profile_does_not_answer(auto):  # noqa: F811
    slug = _contract(auto, slug="checkout", cases=[_case("good", pet_id="a"), _case("bad")])["slug"]
    for body in ({"version": "2.0.0", "cases": ["good"]}, {"version": "2.0.0", "profile": "lenient"}):
        assert client.post(f"{auto['base']}/{slug}/runs", json=body).status_code in (200, 201)
    assert _assess(auto).status == "checking"
    # The partial runs are no duplicates of the one the gate asked for.
    assert _drain(auto) == ["done"]
    assert _assess(auto).status == "warning"


def test_new_workspace_ignore_rules_ask_for_a_new_run(auto):  # noqa: F811
    _contract(auto, slug="checkout", cases=[_case("pet")])
    _assess(auto)
    _drain(auto)
    _policy(auto, "block", [{"operation": "GET /pets/{id}", "reason": "Accepted."}])
    assert _assess(auto).status == "checking"
    assert _drain(auto) == ["done"]
    assert _assess(auto).status == "ok"


def test_an_edited_draft_is_checked_again(auto, monkeypatch):  # noqa: F811
    _contract(auto, slug="checkout", cases=[_case("pet")])
    _assess(auto)
    _drain(auto)
    monkeypatch.setattr("app.contract_tests_publish_gate.spec_stamp", lambda spec: "0" * 64)
    assert _assess(auto).status == "checking"


def test_a_run_that_could_not_be_made_is_not_asked_for_in_a_loop(auto):  # noqa: F811
    _contract(auto, slug="checkout", cases=[_case("pet")])
    _assess(auto)
    auto["cursor"].execute(
        """UPDATE apiome.contract_run_queue SET state = 'error', reason = 'Unreadable.', finished_at = now()
           WHERE tenant_id = %s""",
        (auto["tenant"]["tenant"],),
    )
    result = _assess(auto)
    assert result.status == "unavailable" and not result.blocked
    assert result.contracts[0]["state"] == "not-run" and result.contracts[0]["detail"] == "Unreadable."
    assert _queued(auto) == 0


def test_with_automatic_runs_off_nothing_is_queued(auto, monkeypatch):  # noqa: F811
    _contract(auto, slug="checkout", cases=[_case("pet")])
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", False)
    assert _assess(auto).status == "unavailable"
    assert _queued(auto) == 0


def test_a_contract_with_no_enabled_case_is_left_out(auto):  # noqa: F811
    _contract(auto, slug="off", cases=[{**_case("pet"), "enabled": False}])
    assert _assess(auto).status == "no-contracts"


# ------------------------------------------------------------- the `contract-tests` signal (SCT-7.2)


def _bound(env: Dict[str, Any], label: str, published: bool) -> Dict[str, int]:  # noqa: F811
    return dict(
        read_contract_tests(
            env["db"],
            env["tenant"]["tenant"],
            env["tenant"]["project"],
            {"id": env["versions"][label], "version_id": label, "published": published},
            loader=contract_run_service.load_spec,
        ).counts
    )


def test_the_signal_waits_for_the_publish_run_then_reads_it(auto):  # noqa: F811
    _contract(auto, slug="checkout", cases=[_case("pet")])
    auto["cursor"].execute(
        "UPDATE apiome.versions SET published = TRUE, published_at = now() + interval '1 day' WHERE id = %s",
        (auto["versions"]["2.0.0"],),
    )
    # Nothing asked for a run yet, and reading a published version asks for none.
    assert _bound(auto, "2.0.0", True) == {"not-run": 1}
    assert _queued(auto) == 0
    enqueue_on_publish(auto["db"], auto["tenant"]["tenant"], auto["tenant"]["project"], auto["versions"]["2.0.0"])
    assert _bound(auto, "2.0.0", True) == {"checking": 1}
    assert _drain(auto) == ["done"]
    assert _bound(auto, "2.0.0", True) == {"failed": 1}


def test_a_latest_published_contract_leaves_an_older_version(auto):  # noqa: F811
    _contract(auto, slug="latest", cases=[_case("pet")])
    _contract(auto, slug="every", cases=[_case("pet")], version_policy="every-version")
    assert sum(_bound(auto, "1.0.0", True).values()) == 2
    auto["cursor"].execute(
        "UPDATE apiome.versions SET published = TRUE, published_at = now() + interval '1 day' WHERE id = %s",
        (auto["versions"]["2.0.0"],),
    )
    assert sum(_bound(auto, "1.0.0", True).values()) == 1
    assert sum(_bound(auto, "2.0.0", True).values()) == 2
