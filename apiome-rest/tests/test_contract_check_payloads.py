"""``payloads`` in ``POST …/contracts/check`` — SCT-9.7 (#7482).

``apiome contract test`` sends the schema cases of a contract file here. They must get the verdict a
saved run gives the same case, against an imported version and against a spec file sent with the
request, so both are compared entry by entry with :func:`app.contract_run_service.check_cases`.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.contract_check_batch import check_batch
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_service import (
    CODE_INPUT_UNREADABLE,
    CODE_LIMIT_EXCEEDED,
    CODE_OVER_TIME_BUDGET,
    CODE_REQUEST_INVALID,
    NO_OPERATIONS,
    CheckError,
    CheckSpec,
    parse_check_request,
    read_exchanges,
    read_payloads,
)
from app.contract_exchange import normalize_exchange
from app.contract_local_document import LocalDocument
from app.contract_local_spec import load_local_spec
from app.contract_payload import parse_payload
from app.contract_run_service import check_cases
from app.contracts_limits import check_counts, reset_contract_check_state
from app.main import app
from tests.test_contract_schema_cases import DOCUMENT, INLINE, SCHEMAS_ONLY, TODAY, exchange_case, plan_for

client = TestClient(app)

_URL = "/v1/tenants/acme/contracts/check"
_ROUTES = "app.contract_check_routes"
_AUTH = {"tenant_id": "11111111-1111-4111-8111-111111111111", "user_id": "u1", "auth_method": "api_key"}

#: One payload per outcome a schema case can have.
PAYLOADS: List[Dict[str, Any]] = [
    {"name": "Fits", "schema": "Order", "body": {"json": {"id": 1, "total": 12.5}}},
    {"name": "Breaks", "schema": "Order", "body": {"json": {"id": "x", "total": -1}}},
    {"name": "Rejected, as expected", "schema": "Order", "body": {"json": {}}, "expect": "invalid"},
    {"name": "Accepted, unexpectedly", "schema": "Order", "body": {"json": {"id": 1, "total": 1}}, "expect": "invalid"},
    {"name": "Extra", "schema": "Order", "body": {"json": {"id": 1, "total": 1, "note": "n"}}},
    {"name": "By pointer", "schema": INLINE, "body": {"text": '{"id": 1, "total": 1}'}},
    {"name": "Not JSON", "schema": "Order", "body": {"text": "id=1"}},
    {"name": "No such schema", "schema": "Ordr", "body": {"json": {}}},
    {"name": "No such schema, negative", "schema": "Ordr", "body": {"json": {}}, "expect": "invalid"},
]


@pytest.fixture(autouse=True)
def _principal(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The test principal, no workspace settings, empty counts."""
    monkeypatch.setattr("app.contract_settings_service._fetch_row", lambda *_args, **_kwargs: None)
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    reset_contract_check_state()
    yield
    app.dependency_overrides.clear()
    reset_contract_check_state()


@pytest.fixture
def load() -> Iterator[MagicMock]:
    """versions:view is granted; the version is :data:`DOCUMENT`."""
    spec = CheckSpec(ref="project/shop/1.0.0", document=DOCUMENT, coordinates={"versionLabel": "1.0.0"})
    with (
        patch(f"{_ROUTES}.enforce_permission", return_value="u1"),
        patch(f"{_ROUTES}.load_spec", return_value=spec) as loader,
    ):
        yield loader


def _saved_run(document: Dict[str, Any], **policy: Any) -> List[Dict[str, Any]]:
    """The entries a saved run of :data:`PAYLOADS` as schema cases has."""
    plan = plan_for([{"kind": "schema", "payload": payload} for payload in PAYLOADS], document, **policy)
    return [row["entry"] for row in check_cases(plan, plan.cases)]


def _comparable(entry: Dict[str, Any]) -> Dict[str, Any]:
    """An entry without the fields only a saved case has."""
    return {key: value for key, value in entry.items() if key not in ("caseId", "caseIndex")}


