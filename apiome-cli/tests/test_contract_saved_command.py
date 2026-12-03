"""Tests for ``apiome contract list | show | push | pull | runs | delete | restore`` — SCT-5.3 (#7398).

Every REST answer here is **recorded** from the real routes over a real database by
``apiome-rest/tests/test_contract_cli_answers_db.py`` (``tests/fixtures/contract_saved/``; re-record
with ``RECORD_CONTRACT_CLI_ANSWERS=1``). What is asserted is what the CLI adds around them:

* ``list`` / ``runs`` send the REST filters and page; ``show`` reads contract, cases and status;
* ``pull`` writes the canonical bytes (``yaml`` / ``json`` inline, ``files`` unpacked per contract)
  and asks before replacing a file that differs;
* ``pull`` then ``push --dry-run`` reports no change — cases inline or as ``$file``;
* ``push`` matches a file to the contract its name names, creates it when the handle is free, prints
  the case diff, sends ``$file`` cases inline and skips the write when nothing changed;
* ``runs show --format junit|md`` asks for the stored report in that format;
* ``delete`` asks unless ``--yes``; ``restore`` brings a contract back.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from apiome_cli.contract_file import read_document
from apiome_cli.contract_manage import (
    ContractDiff,
    ManageError,
    diff_contract,
    pull_targets,
    render_diff,
    slug_for_file,
)
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

pytestmark = pytest.mark.usefixtures("api_key_env")

runner = CliRunner()

ANSWERS = Path(__file__).parent / "fixtures" / "contract_saved"
_BASE = "http://localhost:8000/v1/tenants/acme-corp/contracts"
_CHECKOUT = f"{_BASE}/checkout"


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _answer(name: str) -> Any:
    """A recorded JSON answer."""
    return json.loads((ANSWERS / name).read_text(encoding="utf-8"))


def _bytes(name: str) -> bytes:
    """A recorded text answer as bytes."""
    return (ANSWERS / name).read_bytes()


def _zip() -> bytes:
    """The recorded ``format=zip`` export, rebuilt from its member listing."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in _answer("file.zip.json").items():
            archive.writestr(name, text)
    return buffer.getvalue()


def _invoke(*args: str, input: str | None = None) -> Any:
    return runner.invoke(app, ["contract", *args], input=input)


def _requests(httpx_mock: Any, method: str) -> list[Any]:
    return [request for request in httpx_mock.get_requests() if request.method == method]


def _saved_file(httpx_mock: Any) -> None:
    """The saved ``checkout`` as a canonical JSON file (what ``push`` compares with)."""
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format=json", content=_bytes("file.json"), is_reusable=True)


# ------------------------------------------------------------------------------------------- list


def test_list_prints_one_row_per_contract(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_BASE}?limit=100", json=_answer("list.json"))
    result = _invoke("list")
    assert result.exit_code == EXIT_SUCCESS, result.output
    for text in ("checkout", "Checkout flow", "petstore", "latest-published", "failed"):
        assert text in result.output


def test_list_sends_the_rest_filters(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=f"{_BASE}?limit=100&q=check&project=petstore&owner=payments&label=web&verdict=failed",
        json=_answer("list.json"),
    )
    result = _invoke(
        "list", "-q", "check", "--project", "petstore", "--owner", "payments", "--label", "web", "--verdict", "failed"
    )
    assert result.exit_code == EXIT_SUCCESS, result.output


def test_list_refuses_an_unknown_verdict_before_calling(httpx_mock: Any) -> None:
    result = _invoke("list", "--verdict", "green")
    assert result.exit_code == EXIT_USAGE
    assert "--verdict must be one of passed, failed, unchecked, never-run" in result.output
    assert httpx_mock.get_requests() == []


def test_list_follows_the_cursor_until_the_limit(httpx_mock: Any) -> None:
    item = _answer("list.json")["items"][0]
    httpx_mock.add_response(url=f"{_BASE}?limit=2", json={"items": [item], "next_cursor": "c1"})
    httpx_mock.add_response(url=f"{_BASE}?limit=1&cursor=c1", json={"items": [dict(item, slug="orders")], "next_cursor": "c2"})
    result = _invoke("list", "--limit", "2", "--json")
    assert result.exit_code == EXIT_SUCCESS, result.output
    page = json.loads(result.output)
    assert [row["slug"] for row in page["items"]] == ["checkout", "orders"] and page["next_cursor"] == "c2"


def test_list_deleted_shows_the_id_to_restore(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_BASE}?limit=100&state=deleted", json=_answer("list-deleted.json"))
    result = _invoke("list", "--deleted")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _answer("list-deleted.json")["items"][0]["id"] in result.output


