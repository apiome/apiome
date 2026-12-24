"""Tests for ``apiome contract check`` — SCT-5.1 (#7396).

The CLI checks nothing itself. What is asserted here is what it adds around
``POST /v1/tenants/{tenant}/contracts/check``:

* every source (exchange JSON, HAR, raw HTTP, curl, a body on its own, stdin) is read with the
  shared SCT-1.3 readers and sent as one ``exchanges`` document;
* the options reach the request body exactly as given;
* the report the server answered is printed as a table, as ``--json`` (pinned by a golden) or in
  the ``--format`` rendering;
* the exit code follows the verdict: ``0`` passed, ``9`` failed, ``8`` unchecked with
  ``--fail-on-unchecked``, ``1`` could not run, ``2`` usage / input / credentials;
* a credential in a HAR is never printed.

Recorded REST answers are the server's own goldens (``apiome-rest/tests/golden/contract_check_report``)
plus the small reports in ``tests/fixtures/contract_check``. Regenerate the CLI goldens with
``UPDATE_CONTRACT_CHECK_GOLDENS=1``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from apiome_cli.contract_exchange import FORMAT
from apiome_cli.contract_exchange_har import HarFilters
from apiome_cli.contract_exchange_sources import parse_exchange_input
from apiome_cli.credential_mask import mask_exchanges
from apiome_cli.exit_codes import (
    EXIT_CONTRACT_FAILED,
    EXIT_CONTRACT_UNCHECKED,
    EXIT_ERROR,
    EXIT_SUCCESS,
    EXIT_USAGE,
)
from apiome_cli.main import app

pytestmark = pytest.mark.usefixtures("api_key_env")

runner = CliRunner()

_URL = "http://localhost:8000/v1/tenants/acme-corp/contracts/check"
_HERE = Path(__file__).resolve().parent
_FIXTURES = _HERE / "fixtures" / "contract_check"
_GOLDEN = _FIXTURES / "golden"
_REPO = _HERE.parents[1]
_REST_REPORTS = _REPO / "apiome-rest" / "tests" / "golden" / "contract_check_report"
_INPUTS = _REPO / "apiome-rest" / "tests" / "golden" / "contract_exchange" / "inputs"

if not _REST_REPORTS.exists():  # pragma: no cover - a packaged CLI without the monorepo beside it
    pytest.skip("apiome-rest golden files are not checked out", allow_module_level=True)

#: The strings the credentials fixture carries; none may ever reach stdout or stderr.
_SECRETS = (
    "FIXTURE-PASSWORD-7396",
    "FIXTURE-API-KEY-7396",
    "FIXTURE-COOKIE-7396",
    "FIXTURE-BEARER-7396",
    "FIXTURE-HEADER-KEY-7396",
    "FIXTURE-SET-COOKIE-7396",
)

_BASE = ["contract", "check", "--project", "petstore", "--version", "1.0.0"]


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _report(name: str) -> dict[str, Any]:
    """A recorded JSON report: ``rest`` is the server's golden, anything else a CLI fixture."""
    if name == "rest":
        return json.loads((_REST_REPORTS / "report.json").read_text(encoding="utf-8"))
    return json.loads((_FIXTURES / f"{name}-report.json").read_text(encoding="utf-8"))


def _sent(httpx_mock: Any, index: int = 0) -> dict[str, Any]:
    """The JSON body of the ``index``-th request the command sent."""
    return json.loads(httpx_mock.get_requests()[index].content)


def _masked(document: dict[str, Any]) -> dict[str, Any]:
    """A parsed document as the CLI sends it: credential header values masked (RCC-7)."""
    return {**document, "exchanges": mask_exchanges(document["exchanges"])[0]}


