"""Request validation for contract checks — SCT-2.2 (#7379).

The golden fixtures in ``tests/golden/contract_check_request/*.json`` each hold one spec and a
list of cases: an ``apiome.contract.exchange/v1`` exchange, the rule codes the check must report
(exactly), the parts it must report unchecked, and optionally a subset of individual findings.
A case that names a ``rule`` says whether it is that rule's passing or failing form; a test
requires both forms for every request rule code (the acceptance criterion "a fixture per rule in
both a passing and a failing form").

Every finding of every case is also checked for the other criteria: its exchange pointer resolves
in the exchange, its spec pointer resolves in the spec as the user wrote it (Swagger 2.0
included), and no credential value appears anywhere in the result.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

import pytest

from app.contract_check_findings import RULES, VERDICT_FAILED, VERDICT_PASSED, VERDICT_UNCHECKED
from app.contract_check_request import RequestChecker, check_request
from app.contract_check_resolve import OperationIndex, Resolution, resolve_exchange
from app.contract_exchange import normalize_exchange
from app.pact_oas_schema import pointer_tokens

GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_request"
FIXTURES = sorted(GOLDEN.glob("*.json"))
DOCS_PAGE = (
    Path(__file__).resolve().parents[2] / "apiome-docs" / "docs" / "ship" / "contracts" / "contract-findings.mdx"
)

_LOADED: Dict[str, Tuple[Dict[str, Any], RequestChecker, OperationIndex]] = {}


def _fixture(path: Path) -> Dict[str, Any]:
    """Read one fixture file."""
    return json.loads(path.read_text(encoding="utf-8"))


def _cases() -> List[Tuple[str, Path, Dict[str, Any]]]:
    """Every ``(id, fixture path, case)``."""
    return [(f"{path.stem}: {case['name']}", path, case) for path in FIXTURES for case in _fixture(path)["cases"]]


CASES = _cases()


def _prepared(path: Path) -> Tuple[Dict[str, Any], RequestChecker, OperationIndex]:
    """The spec, its checker and its operation index (built once per fixture)."""
    key = str(path)
    if key not in _LOADED:
        spec = _fixture(path)["spec"]
        _LOADED[key] = (spec, RequestChecker(spec), OperationIndex.from_document(spec))
    return _LOADED[key]


def _resolves(document: Any, pointer: str) -> bool:
    """Whether a JSON Pointer names a node of a document."""
    node = document
    for token in pointer_tokens(pointer):
        if isinstance(node, Mapping) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            return False
    return True


def _credentials(spec: Mapping[str, Any], exchange: Mapping[str, Any]) -> List[str]:
    """Every credential value the exchange carries: Authorization and the spec's apiKey carriers."""
    schemes = (spec.get("components") or {}).get("securitySchemes") or spec.get("securityDefinitions") or {}
    headers = {"authorization"}
    names = set()
    for scheme in schemes.values():
        if scheme.get("type") == "apiKey":
            (headers.add(scheme["name"].lower()) if scheme.get("in") == "header" else names.add(scheme["name"]))
    found = []
    request = exchange.get("request") or {}
    for header in request.get("headers") or []:
        lowered = header["name"].lower()
        if lowered in headers:
            found.append(header["value"].split(" ", 1)[-1])
        if lowered == "cookie":
            for item in header["value"].split(";"):
                name, _, value = item.strip().partition("=")
                if name in names:
                    found.append(value)
    for pair in request.get("query") or []:
        if pair["name"] in names:
            found.append(pair["value"])
    url = request.get("url") or ""
    for item in url.partition("?")[2].split("&"):
        name, _, value = item.partition("=")
        if name in names:
            found.append(value)
    return [value for value in found if len(value) >= 4]


def _run(path: Path, case: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Resolution]:
    """Check one case; return the result, the normalized exchange and the resolution."""
    spec, checker, index = _prepared(path)
    exchange = normalize_exchange(case["exchange"])
    resolution = resolve_exchange(index, exchange)
    assert resolution.resolved, f"the fixture's exchange must resolve: {resolution.reason}"
    return checker.check(exchange, resolution).to_dict(), exchange, resolution


