"""Tests for ``apiome contract test`` — SCT-5.2 (#7397).

The CLI checks nothing itself. What is asserted here is what it adds around the check routes and
the stored runs:

* every contract file of a suite is read locally (``$file`` cases included) and checked with one
  ``POST …/contracts/check`` per file (and one ``…/check-trace`` per trace case), against the
  version its policy names or ``--version``, with its own profile or ``--profile`` (SCT-5.5);
* ``--tag`` / ``--case`` choose cases, disabled cases are counted, not sent;
* one summary for the suite; a failing case names its file, its case and its finding;
* ``--junit`` writes test names that are the same on every run;
* ``--contract`` / ``--all`` start stored runs (trigger ``cli``) and wait for them;
* ``--record`` starts a run of the saved contract with the file's project and name;
* exit codes: ``0`` passed, ``9`` failed, ``8`` unchecked with ``--fail-on-unchecked``, ``1`` could
  not run, ``2`` usage / input / credentials.

REST answers are built from the request by small callbacks (a case whose name contains ``fail``
fails, ``unchecked`` is unchecked), the shape of the server's check report.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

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

_BASE = "http://localhost:8000/v1/tenants/acme-corp/contracts"
_CHECK = f"{_BASE}/check"
_TRACE = f"{_BASE}/check-trace"

_FINDING = {
    "code": "response.body.schema",
    "severity": "error",
    "part": "body",
    "exchangePointer": "/response/body/json/id",
    "message": "the response body at /id does not satisfy its schema (type)",
    "expected": "integer",
    "actual": "two",
    "keyword": "type",
}


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")
    for name in ("GITHUB_SHA", "GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "CI_JOB_URL", "BUILD_URL"):
        monkeypatch.delenv(name, raising=False)


# ------------------------------------------------------------------------------------------ helpers


#: What a schema case that does not fit reports.
_PAYLOAD_FINDING = {
    "code": "payload.schema",
    "severity": "error",
    "message": "the payload at /id does not satisfy its schema",
    "exchangePointer": "/id",
    "specPointer": "/components/schemas/Order/properties/id",
}


def _case(name: str, *, tags: tuple[str, ...] = (), enabled: bool = True) -> str:
    """One inline case as YAML."""
    extra = f"    tags: [{', '.join(tags)}]\n" if tags else ""
    extra += "    enabled: false\n" if not enabled else ""
    return (
        f"  - name: {name}\n{extra}"
        "    request: {method: GET, path: /pets/1}\n"
        "    response: {status: 200}\n"
    )


def _contract(path: Path, name: str, cases: list[str], *, policy: str = "latest-published", extra: str = "") -> Path:
    """Write a contract file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"format: apiome.contract/v1\nname: {name}\nproject: petstore\nversionPolicy: {policy}\n{extra}cases:\n"
        + "".join(cases),
        encoding="utf-8",
    )
    return path


def _suite(root: Path, *, contracts: int = 3, cases: int = 20, failing: tuple[str, ...] = ()) -> Path:
    """A suite of ``contracts`` files of ``cases`` cases each; names in ``failing`` fail."""
    for c in range(contracts):
        names = [f"case-{c}-{n:02d}" for n in range(cases)]
        names = [f"{name} fail" if name in failing else name for name in names]
        _contract(root / f"c{c}.contract.yaml", f"Contract {c}", [_case(name) for name in names])
    return root


def _check_answer(request: httpx.Request) -> httpx.Response:
    """A check report built from the request: ``fail`` in a name fails, ``unchecked`` is unchecked."""
    body = json.loads(request.content)
    entries = []
    for index, exchange in enumerate((body.get("exchanges") or {}).get("exchanges", [])):
        name = exchange.get("name") or ""
        verdict = "failed" if "fail" in name else "unchecked" if "unchecked" in name else "passed"
        entries.append(
            {
                "index": index,
                "name": name,
                "verdict": verdict,
                "findings": [_FINDING] if verdict == "failed" else [],
                "unchecked": [{"part": "body", "reason": "No schema for this media type."}]
                if verdict == "unchecked"
                else [],
                "resolution": {"operation": {"method": "GET", "path": "/pets/{petId}", "operationId": "getPet"}},
            }
        )
    for payload in body.get("payloads", []):
        failed = "fail" in payload["name"]
        entries.append(
            {
                "index": len(entries),
                "name": payload["name"],
                "kind": "schema",
                "target": {"name": payload["schema"], "pointer": f"/components/schemas/{payload['schema']}"},
                "verdict": "failed" if failed else "passed",
                "findings": [_PAYLOAD_FINDING] if failed else [],
            }
        )
    verdicts = {entry["verdict"] for entry in entries}
    return httpx.Response(
        200,
        json={
            "format": "apiome.contract.check-report/v1",
            "spec": {"ref": body["spec"], "versionLabel": "1.0.0"},
            "verdict": "failed" if "failed" in verdicts else "unchecked" if "unchecked" in verdicts else "passed",
            "exchanges": entries,
        },
    )


