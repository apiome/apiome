"""Tests for ``apiome contract trace`` — SCT-5.4 (#7399).

The CLI checks nothing itself. What is asserted is what it adds around
``POST /v1/tenants/{tenant}/contracts/check-trace``: the trace or HAR reaches the request as the
route expects, the report is printed as a step table, ``--json`` / ``--format`` pass the server's
renderings through, and the exit code follows the verdict. Recorded answers are the server's own
goldens (``apiome-rest/tests/golden/contract_trace_report``) plus small fixtures.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_CONTRACT_FAILED, EXIT_CONTRACT_UNCHECKED, EXIT_ERROR, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

pytestmark = pytest.mark.usefixtures("api_key_env")

runner = CliRunner()

_URL = "http://localhost:8000/v1/tenants/acme-corp/contracts/check-trace"
_HERE = Path(__file__).resolve().parent
_FIXTURES = _HERE / "fixtures" / "contract_trace"
_REST = _HERE.parents[1] / "apiome-rest" / "tests" / "golden" / "contract_trace_report"

if not _REST.exists():  # pragma: no cover - a packaged CLI without the monorepo beside it
    pytest.skip("apiome-rest golden files are not checked out", allow_module_level=True)

_TRACE = str(_FIXTURES / "trace.json")
_HAR = str(_FIXTURES / "capture.har")
_BASE = ["contract", "trace", "--project", "checkout-flows", "--version", "1.0.0"]


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _report(name: str) -> dict[str, Any]:
    """``rest`` is the server's golden; anything else a CLI fixture."""
    path = _REST / "report.json" if name == "rest" else _FIXTURES / f"{name}-report.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _sent(httpx_mock: Any, index: int = 0) -> dict[str, Any]:
    return json.loads(httpx_mock.get_requests()[index].content)


def test_passing_trace(httpx_mock: Any) -> None:
    """A passing trace sends the trace document, prints the step table and exits 0."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(app, [*_BASE, _TRACE])

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock)
    assert sent["workflow"] == "project/checkout-flows/1.0.0"
    assert sent["trace"] == json.loads(Path(_TRACE).read_text(encoding="utf-8"))
    assert "input" not in sent and "workflow_id" not in sent
    assert sent["profile"] == "balanced" and sent["mode"] == "provider"
    assert "Trace check of workflow checkout-flow" in result.stdout
    assert "Step" in result.stdout and "Criteria" in result.stdout and "Data flow" in result.stdout
    assert "createCart" in result.stdout and "POST /carts" in result.stdout
    assert "passed 1/1" in result.stdout


def test_failing_trace_exits_9_with_the_failed_steps(httpx_mock: Any) -> None:
    """The server's own failing golden: failed steps and findings are shown; a retry is superseded."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))

    result = runner.invoke(app, [*_BASE, _TRACE])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    out = result.stdout
    assert "failed" in out.splitlines()[0]
    assert "createCart (attempt 2)" in out
    assert "superseded" in out
    assert "addItem" in out and "workflow.dataflow.mismatch" in out
    assert "workflow.order.extra-call" in out
    assert "2 failed" in out


def test_unchecked_exits_8_only_with_the_flag(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("unchecked"))
    httpx_mock.add_response(url=_URL, method="POST", json=_report("unchecked"))

    assert runner.invoke(app, [*_BASE, _TRACE]).exit_code == EXIT_SUCCESS
    assert runner.invoke(app, [*_BASE, _TRACE, "--fail-on-unchecked"]).exit_code == EXIT_CONTRACT_UNCHECKED