@pytest.mark.parametrize("case_id,path,case", CASES, ids=[case_id for case_id, _, _ in CASES])
def test_golden_case(case_id: str, path: Path, case: Dict[str, Any]) -> None:
    """Each case reports exactly its codes and unchecked parts, with sound pointers."""
    result, exchange, _ = _run(path, case)
    codes = sorted({finding["code"] for finding in result["findings"]})
    assert codes == sorted(case["codes"]), json.dumps(result, indent=1)
    assert sorted({entry["part"] for entry in result["unchecked"]}) == sorted(case.get("unchecked", []))
    for expected in case.get("findings", []):
        assert any(
            all(finding.get(key) == value for key, value in expected.items()) for finding in result["findings"]
        ), f"no finding matches {expected}: {json.dumps(result['findings'], indent=1)}"
    spec = _fixture(path)["spec"]
    for finding in result["findings"]:
        assert finding["code"] in RULES
        assert _resolves(exchange, finding["exchangePointer"]), finding
        assert _resolves(spec, finding["specPointer"]), finding
    for entry in result["unchecked"]:
        assert _resolves(exchange, entry["exchangePointer"]), entry
        if "specPointer" in entry:
            assert _resolves(spec, entry["specPointer"]), entry
    if "rule" in case:
        assert (case["rule"] in codes) is not case["pass"]
    rendered = json.dumps(result)
    for secret in _credentials(spec, exchange) + case.get("secrets", []):
        assert secret not in rendered, f"credential {secret!r} leaked into the result"
    errors = [finding for finding in result["findings"] if finding["severity"] == "error"]
    if errors:
        assert result["verdict"] == VERDICT_FAILED
    elif result["checked"]:
        assert result["verdict"] == VERDICT_PASSED


def test_every_request_rule_has_a_passing_and_a_failing_fixture() -> None:
    """A fixture per rule in both a passing and a failing form."""
    forms: Dict[str, set] = {}
    for _, _, case in CASES:
        if "rule" in case:
            forms.setdefault(case["rule"], set()).add(case["pass"])
    request_codes = [code for code in RULES if code.startswith("request.")]
    missing = [code for code in request_codes if forms.get(code) != {True, False}]
    assert not missing, f"rules without both a passing and a failing fixture: {missing}"


def test_results_are_deterministic() -> None:
    """The same exchange checked twice gives byte-identical results."""
    for _, path, case in CASES:
        first, _, _ = _run(path, case)
        second, _, _ = _run(path, case)
        assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_every_rule_code_is_on_the_docs_page() -> None:
    """The docs page lists every registered code."""
    text = DOCS_PAGE.read_text(encoding="utf-8")
    missing = [code for code in RULES if f"`{code}`" not in text]
    assert not missing, f"codes missing from {DOCS_PAGE.name}: {missing}"


def test_unresolved_exchange_is_unchecked() -> None:
    """An exchange with no operation is unchecked, never passed."""
    spec = _fixture(GOLDEN / "parameters.json")["spec"]
    exchange = normalize_exchange({"request": {"method": "GET", "path": "/nowhere"}})
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    result = check_request(spec, exchange, resolution)
    assert result.verdict == VERDICT_UNCHECKED
    assert [entry.part for entry in result.unchecked] == ["request"]
    assert result.unchecked[0].reason == resolution.reason


def test_exchange_without_a_request_is_unchecked() -> None:
    """A response-only exchange has no request to check."""
    spec = _fixture(GOLDEN / "parameters.json")["spec"]
    exchange = normalize_exchange({"operation": {"operationId": "getItem"}, "response": {"status": 200}})
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    result = check_request(spec, exchange, resolution)
    assert result.verdict == VERDICT_UNCHECKED
    assert result.findings == []


def test_hint_without_a_request_line_checks_headers_and_body_only() -> None:
    """A request recorded without method and URL still has its headers checked."""
    spec = _fixture(GOLDEN / "parameters.json")["spec"]
    exchange = normalize_exchange(
        {"operation": {"operationId": "search"}, "request": {"headers": [{"name": "X-Count", "value": "x"}]}}
    )
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    result = check_request(spec, exchange, resolution)
    codes = sorted({finding.code for finding in result.findings})
    assert codes == ["request.cookie.required", "request.header.required", "request.header.schema"]
    assert "query" not in result.checked and "path" not in result.checked


def test_the_spec_is_not_mutated() -> None:
    """Checking never changes the document it reads."""
    for path in FIXTURES:
        spec = _fixture(path)["spec"]
        before = json.dumps(spec, sort_keys=True)
        checker = RequestChecker(spec)
        index = OperationIndex.from_document(spec)
        for case in _fixture(path)["cases"]:
            exchange = normalize_exchange(case["exchange"])
            checker.check(exchange, resolve_exchange(index, exchange))
        assert json.dumps(spec, sort_keys=True) == before
