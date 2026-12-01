"""Response validation for contract checks — SCT-2.3 (#7380).

The golden fixtures in ``tests/golden/contract_check_response/*.json`` each hold one spec and a
list of cases: an ``apiome.contract.exchange/v1`` exchange, the reading (``mode``, provider by
default), the rule codes the check must report (exactly), the parts it must report unchecked,
optionally the response object the status must select (``responseKey``), how many findings it
must report (``count``) and a subset of individual findings. A case that names a ``rule`` says
whether it is that rule's passing or failing form; a test requires both forms for every response
rule, and a case in each reading for every rule (the acceptance criterion "fixtures per rule and
per mode").

Every finding of every case is also checked for sound pointers: its exchange pointer resolves in
the exchange and its spec pointer resolves in the spec as the user wrote it (Swagger 2.0 included).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Set, Tuple

import pytest

from app.contract_check_findings import RULES, VERDICT_FAILED, VERDICT_PASSED, VERDICT_UNCHECKED
from app.contract_check_resolve import OperationIndex, Resolution, resolve_exchange
from app.contract_check_response import (
    CONSUMER,
    MODES,
    PROVIDER,
    ResponseChecker,
    check_response,
    select_response,
)
from app.contract_exchange import normalize_exchange
from app.pact_oas_schema import pointer_tokens

GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_response"
FIXTURES = sorted(GOLDEN.glob("*.json"))

_LOADED: Dict[str, Tuple[Dict[str, Any], ResponseChecker, OperationIndex]] = {}


def _fixture(path: Path) -> Dict[str, Any]:
    """Read one fixture file."""
    return json.loads(path.read_text(encoding="utf-8"))


def _cases() -> List[Tuple[str, Path, Dict[str, Any]]]:
    """Every ``(id, fixture path, case)``."""
    return [(f"{path.stem}: {case['name']}", path, case) for path in FIXTURES for case in _fixture(path)["cases"]]


CASES = _cases()


def _prepared(path: Path) -> Tuple[Dict[str, Any], ResponseChecker, OperationIndex]:
    """The spec, its checker and its operation index (built once per fixture)."""
    key = str(path)
    if key not in _LOADED:
        spec = _fixture(path)["spec"]
        _LOADED[key] = (spec, ResponseChecker(spec), OperationIndex.from_document(spec))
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


def _run(path: Path, case: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Resolution]:
    """Check one case; return the result, the normalized exchange and the resolution."""
    _, checker, index = _prepared(path)
    exchange = normalize_exchange(case["exchange"])
    resolution = resolve_exchange(index, exchange)
    assert resolution.resolved, f"the fixture's exchange must resolve: {resolution.reason}"
    return checker.check(exchange, resolution, mode=case.get("mode", PROVIDER)).to_dict(), exchange, resolution


@pytest.mark.parametrize("case_id,path,case", CASES, ids=[case_id for case_id, _, _ in CASES])
def test_golden_case(case_id: str, path: Path, case: Dict[str, Any]) -> None:
    """Each case reports exactly its codes and unchecked parts, with sound pointers."""
    result, exchange, _ = _run(path, case)
    codes = sorted({finding["code"] for finding in result["findings"]})
    assert codes == sorted(case["codes"]), json.dumps(result, indent=1)
    assert sorted({entry["part"] for entry in result["unchecked"]}) == sorted(case.get("unchecked", []))
    assert result["mode"] == case.get("mode", PROVIDER)
    if "responseKey" in case:
        assert result.get("responseKey") == case["responseKey"]
    if "count" in case:
        assert len(result["findings"]) == case["count"], json.dumps(result["findings"], indent=1)
    for expected in case.get("findings", []):
        assert any(
            all(finding.get(key) == value for key, value in expected.items()) for finding in result["findings"]
        ), f"no finding matches {expected}: {json.dumps(result['findings'], indent=1)}"
    spec = _fixture(path)["spec"]
    for finding in result["findings"]:
        assert finding["code"] in RULES and finding["code"].startswith("response.")
        assert _resolves(exchange, finding["exchangePointer"]), finding
        assert _resolves(spec, finding["specPointer"]), finding
    for entry in result["unchecked"]:
        assert _resolves(exchange, entry["exchangePointer"]), entry
        if "specPointer" in entry:
            assert _resolves(spec, entry["specPointer"]), entry
    if "rule" in case:
        assert (case["rule"] in codes) is not case["pass"]
    errors = [finding for finding in result["findings"] if finding["severity"] == "error"]
    if errors:
        assert result["verdict"] == VERDICT_FAILED
    elif result["checked"]:
        assert result["verdict"] == VERDICT_PASSED


def test_every_response_rule_has_fixtures_per_form_and_mode() -> None:
    """A passing and a failing fixture per rule, and a fixture per rule in each reading."""
    forms: Dict[str, Set[bool]] = {}
    modes: Dict[str, Set[str]] = {}
    for _, _, case in CASES:
        if "rule" in case:
            forms.setdefault(case["rule"], set()).add(case["pass"])
            modes.setdefault(case["rule"], set()).add(case.get("mode", PROVIDER))
    response_codes = [code for code in RULES if code.startswith("response.")]
    assert response_codes, "no response rules are registered"
    missing_forms = [code for code in response_codes if forms.get(code) != {True, False}]
    assert not missing_forms, f"rules without both a passing and a failing fixture: {missing_forms}"
    # content-type rules read the same in both modes; every other rule is pinned in each mode.
    mode_free = {"response.content-type.missing", "response.content-type.undeclared"}
    missing_modes = [code for code in response_codes if code not in mode_free and modes.get(code) != set(MODES)]
    assert not missing_modes, f"rules without a fixture in each reading: {missing_modes}"


def test_the_same_body_checked_twice_gives_byte_identical_findings() -> None:
    """Determinism: two checks of one exchange (fresh checkers too) give identical bytes."""
    for _, path, case in CASES:
        first, _, _ = _run(path, case)
        second, _, _ = _run(path, case)
        spec = _fixture(path)["spec"]
        exchange = normalize_exchange(case["exchange"])
        resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
        fresh = check_response(spec, exchange, resolution, mode=case.get("mode", PROVIDER)).to_dict()
        assert json.dumps(first) == json.dumps(second) == json.dumps(fresh)


@pytest.mark.parametrize(
    "keys,status,expected",
    [
        (["200", "2XX", "default"], 200, "200"),
        (["200", "2XX", "default"], 201, "2XX"),
        (["200", "2xx", "default"], 299, "2xx"),
        (["200", "4XX", "default"], 503, "default"),
        (["200", "4XX", "default"], 404, "4XX"),
        (["200"], 500, None),
        ([], 200, None),
        (["default"], 101, "default"),
    ],
)
def test_select_response_precedence(keys: List[str], status: int, expected: Any) -> None:
    """Exact code, then range, then default — default only when nothing else matches."""
    assert select_response({key: {} for key in keys}, status) == expected


def test_unresolved_exchange_is_unchecked() -> None:
    """An exchange with no operation is unchecked, never passed."""
    spec = _fixture(GOLDEN / "status.json")["spec"]
    exchange = normalize_exchange({"request": {"method": "GET", "path": "/nowhere"}, "response": {"status": 200}})
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    result = check_response(spec, exchange, resolution)
    assert result.verdict == VERDICT_UNCHECKED
    assert [entry.part for entry in result.unchecked] == ["response"]
    assert result.unchecked[0].reason == resolution.reason


def test_exchange_without_a_response_is_unchecked() -> None:
    """A request-only exchange has no response to check."""
    spec = _fixture(GOLDEN / "status.json")["spec"]
    exchange = normalize_exchange({"request": {"method": "GET", "path": "/status"}})
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    result = check_response(spec, exchange, resolution, mode=CONSUMER)
    assert result.verdict == VERDICT_UNCHECKED and result.findings == []
    assert result.to_dict()["mode"] == CONSUMER


def test_response_only_exchange_with_an_operation_hint() -> None:
    """A response recorded with an operation hint and no request is checked."""
    spec = _fixture(GOLDEN / "status.json")["spec"]
    exchange = normalize_exchange({"operation": {"operationId": "strict"}, "response": {"status": 418}})
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    result = check_response(spec, exchange, resolution)
    assert [finding.code for finding in result.findings] == ["response.status.undeclared"]


def test_an_unknown_mode_is_refused() -> None:
    """Only the two readings exist."""
    spec = _fixture(GOLDEN / "status.json")["spec"]
    exchange = normalize_exchange({"request": {"method": "GET", "path": "/status"}, "response": {"status": 200}})
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    with pytest.raises(ValueError):
        check_response(spec, exchange, resolution, mode="strict")


def test_the_spec_is_not_mutated() -> None:
    """Checking never changes the document it reads."""
    for path in FIXTURES:
        spec = _fixture(path)["spec"]
        before = json.dumps(spec, sort_keys=True)
        checker = ResponseChecker(spec)
        index = OperationIndex.from_document(spec)
        for case in _fixture(path)["cases"]:
            exchange = normalize_exchange(case["exchange"])
            for mode in MODES:
                checker.check(exchange, resolve_exchange(index, exchange), mode=mode)
        assert json.dumps(spec, sort_keys=True) == before