@pytest.mark.parametrize("profile", ["strict", "balanced", "lenient"])
@pytest.mark.parametrize("mode", ["provider", "consumer"])
def test_a_check_gives_the_entries_of_a_saved_run(profile: str, mode: str) -> None:
    ignore = [{"code": "payload.schema", "pointer": "/total", "reason": "known"}]
    policy = CheckPolicy(profile=profile, ignore=parse_ignore_rules(ignore))
    plan = plan_for([{"kind": "schema", "payload": payload} for payload in PAYLOADS], profile=profile, mode=mode)
    plan = type(plan)(**{**plan.__dict__, "policy": policy})
    saved = [_comparable(row["entry"]) for row in check_cases(plan, plan.cases)]
    spec = CheckSpec(ref="x", document=DOCUMENT)
    report = check_batch(
        spec, [], [parse_payload(payload) for payload in PAYLOADS], policy=policy, mode=mode, today=TODAY
    )
    assert report["exchanges"] == saved


@pytest.mark.parametrize("document", [DOCUMENT, SCHEMAS_ONLY])
def test_a_sent_spec_file_gives_the_verdicts_of_a_saved_run(document: Dict[str, Any]) -> None:
    """Offline (``--spec FILE``) and server verdicts agree, for a file with or without operations."""
    sent = {**document, "paths": document.get("paths", {})}
    spec = load_local_spec(LocalDocument(name="shop.json", content=json.dumps(sent)), require_operations=False)
    assert (spec.unreadable is None) == bool(document.get("paths"))
    report = check_batch(spec, [], [parse_payload(payload) for payload in PAYLOADS], policy=CheckPolicy(), today=TODAY)
    offline = [(e["name"], e["verdict"], [f["code"] for f in e["findings"]]) for e in report["exchanges"]]
    saved = [(e["name"], e["verdict"], [f["code"] for f in e["findings"]]) for e in _saved_run(document)]
    assert offline == saved


def test_the_route_lists_payloads_after_the_exchanges(load: MagicMock) -> None:
    body = {"spec": "project/shop/1.0.0", "exchanges": [exchange_case()], "payloads": PAYLOADS[:2]}
    response = client.post(_URL, json=body)
    assert response.status_code == 200, response.text
    report = response.json()
    assert [(e["index"], e["name"], e["verdict"]) for e in report["exchanges"]] == [
        (0, "One order", "passed"),
        (1, "Fits", "passed"),
        (2, "Breaks", "failed"),
    ]
    assert report["exchanges"][1]["kind"] == "schema"
    assert report["exchanges"][1]["target"] == {"name": "Order", "pointer": "/components/schemas/Order"}
    assert report["verdict"] == "failed"
    assert report["summary"]["byVerdict"] == {"passed": 2, "failed": 1, "unchecked": 0}
    assert report["summary"]["unresolved"] == 0 and len(report["summary"]["byOperation"]) == 1
    assert report["coverage"]["touched"] == 1
    assert load.call_args.kwargs["require_operations"] is False
    assert check_counts() == {"check": {"ok": 1}}


def test_payloads_alone_are_a_request_and_exchanges_alone_are_read_as_before(load: MagicMock) -> None:
    only = client.post(_URL, json={"spec": "project/shop/1.0.0", "payloads": PAYLOADS[:1]})
    assert only.status_code == 200 and only.json()["verdict"] == "passed"
    assert client.post(_URL, json={"spec": "project/shop/1.0.0", "exchanges": [exchange_case()]}).status_code == 200
    assert "require_operations" not in load.call_args.kwargs


@pytest.mark.parametrize("accept", ["application/junit+xml", "text/markdown", "application/sarif+json"])
def test_the_other_formats_list_payloads(load: MagicMock, accept: str) -> None:
    response = client.post(_URL, json={"spec": "project/shop/1.0.0", "payloads": PAYLOADS}, headers={"Accept": accept})
    assert response.status_code == 200 and "payload.target" in response.text


