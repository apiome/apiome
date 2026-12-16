"""Contracts that re-run when the spec changes, against a live Postgres — SCT-3.4 (#7388).

Over the real schema (apiome-db V470), inside one always-rolled-back transaction (so
``CURRENT_TIMESTAMP`` stands still: time is moved by back-dating rows):

* a publish queues one run per ``latest-published`` / ``every-version`` contract of the project, in
  one statement, idempotently; pinned contracts are left alone;
* the sweep runs what is queued: a publish that breaks a contract gives a failed run, with the
  ``publish`` trigger and the policy target, and raises ``contract.verdict.changed``;
* identical (revision, spec stamp) pairs are skipped as ``duplicate``;
* a draft's first sighting is a baseline; a stamp change queues a run, debounced to one per 5 minutes;
* the draft sweep only looks at drafts and contracts changed since its watermark (#7572): an
  unchanged pair is never looked at again, a pass cut short by its limit keeps the watermark;
* a contract schedule lives in ``verification_schedule``, is invisible to provider-verification reads,
  ticks on its cadence and records the result; the schedule routes;
* skipped rows (deleted contract, policy no longer automatic), stale rows, retention;
* 1,000 bound contracts are queued by one statement.

The version read is a fixed document per version (as in ``test_contract_runs_db``). Skipped without
a database or V470.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterator, List

import pytest

from app.contract_automation import (
    claim_queued,
    enqueue_draft_changes,
    enqueue_due_schedules,
    enqueue_on_publish,
    fail_stale_queue,
    process_contract_automation_sweep,
    process_contract_draft_sweep,
    process_queue_item,
    prune_contract_automation,
)
from app.contract_check_service import CheckError, CheckSpec
from app.contract_schedule import ContractScheduleError, put_schedule, read_schedule
from tests.test_contract_runs_db import DOCUMENT, _case, _contract, client
from tests.test_contract_runs_db import env  # noqa: F401 - the SCT-3.3 fixture, reused
from tests.test_usage_index_db import tx  # noqa: F401 - the transaction fixture

pytestmark = pytest.mark.requires_db


@pytest.fixture
def auto(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:  # noqa: F811
    """The SCT-3.3 environment, with versions also readable by id (automatic runs name the version id)."""
    cursor = env["cursor"]
    cursor.execute("SELECT to_regclass('apiome.contract_run_queue') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V470 not applied")
    versions = env["versions"]
    by_id = {version_id: label for label, version_id in versions.items()}

    def load_spec(ref: str, **_: Any) -> CheckSpec:
        token = ref.rsplit("/", 1)[-1]
        label = by_id.get(token) or {"latest-published": "1.0.0", "latest": "2.0.0"}.get(token, token)
        if label not in versions:
            raise CheckError(404, "contracts-check-reference-not-found", f"Version {token!r} was not found.")
        document = json.loads(json.dumps(DOCUMENT))
        if label == "2.0.0":  # 2.0.0 makes the id a string: integer ids now fail
            schema = document["paths"]["/pets/{id}"]["get"]["responses"]["200"]["content"]["application/json"]
            schema["schema"]["properties"]["id"] = {"type": "string"}
        return CheckSpec(ref=ref, document=document, coordinates={"revisionId": versions[label], "versionLabel": label})

    monkeypatch.setattr("app.contract_run_service.load_spec", load_spec)
    monkeypatch.setattr("app.config.settings.contracts_automation_enabled", True)
    yield env


def _queue(env: Dict[str, Any]) -> List[Dict[str, Any]]:
    env["cursor"].execute(
        """SELECT q.trigger, q.state, q.reason, q.version_id::text AS version_id, c.slug, r.number AS run
           FROM apiome.contract_run_queue q JOIN apiome.contract c ON c.id = q.contract_id
           LEFT JOIN apiome.contract_run r ON r.id = q.run_id
           WHERE q.tenant_id = %s ORDER BY q.created_at, c.slug""",
        (env["tenant"]["tenant"],),
    )
    return [dict(row) for row in env["cursor"].fetchall()]


def _runs(env: Dict[str, Any], slug: str) -> List[Dict[str, Any]]:
    return client.get(f"{env['base']}/{slug}/runs").json()["items"]


def _publish(env: Dict[str, Any], label: str) -> str:
    """Publish a version (newest) and run the publish hook; returns its id."""
    version_id = env["versions"][label]
    env["cursor"].execute(
        "UPDATE apiome.versions SET published = true, published_at = now() + interval '1 minute' WHERE id = %s",
        (version_id,),
    )
    enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], version_id)
    return version_id


def _drain(env: Dict[str, Any]) -> List[str]:
    return [process_queue_item(env["db"], row) for row in claim_queued(env["db"], limit=50)]


def _bump(env: Dict[str, Any], label: str) -> None:
    env["cursor"].execute(
        "UPDATE apiome.versions SET content_stamp = content_stamp + 10 WHERE id = %s", (env["versions"][label],)
    )


# ---------------------------------------------------------------------------------------- publish


def test_a_publish_queues_each_automatic_contract_once(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    _contract(env, [_case("Rex")], slug="every", version_policy="every-version")
    _contract(env, [_case("Rex")], slug="pinned", version_policy="pinned:1.0.0")
    version = env["versions"]["1.0.0"]
    assert enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], version) == 2
    assert enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], version) == 0
    assert [(row["slug"], row["trigger"], row["state"]) for row in _queue(env)] == [
        ("every", "publish", "queued"),
        ("latest", "publish", "queued"),
    ]
    # A draft is never "published": nothing is queued for it.
    draft = env["versions"]["2.0.0"]
    assert enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], draft) == 0
    # Another workspace's publish of the same project id queues nothing here.
    assert enqueue_on_publish(env["db"], env["other"]["tenant"], env["tenant"]["project"], version) == 0


def test_a_breaking_publish_gives_a_failed_run_and_a_verdict_change(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    _contract(env, [_case("Rex")], slug="every", version_policy="every-version")
    _publish(env, "1.0.0")
    assert _drain(env) == ["done", "done"]
    runs = _runs(env, "latest")
    assert [(r["trigger"], r["verdict"], r["policy_target"], r["actor_label"]) for r in runs] == [
        ("publish", "passed", "latest-published", "Apiome (on publish)")
    ]
    every = _runs(env, "every")[0]
    assert every["policy_target"] == f"version:{env['versions']['1.0.0']}"

    _publish(env, "2.0.0")  # 2.0.0 turns the id into a string: Rex's integer id now fails
    assert _drain(env) == ["done", "done"]
    latest = _runs(env, "latest")[0]
    assert (latest["trigger"], latest["verdict"], latest["version_label"]) == ("publish", "failed", "2.0.0")

    env["cursor"].execute(
        """SELECT e.event_type, e.payload, c.slug FROM apiome.contract_event e
           JOIN apiome.contract c ON c.id = e.contract_id
           WHERE e.tenant_id = %s AND e.event_type <> 'contract.run.completed'""",
        (env["tenant"]["tenant"],),
    )
    events = [dict(row) for row in env["cursor"].fetchall()]
    # Only the latest-published contract changed verdict for its target; the every-version contract
    # ran 2.0.0 for the first time (a new target: nothing to differ from).
    assert [(e["slug"], e["event_type"]) for e in events] == [("latest", "contract.verdict.changed")]
    payload = events[0]["payload"]
    assert payload["previous_verdict"] == "passed" and payload["verdict"] == "failed"
    assert payload["policy_target"] == "latest-published" and payload["run"] == 2 and payload["previous_run"] == 1
    assert payload["version_label"] == "2.0.0" and payload["previous_version_label"] == "1.0.0"


def test_an_identical_pair_is_never_run_twice(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    _publish(env, "1.0.0")
    assert _drain(env) == ["done"]
    # The stamp moves (a new queue row) but the rendered document — the spec stamp — does not.
    _bump(env, "1.0.0")
    enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], env["versions"]["1.0.0"])
    assert _drain(env) == ["skipped"]
    assert sorted(row["reason"] or "" for row in _queue(env)) == ["", "duplicate"]
    assert len(_runs(env, "latest")) == 1
    # A manual run of the same pair earlier also counts.
    _contract(env, [_case("Rex")], slug="manual")
    assert client.post(f"{env['base']}/manual/runs", json={}).status_code == 201
    enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], env["versions"]["1.0.0"])
    assert _drain(env) == ["skipped", "skipped"]
    assert sorted(row["reason"] or "" for row in _queue(env)) == ["", "duplicate", "duplicate", "duplicate"]
    assert len(_runs(env, "manual")) == 1


def test_a_manual_run_records_its_policy_target(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    first = client.post(f"{env['base']}/latest/runs", json={}).json()
    override = client.post(f"{env['base']}/latest/runs", json={"version": "2.0.0"}).json()
    assert first["policy_target"] == "latest-published"
    assert override["policy_target"] == f"version:{env['versions']['2.0.0']}"


def test_skipped_rows_say_why(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="gone")
    _contract(env, [_case("Rex")], slug="pinned-later")
    _publish(env, "1.0.0")
    assert client.delete(f"{env['base']}/gone").status_code in (200, 204)
    patch = client.patch(f"{env['base']}/pinned-later", json={"version_policy": "pinned:1.0.0"})
    assert patch.status_code == 200, patch.text
    assert sorted(_drain(env)) == ["skipped", "skipped"]
    assert sorted(row["reason"] for row in _queue(env)) == ["contract-deleted", "policy-changed"]


# ---------------------------------------------------------------------------------------- drafts


def test_a_draft_change_is_debounced_after_a_baseline(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    draft = env["versions"]["2.0.0"]
    # First sighting: a baseline, no run.
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50) == {"queued": 0, "baselines": 1}
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50) == {"queued": 0, "baselines": 0}
    _bump(env, "2.0.0")
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50) == {"queued": 1, "baselines": 0}
    assert _drain(env) == ["done"]
    run = _runs(env, "latest")[0]
    assert (run["trigger"], run["version_id"], run["policy_target"]) == ("draft-change", draft, f"version:{draft}")
    # Edited again within 5 minutes: wait.
    _bump(env, "2.0.0")
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)["queued"] == 0
    env["cursor"].execute(
        "UPDATE apiome.contract_run_queue SET created_at = created_at - interval '6 minutes' WHERE version_id = %s",
        (draft,),
    )
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)["queued"] == 1


def _age(env: Dict[str, Any], label: str, contract_id: str) -> None:
    """Make a draft and a contract look untouched for a day, as if the sweep had long seen them."""
    env["cursor"].execute(
        "UPDATE apiome.version_content_changes SET changed_at = now() - interval '1 day' WHERE version_id = %s",
        (env["versions"][label],),
    )
    env["cursor"].execute(
        "UPDATE apiome.contract SET updated_at = now() - interval '1 day' WHERE id = %s", (contract_id,)
    )
    env["cursor"].execute(
        "UPDATE apiome.contract_draft_sweep SET watermark = now() - interval '2 seconds'"
    )


def test_the_draft_sweep_never_looks_at_an_unchanged_pair(auto: Dict[str, Any]) -> None:
    """#7572: a pair whose draft and contract did not change since the watermark is not a candidate.

    The pair is made "due" by removing its baseline row; the old selection (every automatic contract
    against every draft) found it again on every tick, the change-driven one never looks at it.
    """
    env = auto
    contract = _contract(env, [_case("Rex")], slug="latest")
    draft = env["versions"]["2.0.0"]
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50) == {"queued": 0, "baselines": 1}
    env["cursor"].execute("DELETE FROM apiome.contract_run_queue WHERE version_id = %s", (draft,))
    _age(env, "2.0.0", contract["id"])
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50) == {"queued": 0, "baselines": 0}
    assert _queue(env) == []
    # A change to the draft makes it a candidate again (no row: a baseline).
    _bump(env, "2.0.0")
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50) == {"queued": 0, "baselines": 1}


def test_an_edited_contract_baselines_its_drafts(auto: Dict[str, Any]) -> None:
    env = auto
    contract = _contract(env, [_case("Rex")], slug="latest")
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)["baselines"] == 1
    env["cursor"].execute("DELETE FROM apiome.contract_run_queue WHERE tenant_id = %s", (env["tenant"]["tenant"],))
    _age(env, "2.0.0", contract["id"])
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)["baselines"] == 0
    env["cursor"].execute("UPDATE apiome.contract SET updated_at = now() WHERE id = %s", (contract["id"],))
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)["baselines"] == 1


def test_a_draft_change_records_when_and_a_full_pass_moves_the_watermark(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    draft = env["versions"]["2.0.0"]
    changed = "SELECT changed_at FROM apiome.version_content_changes WHERE version_id = %s"
    # A new revision has its row.
    env["cursor"].execute(changed, (draft,))
    assert env["cursor"].fetchone() is not None
    env["cursor"].execute("DELETE FROM apiome.version_content_changes WHERE version_id = %s", (draft,))
    # A write that leaves the stamp alone records nothing.
    env["cursor"].execute("UPDATE apiome.versions SET updated_at = now() WHERE id = %s", (draft,))
    env["cursor"].execute(changed, (draft,))
    assert env["cursor"].fetchone() is None
    # A write that moves the stamp records when.
    _bump(env, "2.0.0")
    env["cursor"].execute(changed, (draft,))
    assert env["cursor"].fetchone()["changed_at"] is not None

    env["cursor"].execute("DELETE FROM apiome.contract_draft_sweep")
    enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)
    env["cursor"].execute("SELECT watermark FROM apiome.contract_draft_sweep")
    assert env["cursor"].fetchone()["watermark"] is not None


def test_a_pass_cut_short_keeps_the_watermark(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="one")
    _contract(env, [_case("Rex")], slug="two")
    env["cursor"].execute("DELETE FROM apiome.contract_draft_sweep")
    # Two due pairs, a limit of one: the pass is cut short and records no watermark.
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=1)["baselines"] == 1
    env["cursor"].execute("SELECT COUNT(*) AS n FROM apiome.contract_draft_sweep")
    assert env["cursor"].fetchone()["n"] == 0
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=1)["baselines"] == 1
    assert enqueue_draft_changes(env["db"], debounce_seconds=300, limit=1)["baselines"] == 0
    env["cursor"].execute("SELECT COUNT(*) AS n FROM apiome.contract_draft_sweep")
    assert env["cursor"].fetchone()["n"] == 1


# ---------------------------------------------------------------------------------------- schedule


def test_a_schedule_ticks_on_its_cadence_and_records_the_result(auto: Dict[str, Any]) -> None:
    env = auto
    contract = _contract(env, [_case("Rex")], slug="latest")
    pinned = _contract(env, [_case("Rex")], slug="pinned", version_policy="pinned:1.0.0")
    tenant = env["tenant"]["tenant"]
    with pytest.raises(ContractScheduleError):
        put_schedule(env["db"], tenant, {**pinned, "id": pinned["id"]}, cadence="daily")
    env["db"].execute_query(
        "UPDATE apiome.versions SET published = true, published_at = now() WHERE id = %s RETURNING id",
        (env["versions"]["1.0.0"],),
    )
    row = put_schedule(env["db"], tenant, contract, cadence="hourly")
    assert row["cadence_seconds"] == 3600 and row["enabled"] is True
    # Provider-verification reads never see a contract schedule.
    assert env["db"].list_verification_schedules(tenant) == []
    assert env["db"].list_due_verification_schedules(limit=500) == [] or all(
        r["tenant_id"] != tenant for r in env["db"].list_due_verification_schedules(limit=500)
    )

    assert enqueue_due_schedules(env["db"], limit=10) == {"ticked": 1, "queued": 1}
    assert enqueue_due_schedules(env["db"], limit=10) == {"ticked": 0, "queued": 0}
    assert _drain(env) == ["done"]
    assert _runs(env, "latest")[0]["trigger"] == "schedule"
    schedule = read_schedule(env["db"].execute_query, tenant, contract["id"])
    assert (schedule["last_status"], schedule["run_count"], schedule["consecutive_failures"]) == ("passed", 1, 0)
    assert schedule["last_success_at"] is not None


def test_the_schedule_routes(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    _contract(env, [_case("Rex")], slug="pinned", version_policy="pinned:1.0.0")
    url = f"{env['base']}/latest/schedule"
    assert client.get(url).json()["detail"]["code"] == "contracts-schedule-not-found"
    bad = client.put(url, json={"cadence": 60})
    assert bad.status_code == 422 and bad.json()["detail"]["location"] == "cadence"
    pinned = client.put(f"{env['base']}/pinned/schedule", json={"cadence": "daily"})
    assert pinned.status_code == 422 and pinned.json()["detail"]["code"] == "contracts-schedule-invalid"
    saved = client.put(url, json={"cadence": "daily", "enabled": False})
    assert saved.status_code == 200, saved.text
    assert saved.json()["cadence_seconds"] == 86400 and saved.json()["enabled"] is False
    assert client.put(url, json={"cadence": 900}).json()["cadence_seconds"] == 900
    assert client.get(url).json()["enabled"] is True
    assert [a["detail"]["change"] for a in env["audits"] if a["action"] == "contracts.contract.update"][-2:] == [
        "schedule",
        "schedule",
    ]
    assert client.delete(url).status_code == 204
    assert client.delete(url).status_code == 404
    assert client.get(url).status_code == 404


# ---------------------------------------------------------------------------------------- the sweep


def test_the_sweep_queues_and_runs_in_one_tick(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    _publish(env, "1.0.0")
    assert process_contract_draft_sweep(env["db"]) == {"drafts": 0, "baselines": 1}  # 2.0.0's first sighting
    counts = process_contract_automation_sweep(env["db"])
    assert counts["done"] == 1


def test_stale_rows_and_retention(auto: Dict[str, Any]) -> None:
    env = auto
    _contract(env, [_case("Rex")], slug="latest")
    _publish(env, "1.0.0")
    claimed = claim_queued(env["db"], limit=5)
    assert len(claimed) == 1
    env["cursor"].execute("UPDATE apiome.contract_run_queue SET started_at = now() - interval '2 hours'")
    assert fail_stale_queue(env["db"], stale_minutes=30) == 1
    assert _queue(env)[0]["state"] == "error"

    enqueue_draft_changes(env["db"], debounce_seconds=300, limit=50)  # the draft's baseline
    env["cursor"].execute(
        "UPDATE apiome.contract_run_queue SET finished_at = now() - interval '30 days', "
        "created_at = now() - interval '30 days' WHERE tenant_id = %s",
        (env["tenant"]["tenant"],),
    )
    assert prune_contract_automation(env["db"])["queue"] == 1  # the publish row; the baseline stays
    assert [row["reason"] for row in _queue(env)] == ["baseline"]


def test_a_thousand_bound_contracts_are_queued_by_one_statement(auto: Dict[str, Any]) -> None:
    env = auto
    contract = _contract(env, [_case("Rex")], slug="seed")
    env["cursor"].execute(
        """INSERT INTO apiome.contract (tenant_id, slug, name, project_id, version_policy, profile, mode)
           SELECT tenant_id, 'bulk-' || n, 'Bulk ' || n, project_id, version_policy, profile, mode
           FROM apiome.contract, generate_series(1, 999) AS n WHERE id = %s""",
        (contract["id"],),
    )
    calls: List[str] = []
    real = env["db"].execute_query

    def counting(query: str, params: Any = None) -> Any:
        calls.append(query)
        return real(query, params)

    env["db"].execute_query = counting  # type: ignore[method-assign]
    version = env["versions"]["1.0.0"]
    env["cursor"].execute("UPDATE apiome.versions SET published = true WHERE id = %s", (version,))
    started = time.monotonic()
    queued = enqueue_on_publish(env["db"], env["tenant"]["tenant"], env["tenant"]["project"], version)
    elapsed = time.monotonic() - started
    assert queued == 1000 and len(calls) == 1
    assert elapsed < 5, f"queueing 1,000 runs took {elapsed:.2f}s"