def _check_golden(name: str, actual: str) -> None:
    """Compare output with ``tests/fixtures/contract_check/golden/<name>``; write it when updating."""
    path = _GOLDEN / name
    if os.environ.get("UPDATE_CONTRACT_CHECK_GOLDENS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(actual, encoding="utf-8")
    assert actual == path.read_text(encoding="utf-8")


# ----------------------------------------------------------------------------------------- sources


@pytest.mark.parametrize(
    ("input_name", "source"),
    [
        ("json-document.json", "json"),
        ("json-array.json", "json"),
        ("har-capture.har", "har"),
        ("http-request.http", "http"),
        ("http-sequence.http", "http"),
        ("curl-json.sh", "curl"),
        ("message-list.json", "message"),
        ("message-single.json", "message"),
        ("graphql-calls.json", "graphql"),
        ("graphql-single.json", "graphql"),
        ("grpc-calls.json", "grpc"),
        ("grpc-single.json", "grpc"),
    ],
)
def test_each_source_is_read_and_sent_as_one_document(httpx_mock: Any, input_name: str, source: str) -> None:
    """Each source is detected and read with the shared readers, so the server gets the same
    document it would read from the raw text."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    path = _INPUTS / input_name

    result = runner.invoke(app, [*_BASE, str(path)])

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock)
    assert sent["spec"] == "project/petstore/1.0.0"
    assert sent["exchanges"] == _masked(parse_exchange_input(path.read_bytes(), source=source))
    assert sent["profile"] == "balanced"
    assert sent["mode"] == "provider"
    assert "ignore" not in sent and "base_path" not in sent and "input" not in sent


def test_from_names_the_source(httpx_mock: Any) -> None:
    """``--from`` reads every file as that source; a file that is not one is refused before sending."""
    result = runner.invoke(app, [*_BASE, "--from", "har", str(_INPUTS / "json-document.json")])

    assert result.exit_code == EXIT_USAGE
    assert "json-document.json" in result.stderr
    assert "FORMAT_MISMATCH" in result.stderr
    assert httpx_mock.get_requests() == []


def test_from_message_reads_event_messages(httpx_mock: Any) -> None:
    """SCT-8.1: ``--from message`` sends ``protocol: message`` exchanges, and the table names each
    message the way the report does — ``MESSAGE <channel>``."""
    report = _report("message")
    httpx_mock.add_response(url=_URL, method="POST", json=report)

    result = runner.invoke(app, [*_BASE, "--from", "message", str(_INPUTS / "message-list.json")])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    exchanges = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert [exchange["protocol"] for exchange in exchanges] == ["message", "message", "message"]
    assert exchanges[0]["message"]["headers"][1] == {"name": "retries", "value": "2"}
    assert "request" not in exchanges[0] and "response" not in exchanges[0]
    _check_golden("message.txt", result.stdout)


def test_from_graphql_reads_graphql_calls(httpx_mock: Any) -> None:
    """SCT-8.2: ``--from graphql`` sends ``protocol: graphql`` exchanges, ``--operation`` is not set on
    them, and the table names each call by the root field it reaches."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("graphql"))

    arguments = [*_BASE, "--from", "graphql", "--operation", "getUser", str(_INPUTS / "graphql-calls.json")]
    result = runner.invoke(app, arguments)

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    exchanges = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert [exchange["protocol"] for exchange in exchanges] == ["graphql", "graphql", "graphql"]
    assert exchanges[0]["request"]["body"]["json"]["variables"] == {"id": "1"}
    assert exchanges[2]["response"]["status"] == 400
    assert not any("operation" in exchange for exchange in exchanges)
    _check_golden("graphql.txt", result.stdout)


def test_from_grpc_reads_grpc_calls(httpx_mock: Any) -> None:
    """SCT-8.3: ``--from grpc`` sends ``protocol: grpc`` exchanges, ``--operation`` never replaces the
    method a call names, and the table names each call by its procedure path."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("grpc"))

    arguments = [*_BASE, "--from", "grpc", "--operation", "getOrder", str(_INPUTS / "grpc-calls.json")]
    result = runner.invoke(app, arguments)

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    exchanges = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert [exchange["protocol"] for exchange in exchanges] == ["grpc", "grpc", "grpc"]
    assert all(exchange["operation"]["method"] == "GetOrder" for exchange in exchanges)
    assert exchanges[1]["response"]["body"] == {"base64": "CgI0Mg=="}
    assert exchanges[2]["response"]["status"] == "NOT_FOUND"
    _check_golden("grpc.txt", result.stdout)


def test_from_message_refuses_a_file_that_is_not_messages(httpx_mock: Any) -> None:
    """A file with a field no message has is refused before anything is sent, naming the message."""
    result = runner.invoke(app, [*_BASE, "--from", "message", str(_INPUTS / "err-message-field.json")])

    assert result.exit_code == EXIT_USAGE
    assert "messages[1]" in result.stderr and "partition" in result.stderr
    assert not httpx_mock.get_requests()


def test_operation_is_not_set_on_a_message(httpx_mock: Any) -> None:
    """``--operation`` hints HTTP exchanges; a message names its channel and has no operation."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-message.json"), "--operation", "getOrder"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    message, http = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert "operation" not in message and http["operation"] == {"operationId": "getOrder"}


