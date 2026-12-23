"""Operation resolution for contract checks — SCT-2.1 (#7378).

The golden fixtures in ``tests/golden/contract_check_resolve/*.json`` each hold one specification
and a list of cases: an ``apiome.contract.exchange/v1`` exchange, optional resolver options
(``base_path``, ``match_host``) and the subset of :meth:`Resolution.to_dict` it must produce.
They cover precedence, trailing slashes, percent-encoding, matrix / label path styles, server
variables, path-level servers, ambiguous templates, hints and Swagger 2.0 ``basePath``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from app.canonical_model import (
    ApiIdentity,
    ApiParadigm,
    CanonicalApi,
    Operation,
    OperationKind,
    Server,
    ServerVariable,
    Service,
)
from app.contract_check_resolve import (
    OUTCOME_AMBIGUOUS,
    OUTCOME_MATCHED,
    OUTCOME_NO_METHOD,
    OUTCOME_NO_PATH,
    OUTCOMES,
    VERDICT_UNCHECKED,
    OperationIndex,
    Resolution,
    resolve_exchange,
    resolve_exchanges,
    verdict_after_checks,
)
from app.contract_exchange import normalize_exchange
from app.inferred_spec import template_path, tokenize_path
from tests.time_budget import budget

GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_resolve"
FIXTURES = sorted(GOLDEN.glob("*.json"))


def _cases() -> List[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    """Every ``(id, spec, case)`` of every fixture file."""
    out = []
    for path in FIXTURES:
        fixture = json.loads(path.read_text(encoding="utf-8"))
        for case in fixture["cases"]:
            out.append((f"{path.stem}: {case['name']}", fixture["spec"], case))
    return out


CASES = _cases()


def test_every_topic_the_issue_names_has_a_fixture() -> None:
    """The acceptance criteria list these topics; each one is a fixture file."""
    stems = {path.stem for path in FIXTURES}
    assert {
        "precedence",
        "trailing_slash",
        "percent_encoding",
        "path_styles",
        "server_variables",
        "path_level_servers",
        "ambiguous",
    } <= stems


@pytest.mark.parametrize("case_id,spec,case", CASES, ids=[case_id for case_id, _, _ in CASES])
def test_golden_case(case_id: str, spec: Dict[str, Any], case: Dict[str, Any]) -> None:
    """Each fixture case resolves to what it expects."""
    exchange = normalize_exchange(case["exchange"])
    index = OperationIndex.from_document(spec)
    result = resolve_exchange(index, exchange, **case.get("options", {})).to_dict()
    for key, expected in case["expect"].items():
        assert result.get(key) == expected, f"{case_id}: {key} = {result.get(key)!r}"


@pytest.mark.parametrize("case_id,spec,case", CASES, ids=[case_id for case_id, _, _ in CASES])
def test_unresolved_cases_are_unchecked(case_id: str, spec: Dict[str, Any], case: Dict[str, Any]) -> None:
    """Every outcome is known, and an unresolved one is ``unchecked`` and can never pass."""
    index = OperationIndex.from_document(spec)
    resolution = resolve_exchange(index, normalize_exchange(case["exchange"]), **case.get("options", {}))
    assert resolution.outcome in OUTCOMES
    assert resolution.reason
    if resolution.resolved:
        assert "verdict" not in resolution.to_dict()
        assert verdict_after_checks(resolution, "passed") == "passed"
    else:
        assert resolution.to_dict()["verdict"] == VERDICT_UNCHECKED
        assert resolution.operation is None
        assert verdict_after_checks(resolution, "passed") == VERDICT_UNCHECKED
        assert verdict_after_checks(resolution, "failed") == VERDICT_UNCHECKED


def test_shares_the_usage_tokenizer() -> None:
    """A usage event and a contract check split a path the same way."""
    assert tokenize_path("/pets/42/") == ("pets", "42")
    assert tokenize_path("/") == ()
    assert tokenize_path("/a//b") == ("a", "", "b")
    assert template_path("/pets/42/") == "/pets/{param}"


def test_duplicate_operation_id_hint_is_ambiguous() -> None:
    """An ``operationId`` declared twice cannot name one operation."""
    index = OperationIndex.from_document(
        {"openapi": "3.1.0", "paths": {"/a": {"get": {"operationId": "dup"}}, "/b": {"get": {"operationId": "dup"}}}}
    )
    resolution = index.resolve("GET", "/a", hint={"operationId": "dup"})
    assert resolution.outcome == OUTCOME_AMBIGUOUS
    assert [c.path for c in resolution.candidates] == ["/a", "/b"]
    assert not resolution.resolved


def test_ignores_non_operation_keys_and_junk() -> None:
    """Path-item keys that are not methods, and malformed nodes, are skipped."""
    index = OperationIndex.from_document(
        {
            "openapi": "3.1.0",
            "paths": {
                "/pets": {"parameters": [], "summary": "x", "get": {}, "x-extension": {}, "trace": "nope"},
                "/bad": "not an object",
            },
        }
    )
    assert index.operation_count == 1
    assert index.resolve("GET", "/pets").outcome == OUTCOME_MATCHED
    assert OperationIndex.from_document("not a document").operation_count == 0  # type: ignore[arg-type]
    assert index.resolve("GET", "/pets").operation.operation_id is None  # type: ignore[union-attr]


def _canonical(raw: Any = None) -> CanonicalApi:
    """A small canonical model with one server variable."""
    return CanonicalApi(
        paradigm=ApiParadigm.REST,
        format="openapi-3.1",
        identity=ApiIdentity(name="Pets"),
        servers=[
            Server(
                url="https://api.acme.com/{version}",
                variables=[ServerVariable(name="version", default="v2", enum=["v1", "v2"])],
            )
        ],
        services=[
            Service(
                key="pets",
                name="pets",
                operations=[
                    Operation(
                        key="GET /pets/{petId}",
                        name="getPet",
                        kind=OperationKind.REQUEST_RESPONSE,
                        http_method="GET",
                        http_path="/pets/{petId}",
                        extras={"operationId": "getPet"},
                    ),
                    Operation(key="Query.x", name="x", kind=OperationKind.QUERY),
                ],
            )
        ],
        raw=raw,
    )


def test_from_canonical_without_raw_uses_operations_and_servers() -> None:
    """Without the native document, the canonical operations and servers are indexed."""
    index = OperationIndex.from_canonical(_canonical())
    resolution = index.resolve("GET", "https://api.acme.com/v1/pets/7")
    assert resolution.outcome == OUTCOME_MATCHED
    assert resolution.operation is not None and resolution.operation.operation_id == "getPet"
    assert dict(resolution.path_parameters) == {"petId": "7"}
    assert index.operation_count == 1


def test_from_canonical_prefers_the_native_document() -> None:
    """The native document keeps path-level servers, so it is used when present."""
    raw = {
        "openapi": "3.0.3",
        "paths": {"/pets": {"servers": [{"url": "/pets-api"}], "get": {"operationId": "listPets"}}},
    }
    index = OperationIndex.from_canonical(_canonical(raw))
    resolution = index.resolve("GET", "/pets-api/pets")
    assert resolution.outcome == OUTCOME_MATCHED
    assert resolution.server == "/pets-api"
    assert index.resolve("GET", "/pets/1").outcome == OUTCOME_NO_PATH


def test_resolve_exchanges_keeps_order_and_reuses_results() -> None:
    """A batch returns one resolution per exchange, in order; repeats resolve once."""
    index = OperationIndex.from_document({"openapi": "3.1.0", "paths": {"/a": {"get": {}}, "/b": {"post": {}}}})
    exchanges = [
        normalize_exchange({"request": {"method": "GET", "path": "/a"}}),
        normalize_exchange({"request": {"method": "GET", "path": "/b"}}),
        normalize_exchange({"request": {"method": "GET", "path": "/a"}}),
    ]
    results = resolve_exchanges(index, exchanges)
    assert [r.outcome for r in results] == [OUTCOME_MATCHED, OUTCOME_NO_METHOD, OUTCOME_MATCHED]
    assert results[0] is results[2]


def test_resolution_to_dict_for_a_bare_result() -> None:
    """Optional keys are left out when they carry nothing."""
    data = Resolution(outcome=OUTCOME_NO_PATH, reason="nothing").to_dict()
    assert data == {"outcome": "no-path", "reason": "nothing", "source": "request", "verdict": "unchecked"}


def _large_spec(operations: int) -> Dict[str, Any]:
    """A spec with ``operations`` operations over 1,000 resources, mixed literals and variables."""
    paths: Dict[str, Any] = {}
    count = 0
    resource = 0
    while count < operations:
        paths[f"/r{resource}"] = {"get": {"operationId": f"list{resource}"}}
        paths[f"/r{resource}/{{id}}"] = {"get": {"operationId": f"get{resource}"}}
        count += 2
        resource += 1
    return {"openapi": "3.1.0", "servers": [{"url": "https://api.example.com/v1"}], "paths": paths}


def test_resolves_5000_exchanges_against_2000_operations_under_a_second() -> None:
    """The acceptance bound: index build plus 5,000 distinct resolutions in under 1 s.

    The best of three attempts counts, and a slow runner gets its usual extra time
    (``APIOME_TEST_TIME_SCALE``): the bound is for the code, not for what else the machine is doing.
    """
    spec = _large_spec(2000)
    exchanges = [
        {"request": {"method": "GET", "url": f"https://api.example.com/v1/r{i % 1000}/{i}"}} for i in range(5000)
    ]
    elapsed = float("inf")
    for _ in range(3):
        started = time.perf_counter()
        index = OperationIndex.from_document(spec)
        results = resolve_exchanges(index, exchanges)
        elapsed = min(elapsed, time.perf_counter() - started)
    assert index.operation_count == 2000
    assert all(r.outcome == OUTCOME_MATCHED for r in results)
    assert elapsed < budget(1.0), f"took {elapsed:.3f}s"