def test_a_spec_with_nothing_to_call_is_read_for_payloads_only() -> None:
    sent = {"name": "shop.json", "content": json.dumps({**SCHEMAS_ONLY, "paths": {}})}
    with patch(f"{_ROUTES}.enforce_permission", return_value="u1"):
        refused = client.post(_URL, json={"spec_document": sent, "exchanges": [exchange_case()]})
        mixed = client.post(
            _URL, json={"spec_document": sent, "exchanges": [exchange_case()], "payloads": PAYLOADS[:1]}
        )
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "contracts-check-spec-unreadable"
    assert [entry["verdict"] for entry in mixed.json()["exchanges"]] == ["unchecked", "passed"]
    assert "declares no HTTP operations" in mixed.json()["exchanges"][0]["reason"]


def test_the_body_takes_exchanges_or_input_or_payloads() -> None:
    def parse(**fields: Any) -> Any:
        return parse_check_request(json.dumps({"spec": "project/shop/1.0.0", **fields}).encode())

    body = parse(payloads=PAYLOADS[:1])
    assert read_exchanges(body) == [] and read_payloads(body)[0]["expect"] == "valid"
    for fields in ({}, {"payloads": []}, {"exchanges": [], "input": "x", "payloads": PAYLOADS}, {"payloads": ["x"]}):
        with pytest.raises(CheckError) as caught:
            parse(**fields)
        assert caught.value.code == CODE_REQUEST_INVALID


@pytest.mark.parametrize(
    ("payload", "status", "code", "location"),
    [
        ({"schema": "Order"}, 422, CODE_INPUT_UNREADABLE, "payloads[1].body"),
        ({"schema": "Order", "body": {"json": 1}, "bogus": 1}, 422, CODE_INPUT_UNREADABLE, "payloads[1].bogus"),
        (
            {"schema": "Order", "body": {"text": "x" * (2 * 1024 * 1024 + 1)}},
            413,
            CODE_LIMIT_EXCEEDED,
            "payloads[1].body",
        ),
    ],
)
def test_an_unreadable_payload_says_where(payload: Dict[str, Any], status: int, code: str, location: str) -> None:
    raw = json.dumps({"spec": "project/shop/1.0.0", "payloads": [PAYLOADS[0], payload]})
    with pytest.raises(CheckError) as caught:
        read_payloads(parse_check_request(raw.encode()))
    detail = caught.value.detail()
    assert (caught.value.status_code, detail["code"], detail["location"], detail["index"]) == (
        status,
        code,
        location,
        1,
    )


def test_the_limits_count_exchanges_and_payloads_together() -> None:
    spec = CheckSpec(ref="x", document=DOCUMENT)
    payload = parse_payload(PAYLOADS[0])
    with pytest.raises(CheckError) as many:
        check_batch(spec, [normalize_exchange(exchange_case())], [payload] * 5000, policy=CheckPolicy())
    assert (many.value.status_code, many.value.code) == (413, CODE_LIMIT_EXCEEDED)
    ticks = iter(range(100))
    with pytest.raises(CheckError) as slow:
        check_batch(spec, [], [payload] * 5, policy=CheckPolicy(), time_budget_seconds=3, clock=lambda: next(ticks))
    assert (slow.value.status_code, slow.value.code) == (413, CODE_OVER_TIME_BUDGET)


def test_no_operations_is_still_the_reason_for_an_imported_version() -> None:
    spec = CheckSpec(ref="x", document=SCHEMAS_ONLY, unreadable=NO_OPERATIONS)
    report = check_batch(
        spec, [normalize_exchange(exchange_case())], [parse_payload(PAYLOADS[0])], policy=CheckPolicy()
    )
    assert [entry["verdict"] for entry in report["exchanges"]] == ["unchecked", "passed"]
    assert report["exchanges"][0]["reason"] == NO_OPERATIONS
