"""Record the REST answers the ``apiome contract`` saved-contract commands are tested with — SCT-5.3 (#7398).

``apiome-cli/tests/test_contract_saved_command.py`` replays these answers. They are recorded from the
real routes over the real schema (one always-rolled-back transaction, the ``env`` fixture of
``tests/test_contract_runs_db.py``), so the CLI is tested against what the server says, not a guess.

Without ``RECORD_CONTRACT_CLI_ANSWERS=1`` this test only checks that the recorded answers still match
what the routes answer now (ids and times aside); with it, it rewrites them::

    RECORD_CONTRACT_CLI_ANSWERS=1 DATABASE_URL=… pytest tests/test_contract_cli_answers_db.py

Skipped without a database or V469.
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterator

import pytest
from fastapi.testclient import TestClient

from app import contract_file_routes
from app.contract_service import BoundVersion
from app.main import app
from tests.test_contract_runs_db import DOCUMENT, env, tx  # noqa: F401 - fixtures

pytestmark = pytest.mark.requires_db

client = TestClient(app)

#: Where the CLI tests read the answers.
ANSWERS = Path(__file__).resolve().parents[2] / "apiome-cli" / "tests" / "fixtures" / "contract_saved"

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?")


@pytest.fixture
def renv(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:  # noqa: F811
    """``env`` with the file routes on the same transaction and the project renamed ``petstore``."""
    env["cursor"].execute("UPDATE apiome.projects SET slug = 'petstore' WHERE id = %s", (env["tenant"]["project"],))
    env["project_slug"] = "petstore"
    monkeypatch.setattr(contract_file_routes, "db", env["db"])
    monkeypatch.setattr(contract_file_routes, "enforce_permission", lambda *a, **k: env["auth"]["user_id"])
    monkeypatch.setattr(
        contract_file_routes,
        "load_bound_version",
        lambda contract, tenant_id, database: BoundVersion(
            reference="project/petstore/latest-published",
            document=DOCUMENT,
            version={"revision_id": None, "version_label": "1.0.0"},
        ),
    )
    monkeypatch.setattr(contract_file_routes, "_entropy", lambda tenant_id: True)
    monkeypatch.setattr(contract_file_routes, "record_contract_audit", lambda *a, **k: True)
    yield env


def _stable(text: str) -> str:
    """Ids numbered in order of appearance and every time fixed, so answers compare across recordings."""
    ids: Dict[str, str] = {}

    def number(match: "re.Match[str]") -> str:
        return ids.setdefault(match.group(0), f"00000000-0000-4000-8000-{len(ids) + 1:012d}")

    text = _UUID.sub(number, text)
    text = _TIME.sub("2026-12-01T10:00:00Z", text)
    text = re.sub(r'"request_id": "[0-9a-f]+"', '"request_id": "0"', text)
    return re.sub(r'"duration_ms": \d+', '"duration_ms": 12', text)


def _json(response: Any) -> str:
    """A JSON answer as stable, indented text."""
    assert response.is_success, response.text
    return _stable(json.dumps(response.json(), indent=2, sort_keys=True)) + "\n"


def _text(response: Any) -> str:
    """A text answer (YAML, JUnit, Markdown) as stable text."""
    assert response.is_success, response.text
    return _stable(response.text)


def _zip_listing(response: Any) -> Dict[str, str]:
    """A zip answer as ``{member: text}`` (the CLI test rebuilds the zip from it)."""
    assert response.is_success, response.text
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        return {info.filename: archive.read(info).decode("utf-8") for info in archive.infolist()}


CHECKOUT_FILE = """format: apiome.contract/v1
name: Checkout flow
project: petstore
labels: [web]
cases:
  - name: Rex
    tags: [smoke]
    request: {method: GET, path: /pets/1}
    response: {status: 200, body: {contentType: application/json, json: {id: 1}}}
  - name: Wrong id
    request: {method: GET, path: /pets/1}
    response: {status: 200, body: {contentType: application/json, json: {id: two}}}
  - name: Owners
    request: {method: GET, path: /owners/1}
    response: {status: 200}
  - name: Off
    enabled: false
    request: {method: GET, path: /pets/2}
    response: {status: 200, body: {contentType: application/json, json: {id: 2}}}
  - name: One pet
    kind: schema
    schema: "/paths/~1pets~1{id}/get/responses/200/content/application~1json/schema"
    body: {json: {id: 3}}
"""


def test_record_or_compare_cli_answers(renv: Dict[str, Any]) -> None:
    base = renv["base"]
    answers: Dict[str, str] = {}

    created = client.post(base, json={"slug": "checkout", "name": "Checkout flow", "project": "petstore"})
    answers["create.json"] = _json(created)
    imported = client.put(f"{base}/checkout/file", content=CHECKOUT_FILE.encode(), params={"message": "From the CLI"})
    answers["push.json"] = _json(imported)

    first = client.post(f"{base}/checkout/runs", json={})
    assert first.status_code == 201, first.text
    second = client.post(f"{base}/checkout/runs", json={"version": "2.0.0", "trigger": "cli", "message": "PR #12"})
    assert second.status_code == 201, second.text

    answers["list.json"] = _json(client.get(base))
    answers["contract.json"] = _json(client.get(f"{base}/checkout"))
    answers["cases.json"] = _json(client.get(f"{base}/checkout/cases"))
    answers["status.json"] = _json(client.get(f"{base}/checkout/status"))
    answers["runs.json"] = _json(client.get(f"{base}/checkout/runs"))
    answers["run-1.json"] = _json(client.get(f"{base}/checkout/runs/1"))
    answers["run-1.junit.xml"] = _text(
        client.get(f"{base}/checkout/runs/1", headers={"Accept": "application/junit+xml"})
    )
    answers["run-1.md"] = _text(client.get(f"{base}/checkout/runs/1", headers={"Accept": "text/markdown"}))
    answers["file.yaml"] = _text(client.get(f"{base}/checkout/file", params={"format": "yaml"}))
    answers["file.json"] = _text(client.get(f"{base}/checkout/file", params={"format": "json"}))
    answers["file.zip.json"] = (
        json.dumps(
            _zip_listing(client.get(f"{base}/checkout/file", params={"format": "zip"})), indent=2, sort_keys=True
        )
        + "\n"
    )
    answers["delete.json"] = _json(client.delete(f"{base}/checkout", params={"reason": "Replaced"}))
    answers["list-deleted.json"] = _json(client.get(base, params={"state": "deleted"}))
    answers["not-found.json"] = (
        _stable(json.dumps(client.get(f"{base}/checkout/file").json(), indent=2, sort_keys=True)) + "\n"
    )
    answers["restore.json"] = _json(client.post(f"{base}/checkout/restore"))

    if os.environ.get("RECORD_CONTRACT_CLI_ANSWERS") == "1":
        ANSWERS.mkdir(parents=True, exist_ok=True)
        for name, text in answers.items():
            (ANSWERS / name).write_text(text, encoding="utf-8")
        return
    for name, text in answers.items():
        recorded = ANSWERS / name
        assert recorded.is_file(), f"{recorded} is missing: record with RECORD_CONTRACT_CLI_ANSWERS=1"
        assert (
            recorded.read_text(encoding="utf-8") == text
        ), f"{name} changed: record with RECORD_CONTRACT_CLI_ANSWERS=1"
