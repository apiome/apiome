"""``apiome schema test`` with the Contracts options — SCT-9.4 (#7479).

The answers in ``fixtures/schema_test_reports.json`` are those of the REST route for one ``Order`` schema:
a payload that failed (with an expired ignore rule), one that passed, and one that is not JSON. Since
SCT-9.10 (#7485) it also holds the route's answers for schemas that are not OpenAPI: an Avro type, a
Protobuf message, a GraphQL type with a scalar the projection cannot constrain, and a registry type. Since
SCT-9.12 (#7487) it holds two ``detect`` answers: one for an order, one for an empty object.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Optional
from xml.etree import ElementTree

import pytest
from pytest_httpx import HTTPXMock
from typer.testing import CliRunner

from apiome_cli.contract_check import is_bare_json
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SCHEMA_TEST_FAILED, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app

runner = CliRunner()

_REF = "project/shop/2.0.0/Order"
_SCHEMAS = "http://localhost:8000/v1/tenants/acme-corp/schemas"
_URL = f"{_SCHEMAS}/{_REF}/validate"
_ANSWERS = json.loads((Path(__file__).parent / "fixtures" / "schema_test_reports.json").read_text(encoding="utf-8"))
_PARTIAL = {"part": "body", "exchangePointer": "/x", "reason": "only the first 100 of 200 properties are listed"}


@pytest.fixture(autouse=True)
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A signed-in CLI."""
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


@pytest.fixture
def order(tmp_path: Path) -> Path:
    """A payload file."""
    path = tmp_path / "order one.json"
    path.write_text('{"id": 1}', encoding="utf-8")
    return path


def _answer(name: str, *, unchecked: Optional[list] = None) -> dict[str, Any]:
    """A recorded answer, optionally with parts that were not checked."""
    answer = copy.deepcopy(_ANSWERS[name])
    if unchecked is not None:
        answer["report"]["unchecked"] = unchecked
    return answer


def _run(*args: object, stdin: Optional[str] = None) -> Any:
    """Run ``schema test`` against the named schema."""
    return runner.invoke(app, ["schema", "test", "--schema", _REF, *map(str, args)], input=stdin)


def _sent(httpx_mock: HTTPXMock) -> dict[str, Any]:
    """The body of the last request."""
    return json.loads(httpx_mock.get_requests()[-1].content)


# ------------------------------------------------------------------------- the Contracts verdict


@pytest.mark.parametrize(
    ("options", "sent"),
    [
        (["--profile", "strict"], {"profile": "strict", "mode": "provider"}),
        (["--mode", "consumer"], {"profile": "balanced", "mode": "consumer"}),
        (["--fail-on-unchecked"], {"profile": "balanced", "mode": "provider"}),
        (
            ["--ignore", "payload.undeclared:a later ticket", "--ignore", "payload.format"],
            {
                "profile": "balanced",
                "mode": "provider",
                "ignore": [
                    {"code": "payload.undeclared", "reason": "a later ticket"},
                    {
                        "code": "payload.format",
                        "reason": "Ignored on the command line (apiome schema test --ignore).",
                    },
                ],
            },
        ),
    ],
)
def test_each_option_asks_for_a_report(
    httpx_mock: HTTPXMock, order: Path, options: list[str], sent: dict[str, Any]
) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("passed"))
    result = _run("--payload", order, *options)
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock) == {"instance_text": '{"id": 1}', "media_type": "application/json", **sent}


def test_a_failed_report_exits_6_and_lists_its_findings(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("failed"))
    result = _run("--payload", order, "--profile", "strict")
    assert result.exit_code == EXIT_SCHEMA_TEST_FAILED
    assert "profile strict, provider reading" in result.stdout
    assert 'error payload.schema expected number but got "12.50" at /total' in result.stdout
    assert "error payload.undeclared" in result.stdout
    assert "expired ignore rule (payload.undeclared, expired 2020-01-01): later" in result.stdout


