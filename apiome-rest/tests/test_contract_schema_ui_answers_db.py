"""Record the REST answers the workspace's schema-case screens are tested with — SCT-9.8 (#7483).

``apiome-ui/tests/contracts-schema-cases-ui.test.tsx`` replays these answers through the BFF: a contract
holding one request and three schema cases, read as its page reads it; a schema case added and edited;
and one run per state of a schema case — passed, failed, a schema the version no longer has, and a
payload that could not be checked. They are recorded from the real routes over the real schema (one
always-rolled-back transaction, the ``env`` fixture of ``tests/test_contract_schema_cases_db.py``).

Without ``RECORD_CONTRACT_UI_ANSWERS=1`` this test only checks that the recorded answers still match
what the routes answer now (ids and times aside); with it, it rewrites them::

    RECORD_CONTRACT_UI_ANSWERS=1 DATABASE_URL=… pytest tests/test_contract_schema_ui_answers_db.py

Skipped without a database or V479.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.test_contract_cli_answers_db import _stable
from tests.test_contract_schema_cases_db import env, exchange_case, schema_case, tx  # noqa: F401 - fixtures

pytestmark = pytest.mark.requires_db

client = TestClient(app)

#: Where the UI tests read the answers.
ANSWERS = Path(__file__).resolve().parents[2] / "apiome-ui" / "tests" / "fixtures" / "contracts-schema-answers.json"


def _answer(response: Any) -> Dict[str, Any]:
    """``{status, body}`` of a response that succeeded."""
    assert response.is_success, response.text
    return {"status": response.status_code, "body": response.json()}


def test_record_or_compare_schema_ui_answers(env: Dict[str, Any]) -> None:  # noqa: F811
    env["cursor"].execute(
        "UPDATE apiome.projects SET slug = 'shop', name = 'Shop' WHERE id = %s", (env["tenant"]["project"],)
    )
    one = f"{env['base']}/orders"
    answers: Dict[str, Any] = {}
    cases = [
        exchange_case("Read an order"),
        {**schema_case(name="One order"), "tags": ["order"]},
        schema_case(body={"id": 1, "total": "12.50"}, name="A total as text"),
        schema_case(body={"total": 3}, name="An order without an id", expect="invalid"),
    ]
    created = client.post(env["base"], json={"slug": "orders", "name": "Orders", "project": "shop", "cases": cases})
    assert created.status_code == 201, created.text
    runs = {"run-failed": "1.0.0", "run-missing": "2.0.0", "run-unchecked": "1.0.0", "run-passed": "1.0.0"}
    listed = client.get(f"{one}/cases").json()["items"]
    for name, version in runs.items():
        body: Dict[str, Any] = {"version": version}
        if name == "run-passed":
            body["cases"] = [listed[1]["id"], listed[3]["id"]]
        if name == "run-unchecked":
            not_json = {"kind": "schema", "payload": {"name": "Not JSON", "schema": "Order", "body": {"text": "id=1"}}}
            added = client.post(f"{one}/cases", json={"cases": [not_json]}).json()["cases"][0]["id"]
            body["cases"] = [added]
        started = client.post(f"{one}/runs", json=body)
        assert started.status_code == 201, started.text
        answers[name] = _answer(client.get(f"{one}/runs/{started.json()['number']}"))
        if name == "run-unchecked":
            client.delete(f"{one}/cases/{added}")

    answers["contract"] = _answer(client.get(one))
    answers["cases"] = _answer(client.get(f"{one}/cases"))
    answers["status"] = _answer(client.get(f"{one}/status"))
    answers["case-add"] = _answer(
        client.post(f"{one}/cases", json={"cases": [schema_case(name="Two lines")], "message": "Added “Two lines”"})
    )
    payload = {"schema": "Order", "body": {"json": {"id": 1, "total": 12.5}}}
    answers["case-update"] = _answer(client.patch(f"{one}/cases/{listed[2]['id']}", json={"payload": payload}))
    gone = {"schema": "Ordr", "body": {"json": {"id": 1}}}
    answers["case-absent"] = _answer(client.patch(f"{one}/cases/{listed[2]['id']}", json={"payload": gone}))

    entries = {name: answers[name]["body"]["report"]["exchanges"] for name in runs}
    assert [entry["verdict"] for entry in entries["run-failed"]] == ["passed", "passed", "failed", "passed"]
    assert [entry["findings"][0]["code"] for entry in entries["run-missing"][1:]] == ["payload.target"] * 3
    assert entries["run-unchecked"][0]["verdict"] == "unchecked"
    assert {entry["verdict"] for entry in entries["run-passed"]} == {"passed"}

    text = _stable(json.dumps(answers, indent=2, sort_keys=True)) + "\n"
    if os.environ.get("RECORD_CONTRACT_UI_ANSWERS") == "1":
        ANSWERS.write_text(text, encoding="utf-8")
        return
    assert ANSWERS.is_file(), f"{ANSWERS} is missing: record with RECORD_CONTRACT_UI_ANSWERS=1"
    assert ANSWERS.read_text(encoding="utf-8") == text, "the answers changed: record with RECORD_CONTRACT_UI_ANSWERS=1"
