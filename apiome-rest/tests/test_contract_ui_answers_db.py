"""Record the REST answers the Contracts list's UI tests replay — SCT-6.3 (#7405).

``apiome-ui/tests/contracts-list-ui.test.tsx`` and ``contracts-list-model.test.ts`` replay these
answers through the BFF: the list, **New contract**, **Import contract files** (each dry-run outcome,
a refused file, the commit), a bulk run, delete and restore. They are recorded from the real routes
over the real schema (one always-rolled-back transaction, the ``renv`` fixture of
``tests/test_contract_cli_answers_db.py``), so the UI is tested against what the server says.

Without ``RECORD_CONTRACT_UI_ANSWERS=1`` this test only checks that the recorded answers still match
what the routes answer now (ids and times aside); with it, it rewrites them::

    RECORD_CONTRACT_UI_ANSWERS=1 DATABASE_URL=… pytest tests/test_contract_ui_answers_db.py

Skipped without a database or V469.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.test_contract_cli_answers_db import _stable, env, renv, tx  # noqa: F401 - fixtures

pytestmark = pytest.mark.requires_db

client = TestClient(app)

#: Where the UI tests read the answers.
ANSWERS = Path(__file__).resolve().parents[2] / "apiome-ui" / "tests" / "fixtures" / "contracts-list-answers.json"

CHECKOUT_FILE = """format: apiome.contract/v1
name: Checkout flow
project: petstore
labels: [web]
cases:
  - name: Rex
    request: {method: GET, path: /pets/1}
    response: {status: 200, body: {contentType: application/json, json: {id: 1}}}
  - name: Owners
    request: {method: GET, path: /owners/1}
    response: {status: 200}
"""

#: The same contract with one case edited, one added and a profile change.
CHECKOUT_CHANGED = """format: apiome.contract/v1
name: Checkout flow
project: petstore
profile: strict
labels: [web]
cases:
  - name: Rex
    request: {method: GET, path: /pets/1}
    response: {status: 404}
  - name: Owners
    request: {method: GET, path: /owners/1}
    response: {status: 200}
  - name: Add pet
    expect: invalid
    request: {method: POST, path: /pets}
"""

#: A contract no live contract has the handle of.
FRAUD_FILE = """format: apiome.contract/v1
name: Fraud checks
project: petstore
cases:
  - name: Score
    request: {method: GET, path: /pets/3}
    response: {status: 200}
"""

#: A file the import refuses, with the pointer of the problem.
BROKEN_FILE = """format: apiome.contract/v1
name: Broken
project: petstore
cases:
  - name: Bad
    expect: ok
    request: {method: GET, path: /pets/1}
"""


def _answer(response: Any) -> Dict[str, Any]:
    """``{status, body}`` of a response (ids and times are made stable over the whole file)."""
    return {"status": response.status_code, "body": response.json()}


def test_record_or_compare_ui_answers(renv: Dict[str, Any]) -> None:  # noqa: F811
    base = renv["base"]
    answers: Dict[str, Any] = {}

    answers["create"] = _answer(
        client.post(
            base,
            json={
                "slug": "checkout",
                "name": "Checkout flow",
                "project": "petstore",
                "version_policy": "every-version",
                "labels": ["web"],
                "input": "curl https://api.example.com/pets/1",
            },
        )
    )
    client.put(f"{base}/checkout/file", content=CHECKOUT_FILE.encode())
    answers["plan-no-change"] = _answer(
        client.put(f"{base}/checkout/file", content=CHECKOUT_FILE.encode(), params={"dry_run": "true"})
    )
    answers["plan-change"] = _answer(
        client.put(f"{base}/checkout/file", content=CHECKOUT_CHANGED.encode(), params={"dry_run": "true"})
    )
    answers["plan-create"] = _answer(
        client.put(f"{base}/fraud-checks/file", content=FRAUD_FILE.encode(), params={"dry_run": "true"})
    )
    answers["plan-refused"] = _answer(
        client.put(f"{base}/broken/file", content=BROKEN_FILE.encode(), params={"dry_run": "true"})
    )
    answers["import-change"] = _answer(
        client.put(f"{base}/checkout/file", content=CHECKOUT_CHANGED.encode(), params={"message": "Sync"})
    )
    answers["create-from-plan"] = _answer(client.post(base, json=answers["plan-create"]["body"]["create"]))
    answers["import-create"] = _answer(client.put(f"{base}/fraud-checks/file", content=FRAUD_FILE.encode()))
    answers["run"] = _answer(client.post(f"{base}/checkout/runs", json={"version": "1.0.0"}))
    answers["label"] = _answer(client.patch(f"{base}/fraud-checks", json={"labels": ["partner"]}))
    answers["list"] = _answer(client.get(base, params={"limit": 25}))
    answers["delete"] = _answer(client.delete(f"{base}/fraud-checks"))
    answers["list-deleted"] = _answer(client.get(base, params={"state": "deleted", "limit": 25}))
    deleted_id = client.get(base, params={"state": "deleted"}).json()["items"][0]["id"]
    answers["restore"] = _answer(client.post(f"{base}/{deleted_id}/restore"))

    for name in ("create", "create-from-plan", "run"):
        assert answers[name]["status"] == 201, answers[name]
    assert answers["plan-refused"]["status"] == 422
    for name, answer in answers.items():
        if name not in ("create", "create-from-plan", "run", "plan-refused"):
            assert answer["status"] == 200, (name, answer)

    text = _stable(json.dumps(answers, indent=2, sort_keys=True)) + "\n"
    if os.environ.get("RECORD_CONTRACT_UI_ANSWERS") == "1":
        ANSWERS.write_text(text, encoding="utf-8")
        return
    assert ANSWERS.is_file(), f"{ANSWERS} is missing: record with RECORD_CONTRACT_UI_ANSWERS=1"
    assert ANSWERS.read_text(encoding="utf-8") == text, "the answers changed: record with RECORD_CONTRACT_UI_ANSWERS=1"