def test_the_report_decides_where_it_differs_from_plain_validation(httpx_mock: HTTPXMock, order: Path) -> None:
    """An undeclared property is valid JSON Schema and an error under ``strict``."""
    answer = _answer("failed")
    answer["valid"], answer["findings"] = True, []
    httpx_mock.add_response(url=_URL, json=answer, is_reusable=True)
    assert _run("--payload", order).exit_code == EXIT_SCHEMA_TEST_FAILED
    result = runner.invoke(app, ["--json", "schema", "test", "--schema", _REF, "--payload", str(order), "--profile", "strict"])
    report = json.loads(result.stdout)
    assert report["profile"] == "strict" and report["mode"] == "provider"
    assert report["cases"][0]["valid"] is True and report["cases"][0]["status"] == "failed"
    assert report["cases"][0]["report"]["verdict"] == "failed"


def test_an_unchecked_payload_exits_1_with_or_without_the_flag(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("unchecked"), is_reusable=True)
    for options in (["--profile", "strict"], ["--fail-on-unchecked"]):
        result = _run("--payload", order, *options)
        assert result.exit_code == EXIT_ERROR
        assert "could not be checked: The instance text is not valid JSON" in result.stdout


def test_a_payload_checked_in_part_exits_1_only_with_the_flag(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("passed", unchecked=[_PARTIAL]), is_reusable=True)
    assert _run("--payload", order, "--profile", "strict").exit_code == EXIT_SUCCESS
    result = _run("--payload", order, "--profile", "strict", "--fail-on-unchecked")
    assert result.exit_code == EXIT_ERROR
    assert "passed, but not all of it could be checked: only the first 100" in result.stdout


def test_a_failure_beats_an_unchecked_part(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("failed", unchecked=[_PARTIAL]))
    assert _run("--payload", order, "--fail-on-unchecked").exit_code == EXIT_SCHEMA_TEST_FAILED


# ------------------------------------------------------------- schemas that are not OpenAPI (SCT-9.10)
def _other(httpx_mock: HTTPXMock, order: Path, name: str, reference: str, *options: str) -> Any:
    """Run one payload against a schema of another format, answered by a recorded answer."""
    httpx_mock.add_response(url=f"{_SCHEMAS}/{reference}/validate", json=_answer(name))
    return runner.invoke(app, ["schema", "test", "--schema", reference, "--payload", str(order), *options])


def test_an_avro_type_is_judged_by_its_own_schema(httpx_mock: HTTPXMock, order: Path) -> None:
    result = _other(httpx_mock, order, "avro_failed", "catalog/shop/2.0.0/Order", "--profile", "balanced")
    assert result.exit_code == EXIT_SCHEMA_TEST_FAILED
    assert "error payload.schema expected enum ['NEW', 'PAID'] but got 1 at /status" in result.stdout


def test_a_protobuf_convention_is_a_warning_under_balanced(httpx_mock: HTTPXMock, order: Path) -> None:
    reference = "catalog/shop/2.0.0/Order"
    httpx_mock.add_response(url=f"{_SCHEMAS}/{reference}/validate", json=_answer("protobuf_convention"))
    result = runner.invoke(app, ["--json", "schema", "test", "--schema", reference, "--payload", str(order), "--mode", "provider"])
    assert result.exit_code == EXIT_SUCCESS
    finding = json.loads(result.stdout)["cases"][0]["report"]["findings"][0]
    assert (finding["code"], finding["severity"]) == ("payload.convention", "warning")
    assert finding["message"].startswith("Protobuf: the payload at /status holds 7")


def test_a_schema_that_constrained_nothing_is_never_a_pass(httpx_mock: HTTPXMock, order: Path) -> None:
    """Plain validation says ``valid``; the report holds the payload back, and the run exits 1."""
    assert _ANSWERS["graphql_held_back"]["valid"] is True
    result = _other(httpx_mock, order, "graphql_held_back", "catalog/shop/2.0.0/Invoice", "--profile", "balanced")
    assert result.exit_code == EXIT_ERROR
    assert "could not be checked: GraphQL: These source scalar types have no JSON Schema equivalent" in result.stdout