# ------------------------------------------------------------------------------------------- show


def test_show_prints_settings_verdicts_and_cases(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_CHECKOUT, json=_answer("contract.json"))
    httpx_mock.add_response(url=f"{_CHECKOUT}/cases", json=_answer("cases.json"))
    httpx_mock.add_response(url=f"{_CHECKOUT}/status", json=_answer("status.json"))
    result = _invoke("show", "checkout")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Checkout flow (checkout)" in result.output
    assert "version policy: latest-published" in result.output
    assert "labels:         web" in result.output
    assert "Latest verdict: failed" in result.output
    assert "1.0.0: failed (run #1)" in result.output
    for name in ("Rex", "Wrong id", "Owners", "Off", "smoke", "One pet", "schema"):
        assert name in result.output


def test_show_json_holds_contract_cases_and_status(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_CHECKOUT, json=_answer("contract.json"))
    httpx_mock.add_response(url=f"{_CHECKOUT}/cases", json=_answer("cases.json"))
    httpx_mock.add_response(url=f"{_CHECKOUT}/status", json=_answer("status.json"))
    result = _invoke("show", "checkout", "--json")
    payload = json.loads(result.output)
    assert payload["contract"]["slug"] == "checkout" and len(payload["cases"]) == 5
    assert payload["cases"][4]["kind"] == "schema"
    assert payload["status"]["verdict"] == "failed"


def test_show_an_unknown_contract_exits_2_with_the_server_message(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_BASE}/nope", status_code=404, json=_answer("not-found.json"))
    result = _invoke("show", "nope")
    assert result.exit_code == EXIT_USAGE
    assert "HTTP 404 [contracts-contract-not-found]" in result.output


# ------------------------------------------------------------------------------------------- pull


def test_pull_writes_the_canonical_yaml(httpx_mock: Any, tmp_path: Path) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format=yaml", content=_bytes("file.yaml"))
    result = _invoke("pull", "checkout", "--out", str(tmp_path / "contracts"))
    assert result.exit_code == EXIT_SUCCESS, result.output
    written = tmp_path / "contracts" / "checkout.contract.yaml"
    assert written.read_bytes() == _bytes("file.yaml")
    assert f"wrote {written}" in result.output
    assert httpx_mock.get_requests()[0].headers["Accept"] == "application/yaml"


def test_pull_files_unpacks_each_contract_into_its_own_folder(httpx_mock: Any, tmp_path: Path) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format=zip", content=_zip())
    result = _invoke("pull", "checkout", "--out", str(tmp_path), "--format", "files")
    assert result.exit_code == EXIT_SUCCESS, result.output
    folder = tmp_path / "checkout"
    assert sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()) == sorted(
        _answer("file.zip.json")
    )
    assert "$file: cases/001-rex.json" in (folder / "checkout.contract.yaml").read_text(encoding="utf-8")


def test_pull_asks_before_replacing_a_file_that_differs(httpx_mock: Any, tmp_path: Path) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format=yaml", content=_bytes("file.yaml"), is_reusable=True)
    target = tmp_path / "checkout.contract.yaml"
    target.write_text("local edits\n", encoding="utf-8")
    refused = _invoke("pull", "checkout", "--out", str(tmp_path))
    assert refused.exit_code == EXIT_USAGE and "Pass --yes" in refused.output
    assert target.read_text(encoding="utf-8") == "local edits\n"
    replaced = _invoke("pull", "checkout", "--out", str(tmp_path), "--yes")
    assert replaced.exit_code == EXIT_SUCCESS, replaced.output
    assert target.read_bytes() == _bytes("file.yaml")
    again = _invoke("pull", "checkout", "--out", str(tmp_path))  # same bytes: nothing to ask
    assert again.exit_code == EXIT_SUCCESS, again.output


def test_pull_files_removes_case_files_the_contract_no_longer_has(httpx_mock: Any, tmp_path: Path) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format=zip", content=_zip())
    stale = tmp_path / "checkout" / "cases" / "009-gone.json"
    stale.parent.mkdir(parents=True)
    stale.write_text("{}", encoding="utf-8")
    result = _invoke("pull", "checkout", "--out", str(tmp_path), "--format", "files", "--yes")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert not stale.exists() and f"removed {stale}" in result.output


def test_pull_refuses_an_unknown_format(httpx_mock: Any) -> None:
    result = _invoke("pull", "checkout", "--format", "xml")
    assert result.exit_code == EXIT_USAGE and httpx_mock.get_requests() == []


# ---------------------------------------------------------------------------------- pull then push


