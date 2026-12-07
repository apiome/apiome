"""``--spec FILE`` and ``--arazzo FILE`` — SCT-5.7 (#7402).

The CLI checks against a spec in the working tree by sending it with the request:

* :func:`read_local_document` sends one self-contained file as text, a file whose ``$ref`` values
  reach sibling files as a zip of its folder rooted at the file, a folder as a zip, and an archive as
  it is — only the folder's JSON / YAML files, never VCS or dependency folders;
* ``contract check --spec`` sends ``spec_document`` instead of ``spec`` and refuses ``--project`` /
  ``--version`` beside it;
* ``contract trace --arazzo`` sends ``workflow_document`` and needs ``--spec``; ``--spec`` is read as a
  file when the path exists and is still a reference otherwise;
* ``contract test --spec`` checks every file (and every trace case) against the file, and refuses
  saved contracts, ``--version`` and ``--record`` beside it.
"""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from apiome_cli.contract_check import CheckInputError
from apiome_cli.contract_local_spec import is_local_path, read_local_document
from apiome_cli.exit_codes import EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

pytestmark = pytest.mark.usefixtures("api_key_env")

runner = CliRunner()

_BASE = "http://localhost:8000/v1/tenants/acme-corp/contracts"
_CHECK = f"{_BASE}/check"
_TRACE = f"{_BASE}/check-trace"
_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contract_trace"
_SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Pets", "version": "1"},
    "paths": {"/pets/{id}": {"get": {}}},
}
_PASSED = {
    "verdict": "passed",
    "summary": {"exchanges": 1, "byVerdict": {"passed": 1}},
    "exchanges": [],
}
_EXCHANGE = {
    "request": {"method": "GET", "path": "/pets/1"},
    "response": {"status": 200},
}


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")
    for name in (
        "GITHUB_SHA",
        "GITHUB_SERVER_URL",
        "GITHUB_REPOSITORY",
        "GITHUB_RUN_ID",
        "CI_JOB_URL",
        "BUILD_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def _write(path: str, text: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _members(document: dict[str, Any]) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(document["archive"]))) as archive:
        return sorted(archive.namelist())


def _sent(httpx_mock: Any, url: str) -> list[dict[str, Any]]:
    return [
        json.loads(r.content) for r in httpx_mock.get_requests() if str(r.url) == url
    ]


# ------------------------------------------------------------------------------------- reading


def test_a_self_contained_file_is_sent_as_text() -> None:
    _write("api/openapi.json", json.dumps(_SPEC))
    assert read_local_document("api/openapi.json") == {
        "name": "openapi.json",
        "content": json.dumps(_SPEC),
    }


def test_a_file_reaching_sibling_files_is_sent_as_the_files_it_reaches() -> None:
    _write(
        "api/openapi.yaml",
        "openapi: 3.0.3\npaths:\n  /pets:\n    $ref: ./paths/pets.yaml\n",
    )
    _write("api/paths/pets.yaml", "get: {}\n")
    _write("api/secrets.yaml", "password: hunter2\n")
    _write("api/README.md", "not a spec")
    _write("api/.git/config", "x")
    _write("api/node_modules/x/package.json", "{}")
    document = read_local_document("api/openapi.yaml")
    assert document["name"] == "openapi.yaml" and document["root"] == "openapi.yaml"
    assert _members(document) == ["openapi.yaml", "paths/pets.yaml"]


def test_refs_are_followed_transitively_and_unrelated_files_stay_home(
    capsys: Any,
) -> None:
    _write("repo/openapi.yaml", "a:\n  $ref: ./schemas/pet.yaml\n")
    _write("repo/schemas/pet.yaml", "b:\n  $ref: '../common/id.yaml#/Id'\n")
    _write("repo/common/id.yaml", "type: string\n")
    _write("repo/package-lock.json", "{}")
    _write("repo/config/credentials.yml", "key: x\n")
    document = read_local_document("repo/openapi.yaml")
    assert _members(document) == [
        "common/id.yaml",
        "openapi.yaml",
        "schemas/pet.yaml",
    ]
    assert "sending 3 file(s)" in capsys.readouterr().err


def test_a_ref_leaving_the_specs_folder_is_refused() -> None:
    _write("repo/api/openapi.yaml", "a:\n  $ref: ../secrets.yaml\n")
    _write("repo/secrets.yaml", "password: x\n")
    with pytest.raises(CheckInputError, match="outside"):
        read_local_document("repo/api/openapi.yaml")


def test_a_closure_over_the_cap_is_refused(monkeypatch: Any) -> None:
    monkeypatch.setattr("apiome_cli.contract_local_spec.MAX_REF_FILES", 1)
    _write("api/openapi.yaml", "a:\n  $ref: ./b.yaml\n")
    _write("api/b.yaml", "x: 1\n")
    with pytest.raises(CheckInputError, match="folder or archive"):
        read_local_document("api/openapi.yaml")


@pytest.mark.parametrize(
    "text",
    ['{"$ref": "#/components/schemas/Pet"}', "$ref: 'https://example.com/pet.json'"],
)
def test_local_pointers_and_urls_are_not_sibling_files(text: str) -> None:
    _write("one.yaml", text)
    assert "content" in read_local_document("one.yaml")


def test_a_folder_is_zipped_and_an_archive_sent_as_it_is() -> None:
    _write("spec/openapi.json", json.dumps(_SPEC))
    folder = read_local_document("spec")
    assert (
        folder["name"] == "spec.zip"
        and "root" not in folder
        and _members(folder) == ["openapi.json"]
    )
    Path("spec.zip").write_bytes(base64.b64decode(folder["archive"]))
    assert read_local_document("spec.zip") == {
        "name": "spec.zip",
        "archive": folder["archive"],
    }


def test_a_missing_or_binary_file_is_a_usage_error() -> None:
    with pytest.raises(CheckInputError, match="no such file"):
        read_local_document("nope.yaml")
    Path("bin.yaml").write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(CheckInputError, match="not UTF-8"):
        read_local_document("bin.yaml", option="--arazzo")
    assert (
        is_local_path("bin.yaml")
        and not is_local_path("project/petstore/1.0.0")
        and not is_local_path(None)
    )


# ----------------------------------------------------------------------------------------- check


def test_check_sends_the_file_instead_of_a_reference(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_CHECK, method="POST", json=_PASSED)
    _write("openapi.json", json.dumps(_SPEC))
    _write("call.json", json.dumps(_EXCHANGE))
    result = runner.invoke(
        app, ["contract", "check", "call.json", "--spec", "openapi.json"]
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock, _CHECK)[0]
    assert "spec" not in sent
    assert sent["spec_document"] == {
        "name": "openapi.json",
        "content": json.dumps(_SPEC),
    }


@pytest.mark.parametrize(
    "args",
    [
        ["--spec", "openapi.json", "--project", "petstore"],
        ["--spec", "openapi.json", "--version", "1.0.0"],
        ["--project", "petstore"],
        ["--spec", "missing.json"],
    ],
)
def test_check_takes_a_version_or_a_file(args: list[str], httpx_mock: Any) -> None:
    _write("openapi.json", json.dumps(_SPEC))
    _write("call.json", json.dumps(_EXCHANGE))
    result = runner.invoke(app, ["contract", "check", "call.json", *args])
    assert result.exit_code == EXIT_USAGE, result.output
    assert httpx_mock.get_requests() == []


# ----------------------------------------------------------------------------------------- trace


def _trace_report() -> dict[str, Any]:
    return json.loads((_FIXTURES / "passed-report.json").read_text(encoding="utf-8"))


def test_trace_sends_the_workflow_and_the_spec_files(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_TRACE, method="POST", json=_trace_report())
    _write("flows.arazzo.yaml", "arazzo: 1.0.1\nworkflows: []\n")
    _write("shop.json", json.dumps(_SPEC))
    result = runner.invoke(
        app,
        [
            "contract",
            "trace",
            str(_FIXTURES / "trace.json"),
            "--arazzo",
            "flows.arazzo.yaml",
            "--spec",
            "shop.json",
        ],
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock, _TRACE)[0]
    assert "workflow" not in sent and "spec" not in sent
    assert sent["workflow_document"]["name"] == "flows.arazzo.yaml"
    assert sent["spec_document"]["name"] == "shop.json"


def test_trace_spec_is_still_a_reference_when_no_such_path_exists(
    httpx_mock: Any,
) -> None:
    httpx_mock.add_response(url=_TRACE, method="POST", json=_trace_report())
    result = runner.invoke(
        app,
        [
            "contract",
            "trace",
            str(_FIXTURES / "trace.json"),
            "--project",
            "checkout-flows",
            "--version",
            "1.0.0",
            "--spec",
            "project/shop/2.0.0",
        ],
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock, _TRACE)[0]
    assert sent["spec"] == "project/shop/2.0.0" and "spec_document" not in sent


@pytest.mark.parametrize(
    "args",
    [
        ["--arazzo", "flows.yaml"],
        [
            "--arazzo",
            "flows.yaml",
            "--spec",
            "shop.json",
            "--project",
            "checkout-flows",
        ],
        ["--spec", "shop.json"],
    ],
)
def test_trace_takes_a_stored_workflow_or_a_file_with_a_spec(
    args: list[str], httpx_mock: Any
) -> None:
    _write("flows.yaml", "arazzo: 1.0.1\n")
    _write("shop.json", json.dumps(_SPEC))
    result = runner.invoke(
        app, ["contract", "trace", str(_FIXTURES / "trace.json"), *args]
    )
    assert result.exit_code == EXIT_USAGE, result.output
    assert httpx_mock.get_requests() == []


# ------------------------------------------------------------------------------------------ test


def _contract(path: str, *, trace: bool = False) -> None:
    case = (
        "  - name: flow\n    kind: trace\n    trace:\n      format: apiome.contract.trace/v1\n"
        "      workflow: {id: checkout-flow}\n      steps: []\n"
        if trace
        else "  - name: one\n    request: {method: GET, path: /pets/1}\n    response: {status: 200}\n"
    )
    _write(
        path,
        f"format: apiome.contract/v1\nname: Pets\nproject: petstore\nversionPolicy: latest-published\ncases:\n{case}",
    )


def _check_answer(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    entries = [
        {"index": i, "name": e.get("name"), "verdict": "passed", "findings": []}
        for i, e in enumerate(body["exchanges"]["exchanges"])
    ]
    return httpx.Response(
        200,
        json={
            "verdict": "passed",
            "spec": {"ref": "local/openapi.json"},
            "exchanges": entries,
        },
    )


def test_test_checks_every_file_against_the_spec_file(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract("contracts/pets.contract.yaml")
    _write("openapi.json", json.dumps(_SPEC))
    result = runner.invoke(
        app, ["contract", "test", "contracts", "--spec", "openapi.json"]
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock, _CHECK)[0]
    assert "spec" not in sent and sent["spec_document"]["name"] == "openapi.json"
    assert "local/openapi.json" in result.output


def test_test_sends_the_files_with_trace_cases(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_TRACE, method="POST", json=_trace_report())
    _contract("contracts/flow.contract.yaml", trace=True)
    _write("openapi.json", json.dumps(_SPEC))
    _write("flows.arazzo.yaml", "arazzo: 1.0.1\n")
    result = runner.invoke(
        app,
        [
            "contract",
            "test",
            "contracts",
            "--spec",
            "openapi.json",
            "--arazzo",
            "flows.arazzo.yaml",
        ],
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock, _TRACE)[0]
    assert sent["spec_document"]["name"] == "openapi.json"
    assert sent["workflow_document"]["name"] == "flows.arazzo.yaml"
    assert "spec" not in sent and "workflow" not in sent


@pytest.mark.parametrize(
    "args",
    [
        ["--spec", "openapi.json", "--version", "1.0.0"],
        ["--spec", "openapi.json", "--record"],
        ["--spec", "openapi.json", "--contract", "pets"],
        ["--spec", "missing.json"],
    ],
)
def test_test_refuses_a_spec_file_beside_what_needs_a_version(
    args: list[str], httpx_mock: Any
) -> None:
    _contract("contracts/pets.contract.yaml")
    _write("openapi.json", json.dumps(_SPEC))
    paths = [] if "--contract" in args else ["contracts"]
    result = runner.invoke(app, ["contract", "test", *paths, *args])
    assert result.exit_code == EXIT_USAGE, result.output
    assert httpx_mock.get_requests() == []