def test_a_registry_type_is_judged(httpx_mock: HTTPXMock, order: Path) -> None:
    result = _other(httpx_mock, order, "registry_passed", "registry/acme/v1/order", "--profile", "strict")
    assert result.exit_code == EXIT_SUCCESS


def test_a_suite_keeps_its_expectations(httpx_mock: HTTPXMock, tmp_path: Path) -> None:
    (tmp_path / "bad.json").write_text("{}", encoding="utf-8")
    entry = {"path": "bad.json", "features": ["instance-payload"], "validity_class": "invalid"}
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"entries": [entry]}), encoding="utf-8")
    run = ("--suite", manifest, "--no-generate", "--profile", "strict", "--format", "sarif")
    httpx_mock.add_response(url=_URL, json=_answer("failed"))
    passed = _run(*run)
    assert passed.exit_code == EXIT_SUCCESS
    assert json.loads(passed.stdout)["runs"][0]["results"] == []
    httpx_mock.add_response(url=_URL, json=_answer("passed"))
    failed = _run(*run)
    assert failed.exit_code == EXIT_SCHEMA_TEST_FAILED
    assert [r["ruleId"] for r in json.loads(failed.stdout)["runs"][0]["results"]] == ["schema-test.verdict"]


# --------------------------------------------------------------------------- pointer and stdin


def test_pointer_goes_with_a_whole_version(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=f"{_SCHEMAS}/project/shop/2.0.0/validate", json=_answer("passed"))
    result = runner.invoke(
        app,
        ["schema", "test", "--schema", "project/shop/2.0.0", "--payload", str(order), "--pointer", "/components/schemas/X"],
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    body = _sent(httpx_mock)
    assert body["pointer"] == "/components/schemas/X" and "profile" not in body


@pytest.mark.parametrize(("text", "media"), [('{"id": 1}', "application/json"), (" <a/>", "application/xml")])
def test_stdin_is_a_payload(httpx_mock: HTTPXMock, text: str, media: str) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("passed"))
    result = _run("--payload", "-", stdin=text)
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock) == {"instance_text": text, "media_type": media}


# ---------------------------------------------------------------------------------- --spec-file


def _spec(tmp_path: Path) -> Path:
    """A spec file."""
    path = tmp_path / "shop.json"
    path.write_text('{"type": "object"}', encoding="utf-8")
    return path


@pytest.mark.parametrize(("name", "segment"), [("Order", "/Order"), ("a/b c#", "/a%2Fb%20c%23"), (None, "")])
def test_spec_file_is_sent_with_each_payload(
    httpx_mock: HTTPXMock, tmp_path: Path, order: Path, name: Optional[str], segment: str
) -> None:
    httpx_mock.add_response(url=f"{_SCHEMAS}/local{segment}/validate", json=_answer("passed"))
    named = ["--schema", name] if name else []
    result = runner.invoke(app, ["schema", "test", "--spec-file", str(_spec(tmp_path)), *named, "--payload", str(order)])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Schema test for local/shop.json" in result.stdout
    assert _sent(httpx_mock)["spec_document"] == {"name": "shop.json", "content": '{"type": "object"}'}


@pytest.mark.parametrize(("status", "code"), [(404, EXIT_USAGE), (422, EXIT_USAGE), (413, EXIT_ERROR), (429, EXIT_ERROR)])
def test_a_refused_spec_file(httpx_mock: HTTPXMock, tmp_path: Path, order: Path, status: int, code: int) -> None:
    detail = {"code": "contracts-check-refused", "message": "why"}
    httpx_mock.add_response(url=f"{_SCHEMAS}/local/validate", status_code=status, json={"detail": detail})
    result = runner.invoke(app, ["schema", "test", "--spec-file", str(_spec(tmp_path)), "--payload", str(order)])
    assert result.exit_code == code
    assert "why" in result.stderr