def _sent(httpx_mock: Any, url: str) -> list[dict[str, Any]]:
    """The JSON bodies sent to ``url``."""
    return [json.loads(r.content) for r in httpx_mock.get_requests() if str(r.url) == url]


def _run(number: int, *, state: str = "complete", verdict: str | None = "passed") -> dict[str, Any]:
    """A stored run."""
    return {
        "number": number,
        "state": state,
        "verdict": verdict if state == "complete" else None,
        "revision_number": 2,
        "spec_ref": "project/petstore/latest-published",
        "version_label": "1.0.0",
        "trigger": "cli",
        "counts": {"passed": 1, "failed": 0},
        "case_count": 2,
        "cases_done": 1 if state == "running" else 2,
        "error": "the version was deleted" if state == "error" else None,
    }


# ------------------------------------------------------------------------------- contract files


def test_a_suite_of_three_contracts_of_twenty_cases_has_one_summary_and_stable_junit(
    httpx_mock: Any, tmp_path: Path
) -> None:
    """The acceptance suite: 3 contracts × 20 cases, one request per contract, one summary, and
    a JUnit file that is byte-identical on a second run."""
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    suite = _suite(Path("contracts"))

    first = runner.invoke(app, ["contract", "test", str(suite), "--junit", "first.xml"])
    second = runner.invoke(app, ["contract", "test", str(suite), "--junit", "second.xml"])

    assert first.exit_code == EXIT_SUCCESS, first.output
    assert second.exit_code == EXIT_SUCCESS, second.output
    assert len(_sent(httpx_mock, _CHECK)) == 6
    assert first.output.count("Summary:") == 1
    assert "Summary: 3 contracts · 60 cases: 60 passed · 0 failed · 0 unchecked" in first.output
    junit = Path("first.xml").read_text(encoding="utf-8")
    assert junit == Path("second.xml").read_text(encoding="utf-8")
    assert junit.count("<testcase ") == 60
    assert 'classname="contracts/c0.contract.yaml" name="#1 case-0-00"' in junit
    assert 'tests="60" failures="0" errors="0" skipped="0"' in junit