@pytest.mark.parametrize("fmt, export", [("yaml", "yaml"), ("json", "json"), ("files", "zip")])
def test_pull_then_push_dry_run_reports_no_change(httpx_mock: Any, tmp_path: Path, fmt: str, export: str) -> None:
    content = _zip() if export == "zip" else _bytes(f"file.{export}")
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format={export}", content=content)
    _saved_file(httpx_mock)
    assert _invoke("pull", "checkout", "--out", str(tmp_path), "--format", fmt).exit_code == EXIT_SUCCESS
    result = _invoke("push", str(tmp_path), "--dry-run")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "→ checkout: no change" in result.output
    assert _requests(httpx_mock, "PUT") == [] and _requests(httpx_mock, "POST") == []


def test_push_without_dry_run_skips_the_write_when_nothing_changed(httpx_mock: Any, tmp_path: Path) -> None:
    (tmp_path / "checkout.contract.yaml").write_bytes(_bytes("file.yaml"))
    _saved_file(httpx_mock)
    result = _invoke("push", str(tmp_path))
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "no change" in result.output and _requests(httpx_mock, "PUT") == []


# ------------------------------------------------------------------------------------------- push


def _edited(tmp_path: Path) -> Path:
    """The pulled checkout file with a case changed, one added, one removed and the profile changed."""
    text = _bytes("file.yaml").decode()
    text = text.replace("profile: balanced", "profile: strict")
    text = text.replace("      json:\n        id: two", "      json:\n        id: 3")
    text = text.replace("- name: Owners\n  request:\n    method: GET\n    path: /owners/1\n  response:\n    status: 200\n", "")
    text += "- name: Add pet\n  expect: invalid\n  request:\n    method: POST\n    path: /pets\n"
    path = tmp_path / "checkout.contract.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_push_dry_run_prints_the_case_diff_and_saves_nothing(httpx_mock: Any, tmp_path: Path) -> None:
    _saved_file(httpx_mock)
    result = _invoke("push", str(_edited(tmp_path)), "--dry-run")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "checkout: would change: 1 setting changed, 1 case changed, 1 case added, 1 case removed" in result.output
    assert "  profile: balanced → strict" in result.output
    assert "  ~ Wrong id" in result.output and "  + Add pet" in result.output and "  - Owners" in result.output
    assert _requests(httpx_mock, "PUT") == []


def test_push_dry_run_json(httpx_mock: Any, tmp_path: Path) -> None:
    _saved_file(httpx_mock)
    result = _invoke("push", str(_edited(tmp_path)), "--dry-run", "--json")
    payload = json.loads(result.output)
    diff = payload["files"][0]["diff"]
    assert payload["dry_run"] is True and diff["changed"] is True and diff["created"] is False
    assert {(case["change"], case["name"]) for case in diff["cases"]} == {
        ("changed", "Wrong id"),
        ("added", "Add pet"),
        ("removed", "Owners"),
    }


def test_push_imports_the_file_with_its_message(httpx_mock: Any, tmp_path: Path) -> None:
    _saved_file(httpx_mock)
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?message=PR+%2312", method="PUT", json=_answer("push.json"))
    result = _invoke("push", str(_edited(tmp_path)), "-m", "PR #12")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "checkout: changed:" in result.output and "saved as revision 2" in result.output
    sent = json.loads(_requests(httpx_mock, "PUT")[0].content)
    assert sent["profile"] == "strict" and [case["name"] for case in sent["cases"]] == ["Rex", "Wrong id", "Off", "One pet", "Add pet"]
    # The recorded answer resolves "Owners" to no operation: push says so.
    assert "warning: case Owners matches no operation of project/petstore/latest-published" in result.output


def test_push_creates_a_contract_whose_handle_is_free(httpx_mock: Any, tmp_path: Path) -> None:
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "rex.json").write_text(
        json.dumps({"request": {"method": "GET", "path": "/pets/1"}, "response": {"status": 200}}), encoding="utf-8"
    )
    (tmp_path / "checkout.contract.yaml").write_text(
        "format: apiome.contract/v1\nname: Checkout flow\nproject: petstore\nlabels: [web]\nowner: payments\n"
        "cases:\n  - $file: cases/rex.json\n    name: Rex\n",
        encoding="utf-8",
    )
    httpx_mock.add_response(url=f"{_CHECKOUT}/file?format=json", status_code=404, json=_answer("not-found.json"))
    httpx_mock.add_response(url=_BASE, method="POST", status_code=201, json=_answer("create.json"))
    httpx_mock.add_response(url=f"{_CHECKOUT}/file", method="PUT", json=_answer("push.json"))
    result = _invoke("push", str(tmp_path))
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "checkout.contract.yaml → checkout: created with 1 case" in result.output
    created = json.loads(_requests(httpx_mock, "POST")[0].content)
    assert created == {
        "slug": "checkout",
        "name": "Checkout flow",
        "project": "petstore",
        "version_policy": "latest-published",
        "profile": "balanced",
        "mode": "provider",
        "owner_team": "payments",
        "labels": ["web"],
    }
    sent = json.loads(_requests(httpx_mock, "PUT")[0].content)
    assert sent["cases"] == [
        {
            "name": "Rex",
            "protocol": "http",
            "expect": "valid",
            "request": {"method": "GET", "path": "/pets/1", "headers": []},
            "response": {"status": 200, "headers": []},
        }
    ]
    assert "$file" not in json.dumps(sent)