def test_a_suite_against_a_spec_file_generates_nothing(httpx_mock: HTTPXMock, tmp_path: Path, order: Path) -> None:
    suite = tmp_path / "suite"
    suite.mkdir()
    order.rename(suite / "a.json")
    httpx_mock.add_response(url=f"{_SCHEMAS}/local/validate", json=_answer("passed"))
    result = runner.invoke(app, ["schema", "test", "--spec-file", str(_spec(tmp_path)), "--suite", str(suite)])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert len(httpx_mock.get_requests()) == 1


# ------------------------------------------------------------------------------------- --detect (SCT-9.12)


def _detect(httpx_mock: HTTPXMock, order: Path, answer: dict[str, Any], *options: str, json_out: bool = False) -> Any:
    """Look for the schema of one payload in a whole version."""
    httpx_mock.add_response(url=f"{_SCHEMAS}/project/shop/2.0.0/validate", json=answer)
    args = [*(["--json"] if json_out else []), "schema", "test", "--schema", "project/shop/2.0.0", "--payload", str(order)]
    return runner.invoke(app, [*args, "--detect", *options])


def test_detect_lists_the_schemas_and_picks_none(httpx_mock: HTTPXMock, order: Path) -> None:
    result = _detect(httpx_mock, order, _answer("detected"))
    assert result.exit_code == EXIT_ERROR
    assert _sent(httpx_mock) == {
        "instance_text": '{"id": 1}',
        "media_type": "application/json",
        "profile": "balanced",
        "mode": "provider",
        "detect": True,
    }
    assert "Schema test for project/shop/2.0.0 — no schema named, so nothing was checked" in result.stdout
    assert "the payload fits 'Order'" in result.stdout
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()[:2] in ("1.", "2.", "3.", "4.")]
    assert lines == [
        "1. Order [likely] — passed, declares 2 of 2 properties (--schema Order)",
        "2. OrderPatch — passed, declares 1 of 2 properties (--schema OrderPatch)",
        "3. Customer — 1 error, declares 0 of 2 properties (--schema Customer)",
        "4. Metadata [accepts nearly anything] — passed, declares 0 of 2 properties (--schema Metadata)",
    ]


def test_detect_says_how_to_name_each_schema_and_how_many_it_left_out(httpx_mock: HTTPXMock, order: Path) -> None:
    answer = _answer("detected")
    answer["suggestions"]["tried"] = 1200
    listed = answer["suggestions"]["schemas"]
    listed[0]["ref"], listed[1]["ref"], listed[2]["ref"] = "project/shop/2.0.0/Order", None, "local"
    result = _detect(httpx_mock, order, answer, "--profile", "strict")
    assert "(--schema project/shop/2.0.0/Order)" in result.stdout
    assert "(--pointer /components/schemas/OrderPatch)" in result.stdout
    assert "(leave out --schema)" in result.stdout
    assert "and 1,196 more" in result.stdout
    assert _sent(httpx_mock)["profile"] == "strict"


def test_detect_is_confident_of_nothing_for_an_empty_object(httpx_mock: HTTPXMock, order: Path) -> None:
    result = _detect(httpx_mock, order, _answer("detected_nothing"))
    assert result.exit_code == EXIT_ERROR
    assert "none clearly fits this payload" in result.stdout and "[likely]" not in result.stdout


def test_detect_is_in_the_json_and_in_every_format(httpx_mock: HTTPXMock, order: Path) -> None:
    case = json.loads(_detect(httpx_mock, order, _answer("detected"), json_out=True).stdout)["cases"][0]
    assert case["status"] == "error" and case["suggestions"]["schemas"][0]["name"] == "Order"
    assert "- 1. Order [likely]" in _detect(httpx_mock, order, _answer("detected"), "--format", "md").stdout
    junit = ElementTree.fromstring(_detect(httpx_mock, order, _answer("detected"), "--format", "junit").stdout)
    assert "1. Order [likely]" in str(junit.findtext(".//error"))