def test_har_is_sent_as_input_with_workflow_filters_and_inputs(httpx_mock: Any, tmp_path: Path) -> None:
    """A HAR travels as raw ``input`` with the workflow id, its inputs and the entry filters."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    inputs = tmp_path / "inputs.json"
    inputs.write_text('{"sku": "A-1"}', encoding="utf-8")

    result = runner.invoke(
        app,
        [*_BASE, _HAR, "--workflow", "checkout-flow", "--inputs", str(inputs), "--har-filter", "url=*/carts*",
         "--har-filter", "method=POST", "--har-filter", "status=2xx", "--from", "har"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock)
    assert sent["input"] == Path(_HAR).read_text(encoding="utf-8")
    assert sent["workflow_id"] == "checkout-flow"
    assert sent["inputs"] == {"sku": "A-1"}
    assert sent["har_urls"] == ["*/carts*"] and sent["har_methods"] == ["POST"] and sent["har_statuses"] == ["2xx"]
    assert "trace" not in sent


def test_options_reach_the_request(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(
        app,
        ["contract", "trace", "--catalog", "shop", "--version", "latest", _TRACE, "--workflow", "checkout-flow",
         "--spec", "project/shop/2.0.0", "--profile", "strict", "--mode", "consumer",
         "--ignore", "workflow.order.extra-call:retries are fine", "--ignore", "x.y", "--base-path", "/api"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock)
    assert sent["workflow"] == "catalog/shop/latest"
    assert sent["workflow_id"] == "checkout-flow"
    assert sent["spec"] == "project/shop/2.0.0"
    assert sent["profile"] == "strict" and sent["mode"] == "consumer" and sent["base_path"] == "/api"
    assert sent["ignore"][0] == {"code": "workflow.order.extra-call", "reason": "retries are fine"}
    assert sent["ignore"][1]["code"] == "x.y" and sent["ignore"][1]["reason"]


def test_stdin(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(app, [*_BASE, "-"], input=Path(_TRACE).read_text(encoding="utf-8"))

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock)["trace"]["workflow"] == "checkout-flow"


def test_json_prints_the_report_verbatim(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))

    result = runner.invoke(app, [*_BASE, _TRACE, "--json"])

    assert result.exit_code == EXIT_CONTRACT_FAILED
    assert json.loads(result.stdout) == _report("rest")


def test_junit_has_one_test_per_step(httpx_mock: Any, tmp_path: Path) -> None:
    """``--format junit --out`` writes the server's rendering: a testcase per call, plus the order."""
    junit = (_REST / "report.junit.xml").read_text(encoding="utf-8")
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))
    httpx_mock.add_response(url=_URL, method="POST", text=junit, headers={"content-type": "application/junit+xml"})
    out = tmp_path / "trace.xml"

    result = runner.invoke(app, [*_BASE, _TRACE, "--format", "junit", "--out", str(out)])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    assert httpx_mock.get_requests()[1].headers["accept"] == "application/junit+xml"
    text = out.read_text(encoding="utf-8")
    assert text == junit
    assert text.count("<testcase ") == len(_report("rest")["steps"]) + 1  # one per step, one for the order


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--version", "1"], "exactly one of"),
        (["--project", "p", "--catalog", "c", "--version", "1"], "exactly one of"),
        (["--project", "p", "--version", "1", "--from", "xml"], "--from must be"),
        (["--project", "p", "--version", "1", "--profile", "x"], "--profile must be"),
        (["--project", "p", "--version", "1", "--mode", "x"], "--mode must be"),
        (["--project", "p", "--version", "1", "--json", "--format", "junit"], "stdout"),
        (["--project", "p", "--version", "1", "--out", "x"], "--out writes"),
        (["--project", "p", "--version", "1", "--har-filter", "method=GET"], "apply to HAR"),
        (["--project", "p", "--version", "1", "--from", "har"], "reads as a trace"),
    ],
)
def test_usage_errors_send_nothing(httpx_mock: Any, args: list[str], message: str) -> None:
    result = runner.invoke(app, ["contract", "trace", _TRACE, *args, *([] if "--version" in args else ["--version", "1"])])

    assert result.exit_code == EXIT_USAGE, result.output
    assert message in result.stderr or message in result.output
    assert httpx_mock.get_requests() == []


def test_har_needs_workflow_and_input_must_be_json(httpx_mock: Any, tmp_path: Path) -> None:
    result = runner.invoke(app, [*_BASE, _HAR])
    assert result.exit_code == EXIT_USAGE and "--workflow" in result.stderr

    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    result = runner.invoke(app, [*_BASE, str(bad)])
    assert result.exit_code == EXIT_USAGE and "not JSON" in result.stderr

    result = runner.invoke(app, [*_BASE, str(tmp_path / "missing.json")])
    assert result.exit_code == EXIT_USAGE and "cannot be read" in result.stderr
    assert httpx_mock.get_requests() == []


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, EXIT_USAGE), (422, EXIT_USAGE), (401, EXIT_USAGE), (413, EXIT_ERROR), (429, EXIT_ERROR), (503, EXIT_ERROR)],
)
def test_refusals_map_to_exit_codes(httpx_mock: Any, status: int, code: int) -> None:
    detail = {"detail": {"code": "contracts-trace-workflow-not-found", "message": "no such workflow"}}
    httpx_mock.add_response(url=_URL, method="POST", status_code=status, json=detail)

    result = runner.invoke(app, [*_BASE, _TRACE])

    assert result.exit_code == code
    assert "contracts-trace-workflow-not-found" in result.stderr