def test_several_files_and_stdin_make_one_batch(httpx_mock: Any) -> None:
    """Files and ``-`` are read in order into one document."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    curl = (_INPUTS / "curl-json.sh").read_bytes()

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json"), "-"], input=curl)

    assert result.exit_code == EXIT_SUCCESS, result.output
    exchanges = _sent(httpx_mock)["exchanges"]["exchanges"]
    expected = mask_exchanges(
        parse_exchange_input((_INPUTS / "json-single.json").read_bytes())["exchanges"]
        + parse_exchange_input(curl)["exchanges"]
    )[0]
    assert exchanges == expected


def test_no_file_reads_piped_stdin(httpx_mock: Any) -> None:
    """With no FILE and input on a pipe, stdin is the input."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    data = (_INPUTS / "http-request.http").read_bytes()

    result = runner.invoke(app, _BASE, input=data)

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock)["exchanges"] == _masked(parse_exchange_input(data))


def test_har_filters_keep_matching_entries(httpx_mock: Any) -> None:
    """``--har-filter`` is applied while the HAR is read, as the shared reader does it."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    path = _INPUTS / "har-capture.har"

    result = runner.invoke(
        app,
        [*_BASE, str(path), "--har-filter", "url=*/api/pets*", "--har-filter", "method=GET",
         "--har-filter", "method=POST", "--har-filter", "status=2xx"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    filters = HarFilters(urls=("*/api/pets*",), methods=("GET", "POST"), statuses=("2xx",))
    assert _sent(httpx_mock)["exchanges"] == _masked(parse_exchange_input(path.read_bytes(), har_filters=filters))


def test_har_filters_that_keep_nothing_are_refused(httpx_mock: Any) -> None:
    """A filter that keeps no entry is an input problem (exit 2), named, and nothing is sent."""
    result = runner.invoke(app, [*_BASE, str(_INPUTS / "har-capture.har"), "--har-filter", "status=5xx"])

    assert result.exit_code == EXIT_USAGE
    assert "har-capture.har" in result.stderr
    assert httpx_mock.get_requests() == []


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--har-filter", "host=example.com"], "url=PATTERN"),
        (["--har-filter", "status=20"], "status filter"),
        (["--har-filter", "method=GET"], "no input is one"),
    ],
)
def test_bad_har_filters_are_usage_errors(httpx_mock: Any, args: list[str], message: str) -> None:
    """An unknown key, a malformed status, or a filter with no HAR input: exit 2, nothing sent."""
    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json"), *args])

    assert result.exit_code == EXIT_USAGE
    assert message in result.stderr
    assert httpx_mock.get_requests() == []


def test_operation_is_a_hint_for_exchanges_that_name_none(httpx_mock: Any) -> None:
    """``--operation`` fills the hint of exchanges without one and leaves an existing hint alone."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    document = {
        "format": FORMAT,
        "exchanges": [
            {"request": {"method": "GET", "path": "/pets/1"}},
            {"operation": {"operationId": "listPets"}, "request": {"method": "GET", "path": "/pets"}},
        ],
    }

    result = runner.invoke(app, [*_BASE, "-", "--operation", "GET /pets/{petId}"], input=json.dumps(document))

    assert result.exit_code == EXIT_SUCCESS, result.output
    exchanges = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert exchanges[0]["operation"] == {"method": "GET", "path": "/pets/{petId}"}
    assert exchanges[1]["operation"] == {"operationId": "listPets"}


