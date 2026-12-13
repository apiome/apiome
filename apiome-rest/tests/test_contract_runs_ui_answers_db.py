"""Record the REST answers the run pages' UI tests replay — SCT-6.5 (#7407).

``apiome-ui/tests/contracts-runs-ui.test.tsx`` and ``contracts-runs-model.test.ts`` replay these answers
through the BFF: every run of the workspace (all, filtered, two pages), one run in each state the run
page draws (failed, passed, partly unchecked, still running as a job), the run before it for **Compare
with the previous run**, a first run that has none, a run that does not exist, and **Run again** — and,
for live runs (SCT-8.4, #7421), a live run with an answered, a failing and an unsent case, one whose target
never answered, and a contract's runs with live ones among them. They
are recorded from the real routes over the real schema (one always-rolled-back transaction, the
``renv`` fixture of ``tests/test_contract_cli_answers_db.py``), so the UI is tested against what the
server says.

Without ``RECORD_CONTRACT_UI_ANSWERS=1`` this test only checks that the recorded answers still match
what the routes answer now (ids, times and cursors aside); with it, it rewrites them::

    RECORD_CONTRACT_UI_ANSWERS=1 DATABASE_URL=… pytest tests/test_contract_runs_ui_answers_db.py

Skipped without a database or V469.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from app import contract_run_jobs, contract_run_routes
from app.config import settings
from app.contract_run_live import LivePlan
from app.main import app
from app.verification_target import ResolvedTarget, TargetAuthReference, VerificationPolicy
from tests.test_contract_cli_answers_db import _stable, env, renv, tx  # noqa: F401 - fixtures

pytestmark = pytest.mark.requires_db

client = TestClient(app)

#: Where the UI tests read the answers.
ANSWERS = Path(__file__).resolve().parents[2] / "apiome-ui" / "tests" / "fixtures" / "contracts-runs-answers.json"

#: A case that fits 1.0.0 (an integer id) and fails 2.0.0 (a string id).
READ = {
    "name": "Read a pet",
    "request": {"method": "GET", "path": "/pets/1"},
    "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": 1}}},
}
#: The other way round: fails 1.0.0, fits 2.0.0.
TEXT_ID = {
    "name": "Read a pet with a text id",
    "request": {"method": "GET", "path": "/pets/2"},
    "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": "two"}}},
}
#: A request the spec must refuse.
REJECT = {
    "name": "Reject an id that is not a number",
    "expect": "invalid",
    "request": {"method": "GET", "path": "/pets/rex"},
}
#: A call no operation of the spec has: unchecked.
WALLET = {
    "name": "Wallet top-up",
    "request": {"method": "POST", "path": "/wallet/top-ups"},
    "response": {"status": 201},
}


def _answer(response: Any) -> Dict[str, Any]:
    """``{status, body}`` of a response."""
    return {"status": response.status_code, "body": response.json()}


def _ran(renv: Dict[str, Any], slug: str, **body: Any) -> Dict[str, Any]:  # noqa: F811
    """Run ``slug``, then move every earlier run a minute back, so the history lists runs in the order made."""
    response = client.post(f"{renv['base']}/{slug}/runs", json=body)
    assert response.status_code in (201, 202), response.text
    run = response.json()
    renv["cursor"].execute(
        """
        ALTER TABLE apiome.contract_run DISABLE TRIGGER trg_contract_run_immutable;
        UPDATE apiome.contract_run SET started_at = started_at - interval '1 minute',
            finished_at = finished_at - interval '1 minute'
        WHERE tenant_id = %s AND NOT (contract_id = (SELECT id FROM apiome.contract WHERE tenant_id = %s
            AND slug = %s AND deleted_at IS NULL) AND number = %s);
        ALTER TABLE apiome.contract_run ENABLE TRIGGER trg_contract_run_immutable;
        """,
        (renv["tenant"]["tenant"], renv["tenant"]["tenant"], slug, run["number"]),
    )
    return {"status": response.status_code, "body": run}


def _live_target(request: httpx.Request) -> httpx.Response:
    """The deployment a live run is sent to: pet 1 as stored (and a name more), pet 2 without its id."""
    if request.url.host == "down.acme.dev":
        raise httpx.ConnectError("connection refused", request=request)
    if request.url.path == "/pets/1":
        return httpx.Response(200, json={"id": 1, "name": "Rex"})
    if request.url.path == "/pets/2":
        return httpx.Response(200, json={"name": "Tom"})
    return httpx.Response(400, json={"error": "id must be a number"})


def _live_plan(tenant_id: str, option: Any, spec: Any, auth_data: Any, user_id: Any) -> LivePlan:
    """The run route's live plan, with a fixed target (resolving one is ECA-1.2's) and no network."""
    down = option.target == "down"
    target = ResolvedTarget(
        target_id="5f0c1c8e-3d0b-4a7e-9a55-0f6f1b7d2a10",
        slug=option.target,
        name="Down" if down else "Staging",
        environment="staging",
        network_class="public",
        base_url="https://down.acme.dev" if down else "https://staging.acme.dev",
        policy=VerificationPolicy(retry_attempts=0),
        auth=TargetAuthReference(kind="none"),
        resolved_at=datetime.now(timezone.utc),
    )
    return LivePlan(
        target=target,
        allow_mutating=option.allow_mutating,
        client=httpx.Client(transport=httpx.MockTransport(_live_target)),
    )


def _cursors(value: Any, seen: List[str]) -> Any:
    """``next_cursor`` values replaced by ``cursor-<n>`` (they encode a start time, which changes per recording)."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key == "next_cursor" and isinstance(item, str):
                if item not in seen:
                    seen.append(item)
                out[key] = f"cursor-{seen.index(item) + 1}"
            else:
                out[key] = _cursors(item, seen)
        return out
    if isinstance(value, list):
        return [_cursors(item, seen) for item in value]
    return value