def test_detect_in_a_spec_file_names_no_schema(httpx_mock: HTTPXMock, tmp_path: Path, order: Path) -> None:
    httpx_mock.add_response(url=f"{_SCHEMAS}/local/validate", json=_answer("detected"))
    result = runner.invoke(app, ["schema", "test", "--spec-file", str(_spec(tmp_path)), "--payload", str(order), "--detect"])
    assert result.exit_code == EXIT_ERROR and "1. Order [likely]" in result.stdout
    assert _sent(httpx_mock)["detect"] is True and "spec_document" in _sent(httpx_mock)


@pytest.mark.parametrize(("status", "code"), [(400, EXIT_USAGE), (422, EXIT_USAGE), (413, EXIT_ERROR), (429, EXIT_ERROR)])
def test_a_refused_detect(httpx_mock: HTTPXMock, order: Path, status: int, code: int) -> None:
    detail = {"code": "contracts-check-over-time-budget", "message": "not tried against all 1,000 schemas"}
    httpx_mock.add_response(url=f"{_SCHEMAS}/project/shop/2.0.0/validate", status_code=status, json={"detail": detail})
    args = ["schema", "test", "--schema", "project/shop/2.0.0", "--payload", str(order), "--detect"]
    result = runner.invoke(app, args)
    assert result.exit_code == code and "not tried against all" in result.stderr


# ------------------------------------------------------------------------------------- --format


def test_markdown_takes_the_place_of_the_summary(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("failed"))
    result = _run("--payload", order, "--profile", "strict", "--format", "md")
    assert result.exit_code == EXIT_SCHEMA_TEST_FAILED
    assert result.stdout.startswith("## Schema test: failed\n")
    assert "**Profile:** strict" in result.stdout
    assert '| error | `payload.schema` | `/total` | expected number but got "12.50" at /total |' in result.stdout