def test_a_response_body_on_its_own(httpx_mock: Any) -> None:
    """``--response-body`` + ``--status`` + ``--operation`` make one response-only exchange."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(
        app,
        [*_BASE, "--response-body", str(_INPUTS / "body-pet.json"), "--status", "200", "--operation", "getPet"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    [exchange] = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert exchange["operation"] == {"operationId": "getPet"}
    assert exchange["response"]["status"] == 200
    assert exchange["response"]["body"]["contentType"] == "application/json"
    assert "request" not in exchange


def test_a_request_and_a_response_body_make_one_exchange(httpx_mock: Any) -> None:
    """Both body flags together describe one call: the exchange carries both sides."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))
    body = str(_INPUTS / "body-pet.json")

    result = runner.invoke(
        app,
        [*_BASE, "--request-body", body, "--response-body", body, "--status", "201", "--operation", "POST /pets"],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    [exchange] = _sent(httpx_mock)["exchanges"]["exchanges"]
    assert exchange["operation"] == {"method": "POST", "path": "/pets"}
    assert exchange["request"]["body"]["json"] == exchange["response"]["body"]["json"]
    assert exchange["response"]["status"] == 201


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--response-body", "BODY", "--operation", "getPet"], "--status"),
        (["--request-body", "BODY"], "--operation"),
        (["--request-body", "BODY", "--operation", "getPet", "--status", "200"], "--status goes with"),
        (["--request-body", "BODY", "--operation", "getPet", "FILE"], "not both"),
        (["--operation", "GET pets", "FILE"], "path template"),
        (["--status", "200", "FILE"], "--status goes with"),
        (["--catalog", "legacy", "FILE"], "exactly one of --project and --catalog"),
        (["--profile", "loose", "FILE"], "--profile"),
        (["--mode", "both", "FILE"], "--mode"),
        (["--format", "html", "FILE"], "--format"),
        (["--out", "report.xml", "FILE"], "--out"),
        (["--json", "--format", "md", "FILE"], "--out FILE"),
        (["--ignore", ":no code", "FILE"], "rule code"),
        (["--from", "yaml", "FILE"], "--from"),
        (["FILE", "-", "-"], "once"),
        (["missing-file.json"], "cannot be read"),
    ],
)
def test_usage_errors_exit_2_and_send_nothing(httpx_mock: Any, args: list[str], message: str) -> None:
    """Every option mistake is caught locally, named on stderr, and exits 2 before any request."""
    replace = {"BODY": str(_INPUTS / "body-pet.json"), "FILE": str(_INPUTS / "json-single.json")}
    resolved = [replace.get(arg, arg) for arg in args]

    result = runner.invoke(app, [*_BASE, *resolved], input="")

    assert result.exit_code == EXIT_USAGE
    assert message in result.stderr
    assert httpx_mock.get_requests() == []


def test_options_reach_the_request_body(httpx_mock: Any) -> None:
    """Profile, mode, ignore rules (with and without a reason), base path and an API Library reference."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(
        app,
        [
            "contract", "check", str(_INPUTS / "json-single.json"),
            "--catalog", "legacy", "--version", "latest",
            "--profile", "strict", "--mode", "consumer",
            "--ignore", "request.header.undeclared:the gateway adds it",
            "--ignore", "request.query.undeclared",
            "--base-path", "/api",
        ],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = _sent(httpx_mock)
    assert sent["spec"] == "catalog/legacy/latest"
    assert sent["profile"] == "strict"
    assert sent["mode"] == "consumer"
    assert sent["base_path"] == "/api"
    assert sent["ignore"][0] == {"code": "request.header.undeclared", "reason": "the gateway adds it"}
    assert sent["ignore"][1]["code"] == "request.query.undeclared"
    assert sent["ignore"][1]["reason"]
    assert httpx_mock.get_requests()[0].headers["accept"] == "application/json"


# ------------------------------------------------------------------------------------------ output


def test_the_table_prints_expected_but_got_at(httpx_mock: Any) -> None:
    """The human output of the server's golden report, pinned."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-document.json")])

    assert result.exit_code == EXIT_CONTRACT_FAILED
    assert 'expected integer but got "two" at /response/body/json/id' in result.stdout
    _check_golden("report.txt", result.stdout)