def test_push_a_refused_file_goes_on_with_the_others_and_exits_with_its_code(httpx_mock: Any, tmp_path: Path) -> None:
    (tmp_path / "a.contract.yaml").write_bytes(_bytes("file.yaml"))
    (tmp_path / "b.contract.yaml").write_bytes(_bytes("file.yaml"))
    httpx_mock.add_response(url=f"{_BASE}/a/file?format=json", status_code=503, json={"detail": "down"})
    httpx_mock.add_response(url=f"{_BASE}/b/file?format=json", content=_bytes("file.json"))
    result = _invoke("push", str(tmp_path))
    assert result.exit_code == EXIT_ERROR
    assert "a.contract.yaml → a: HTTP 503" in result.output and "b.contract.yaml → b: no change" in result.output


def test_push_refuses_a_file_name_that_is_not_a_handle(httpx_mock: Any, tmp_path: Path) -> None:
    (tmp_path / "Checkout Flow.contract.yaml").write_bytes(_bytes("file.yaml"))
    result = _invoke("push", str(tmp_path))
    assert result.exit_code == EXIT_USAGE and "is not one" in result.output
    assert httpx_mock.get_requests() == []


def test_push_refuses_two_files_naming_one_contract(httpx_mock: Any, tmp_path: Path) -> None:
    (tmp_path / "checkout.contract.yaml").write_bytes(_bytes("file.yaml"))
    (tmp_path / "checkout.contract.json").write_bytes(_bytes("file.json"))
    result = _invoke("push", str(tmp_path))
    assert result.exit_code == EXIT_USAGE and "both name the contract checkout" in result.output


def test_push_refuses_an_unreadable_file_before_calling(httpx_mock: Any, tmp_path: Path) -> None:
    (tmp_path / "checkout.contract.yaml").write_text("format: apiome.contract/v1\nname: X\nproject: p\ncolour: red\n", encoding="utf-8")
    result = _invoke("push", str(tmp_path))
    assert result.exit_code == EXIT_USAGE and "colour" in result.output
    assert httpx_mock.get_requests() == []


# ------------------------------------------------------------------------------------------- runs