def test_sarif_names_the_payload_file(httpx_mock: HTTPXMock, order: Path, tmp_path: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("failed"))
    out = tmp_path / "run.sarif"
    result = _run("--payload", order, "--profile", "strict", "--format", "sarif", "--out", out)
    assert f"wrote sarif report to {out}" in result.stdout.replace("\n", "")
    (run,) = json.loads(out.read_text(encoding="utf-8"))["runs"]
    assert [item["ruleId"] for item in run["results"]] == ["payload.schema", "payload.undeclared", "payload.schema"]
    uri = run["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
    assert uri.endswith("order%20one.json")
    assert {rule["id"] for rule in run["tool"]["driver"]["rules"]} == {"payload.schema", "payload.undeclared"}


def test_formats_render_plain_validation_too(httpx_mock: HTTPXMock, order: Path) -> None:
    answer = _answer("failed")
    del answer["report"]
    httpx_mock.add_response(url=_URL, json=answer, is_reusable=True)
    assert "| error | `type` | `/total` |" in _run("--payload", order, "--format", "md").stdout
    sarif = json.loads(_run("--payload", order, "--format", "sarif").stdout)
    assert [item["ruleId"] for item in sarif["runs"][0]["results"]] == ["required", "type"]
    assert "profile" not in _sent(httpx_mock)


def test_an_unchecked_case_is_in_every_format(httpx_mock: HTTPXMock, order: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("unchecked"), is_reusable=True)
    assert "### Could not be checked" in _run("--payload", order, "--profile", "strict", "--format", "md").stdout
    sarif = json.loads(_run("--payload", order, "--profile", "strict", "--format", "sarif").stdout)
    assert [item["ruleId"] for item in sarif["runs"][0]["results"]] == ["schema-test.unchecked"]
    junit = _run("--payload", order, "--profile", "strict", "--format", "junit").stdout
    assert ElementTree.fromstring(junit).get("errors") == "1"


def test_junit_lists_the_findings_of_the_report(httpx_mock: HTTPXMock, order: Path, tmp_path: Path) -> None:
    httpx_mock.add_response(url=_URL, json=_answer("failed"))
    out = tmp_path / "junit.xml"
    _run("--payload", order, "--profile", "strict", "--junit", out)
    failure = ElementTree.parse(out).getroot().find(".//failure")
    assert failure is not None and "error payload.undeclared" in str(failure.text)


# ------------------------------------------------------------------------------- refused options


@pytest.mark.parametrize(
    "args",
    [
        ["--payload", "FILE"],
        ["--schema", _REF, "--payload", "FILE", "--profile", "loose"],
        ["--schema", _REF, "--payload", "FILE", "--mode", "reader"],
        ["--schema", _REF, "--payload", "FILE", "--ignore", ":no code"],
        ["--schema", _REF, "--payload", "FILE", "--format", "html"],
        ["--schema", _REF, "--payload", "FILE", "--out", "x.md"],
        ["--schema", _REF, "--payload", "FILE", "--format", "md", "--junit", "-"],
        ["--schema", _REF, "--payload", "FILE", "--pointer", "/a", "--generate"],
        ["--schema", _REF, "--payload", "-", "--payload", "-"],
        ["--schema", _REF, "--generate", "--profile", "strict"],
        ["--schema", _REF, "--generate", "--fail-on-unchecked"],
        ["--schema", "Order", "--spec-file", "FILE", "--payload", "FILE", "--generate"],
        ["--schema", "Order", "--spec-file", "FILE", "--payload", "FILE", "--pointer", "/a"],
        ["--schema", "Order", "--spec-file", "missing.yaml", "--payload", "FILE"],
        ["--schema", _REF, "--detect"],
        ["--schema", _REF, "--payload", "FILE", "--detect", "--generate"],
        ["--schema", _REF, "--payload", "FILE", "--detect", "--suite", "FILE"],
        ["--schema", _REF, "--payload", "FILE", "--detect", "--pointer", "/a"],
        ["--schema", "Order", "--spec-file", "FILE", "--payload", "FILE", "--detect"],
    ],
)
def test_options_that_cannot_be_used_exit_2_before_anything_is_sent(
    httpx_mock: HTTPXMock, order: Path, args: list[str]
) -> None:
    result = runner.invoke(app, ["schema", "test", *[str(order) if arg == "FILE" else arg for arg in args]])
    assert result.exit_code == EXIT_USAGE, result.output
    assert httpx_mock.get_requests() == []


def test_json_and_format_need_out(httpx_mock: HTTPXMock, order: Path) -> None:
    result = runner.invoke(app, ["--json", "schema", "test", "--schema", _REF, "--payload", str(order), "--format", "md"])
    assert result.exit_code == EXIT_USAGE


# --------------------------------------------------------------- the pointer from contract check


@pytest.mark.parametrize("text", ['{"id": 1}', '[{"id": 1}]', "42", '"text"', "null"])
def test_contract_check_points_a_bare_payload_here(tmp_path: Path, text: str) -> None:
    path = tmp_path / "order one.json"
    path.write_text(text, encoding="utf-8")
    result = runner.invoke(app, ["contract", "check", str(path), "--project", "shop", "--version", "2.0.0"])
    assert result.exit_code == EXIT_USAGE
    assert "apiome schema test --schema project/PROJECT/VERSION/SCHEMA --payload '" in result.stderr


@pytest.mark.parametrize("text", ['{"request": 1}', '{"exchanges": {}}', "{ not json", "nonsense"])
def test_contract_check_does_not_for_a_broken_exchange(tmp_path: Path, text: str) -> None:
    path = tmp_path / "exchange.json"
    path.write_text(text, encoding="utf-8")
    result = runner.invoke(app, ["contract", "check", str(path), "--project", "shop", "--version", "2.0.0"])
    assert result.exit_code == EXIT_USAGE
    assert "apiome schema test" not in result.stderr


def test_contract_check_help_names_the_command() -> None:
    assert "apiome schema test" in runner.invoke(app, ["contract", "check", "--help"]).stdout


def test_a_har_is_not_a_bare_payload() -> None:
    assert is_bare_json(b'{"log": {}}') is False
