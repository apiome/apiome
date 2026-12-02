"""Record the REST answers the contract detail page's UI tests replay — SCT-6.4 (#7406).

``apiome-ui/tests/contracts-detail-ui.test.tsx`` and ``contracts-detail-model.test.ts`` replay these
answers through the BFF: one contract read every way the page reads it (the contract, its cases, its
status, its runs, the newest run's report, its revisions and two of them for the diff), then each
write the page makes (a case edited, disabled, added, reordered and deleted; a stale ``If-Match``;
the settings with ignore rules; a refused setting). They are recorded from the real routes over the
real schema (one always-rolled-back transaction, the ``renv`` fixture of
``tests/test_contract_cli_answers_db.py``), so the UI is tested against what the server says.

Without ``RECORD_CONTRACT_UI_ANSWERS=1`` this test only checks that the recorded answers still match
what the routes answer now (ids and times aside); with it, it rewrites them::

    RECORD_CONTRACT_UI_ANSWERS=1 DATABASE_URL=… pytest tests/test_contract_detail_ui_answers_db.py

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
ANSWERS = Path(__file__).resolve().parents[2] / "apiome-ui" / "tests" / "fixtures" / "contracts-detail-answers.json"

#: The contract's first cases: one that passes, one that fails, one the spec must reject, one no path fits.
CASES = [
    {
        "name": "Read a pet",
        "tags": ["pets", "happy-path"],
        "request": {
            "method": "GET",
            "path": "/pets/1",
            "headers": [{"name": "Authorization", "value": "Bearer s3cret"}],
        },
        "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": 1, "name": "Rex"}}},
    },
    {
        "name": "Read a pet with a text id",
        "tags": ["pets"],
        "request": {"method": "GET", "path": "/pets/2"},
        "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": "two"}}},
    },
    {
        "name": "Reject an id that is not a number",
        "expect": "invalid",
        "tags": ["negative"],
        "request": {"method": "GET", "path": "/pets/rex"},
    },
    {
        "name": "Wallet top-up",
        "tags": ["wallet"],
        "request": {"method": "POST", "path": "/wallet/top-ups"},
        "response": {"status": 201},
    },
]

#: Two ignore rules: one still ignoring, one whose date has passed.
IGNORE = [
    {
        "code": "response.body.undeclared",
        "operation": "GET /pets/{id}",
        "reason": "The gateway wraps the body",
        "expires": "2099-12-31",
    },
    {"code": "request.query.undeclared", "reason": "analytics param", "expires": "2026-11-20"},
]


def _answer(response: Any) -> Dict[str, Any]:
    """``{status, body}`` of a response (ids and times are made stable over the whole file)."""
    return {"status": response.status_code, "body": response.json()}


def test_record_or_compare_detail_ui_answers(renv: Dict[str, Any]) -> None:  # noqa: F811
    base = renv["base"]
    one = f"{base}/mobile-checkout"
    answers: Dict[str, Any] = {}
    renv["cursor"].execute(
        "INSERT INTO apiome.teams (tenant_id, name, slug) VALUES (%s, 'Mobile team', 'mobile')",
        (renv["tenant"]["tenant"],),
    )

    created = client.post(
        base,
        json={
            "slug": "mobile-checkout",
            "name": "Mobile checkout",
            "description": "The pet calls the mobile app makes at checkout.",
            "project": "petstore",
            "version_policy": "every-version",
            "owner_team": "mobile",
            "labels": ["mobile"],
            "cases": CASES,
            "message": "First cases",
        },
    )
    assert created.status_code == 201, created.text
    answers["settings"] = _answer(client.patch(one, json={"ignore": IGNORE}))
    answers["case-add"] = _answer(
        client.post(
            f"{one}/cases",
            json={
                "cases": [{"name": "Remove a pet", "request": {"method": "DELETE", "path": "/pets/1"}}],
                "message": "Added “Remove a pet”",
            },
        )
    )
    added = answers["case-add"]["body"]["cases"][0]["id"]
    answers["case-disable"] = _answer(
        client.patch(f"{one}/cases/{added}", json={"enabled": False, "message": "Disabled “Remove a pet”"})
    )
    client.post(f"{one}/runs", json={"version": "1.0.0"})
    answers["run"] = _answer(client.post(f"{one}/runs", json={"version": "2.0.0"}))

    # What the page reads when it opens.
    answers["contract"] = _answer(client.get(one))
    answers["cases"] = _answer(client.get(f"{one}/cases"))
    answers["status"] = _answer(client.get(f"{one}/status"))
    answers["runs"] = _answer(client.get(f"{one}/runs", params={"limit": 10}))
    answers["run-report"] = _answer(client.get(f"{one}/runs/{answers['run']['body']['number']}"))
    answers["revisions"] = _answer(client.get(f"{one}/revisions", params={"limit": 50}))
    answers["revision-3"] = _answer(client.get(f"{one}/revisions/3"))
    answers["revision-2"] = _answer(client.get(f"{one}/revisions/2"))
    answers["not-found"] = _answer(client.get(f"{base}/no-such-contract"))

    # What it answers to each write.
    cases = answers["cases"]["body"]["items"]
    head = answers["cases"]["body"]["revision"]["content_hash"]
    first = cases[0]["id"]
    answers["case-update"] = _answer(
        client.patch(
            f"{one}/cases/{first}",
            json={"name": "Read one pet", "tags": ["pets"], "message": "Edited “Read one pet”"},
            headers={"If-Match": f'"{head}"'},
        )
    )
    answers["conflict"] = _answer(
        client.patch(f"{one}/cases/{first}", json={"expect": "invalid"}, headers={"If-Match": f'"{head}"'})
    )
    order = [case["id"] for case in cases]
    answers["reorder"] = _answer(
        client.post(f"{one}/cases/reorder", json={"order": [order[1], order[0], *order[2:]], "message": "Reordered"})
    )
    answers["case-delete"] = _answer(
        client.delete(f"{one}/cases/{added}", params={"message": "Deleted “Remove a pet”"})
    )
    answers["settings-name"] = _answer(client.patch(one, json={"name": "Mobile checkout v2", "profile": "strict"}))
    answers["settings-refused"] = _answer(client.patch(one, json={"ignore": [{"code": "response.body.undeclared"}]}))

    assert answers["run"]["status"] == 201, answers["run"]
    assert answers["not-found"]["status"] == 404
    assert answers["conflict"]["status"] == 412, answers["conflict"]
    assert answers["settings-refused"]["status"] == 422, answers["settings-refused"]
    for name, answer in answers.items():
        if name not in ("run", "not-found", "conflict", "settings-refused"):
            assert answer["status"] in (200, 201), (name, answer)

    text = _stable(json.dumps(answers, indent=2, sort_keys=True)) + "\n"
    if os.environ.get("RECORD_CONTRACT_UI_ANSWERS") == "1":
        ANSWERS.write_text(text, encoding="utf-8")
        return
    assert ANSWERS.is_file(), f"{ANSWERS} is missing: record with RECORD_CONTRACT_UI_ANSWERS=1"
    assert ANSWERS.read_text(encoding="utf-8") == text, "the answers changed: record with RECORD_CONTRACT_UI_ANSWERS=1"