@pytest.mark.parametrize("flag_position", ["global", "local"])
def test_json_is_the_report_verbatim(httpx_mock: Any, flag_position: str) -> None:
    """``--json`` (global or on the command) prints the route's report unchanged, pinned by a golden."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))
    args = ["--json", *_BASE] if flag_position == "global" else [*_BASE, "--json"]

    result = runner.invoke(app, [*args, str(_INPUTS / "json-document.json")])

    assert result.exit_code == EXIT_CONTRACT_FAILED
    assert json.loads(result.stdout) == _report("rest")
    _check_golden("report.json", result.stdout)


@pytest.mark.parametrize(
    ("fmt", "accept", "golden"),
    [
        ("junit", "application/junit+xml", "report.junit.xml"),
        ("md", "text/markdown", "report.md"),
        ("sarif", "application/sarif+json", "report.sarif.json"),
    ],
)
def test_format_writes_the_server_rendering(httpx_mock: Any, tmp_path: Path, fmt: str, accept: str, golden: str) -> None:
    """``--format X --out FILE`` asks the route for that rendering and writes it untouched; the
    table and the exit code still come from the JSON report."""
    rendered = (_REST_REPORTS / golden).read_text(encoding="utf-8")
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"), match_headers={"Accept": "application/json"})
    httpx_mock.add_response(url=_URL, method="POST", text=rendered, match_headers={"Accept": accept})
    out = tmp_path / golden

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-document.json"), "--format", fmt, "--out", str(out)])

    assert result.exit_code == EXIT_CONTRACT_FAILED
    assert out.read_text(encoding="utf-8") == rendered
    assert f"Wrote the {fmt} report to {out}" in result.stdout
    assert "Contract check against project/petstore/1.0.0" in result.stdout
    assert _sent(httpx_mock, 0) == _sent(httpx_mock, 1)


def test_format_without_out_prints_the_rendering_only(httpx_mock: Any) -> None:
    """Without ``--out`` the rendering is the whole of stdout, ready to pipe."""
    rendered = (_REST_REPORTS / "report.md").read_text(encoding="utf-8")
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"), match_headers={"Accept": "application/json"})
    httpx_mock.add_response(url=_URL, method="POST", text=rendered, match_headers={"Accept": "text/markdown"})

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-document.json"), "--format", "md"])

    assert result.exit_code == EXIT_CONTRACT_FAILED
    assert result.stdout == rendered


# -------------------------------------------------------------------------------------- exit codes


def test_passed_exits_0(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json")])

    assert result.exit_code == EXIT_SUCCESS
    assert "[passed] #1 Get Rex" in result.stdout
    assert "Summary: 1 passed · 0 failed · 0 unchecked" in result.stdout


def test_failed_exits_9(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json")])

    assert result.exit_code == EXIT_CONTRACT_FAILED == 9


def test_failed_wins_over_unchecked(httpx_mock: Any) -> None:
    """The server's golden has both failed and unchecked exchanges: a failure is the answer."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("rest"))

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json"), "--fail-on-unchecked"])

    assert result.exit_code == EXIT_CONTRACT_FAILED


@pytest.mark.parametrize(("flag", "code"), [([], EXIT_SUCCESS), (["--fail-on-unchecked"], EXIT_CONTRACT_UNCHECKED)])
def test_unchecked_exits_8_only_when_asked(httpx_mock: Any, flag: list[str], code: int) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("unchecked"))

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json"), *flag])

    assert result.exit_code == code
    assert "unresolved (no-path)" in result.stdout


@pytest.mark.parametrize(
    ("status", "detail", "code"),
    [
        (500, {"code": "internal", "message": "boom"}, EXIT_ERROR),
        (503, {"code": "unavailable", "message": "later"}, EXIT_ERROR),
        (413, {"code": "contracts-check-over-time-budget", "message": "split the batch"}, EXIT_ERROR),
        (429, {"code": "contracts-check-rate-limited", "message": "retry later"}, EXIT_ERROR),
        (400, {"code": "contracts-check-reference-invalid", "message": "bad ref"}, EXIT_USAGE),
        (401, "Invalid API key", EXIT_USAGE),
        (403, "Missing scope contracts:check", EXIT_USAGE),
        (404, {"code": "contracts-check-reference-not-found", "message": "no such version"}, EXIT_USAGE),
        (
            422,
            {"code": "contracts-check-input-unreadable", "message": "unreadable", "reason": "INPUT_MALFORMED", "index": 3},
            EXIT_USAGE,
        ),
    ],
)
def test_refusals_map_to_could_not_run_or_usage(httpx_mock: Any, status: int, detail: Any, code: int) -> None:
    """413 / 429 / 5xx: the check could not run (1). Any other refusal: usage or credentials (2)."""
    httpx_mock.add_response(url=_URL, method="POST", status_code=status, json={"detail": detail})

    result = runner.invoke(app, [*_BASE, str(_INPUTS / "json-single.json")])

    assert result.exit_code == code
    assert f"HTTP {status}" in result.stderr
    if isinstance(detail, dict):
        assert f"[{detail['code']}]" in result.stderr
        if "index" in detail:
            assert "index 3" in result.stderr
    assert result.stdout == ""


def test_an_unreadable_input_exits_2_with_where(httpx_mock: Any) -> None:
    """A HAR the reader refuses is named with its entry, locally, before anything is sent."""
    result = runner.invoke(app, [*_BASE, str(_INPUTS / "err-har-entry.har")])

    assert result.exit_code == EXIT_USAGE
    assert "err-har-entry.har:" in result.stderr
    assert "entry" in result.stderr
    assert httpx_mock.get_requests() == []


# ------------------------------------------------------------------------------------- credentials