def test_runs_lists_the_history_newest_first(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/runs?limit=20", json=_answer("runs.json"))
    result = _invoke("runs", "checkout")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert result.output.index("2.0.0") < result.output.index("1.0.0")
    assert "2 passed · 1 failed · 1 unchecked · 1 disabled" in result.output


def test_runs_sends_the_filters_in_either_order(httpx_mock: Any) -> None:
    url = f"{_CHECKOUT}/runs?limit=5&verdict=failed&trigger=cli&version=2.0.0"
    httpx_mock.add_response(url=url, json=_answer("runs.json"), is_reusable=True)
    for args in (
        ("runs", "checkout", "--verdict", "failed", "--trigger", "cli", "--version", "2.0.0", "--limit", "5"),
        ("runs", "--verdict", "failed", "checkout", "--trigger", "cli", "--version", "2.0.0", "--limit", "5"),
        ("runs", "list", "checkout", "--verdict", "failed", "--trigger", "cli", "--version", "2.0.0", "--limit", "5"),
    ):
        result = _invoke(*args)
        assert result.exit_code == EXIT_SUCCESS, result.output


def test_runs_refuses_an_unknown_trigger(httpx_mock: Any) -> None:
    result = _invoke("runs", "checkout", "--trigger", "nightly")
    assert result.exit_code == EXIT_USAGE and httpx_mock.get_requests() == []


def test_runs_show_prints_the_run_and_its_findings(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/runs/1", json=_answer("run-1.json"))
    result = _invoke("runs", "show", "checkout", "1")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "checkout run #1: failed" in result.output
    assert "revision 2 against 1.0.0" in result.output
    assert "Wrong id" in result.output and "response.body.schema" in result.output


@pytest.mark.parametrize("fmt, accept, answer", [("junit", "application/junit+xml", "run-1.junit.xml"), ("md", "text/markdown", "run-1.md")])
def test_runs_show_format_asks_for_the_stored_report(httpx_mock: Any, fmt: str, accept: str, answer: str) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/runs/1", match_headers={"Accept": accept}, content=_bytes(answer))
    result = _invoke("runs", "show", "checkout", "1", "--format", fmt)
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert result.output.rstrip("\n") == _bytes(answer).decode().rstrip("\n")


def test_runs_show_format_writes_to_out(httpx_mock: Any, tmp_path: Path) -> None:
    httpx_mock.add_response(url=f"{_CHECKOUT}/runs/1", content=_bytes("run-1.junit.xml"))
    out = tmp_path / "run.xml"
    result = _invoke("runs", "show", "checkout", "1", "--format", "junit", "--out", str(out))
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert out.read_bytes() == _bytes("run-1.junit.xml")


def test_runs_show_out_needs_a_format(httpx_mock: Any, tmp_path: Path) -> None:
    result = _invoke("runs", "show", "checkout", "1", "--out", str(tmp_path / "x"))
    assert result.exit_code == EXIT_USAGE and httpx_mock.get_requests() == []


def test_runs_show_a_pruned_run_exits_2(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=f"{_CHECKOUT}/runs/7",
        status_code=404,
        json={"detail": {"code": "contracts-run-pruned", "message": "Run #7 was removed by the retention rule."}},
    )
    result = _invoke("runs", "show", "checkout", "7")
    assert result.exit_code == EXIT_USAGE and "contracts-run-pruned" in result.output


# ---------------------------------------------------------------------------------- delete / restore


def test_delete_asks_and_refuses_without_a_terminal_or_yes(httpx_mock: Any) -> None:
    result = _invoke("delete", "checkout")
    assert result.exit_code == EXIT_USAGE and "Pass --yes" in result.output
    assert httpx_mock.get_requests() == []


def test_delete_declined_at_the_prompt_deletes_nothing(httpx_mock: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("apiome_cli.terminal.interactive_enabled", lambda: True)
    result = _invoke("delete", "checkout", input="n\n")
    assert result.exit_code == EXIT_SUCCESS and httpx_mock.get_requests() == []


def test_delete_with_yes_names_the_id_to_restore(httpx_mock: Any) -> None:
    deleted = _answer("delete.json")
    httpx_mock.add_response(url=f"{_CHECKOUT}?reason=Replaced", method="DELETE", json=deleted)
    result = _invoke("delete", "checkout", "--reason", "Replaced", "--yes")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert f"apiome contract restore {deleted['id']}" in result.output


def test_restore_brings_the_contract_back(httpx_mock: Any) -> None:
    deleted = _answer("delete.json")
    httpx_mock.add_response(url=f"{_BASE}/{deleted['id']}/restore", method="POST", json=_answer("restore.json"))
    result = _invoke("restore", deleted["id"])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Restored checkout (Checkout flow)" in result.output


# ------------------------------------------------------------------------------------- pure helpers


def test_slug_for_file() -> None:
    assert slug_for_file(Path("a/checkout.contract.yaml")) == "checkout"
    assert slug_for_file(Path("orders-v2.contract.json")) == "orders-v2"
    with pytest.raises(ManageError):
        slug_for_file(Path("Orders.contract.yml"))


def test_diff_of_a_new_contract_lists_every_case_as_added() -> None:
    document = read_document({"format": "apiome.contract/v1", "name": "X", "project": "p", "cases": []})
    diff = diff_contract(None, (document, [{"name": "a"}, {"name": "a"}, {}]))
    assert diff.created and [case.name for case in diff.cases] == ["a", "a (2)", "#3"]
    assert render_diff("x.contract.yaml", "x", diff, dry_run=True).startswith("x.contract.yaml → x: would create with 3 cases")


def test_diff_notices_a_reorder_alone() -> None:
    document = read_document({"format": "apiome.contract/v1", "name": "X", "project": "p", "cases": []})
    diff = diff_contract((document, [{"name": "a"}, {"name": "b"}]), (document, [{"name": "b"}, {"name": "a"}]))
    assert diff.changed and diff.reordered and diff.cases == []
    assert render_diff("x", "x", ContractDiff(), dry_run=False) == "x → x: no change\n"


def test_pull_targets_refuse_a_zip_member_that_leaves_its_folder(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("../evil.json", "{}")
    with pytest.raises(ManageError, match="unsafe path"):
        pull_targets("checkout", "files", buffer.getvalue(), tmp_path)