def test_each_file_is_checked_against_its_policy_with_its_settings(httpx_mock: Any) -> None:
    """The request carries the file's version policy, profile, mode and ignore rules; the cases
    are named and carry no ``tags`` / ``enabled``."""
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(
        Path("s/pinned.contract.yaml"),
        "Pinned",
        [_case("one", tags=("smoke",))],
        policy="pinned:2.0.0",
        extra="profile: strict\nmode: consumer\nignore:\n  - code: response.header.undeclared\n    reason: gateway\n",
    )
    _contract(Path("s/every.contract.yaml"), "Every", [_case("two")], policy="every-version")
    _contract(Path("s/latest.contract.yaml"), "Latest", [_case("three")])

    result = runner.invoke(app, ["contract", "test", "s"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = {body["spec"]: body for body in _sent(httpx_mock, _CHECK)}
    assert set(sent) == {"project/petstore/2.0.0", "project/petstore/latest", "project/petstore/latest-published"}
    pinned = sent["project/petstore/2.0.0"]
    assert pinned["profile"] == "strict" and pinned["mode"] == "consumer"
    assert pinned["ignore"] == [{"code": "response.header.undeclared", "reason": "gateway"}]
    exchange = pinned["exchanges"]["exchanges"][0]
    assert exchange["name"] == "one" and "tags" not in exchange and "enabled" not in exchange


def test_version_overrides_every_policy(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")], policy="pinned:2.0.0")

    result = runner.invoke(app, ["contract", "test", "s", "--version", "2.1.0-draft"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, _CHECK)[0]["spec"] == "project/petstore/2.1.0-draft"


def test_profile_overrides_every_contracts_own(httpx_mock: Any) -> None:
    """``--profile`` (SCT-5.5) replaces each file's ``profile`` in what is sent, like ``--version``."""
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")], extra="profile: lenient\n")
    _contract(Path("s/b.contract.yaml"), "B", [_case("one")])

    result = runner.invoke(app, ["contract", "test", "s", "--profile", "strict"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert [body["profile"] for body in _sent(httpx_mock, _CHECK)] == ["strict", "strict"]


def test_without_profile_each_contract_keeps_its_own(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")], extra="profile: lenient\n")

    result = runner.invoke(app, ["contract", "test", "s"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, _CHECK)[0]["profile"] == "lenient"


def test_a_failing_case_names_file_case_and_finding_and_exits_9(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    suite = _suite(Path("contracts"), contracts=2, cases=3, failing=("case-1-02",))

    result = runner.invoke(app, ["contract", "test", str(suite), "--junit", "out.xml"])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    assert (
        "contracts/c1.contract.yaml › #3 case-1-02 fail › response.body.schema: "
        'expected integer but got "two" at /response/body/json/id'
    ) in result.output
    assert "contracts/c1.contract.yaml — Contract 1 against project/petstore/latest-published (version 1.0.0): failed" in result.output
    junit = Path("out.xml").read_text(encoding="utf-8")
    assert '<failure message="response.body.schema: expected integer but got &quot;two&quot;' in junit
    assert 'failures="1"' in junit


def test_file_cases_are_read_locally_and_disabled_cases_are_counted_not_sent(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    Path("s/cases").mkdir(parents=True)
    Path("s/cases/two.http").write_text(
        "GET /pets/2 HTTP/1.1\r\nHost: api.example.com\r\n\r\n", encoding="utf-8"
    )
    _contract(
        Path("s/a.contract.yaml"),
        "A",
        [_case("one"), "  - $file: cases/two.http\n    name: from a file\n", _case("off", enabled=False)],
    )

    result = runner.invoke(app, ["contract", "test", "s"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    exchanges = _sent(httpx_mock, _CHECK)[0]["exchanges"]["exchanges"]
    assert [exchange["name"] for exchange in exchanges] == ["one", "from a file"]
    assert exchanges[1]["request"]["method"] == "GET"
    assert "[disabled] #3 off" in result.output
    assert "1 disabled" in result.output


def test_tag_and_case_choose_cases(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(
        Path("s/a.contract.yaml"),
        "A",
        [_case("one", tags=("smoke",)), _case("two", tags=("slow",)), _case("three", tags=("smoke",))],
    )

    tagged = runner.invoke(app, ["contract", "test", "s", "--tag", "smoke"])
    named = runner.invoke(app, ["contract", "test", "s", "--tag", "smoke", "--case", "three"])

    assert tagged.exit_code == EXIT_SUCCESS, tagged.output
    assert named.exit_code == EXIT_SUCCESS, named.output
    batches = [[e["name"] for e in body["exchanges"]["exchanges"]] for body in _sent(httpx_mock, _CHECK)]
    assert batches == [["one", "three"], ["three"]]
    # The JUnit name keeps the case's place in the contract, whatever the filter.
    assert "#3 three" in named.output


def test_a_case_name_that_matches_nothing_is_a_usage_error(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True, is_optional=True)
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")])

    result = runner.invoke(app, ["contract", "test", "s", "--case", "nope"])

    assert result.exit_code == EXIT_USAGE
    assert "--case matched no case: nope" in result.output


def test_a_trace_case_is_checked_with_check_trace(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    httpx_mock.add_response(
        url=_TRACE,
        method="POST",
        json={
            "verdict": "failed",
            "spec": {"versionLabel": "1.0.0"},
            "steps": [{"findings": [{**_FINDING, "code": "workflow.criteria.failed", "step": "createCart"}]}],
            "order": {"findings": [], "unchecked": []},
        },
    )
    trace_case = (
        "  - name: Checkout flow\n    kind: trace\n    trace:\n"
        "      format: apiome.contract.trace/v1\n"
        "      workflow: {id: checkout, revision: project/flows/1.0.0}\n"
        "      steps:\n        - {request: {method: POST, path: /carts}, response: {status: 503}}\n"
    )
    _contract(Path("s/a.contract.yaml"), "A", [_case("one"), trace_case])

    result = runner.invoke(app, ["contract", "test", "s"])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    body = _sent(httpx_mock, _TRACE)[0]
    assert body["workflow"] == "project/flows/1.0.0"
    assert body["spec"] == "project/petstore/latest-published"
    assert body["trace"]["workflow"]["id"] == "checkout"
    assert "#2 Checkout flow › workflow.criteria.failed: step createCart:" in result.output
    assert len(_sent(httpx_mock, _CHECK)[0]["exchanges"]["exchanges"]) == 1


def _schema_case(name: str, extra: str = "    body: {json: {id: 1}}\n") -> str:
    """A schema case of a contract file."""
    return f"  - name: {name}\n    kind: schema\n    schema: Order\n{extra}"


def test_schema_cases_are_sent_as_payloads_in_the_same_check(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    Path("s/payloads").mkdir(parents=True)
    Path("s/payloads/order.json").write_text('{"id": "x"}', encoding="utf-8")
    from_file = "    expect: invalid\n    tags: [neg]\n    file: payloads/order.json\n"
    cases = [_schema_case("fits"), _case("one"), _schema_case("order fail", from_file)]
    _contract(Path("s/a.contract.yaml"), "A", [*cases, _schema_case("off", "    enabled: false\n    body: {json: 1}\n")])

    result = runner.invoke(app, ["contract", "test", "s", "--junit", "out.xml"])

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    (body,) = _sent(httpx_mock, _CHECK)
    assert [exchange["name"] for exchange in body["exchanges"]["exchanges"]] == ["one"]
    assert body["payloads"] == [
        {"name": "fits", "schema": "Order", "body": {"json": {"id": 1}}, "expect": "valid"},
        {"name": "order fail", "schema": "Order", "body": {"json": {"id": "x"}}, "expect": "invalid"},
    ]
    assert "[passed] #1 fits — schema Order" in result.output
    assert "[passed] #2 one — GET /pets/{petId}" in result.output
    assert "#3 order fail › payload.schema:" in result.output
    junit = Path("out.xml").read_text(encoding="utf-8")
    names = [f'name="#{number} {name}"' for number, name in enumerate(("fits", "one", "order fail", "off"), start=1)]
    positions = [junit.index(name) for name in names]
    assert positions == sorted(positions)


def test_schema_cases_alone_send_no_exchanges_and_a_spec_file_replaces_the_version(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=_CHECK, method="POST", json={"exchanges": [{"kind": "schema", "name": "fits", "verdict": "passed"}]}
    )
    _contract(Path("s/a.contract.yaml"), "A", [_schema_case("fits")])
    Path("openapi.yaml").write_text("openapi: 3.1.0\ninfo: {title: A, version: '1'}\npaths: {}\n", encoding="utf-8")

    result = runner.invoke(app, ["--json", "contract", "test", "s", "--spec", "openapi.yaml"])

    assert result.exit_code == 0, result.output
    (body,) = _sent(httpx_mock, _CHECK)
    assert "exchanges" not in body and "spec" not in body
    assert body["spec_document"]["name"] == "openapi.yaml" and len(body["payloads"]) == 1
    case = json.loads(result.output)["contracts"][0]["cases"][0]
    assert (case["kind"], case["test"], case["verdict"]) == ("schema", "#1 fits", "passed")


def test_unchecked_exits_8_only_with_fail_on_unchecked(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(Path("s/a.contract.yaml"), "A", [_case("one unchecked")])

    plain = runner.invoke(app, ["contract", "test", "s"])
    strict = runner.invoke(app, ["contract", "test", "s", "--fail-on-unchecked"])

    assert plain.exit_code == EXIT_SUCCESS, plain.output
    assert strict.exit_code == EXIT_CONTRACT_UNCHECKED, strict.output
    assert "body: No schema for this media type." in plain.output


def test_json_and_markdown(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    _contract(Path("s/a.contract.yaml"), "A | pipes", [_case("one"), _case("two fail")])

    as_json = runner.invoke(app, ["contract", "test", "s", "--json"])
    as_md = runner.invoke(app, ["contract", "test", "s", "--format", "md"])

    assert as_json.exit_code == EXIT_CONTRACT_FAILED
    report = json.loads(as_json.stdout)
    assert report["format"] == "apiome.contract.test-report/v1"
    assert report["summary"] == {
        "contracts": 1,
        "cases": 2,
        "byVerdict": {"passed": 1, "failed": 1, "unchecked": 0},
        "disabled": 0,
        "errors": 0,
    }
    assert report["contracts"][0]["cases"][1]["test"] == "#2 two fail"
    assert report["contracts"][0]["cases"][1]["findings"][0]["code"] == "response.body.schema"
    assert as_md.exit_code == EXIT_CONTRACT_FAILED
    assert as_md.stdout.startswith("### Contract tests: failed\n")
    assert "| `s/a.contract.yaml` A \\| pipes | 1.0.0 | **failed** | 1 | 1 | 0 | 0 |" in as_md.stdout
    assert "**Failures**" in as_md.stdout


def test_a_refused_contract_is_reported_and_the_suite_goes_on(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=_CHECK, method="POST", status_code=503, json={"detail": {"code": "busy", "message": "Try later."}}
    )
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST")
    _suite(Path("s"), contracts=2, cases=1)

    result = runner.invoke(app, ["contract", "test", "s", "--junit", "out.xml"])

    assert result.exit_code == EXIT_ERROR, result.output
    assert "could not run: HTTP 503 [busy] Try later." in result.output
    assert "s/c1.contract.yaml — Contract 1 against project/petstore/latest-published (version 1.0.0): passed" in result.output
    assert '<error message="HTTP 503 [busy] Try later." type="could-not-run"' in Path("out.xml").read_text()


def test_a_rejected_credential_stops_the_suite(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_CHECK, method="POST", status_code=401, json={"detail": "Invalid API key"})
    _suite(Path("s"), contracts=2, cases=1)

    result = runner.invoke(app, ["contract", "test", "s"])

    assert result.exit_code == EXIT_USAGE
    assert "HTTP 401: Invalid API key" in result.output
    assert len(httpx_mock.get_requests()) == 1


def test_an_invalid_file_is_named_before_anything_is_sent(httpx_mock: Any) -> None:
    Path("s").mkdir()
    Path("s/bad.contract.yaml").write_text(
        "format: apiome.contract/v1\nname: Bad\nproject: p\ncases:\n  - reqest: {}\n", encoding="utf-8"
    )

    result = runner.invoke(app, ["contract", "test", "s"])

    assert result.exit_code == EXIT_USAGE
    assert "s/bad.contract.yaml at /cases/0/reqest" in result.output
    assert httpx_mock.get_requests() == []


def test_no_contract_files_is_a_usage_error() -> None:
    Path("empty").mkdir()
    result = runner.invoke(app, ["contract", "test", "empty"])
    assert result.exit_code == EXIT_USAGE
    assert "No contract files" in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["s", "--contract", "pets"],
        ["--contract", "pets", "--all", "--project", "p"],
        ["--all"],
        ["--project", "p"],
        ["--contract", "pets", "--record"],
        ["s", "--json", "--format", "md"],
        ["s", "--format", "html"],
        ["s", "--profile", "loose"],
        ["s", "--live", "staging"],  # live mode runs saved contracts
        ["--contract", "pets", "--allow-mutating"],  # the opt-in goes with --live
        ["--contract", "pets", "--live", " "],
    ],
)
def test_option_conflicts_are_usage_errors(args: list[str]) -> None:
    result = runner.invoke(app, ["contract", "test", *args])
    assert result.exit_code == EXIT_USAGE, result.output


# --------------------------------------------------------------------------------------- record


def _saved_file(cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {"format": "apiome.contract/v1", "name": "A", "project": "petstore", "cases": cases}


def test_record_starts_a_cli_run_of_the_matching_saved_contract(
    httpx_mock: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--record`` finds the saved contract by project and name and starts a run with trigger
    ``cli`` carrying the commit and the build URL; the run is then in the API."""
    monkeypatch.setenv("GITHUB_SHA", "1a2b3c")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/shop")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST")
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&q=A&limit=100",
        json={"items": [{"slug": "a", "name": "A"}, {"slug": "ab", "name": "AB"}], "next_cursor": None},
    )
    case = {"name": "one", "request": {"method": "GET", "path": "/pets/1"}, "response": {"status": 200}}
    httpx_mock.add_response(url=f"{_BASE}/a/file?format=json", json=_saved_file([case]))
    httpx_mock.add_response(url=f"{_BASE}/a/runs", method="POST", status_code=201, json=_run(7))
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")])

    result = runner.invoke(app, ["contract", "test", "s", "--record"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    body = _sent(httpx_mock, f"{_BASE}/a/runs")[0]
    assert body == {
        "trigger": "cli",
        "message": "apiome contract test · s/a.contract.yaml · commit 1a2b3c · build https://github.com/acme/shop/actions/runs/42",
    }
    assert "recorded as run #7 of a (complete)" in result.output
    assert "differ" not in result.output


def test_record_warns_when_the_saved_contract_differs_or_is_missing(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST", is_reusable=True)
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&q=A&limit=100", json={"items": [{"slug": "a", "name": "A"}]}
    )
    httpx_mock.add_response(url=f"{_BASE}/a/file?format=json", json=_saved_file([]))
    httpx_mock.add_response(url=f"{_BASE}/a/runs", method="POST", status_code=201, json=_run(3))
    httpx_mock.add_response(url=f"{_BASE}?project=petstore&q=B&limit=100", json={"items": []})
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")])
    _contract(Path("s/b.contract.yaml"), "B", [_case("one")])

    result = runner.invoke(app, ["contract", "test", "s", "--record", "--version", "2.0.0", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, f"{_BASE}/a/runs")[0]["version"] == "2.0.0"
    assert "the saved contract's cases differ from s/a.contract.yaml" in result.output
    assert "not recorded: no saved contract in project petstore named 'B'" in result.output


def test_a_refused_record_fails_an_otherwise_passing_suite(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST")
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&q=A&limit=100", json={"items": [{"slug": "a", "name": "A"}]}
    )
    httpx_mock.add_response(url=f"{_BASE}/a/file?format=json", json=_saved_file([]))
    httpx_mock.add_response(
        url=f"{_BASE}/a/runs",
        method="POST",
        status_code=404,
        json={"detail": {"code": "contracts-run-version-not-found", "message": "No version 9."}},
    )
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")])

    result = runner.invoke(app, ["contract", "test", "s", "--record", "--commit", "abc"])

    assert result.exit_code == EXIT_USAGE, result.output
    assert "recording failed: HTTP 404 [contracts-run-version-not-found]" in result.output


def test_record_sends_profile_and_ignores_a_profile_drift(httpx_mock: Any) -> None:
    """With ``--profile`` the stored run uses it, so a saved profile that differs is no drift."""
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST")
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&q=A&limit=100", json={"items": [{"slug": "a", "name": "A"}]}
    )
    case = {"name": "one", "request": {"method": "GET", "path": "/pets/1"}, "response": {"status": 200}}
    httpx_mock.add_response(url=f"{_BASE}/a/file?format=json", json=_saved_file([case]))
    httpx_mock.add_response(url=f"{_BASE}/a/runs", method="POST", status_code=201, json=_run(5))
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")], extra="profile: lenient\n")

    result = runner.invoke(app, ["contract", "test", "s", "--record", "--profile", "strict", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, f"{_BASE}/a/runs")[0]["profile"] == "strict"
    assert "differ" not in result.output


def test_record_without_profile_reports_a_profile_drift(httpx_mock: Any) -> None:
    httpx_mock.add_callback(_check_answer, url=_CHECK, method="POST")
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&q=A&limit=100", json={"items": [{"slug": "a", "name": "A"}]}
    )
    case = {"name": "one", "request": {"method": "GET", "path": "/pets/1"}, "response": {"status": 200}}
    httpx_mock.add_response(url=f"{_BASE}/a/file?format=json", json=_saved_file([case]))
    httpx_mock.add_response(url=f"{_BASE}/a/runs", method="POST", status_code=201, json=_run(5))
    _contract(Path("s/a.contract.yaml"), "A", [_case("one")], extra="profile: lenient\n")

    result = runner.invoke(app, ["contract", "test", "s", "--record", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "profile" not in _sent(httpx_mock, f"{_BASE}/a/runs")[0]
    assert "the saved contract's profile differ" in result.output


# ---------------------------------------------------------------------------------------- saved


def _detail(run: dict[str, Any], *entries: dict[str, Any]) -> dict[str, Any]:
    return {"run": run, "report": {"contract": {"slug": "pets", "name": "Pets"}, "exchanges": list(entries)}}


def test_a_saved_contract_runs_on_the_server_and_is_waited_for(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=202, json=_run(4, state="running"))
    httpx_mock.add_response(url=f"{_BASE}/pets/runs/4", json=_detail(_run(4, state="running")))
    httpx_mock.add_response(
        url=f"{_BASE}/pets/runs/4",
        json=_detail(
            _run(4, verdict="failed"),
            {"name": "one", "verdict": "passed"},
            {"name": "two", "verdict": "failed", "findings": [_FINDING]},
        ),
    )

    result = runner.invoke(
        app, ["contract", "test", "--contract", "pets", "--version", "3.0.0", "--commit", "abc", "--junit", "o.xml"]
    )

    assert result.exit_code == EXIT_CONTRACT_FAILED, result.output
    assert _sent(httpx_mock, f"{_BASE}/pets/runs")[0] == {
        "trigger": "cli",
        "message": "apiome contract test · commit abc",
        "version": "3.0.0",
    }
    assert "pets — Pets against project/petstore/latest-published (version 1.0.0), run #4: failed" in result.output
    assert "pets › #2 two › response.body.schema" in result.output
    assert 'classname="pets" name="#2 two"' in Path("o.xml").read_text()


def test_profile_is_sent_with_a_saved_contracts_run(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=201, json=_run(2))
    httpx_mock.add_response(url=f"{_BASE}/pets/runs/2", json=_detail(_run(2), {"name": "one", "verdict": "passed"}))

    result = runner.invoke(app, ["contract", "test", "--contract", "pets", "--profile", "lenient", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, f"{_BASE}/pets/runs")[0]["profile"] == "lenient"


def test_all_runs_every_saved_contract_of_the_project(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&limit=100", json={"items": [{"slug": "b"}], "next_cursor": "c1"}
    )
    httpx_mock.add_response(
        url=f"{_BASE}?project=petstore&limit=100&cursor=c1", json={"items": [{"slug": "a"}], "next_cursor": None}
    )
    for slug, number in (("a", 1), ("b", 2)):
        httpx_mock.add_response(url=f"{_BASE}/{slug}/runs", method="POST", status_code=201, json=_run(number))
        httpx_mock.add_response(
            url=f"{_BASE}/{slug}/runs/{number}", json=_detail(_run(number), {"name": "one", "verdict": "passed"})
        )

    result = runner.invoke(app, ["contract", "test", "--all", "--project", "petstore", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert result.output.index("a — ") < result.output.index("b — ")
    assert "Summary: 2 contracts · 2 cases: 2 passed" in result.output


def test_saved_case_filters_send_case_ids(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=f"{_BASE}/pets/cases",
        json={
            "items": [
                {"id": "c1", "name": "one", "tags": ["smoke"], "enabled": True},
                {"id": "c2", "name": "two", "tags": [], "enabled": True},
            ]
        },
    )
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=201, json=_run(1))
    httpx_mock.add_response(url=f"{_BASE}/pets/runs/1", json=_detail(_run(1), {"name": "one", "verdict": "passed"}))

    result = runner.invoke(app, ["contract", "test", "--contract", "pets", "--tag", "smoke", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, f"{_BASE}/pets/runs")[0]["cases"] == ["c1"]


_LIVE = {"target": {"slug": "staging", "environment": "staging"}, "allow_mutating": False}


def test_live_sends_the_target_and_reads_refused_cases_as_unchecked(httpx_mock: Any) -> None:
    """SCT-8.4: --live starts a live run; a refused mutating case is unchecked, never failed."""
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=201, json={**_run(6), "live": _LIVE})
    httpx_mock.add_response(
        url=f"{_BASE}/pets/runs/6",
        json=_detail(
            {**_run(6), "live": _LIVE},
            {"name": "one", "verdict": "passed", "live": {"sent": True, "outcome": "answered"}},
            {
                "name": "two",
                "verdict": "unchecked",
                "reason": "Refused: POST changes data, and this run did not allow requests that change data.",
                "live": {"sent": False, "outcome": "mutating-refused"},
            },
        ),
    )

    result = runner.invoke(app, ["contract", "test", "--contract", "pets", "--live", "staging", "--commit", "abc"])

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, f"{_BASE}/pets/runs")[0]["live"] == {"target": "staging", "allow_mutating": False}
    assert "run #6, live against staging: unchecked" in result.output
    assert "Refused: POST changes data" in result.output


def test_allow_mutating_is_sent_with_live_and_live_is_in_the_json(httpx_mock: Any) -> None:
    live = {**_LIVE, "allow_mutating": True}
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=201, json={**_run(7), "live": live})
    httpx_mock.add_response(
        url=f"{_BASE}/pets/runs/7", json=_detail({**_run(7), "live": live}, {"name": "one", "verdict": "passed"})
    )

    result = runner.invoke(
        app, ["contract", "test", "--contract", "pets", "--live", "staging", "--allow-mutating", "--commit", "abc", "--json"]
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert _sent(httpx_mock, f"{_BASE}/pets/runs")[0]["live"] == {"target": "staging", "allow_mutating": True}
    assert json.loads(result.output)["contracts"][0]["run"]["live"]["target"]["slug"] == "staging"


def test_a_target_that_never_answers_could_not_connect_and_is_not_a_failure(httpx_mock: Any) -> None:
    """SCT-8.4 acceptance: could not connect ends in exit 1 (could not run), never 9 (failed)."""
    run = {
        **_run(8, state="error"),
        "error": "Could not connect to target 'staging' (https://staging.example.test): the first request, "
        "of case 'one', got no answer (transport error: ConnectError).",
        "live": {**_LIVE, "outcome": "could-not-connect"},
    }
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=201, json=run)
    httpx_mock.add_response(url=f"{_BASE}/pets/runs/8", json=_detail(run))

    result = runner.invoke(app, ["contract", "test", "--contract", "pets", "--live", "staging", "--commit", "abc"])

    assert result.exit_code == EXIT_ERROR, result.output
    assert "could not run: Could not connect to target 'staging'" in result.output
    assert "ended in error" not in result.output and "[failed]" not in result.output


def test_a_refused_live_run_is_reported(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        url=f"{_BASE}/pets/runs",
        method="POST",
        status_code=422,
        json={
            "detail": {
                "code": "contracts-run-live-mutating-production",
                "message": "Requests that change data are never sent to a production target.",
                "location": "live",
            }
        },
    )

    result = runner.invoke(
        app, ["contract", "test", "--contract", "pets", "--live", "prod", "--allow-mutating", "--commit", "abc"]
    )

    assert result.exit_code != EXIT_SUCCESS and result.exit_code != EXIT_CONTRACT_FAILED, result.output
    assert "never sent to a production target" in result.output


def test_a_run_that_ends_in_error_could_not_run(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=201, json=_run(1, state="error"))
    httpx_mock.add_response(url=f"{_BASE}/pets/runs/1", json=_detail(_run(1, state="error")))

    result = runner.invoke(app, ["contract", "test", "--contract", "pets", "--commit", "abc"])

    assert result.exit_code == EXIT_ERROR, result.output
    assert "run #1 ended in error: the version was deleted" in result.output


def test_a_run_that_does_not_finish_in_time_could_not_run(httpx_mock: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter(range(0, 10_000, 5))
    monkeypatch.setattr("apiome_cli.contract_test_run.time.monotonic", lambda: next(clock))
    monkeypatch.setattr("apiome_cli.contract_test_run.time.sleep", lambda _s: None)
    httpx_mock.add_response(url=f"{_BASE}/pets/runs", method="POST", status_code=202, json=_run(1, state="running"))
    httpx_mock.add_response(url=f"{_BASE}/pets/runs/1", json=_detail(_run(1, state="running")), is_reusable=True)

    result = runner.invoke(app, ["contract", "test", "--contract", "pets", "--commit", "abc", "--timeout", "12"])

    assert result.exit_code == EXIT_ERROR, result.output
    assert "run #1 was still running after 12 s" in result.output