@pytest.mark.parametrize("extra", [[], ["--json"]])
def test_credentials_in_a_har_are_never_printed(httpx_mock: Any, extra: list[str]) -> None:
    """The HAR's credentials never reach the terminal: the CLI prints only the report, whose
    targets the server masks."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("credentials"))

    result = runner.invoke(app, [*_BASE, str(_FIXTURES / "credentials.har"), *extra])

    assert result.exit_code == EXIT_CONTRACT_FAILED
    for secret in _SECRETS:
        assert secret not in result.stdout
        assert secret not in result.stderr
    assert "redacted-credential" in result.stdout


def test_credentials_are_not_printed_when_the_har_is_refused(httpx_mock: Any, tmp_path: Path) -> None:
    """A refusal names the file and the entry, never the values it was reading."""
    broken = json.loads((_FIXTURES / "credentials.har").read_text(encoding="utf-8"))
    broken["log"]["entries"][0]["request"]["method"] = 7
    path = tmp_path / "broken.har"
    path.write_text(json.dumps(broken), encoding="utf-8")

    result = runner.invoke(app, [*_BASE, str(path)])

    assert result.exit_code == EXIT_USAGE
    assert "broken.har" in result.stderr
    for secret in _SECRETS:
        assert secret not in result.stdout
        assert secret not in result.stderr
    assert httpx_mock.get_requests() == []


def test_credentials_are_not_printed_when_the_server_refuses(httpx_mock: Any) -> None:
    """A refusal prints the server's code and message, never the request that was sent."""
    httpx_mock.add_response(
        url=_URL,
        method="POST",
        status_code=422,
        json={"detail": {"code": "contracts-check-request-invalid", "message": "a field is wrong"}},
    )

    result = runner.invoke(app, [*_BASE, str(_FIXTURES / "credentials.har")])

    assert result.exit_code == EXIT_USAGE
    for secret in _SECRETS:
        assert secret not in result.stdout
        assert secret not in result.stderr


#: The fixture's header credentials, masked on this machine unless --keep-credentials (RCC-7, #7672).
_HEADER_SECRETS = ("FIXTURE-BEARER-7396", "FIXTURE-COOKIE-7396", "FIXTURE-HEADER-KEY-7396", "FIXTURE-SET-COOKIE-7396")


def test_credential_headers_are_masked_before_they_are_sent(httpx_mock: Any) -> None:
    """A HAR's Authorization, Cookie, X-API-Key and Set-Cookie values never leave the machine;
    the scheme word and the cookie names do, so the server's security checks still read them."""
    httpx_mock.add_response(url=_URL, method="POST", json=_report("credentials"))

    result = runner.invoke(app, [*_BASE, str(_FIXTURES / "credentials.har")])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    sent = httpx_mock.get_requests()[0].content.decode("utf-8")
    for secret in _HEADER_SECRETS:
        assert secret not in sent
    exchange = json.loads(sent)["exchanges"]["exchanges"][0]
    request = {h["name"]: h["value"] for h in exchange["request"]["headers"]}
    assert request["Authorization"] == "Bearer redacted-token"
    assert request["Cookie"] == "session=redacted"
    assert request["X-API-Key"] == "redacted-credential"
    response = {h["name"]: h["value"] for h in exchange["response"]["headers"]}
    assert response["Set-Cookie"] == "session=redacted"
    assert response["Content-Type"] == "application/json"


def test_curl_credential_headers_are_masked_before_they_are_sent(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("passed"))

    result = runner.invoke(
        app,
        [*_BASE, "-"],
        input="curl -H 'Authorization: Bearer CURL-SECRET-7672' -H 'X-Api-Key: CURL-KEY-7672' https://api.example.com/v1/pets\n",
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = httpx_mock.get_requests()[0].content.decode("utf-8")
    assert "CURL-SECRET-7672" not in sent and "CURL-KEY-7672" not in sent
    assert "Bearer redacted-token" in sent


def test_keep_credentials_sends_the_headers_as_recorded(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_URL, method="POST", json=_report("credentials"))
    path = _FIXTURES / "credentials.har"

    result = runner.invoke(app, [*_BASE, str(path), "--keep-credentials"])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    assert _sent(httpx_mock)["exchanges"] == parse_exchange_input(path.read_bytes())
    for secret in _SECRETS:
        assert secret not in result.stdout


def test_help_says_what_is_uploaded() -> None:
    result = runner.invoke(app, ["contract", "check", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    assert "--keep-credentials" in result.stdout
    assert "What is uploaded" in result.stdout