def test_record_or_compare_runs_ui_answers(renv: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    base = renv["base"]
    for slug, name, policy, cases in (
        ("mobile-checkout", "Mobile checkout", "every-version", [READ, TEXT_ID, REJECT, WALLET]),
        ("partner-refunds", "Partner refunds", "latest-published", [READ, WALLET]),
        ("pets-smoke", "Pets smoke", "latest-published", [READ]),
        ("big-checkout", "Big checkout", "latest-published", [READ, TEXT_ID, REJECT]),
    ):
        created = client.post(
            base, json={"slug": slug, "name": name, "project": "petstore", "version_policy": policy, "cases": cases}
        )
        assert created.status_code == 201, created.text

    answers: Dict[str, Any] = {}
    _ran(renv, "mobile-checkout", version="1.0.0")
    _ran(renv, "pets-smoke")
    _ran(renv, "partner-refunds", trigger="cli", message="build 2211")
    answers["run-start"] = _ran(renv, "mobile-checkout", version="2.0.0")
    with monkeypatch.context() as held:
        held.setattr(settings, "contracts_run_inline_max_cases", 1)
        # No worker claims the ``contract.run`` job, so the run stays ``running`` (JOB-1.18).
        held.setattr(contract_run_jobs, "_run_inline", False)
        answers["run-job"] = _ran(renv, "big-checkout")

    # The Runs page: every run, filtered, and two pages.
    answers["runs"] = _answer(client.get(f"{base}/runs", params={"limit": 25}))
    answers["runs-failed"] = _answer(client.get(f"{base}/runs", params={"verdict": "failed", "limit": 25}))
    answers["runs-contract"] = _answer(client.get(f"{base}/runs", params={"contract": "mobile-checkout", "limit": 25}))
    answers["runs-none"] = _answer(client.get(f"{base}/runs", params={"trigger": "schedule", "limit": 25}))
    answers["runs-page-1"] = _answer(client.get(f"{base}/runs", params={"limit": 2}))
    cursor = answers["runs-page-1"]["body"]["next_cursor"]
    answers["runs-page-2"] = _answer(client.get(f"{base}/runs", params={"limit": 2, "cursor": cursor}))
    answers["contracts"] = _answer(client.get(base, params={"limit": 100}))

    # One run page each: failed (with the run before it), passed, partly unchecked, running.
    for slug in ("mobile-checkout", "partner-refunds", "pets-smoke", "big-checkout"):
        answers[f"contract-{slug}"] = _answer(client.get(f"{base}/{slug}"))
    answers["run-failed"] = _answer(client.get(f"{base}/mobile-checkout/runs/2"))
    answers["previous"] = _answer(client.get(f"{base}/mobile-checkout/runs", params={"before": 2, "limit": 1}))
    answers["run-previous"] = _answer(client.get(f"{base}/mobile-checkout/runs/1"))
    answers["run-passed"] = _answer(client.get(f"{base}/pets-smoke/runs/1"))
    answers["previous-none"] = _answer(client.get(f"{base}/pets-smoke/runs", params={"before": 1, "limit": 1}))
    answers["run-unchecked"] = _answer(client.get(f"{base}/partner-refunds/runs/1"))
    answers["run-running"] = _answer(client.get(f"{base}/big-checkout/runs/1"))
    answers["run-not-found"] = _answer(client.get(f"{base}/mobile-checkout/runs/99"))
    answers["run-again"] = _answer(
        client.post(f"{base}/mobile-checkout/runs", json={"version": "1.0.0", "profile": "strict"})
    )

    # Live runs (SCT-8.4), recorded last so the answers above stay as they were: a live run of a
    # contract, one whose target never answers, and the contract's runs with the live ones among them.
    monkeypatch.setattr(contract_run_routes, "_live_plan", _live_plan)
    monkeypatch.setattr(
        contract_run_jobs,
        "build_live_plan",
        lambda tenant_id, target, *, allow_mutating, spec: LivePlan(
            target=target,
            allow_mutating=allow_mutating,
            client=httpx.Client(transport=httpx.MockTransport(_live_target)),
        ),
    )
    answers["run-live-start"] = _ran(renv, "mobile-checkout", version="1.0.0", live={"target": "staging"})
    live_number = answers["run-live-start"]["body"]["number"]
    answers["run-live"] = _answer(client.get(f"{base}/mobile-checkout/runs/{live_number}"))
    answers["run-live-down-start"] = _ran(renv, "mobile-checkout", version="1.0.0", live={"target": "down"})
    down_number = answers["run-live-down-start"]["body"]["number"]
    answers["run-live-down"] = _answer(client.get(f"{base}/mobile-checkout/runs/{down_number}"))
    answers["runs-live"] = _answer(client.get(f"{base}/mobile-checkout/runs", params={"limit": 10}))
    live_report = answers["run-live"]["body"]["report"]
    assert [entry["verdict"] for entry in live_report["exchanges"]] == ["passed", "failed", "passed", "unchecked"]
    assert [entry["live"]["outcome"] for entry in live_report["exchanges"]] == [
        "answered",
        "answered",
        "answered",
        "not-sent",
    ]
    assert answers["run-live"]["body"]["run"]["live"]["target"]["slug"] == "staging"
    down = answers["run-live-down"]["body"]["run"]
    assert down["state"] == "error" and down["live"]["outcome"] == "could-not-connect"

    assert answers["run-failed"]["body"]["run"]["verdict"] == "failed"
    assert answers["run-passed"]["body"]["run"]["verdict"] == "passed"
    unchecked = answers["run-unchecked"]["body"]["run"]
    assert unchecked["counts"].get("unchecked") == 1 and unchecked["trigger"] == "cli"
    running = answers["run-running"]["body"]
    assert running["run"]["state"] == "running" and running["report"] is None
    assert answers["previous"]["body"]["items"][0]["number"] == 1
    assert answers["previous-none"]["body"]["items"] == []
    assert answers["run-not-found"]["status"] == 404
    assert [item["contract_slug"] for item in answers["runs"]["body"]["items"]] == [
        "big-checkout",
        "mobile-checkout",
        "partner-refunds",
        "pets-smoke",
        "mobile-checkout",
    ]
    assert len(answers["runs-page-2"]["body"]["items"]) == 2
    for name, answer in answers.items():
        if name != "run-not-found":
            assert answer["status"] in (200, 201, 202), (name, answer)

    text = _stable(json.dumps(_cursors(answers, []), indent=2, sort_keys=True)) + "\n"
    # How long each request of a live run took changes with every recording.
    text = re.sub(r'"durationMs": \d+', '"durationMs": 12', text)
    if os.environ.get("RECORD_CONTRACT_UI_ANSWERS") == "1":
        ANSWERS.write_text(text, encoding="utf-8")
        return
    assert ANSWERS.is_file(), f"{ANSWERS} is missing: record with RECORD_CONTRACT_UI_ANSWERS=1"
    assert ANSWERS.read_text(encoding="utf-8") == text, "the answers changed: record with RECORD_CONTRACT_UI_ANSWERS=1"
