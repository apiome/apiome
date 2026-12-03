"""Schema cases in saved contracts and runs, without a database — SCT-9.6 (#7481).

A schema case is a bare payload checked against a schema of the version (``kind: schema``, an
``apiome.contract.payload/v1`` document). These tests cover what every layer does with one:

* the model: validation, the stored columns, the revision snapshot and its hash (an exchange case's
  snapshot and hash are what they were before the kind existed);
* redaction: body values only, pointers under ``/body``, values restored from the named schema;
* the service: advice, ``PATCH`` and reorder inputs, the redactor keeping an unchanged case as stored;
* the check engine: a version read for its schemas only leaves every exchange unchecked;
* runs: valid and invalid cases, removed and renamed schemas, mixed contracts, live runs, the
  contract's own profile, mode and ignore rules, summary, coverage and exports;
* the consumers of ``kind`` that leave a schema case out: consumer sync and contract files.

The database and REST side is in ``test_contract_schema_cases_db.py``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_report import render_junit, render_markdown, render_sarif
from app.contract_check_service import (
    CODE_SPEC_UNREADABLE,
    NO_OPERATIONS,
    OUTCOME_NO_OPERATIONS,
    CheckError,
    CheckSpec,
    check_exchanges,
    load_spec,
)
from app.contract_consumer_sync import _checked_exchanges
from app.contract_exchange import normalize_exchange
from app.contract_file_routes import CODE_FILE_SCHEMA_CASES, _refuse_schema_cases
from app.contract_model import (
    CASE_KINDS,
    KIND_SCHEMA,
    ContractInvalidError,
    ContractTooLargeError,
    cases_hash,
    prepare_case,
    prepare_cases,
)
from app.contract_payload import FORMAT, is_payload, payload_instance
from app.contract_redaction import ContractRedactionError, build_redactor
from app.contract_run_service import (
    RunCase,
    RunPlan,
    check_cases,
    coverage_entries,
    has_schema_cases,
    resolve_target,
    run_report,
    select_cases,
    summary_of,
)
from app.contract_service import (
    ADVICE_RESOLVED,
    ADVICE_UNAVAILABLE,
    SCHEMA_CASE_EDITABLE,
    BoundVersion,
    build_case_redactor,
    case_advice,
    case_input,
    load_bound_version,
    reorder_cases,
    update_case,
)

TODAY = date(2026, 12, 2)
SECRET = "sk_live_51Habcdefghijklmnop"

ORDER: Dict[str, Any] = {
    "type": "object",
    "required": ["id", "total"],
    "properties": {
        "id": {"type": "integer"},
        "total": {"type": "number", "minimum": 0},
        "apiKey": {"type": "string", "example": "key-example"},
    },
}

DOCUMENT: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Shop", "version": "1.0.0"},
    "paths": {
        "/orders/{id}": {
            "get": {
                "operationId": "getOrder",
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {
                    "200": {
                        "description": "An order",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}},
                    }
                },
            }
        }
    },
    "components": {"schemas": {"Order": ORDER}},
}

#: The same version with nothing to call: only its schemas.
SCHEMAS_ONLY: Dict[str, Any] = {key: value for key, value in DOCUMENT.items() if key != "paths"}

#: The next version renames ``Order``.
RENAMED: Dict[str, Any] = {
    **SCHEMAS_ONLY,
    "components": {"schemas": {"Orders": ORDER, "OrderLine": {"type": "object"}}},
}

INLINE = "/paths/~1orders~1{id}/get/responses/200/content/application~1json/schema"


def identity(document: Dict[str, Any]) -> Any:
    """A redactor that changes nothing."""
    return document, []


def schema_case(schema: str = "Order", body: Any = None, **payload: Any) -> Dict[str, Any]:
    """A schema case as a caller sends it."""
    json_body = {"id": 1, "total": 12.5} if body is None else body
    return {"kind": "schema", "payload": {"schema": schema, "body": {"json": json_body}, **payload}}


def exchange_case(name: str = "One order", order_id: Any = 1) -> Dict[str, Any]:
    """An exchange case that lands on ``getOrder``."""
    return {
        "name": name,
        "request": {"method": "GET", "path": "/orders/1"},
        "response": {
            "status": 200,
            "body": {"contentType": "application/json", "json": {"id": order_id, "total": 1}},
        },
    }


def plan_for(
    raws: List[Dict[str, Any]],
    document: Dict[str, Any] = DOCUMENT,
    *,
    unreadable: Optional[str] = None,
    profile: str = "balanced",
    mode: str = "provider",
    ignore: Optional[List[Dict[str, Any]]] = None,
    live: Any = None,
) -> RunPlan:
    """A run plan over cases saved through the model."""
    snapshot = [case.snapshot() for case in prepare_cases(raws, redact=identity)]
    cases, disabled = select_cases(snapshot, [])
    rules = list(ignore or [])
    return RunPlan(
        spec=CheckSpec(ref="project/shop/1.0.0", document=document, unreadable=unreadable),
        target={"spec_ref": "project/shop/1.0.0"},
        policy=CheckPolicy(profile=profile, ignore=parse_ignore_rules(rules)),
        policy_out={"profile": profile, "mode": mode, "ignore": rules},
        cases=tuple(cases),
        disabled=disabled,
        today=TODAY,
        live=live,
    )


def entries_of(plan: RunPlan) -> List[Dict[str, Any]]:
    """The report entries of a plan's cases."""
    return [row["entry"] for row in check_cases(plan, plan.cases)]


# ------------------------------------------------------------------------------------- the model


def test_schema_is_a_case_kind() -> None:
    assert CASE_KINDS == ("exchange", "trace", "schema") and KIND_SCHEMA == "schema"


def test_a_schema_case_is_split_into_the_stored_columns() -> None:
    case = prepare_case(
        schema_case(name="One order", expect="invalid") | {"tags": ["smoke"], "id": "c1"}, redact=identity
    )
    assert (case.kind, case.name, case.expect, case.operation) == ("schema", "One order", "invalid", None)
    assert case.is_schema and not case.is_trace
    assert case.exchange == {"format": FORMAT, "schema": "Order", "body": {"json": {"id": 1, "total": 12.5}}}
    assert case.tags == ("smoke",) and case.enabled and case.id == "c1"


def test_the_name_defaults_to_the_schema_and_expect_to_valid() -> None:
    assert prepare_case(schema_case(), redact=identity).name == "Payload for Order"
    assert prepare_case(schema_case(), redact=identity).expect == "valid"
    long_pointer = "/components/schemas/" + "x" * 400
    assert len(prepare_case(schema_case(long_pointer), redact=identity).name) == 255


def test_a_stored_schema_case_reads_back_as_its_payload_document() -> None:
    case = prepare_case(schema_case(name="One order", expect="invalid"), redact=identity)
    payload = case.as_payload()
    assert payload == {
        "format": FORMAT,
        "name": "One order",
        "schema": "Order",
        "body": {"json": {"id": 1, "total": 12.5}},
        "expect": "invalid",
    }
    assert is_payload(payload) and not is_payload(normalize_exchange(exchange_case()))
    assert case.as_input() == case.as_exchange() == {"kind": "schema", "payload": payload}
    # What comes back saves as the same case.
    assert prepare_case(case.as_input(), redact=identity) == case


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"kind": "schema"}, "cases[0].payload"),
        ({"kind": "schema", "payload": "Order"}, "cases[0].payload"),
        ({"kind": "schema", "payload": {"body": {"json": 1}}}, "cases[0].payload.schema"),
        ({"kind": "schema", "payload": {"schema": "Order"}}, "cases[0].payload.body"),
        (
            {"kind": "schema", "payload": {"schema": "Order", "body": {"json": 1}, "expect": "maybe"}},
            "cases[0].payload.expect",
        ),
        ({"kind": "schema", "payload": {"schema": "/a~2", "body": {"json": 1}}}, "cases[0].payload.schema"),
        (
            {"kind": "schema", "payload": {"schema": "Order", "body": {"json": 1}, "operation": {}}},
            "cases[0].payload.operation",
        ),
        # Name, expect and an operation hint are not case keys: the document holds the first two.
        ({**schema_case(), "name": "x"}, "cases[0].name"),
        ({**schema_case(), "expect": "invalid"}, "cases[0].expect"),
        ({**schema_case(), "operation": {"operationId": "getOrder"}}, "cases[0].operation"),
        ({**schema_case(), "request": {"method": "GET", "path": "/x"}}, "cases[0].request"),
        ({**schema_case(), "enabled": "yes"}, "cases[0].enabled"),
        ({**schema_case(), "id": 4}, "cases[0].id"),
        ({"kind": "payload", "payload": {}}, "cases[0].kind"),
    ],
)
def test_a_schema_case_that_cannot_be_stored_names_what_is_wrong(raw: Dict[str, Any], location: str) -> None:
    with pytest.raises(ContractInvalidError) as caught:
        prepare_case(raw, redact=identity)
    assert caught.value.location == location


def test_a_body_over_the_limit_is_too_large() -> None:
    with pytest.raises(ContractTooLargeError):
        prepare_case(schema_case(body="x" * (2 * 1024 * 1024 + 1)), redact=identity)


def test_a_snapshot_carries_the_kind_only_when_it_is_not_an_exchange() -> None:
    exchange, schema = prepare_cases([exchange_case(), schema_case(expect="invalid")], redact=identity)
    assert "kind" not in exchange.snapshot()
    assert schema.snapshot() == {
        "name": "Payload for Order",
        "expect": "invalid",
        "operation": None,
        "tags": [],
        "enabled": True,
        "exchange": {"format": FORMAT, "schema": "Order", "body": {"json": {"id": 1, "total": 12.5}}},
        "redactions": [],
        "kind": "schema",
    }


def test_the_hash_of_exchange_cases_is_what_it_was_before_schema_cases() -> None:
    """Hash stability: SHA-256 of the canonical JSON of the SCT-3.1 snapshot, written out here by hand."""
    cases = prepare_cases([exchange_case()], redact=identity)
    snapshot = [
        {
            "name": "One order",
            "expect": "valid",
            "operation": None,
            "tags": [],
            "enabled": True,
            "exchange": {
                "protocol": "http",
                "request": {"method": "GET", "path": "/orders/1", "headers": []},
                "response": {
                    "status": 200,
                    "headers": [],
                    "body": {"contentType": "application/json", "json": {"id": 1, "total": 1}},
                },
            },
            "redactions": [],
        }
    ]
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert cases_hash(cases) == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def test_the_hash_tells_schema_cases_apart() -> None:
    one = cases_hash(prepare_cases([schema_case()], redact=identity))
    assert one == cases_hash(prepare_cases([schema_case()], redact=identity))
    assert one != cases_hash(prepare_cases([schema_case(expect="invalid")], redact=identity))
    assert one != cases_hash(prepare_cases([schema_case("Orders")], redact=identity))
    assert one != cases_hash(prepare_cases([schema_case(body={"id": 2, "total": 1})], redact=identity))


def test_a_json_text_or_base64_body_gives_the_value_to_check() -> None:
    assert payload_instance({"json": {"id": 1}}) == ({"id": 1}, None)
    assert payload_instance({"json": None}) == (None, None)
    assert payload_instance({"text": '{"id": 1}'}) == ({"id": 1}, None)
    assert payload_instance({"base64": "eyJpZCI6IDF9"}) == ({"id": 1}, None)
    value, reason = payload_instance({"text": "id=1"})
    assert value is None and reason is not None and "`text` body is not JSON" in reason
    assert "`base64`" in (payload_instance({"base64": "/w=="})[1] or "")


# ------------------------------------------------------------------------------------- redaction


def test_body_values_are_redacted_with_pointers_under_body() -> None:
    redact = build_redactor(document=DOCUMENT)
    case = prepare_case(schema_case(body={"id": 1, "total": 2, "apiKey": SECRET, "note": "ok"}), redact=redact)
    assert case.redactions == ("/body/json/apiKey",)
    # Restored from the schema the case names, so the case still validates.
    assert case.exchange["body"]["json"] == {"id": 1, "total": 2, "apiKey": "key-example", "note": "ok"}
    assert case.exchange["schema"] == "Order" and SECRET not in json.dumps(case.snapshot())


def test_a_schema_named_by_pointer_restores_values_too() -> None:
    redact = build_redactor(document=DOCUMENT)
    case = prepare_case(schema_case("/components/schemas/Order", body={"apiKey": SECRET}), redact=redact)
    assert case.exchange["body"]["json"] == {"apiKey": "key-example"} and case.redactions == ("/body/json/apiKey",)


def test_a_version_without_operations_still_restores_from_its_schemas() -> None:
    redacted, pointers = build_redactor(document=SCHEMAS_ONLY)(
        {"format": FORMAT, "schema": "Order", "body": {"json": {"apiKey": SECRET}}, "expect": "valid"}
    )
    assert redacted["body"]["json"]["apiKey"] == "key-example" and pointers == ["/body/json/apiKey"]


def test_a_schema_the_version_lacks_gets_a_value_of_the_same_type() -> None:
    for document in (DOCUMENT, None):
        redacted, pointers = build_redactor(document=document)(
            {
                "format": FORMAT,
                "schema": "Gone",
                "body": {"json": {"lines": [{"password": "hunter2hunter2"}], "apiKey": SECRET}},
                "expect": "valid",
            }
        )
        assert redacted["body"]["json"] == {"lines": [{"password": "redacted"}], "apiKey": "redacted"}
        assert pointers == ["/body/json/lines/0/password", "/body/json/apiKey"]


def test_a_text_body_is_scrubbed_in_place_and_a_clean_body_is_untouched() -> None:
    redact = build_redactor(document=DOCUMENT)
    text = prepare_case(
        {"kind": "schema", "payload": {"schema": "Order", "body": {"text": f"token={SECRET}"}}}, redact=redact
    )
    assert text.redactions == ("/body/text",) and SECRET not in text.exchange["body"]["text"]
    clean = prepare_case(schema_case(), redact=redact)
    assert clean.redactions == () and clean.exchange["body"] == {"json": {"id": 1, "total": 12.5}}


def test_only_the_body_is_read_for_secrets() -> None:
    """The schema's name and the case's name are not payload values: they are stored as written."""
    redact = build_redactor(document=DOCUMENT)
    case = prepare_case(schema_case("Order", name="apiKey check"), redact=redact)
    assert case.name == "apiKey check" and case.redactions == ()


def test_a_value_left_behind_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import contract_redaction

    monkeypatch.setattr(contract_redaction._ContractRedactor, "apply", lambda self, exchange, hits, **_: [])
    with pytest.raises(ContractRedactionError) as caught:
        prepare_case(schema_case(body={"apiKey": SECRET}), redact=build_redactor(document=DOCUMENT))
    assert caught.value.code == "contracts-redaction-incomplete" and SECRET not in str(caught.value)


# ----------------------------------------------------------------------------------- the service


def stored(raws: List[Dict[str, Any]], redact: Any = identity) -> List[Dict[str, Any]]:
    """Cases as :func:`app.contract_store.list_cases` reads them."""
    out = []
    for position, case in enumerate(prepare_cases(raws, redact=redact)):
        out.append(
            {
                "id": f"c{position}",
                "position": position,
                "kind": case.kind,
                "name": case.name,
                "exchange": None if case.is_schema else case.as_exchange(),
                "trace": None,
                "payload": case.as_payload() if case.is_schema else None,
                "expect": case.expect,
                "operation": case.operation,
                "tags": list(case.tags),
                "enabled": case.enabled,
                "redactions": list(case.redactions),
            }
        )
    return out


def test_a_stored_schema_case_goes_back_in_as_it_came_out() -> None:
    current = stored([schema_case(name="One order", expect="invalid") | {"tags": ["smoke"]}])
    again = case_input(current[0])
    assert again == {
        "kind": "schema",
        "payload": current[0]["payload"],
        "id": "c0",
        "tags": ["smoke"],
        "enabled": True,
    }
    assert (
        prepare_case(again, redact=identity).snapshot()
        == prepare_case(
            schema_case(name="One order", expect="invalid") | {"tags": ["smoke"]}, redact=identity
        ).snapshot()
    )


def test_a_patch_changes_name_expect_payload_tags_and_enabled() -> None:
    current = stored([exchange_case(), schema_case(name="One order")])
    assert SCHEMA_CASE_EDITABLE == {"name", "expect", "payload", "tags", "enabled"}
    cases, previous = update_case(
        current, "c1", {"name": "Renamed", "expect": "invalid", "enabled": False, "tags": ["x"]}
    )
    edited = prepare_cases(cases, redact=identity)[1]
    assert (edited.name, edited.expect, edited.enabled, edited.tags) == ("Renamed", "invalid", False, ("x",))
    assert edited.exchange["schema"] == "Order" and previous == current

    # A new document keeps the name and expectation it does not state.
    cases, _ = update_case(current, "c1", {"payload": {"schema": "Orders", "body": {"json": [1]}}})
    replaced = prepare_cases(cases, redact=identity)[1]
    assert (replaced.name, replaced.expect) == ("One order", "valid")
    assert replaced.exchange == {"format": FORMAT, "schema": "Orders", "body": {"json": [1]}}

    # Both at once: the document first, then the fields.
    cases, _ = update_case(
        current, "c1", {"payload": {"schema": "Orders", "body": {"json": 1}, "expect": "invalid"}, "expect": "valid"}
    )
    assert prepare_cases(cases, redact=identity)[1].expect == "valid"


@pytest.mark.parametrize("field", ["operation", "request", "response", "protocol", "trace", "event"])
def test_a_patch_refuses_what_a_schema_case_does_not_have(field: str) -> None:
    current = stored([schema_case()])
    with pytest.raises(ContractInvalidError) as caught:
        update_case(current, "c0", {field: {}})
    assert caught.value.location == field and "a schema case" in str(caught.value)


def test_a_patch_refuses_a_payload_on_an_exchange_case_or_one_that_is_not_an_object() -> None:
    current = stored([exchange_case(), schema_case()])
    with pytest.raises(ContractInvalidError) as caught:
        update_case(current, "c0", {"payload": {"schema": "Order", "body": {"json": 1}}})
    assert "an exchange case" in str(caught.value)
    with pytest.raises(ContractInvalidError) as caught:
        update_case(current, "c1", {"payload": "Order"})
    assert caught.value.location == "payload"


def test_reordering_keeps_schema_cases_whole() -> None:
    current = stored([exchange_case(), schema_case(name="A"), schema_case("Orders", name="B", expect="invalid")])
    cases, previous = reorder_cases(current, ["c2", "c0", "c1"])
    reordered = prepare_cases(cases, redact=identity)
    assert [case.name for case in reordered] == ["B", "One order", "A"]
    assert [case.kind for case in reordered] == ["schema", "exchange", "schema"]
    assert reordered[0].expect == "invalid" and [case["id"] for case in previous if case] == ["c2", "c0", "c1"]


def test_an_unchanged_schema_case_keeps_its_stored_redactions() -> None:
    """A reorder or an edit of another case must not redact a case twice (its restored value reads as clean)."""
    bound = BoundVersion(reference="x", document=DOCUMENT, schemas=DOCUMENT)
    first = stored(
        [schema_case(body={"id": 1, "total": 2, "apiKey": SECRET})], redact=build_redactor(document=DOCUMENT)
    )
    assert first[0]["redactions"] == ["/body/json/apiKey"]
    cases, previous = update_case(first, "c0", {"tags": ["later"]})
    again = prepare_cases(cases, redact=build_case_redactor(bound, previous=previous))
    assert (
        again[0].redactions == ("/body/json/apiKey",) and again[0].exchange["body"]["json"]["apiKey"] == "key-example"
    )
    # An edited body keeps the pointer whose value is still the replaced one.
    cases, previous = update_case(
        first, "c0", {"payload": {"schema": "Order", "body": {"json": {"id": 9, "total": 2, "apiKey": "key-example"}}}}
    )
    edited = prepare_cases(cases, redact=build_case_redactor(bound, previous=previous))
    assert edited[0].redactions == ("/body/json/apiKey",) and edited[0].exchange["body"]["json"]["id"] == 9


def test_advice_says_whether_the_version_has_the_schema() -> None:
    bound = BoundVersion(reference="project/shop/latest", document=DOCUMENT, schemas=DOCUMENT)
    advice = case_advice(bound, stored([schema_case(), schema_case("Gone"), schema_case(INLINE), exchange_case()]))
    assert advice["status"] == ADVICE_RESOLVED and advice["unresolved"] == 1
    assert [(entry["resolved"], entry["outcome"]) for entry in advice["cases"]] == [
        (True, "schema"),
        (False, "schema-missing"),
        (True, "schema"),
        (True, "matched"),
    ]
    assert advice["cases"][0]["operation"] is None and "payload.target" in advice["cases"][1]["reason"]


def test_advice_on_a_version_with_schemas_and_no_operations() -> None:
    bound = BoundVersion(reference="project/shop/latest", problem=NO_OPERATIONS, schemas=SCHEMAS_ONLY)
    assert bound.document is None and bound.has_schema("Order") and not bound.has_schema("Gone")
    advice = case_advice(bound, stored([schema_case(), exchange_case()]))
    assert advice["status"] == ADVICE_RESOLVED
    assert [(entry["resolved"], entry["outcome"]) for entry in advice["cases"]] == [
        (True, "schema"),
        (False, OUTCOME_NO_OPERATIONS),
    ]
    assert advice["cases"][1]["reason"] == NO_OPERATIONS
    # Without a schema case nothing changes: the advice is unavailable, with the reason.
    only_exchanges = case_advice(bound, stored([exchange_case()]))
    assert only_exchanges["status"] == ADVICE_UNAVAILABLE and only_exchanges["reason"] == NO_OPERATIONS


def test_advice_is_unavailable_when_the_version_cannot_be_read() -> None:
    bound = BoundVersion(reference="x", problem="No published version yet.")
    assert bound.has_schema("Order") is None
    assert case_advice(bound, stored([schema_case()]))["status"] == ADVICE_UNAVAILABLE


def test_the_bound_version_keeps_the_schemas_of_a_version_with_nothing_to_call(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: List[Dict[str, Any]] = []

    def read(ref: str, **options: Any) -> CheckSpec:
        asked.append(options)
        return CheckSpec(ref=ref, document=SCHEMAS_ONLY, coordinates={"revisionId": "rev-1"}, unreadable=NO_OPERATIONS)

    monkeypatch.setattr("app.contract_service.load_spec", read)
    database = SimpleNamespace(execute_query=lambda query, params: [])
    bound = load_bound_version({"project": {"slug": "shop"}, "version_policy": "latest-published"}, "t", database)
    assert asked[0]["require_operations"] is False
    assert bound.document is None and bound.spec is None and bound.problem == NO_OPERATIONS
    assert bound.schemas is SCHEMAS_ONLY and bound.version == {"revision_id": "rev-1", "version_label": None}


# ------------------------------------------------------------------------------ the check engine

_SERVICE = "app.contract_check_service"


def _load(document: Any, **options: Any) -> CheckSpec:
    """``load_spec`` of a version whose rendering is ``document`` and which has nothing else to call."""
    database = MagicMock()
    database.get_version_source_projection.return_value = {"id": "a1", "project_slug": "shop", "version_label": "1"}
    rendered = MagicMock()
    rendered.json.return_value = document
    rendered.sha256 = "abc"
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value={"id": "a1", "slug": "shop"}),
        patch(f"{_SERVICE}.resolve_revision_id", return_value="r-1"),
        patch(f"{_SERVICE}.rendered_document", return_value=None if document is None else rendered),
        patch(f"{_SERVICE}.revision_asyncapi", return_value=None),
        patch(f"{_SERVICE}.revision_graphql", return_value=None),
    ):
        return load_spec("project/shop/1", tenant_id="t1", database=database, **options)


def test_a_version_with_nothing_to_call_is_read_for_its_schemas_when_asked() -> None:
    with pytest.raises(CheckError) as refused:
        _load(SCHEMAS_ONLY)
    assert refused.value.status_code == 422 and refused.value.code == CODE_SPEC_UNREADABLE
    assert refused.value.message == NO_OPERATIONS
    spec = _load(SCHEMAS_ONLY, require_operations=False)
    assert spec.unreadable == NO_OPERATIONS and spec.document == SCHEMAS_ONLY
    assert spec.coordinates["revisionId"] == "r-1" and spec.coordinates["sha256"] == "abc"
    assert _load(None, require_operations=False).document == {}
    # A version with operations reads the same either way.
    assert _load(DOCUMENT, require_operations=False).unreadable is None and _load(DOCUMENT).unreadable is None


def test_every_exchange_is_unchecked_against_a_version_read_for_its_schemas() -> None:
    spec = CheckSpec(ref="project/shop/1", document=SCHEMAS_ONLY, unreadable=NO_OPERATIONS)
    exchanges = [
        normalize_exchange(exchange_case()),
        normalize_exchange({"protocol": "message", "message": {"channel": "orders", "payload": {"json": {}}}}),
        normalize_exchange({**exchange_case("Negative"), "expect": "invalid"}),
    ]
    report = check_exchanges(spec, exchanges, today=TODAY)
    assert report["verdict"] == "unchecked" and report["summary"]["unresolved"] == 3
    for entry in report["exchanges"]:
        assert entry["verdict"] == "unchecked" and entry["reason"] == NO_OPERATIONS and entry["findings"] == []
        assert entry["resolution"]["outcome"] == OUTCOME_NO_OPERATIONS
    assert report["coverage"]["total"] == 0


# ------------------------------------------------------------------------------------------ runs


def test_a_valid_and_an_invalid_payload() -> None:
    plan = plan_for([schema_case(name="Fits"), schema_case(name="Breaks", body={"total": "12.50"})])
    rows = check_cases(plan, plan.cases)
    fits, breaks = (row["entry"] for row in rows)
    assert [row["verdict"] for row in rows] == ["passed", "failed"] and [row["operation"] for row in rows] == [
        None,
        None,
    ]
    assert fits == {
        "name": "Fits",
        "index": 0,
        "caseIndex": 0,
        "kind": "schema",
        "target": {"name": "Order", "pointer": "/components/schemas/Order"},
        "mode": "provider",
        "verdict": "passed",
        "expect": "valid",
        "profile": "balanced",
        "findings": [],
        "unchecked": [],
        "expiredIgnores": [],
        "counts": {"findings": 0, "errors": 0, "warnings": 0, "info": 0, "ignored": 0, "byCode": []},
    }
    assert {finding["code"] for finding in breaks["findings"]} == {"payload.schema"}
    assert sorted(finding["exchangePointer"] for finding in breaks["findings"]) == ["/id", "/total"]
    assert all("specFragment" in finding for finding in breaks["findings"])
    assert breaks["counts"]["errors"] == 2 and "resolution" not in breaks


def test_a_negative_case_passes_when_the_schema_rejects_it_and_fails_when_it_does_not() -> None:
    rejected, accepted = entries_of(
        plan_for([schema_case(body={"total": "12.50"}, expect="invalid"), schema_case(expect="invalid")])
    )
    assert rejected["verdict"] == "passed" and rejected["expect"] == "invalid"
    assert {item["code"] for item in rejected["rejectedBy"]} == {"payload.schema"} and "as expected" in rejected[
        "reason"
    ]
    assert accepted["verdict"] == "failed" and accepted["expect"] == "invalid" and accepted["reason"]


def test_a_removed_schema_fails_with_payload_target() -> None:
    """A removed schema is a break, so the case fails: it is not left unchecked."""
    entry = entries_of(plan_for([schema_case()], {**SCHEMAS_ONLY, "components": {"schemas": {}}}))[0]
    assert entry["verdict"] == "failed" and [finding["code"] for finding in entry["findings"]] == ["payload.target"]
    assert entry["target"] == {"name": "Order", "pointer": "/components/schemas/Order"}
    assert entry["findings"][0]["severity"] == "error" and entry["findings"][0]["actual"] == "Order"
    # The same against a version that has no document at all.
    assert entries_of(plan_for([schema_case()], {}))[0]["verdict"] == "failed"


def test_a_renamed_schema_fails_and_names_the_closest_ones() -> None:
    entry = entries_of(plan_for([schema_case()], RENAMED))[0]
    finding = entry["findings"][0]
    assert entry["verdict"] == "failed" and finding["code"] == "payload.target"
    assert "did you mean 'Orders'" in finding["message"] and finding["expected"] == ["OrderLine", "Orders"]


def test_a_negative_case_of_a_removed_schema_fails_too() -> None:
    entry = entries_of(plan_for([schema_case(expect="invalid")], RENAMED))[0]
    assert entry["verdict"] == "failed" and "does not have its schema" in entry["reason"]


def test_a_schema_named_by_pointer_is_checked_and_a_removed_one_fails() -> None:
    inline = entries_of(plan_for([schema_case(INLINE, body={"id": "one", "total": 1})]))[0]
    assert inline["verdict"] == "failed" and inline["target"] == {"name": None, "pointer": INLINE}
    gone = entries_of(plan_for([schema_case(INLINE)], SCHEMAS_ONLY))[0]
    assert gone["verdict"] == "failed" and gone["findings"][0]["code"] == "payload.target"
    assert gone["target"] == {"name": None, "pointer": INLINE}


def test_a_body_that_is_not_json_is_unchecked_with_the_reason() -> None:
    entry = entries_of(plan_for([{"kind": "schema", "payload": {"schema": "Order", "body": {"text": "id=1"}}}]))[0]
    assert entry["verdict"] == "unchecked" and "not JSON" in entry["reason"]
    assert entry["unchecked"] == [{"part": "body", "exchangePointer": "", "reason": entry["reason"]}]
    assert entry["target"] == {"name": "Order", "pointer": None}
    text = entries_of(
        plan_for([{"kind": "schema", "payload": {"schema": "Order", "body": {"text": '{"id":1,"total":1}'}}}])
    )
    assert text[0]["verdict"] == "passed"


def test_the_contracts_own_profile_mode_and_ignore_rules_apply() -> None:
    extra = schema_case(body={"id": 1, "total": 1, "coupon": "X"})
    assert entries_of(plan_for([extra]))[0]["verdict"] == "passed"
    strict = entries_of(plan_for([extra], profile="strict"))[0]
    assert strict["verdict"] == "failed" and strict["findings"][0]["code"] == "payload.undeclared"
    assert strict["profile"] == "strict"

    # Consumer reading: `required` is lifted, an undeclared property is an error in every profile.
    partial = schema_case(body={"id": 1})
    assert entries_of(plan_for([partial]))[0]["verdict"] == "failed"
    consumer = entries_of(plan_for([partial], mode="consumer"))[0]
    assert consumer["verdict"] == "passed" and consumer["mode"] == "consumer"
    assert entries_of(plan_for([extra], mode="consumer"))[0]["verdict"] == "failed"

    # An ignore rule that names the schema; one that names an operation never matches a payload.
    by_schema = [{"code": "payload.undeclared", "schema": "Order", "reason": "Coupons are rolling out"}]
    ignored = entries_of(plan_for([extra], profile="strict", ignore=by_schema))[0]
    assert ignored["verdict"] == "passed" and ignored["counts"]["ignored"] == 1
    by_operation = [{"code": "payload.undeclared", "operation": "getOrder", "reason": "Not this one"}]
    assert entries_of(plan_for([extra], profile="strict", ignore=by_operation))[0]["verdict"] == "failed"


def test_a_mixed_contract_checks_each_case_by_its_kind() -> None:
    plan = plan_for(
        [exchange_case(), schema_case(body={"id": "x"}), exchange_case("Wrong id", order_id="one"), schema_case()]
    )
    rows = check_cases(plan, plan.cases)
    assert [row["verdict"] for row in rows] == ["passed", "failed", "failed", "passed"]
    assert [row["entry"].get("kind") for row in rows] == [None, "schema", None, "schema"]
    assert [row["entry"]["index"] for row in rows] == [0, 1, 2, 3]
    assert rows[0]["operation"]["operationId"] == "getOrder" and rows[1]["operation"] is None

    entries = [row["entry"] for row in rows]
    summary = summary_of(entries)
    assert summary["exchanges"] == 4 and summary["byVerdict"] == {"passed": 2, "failed": 2, "unchecked": 0}
    # A schema case names a schema and no operation: it is in neither count.
    assert summary["unresolved"] == 0 and [row["operationId"] for row in summary["byOperation"]] == ["getOrder"]
    assert {row["code"] for row in summary["byCode"]} == {"payload.schema", "response.body.schema"}
    assert [entry.get("kind") for entry in coverage_entries(entries)] == [None, None]


def test_a_version_without_operations_checks_schema_cases_and_leaves_exchanges_unchecked() -> None:
    plan = plan_for([exchange_case(), schema_case(), schema_case(body={})], SCHEMAS_ONLY, unreadable=NO_OPERATIONS)
    exchange, fits, breaks = entries_of(plan)
    assert exchange["verdict"] == "unchecked" and exchange["reason"] == NO_OPERATIONS
    assert exchange["resolution"]["outcome"] == OUTCOME_NO_OPERATIONS
    assert (fits["verdict"], breaks["verdict"]) == ("passed", "failed")
    # Schema cases alone decide such a run.
    only = plan_for([schema_case()], SCHEMAS_ONLY, unreadable=NO_OPERATIONS)
    assert [entry["verdict"] for entry in entries_of(only)] == ["passed"]


def test_a_trace_case_is_unchecked_against_a_version_without_operations() -> None:
    trace = {"workflow": {"id": "checkout"}, "steps": [{"stepId": "one", **exchange_case()}]}
    plan = plan_for([{"kind": "trace", "trace": trace}, schema_case()], SCHEMAS_ONLY, unreadable=NO_OPERATIONS)
    rows = check_cases(plan, plan.cases, workflows=lambda ref, workflow_id: pytest.fail("no workflow is read"))
    assert rows[0]["entry"]["kind"] == "trace" and rows[0]["verdict"] == "unchecked"
    assert rows[0]["entry"]["reason"] == NO_OPERATIONS and rows[1]["verdict"] == "passed"


def test_a_live_run_does_not_send_a_schema_case(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.contract_run_service.check_live_cases", lambda *a, **k: pytest.fail("nothing to send"))
    entry = entries_of(plan_for([schema_case(expect="invalid")], live=object()))[0]
    assert entry["verdict"] == "unchecked" and entry["kind"] == "schema" and entry["expect"] == "invalid"
    assert entry["live"] == {"sent": False, "outcome": "not-sent", "reason": entry["reason"]}
    assert entry["target"] == {"name": "Order", "pointer": None}


def test_the_checker_is_built_once_per_run() -> None:
    plan = plan_for([schema_case(), schema_case()])
    assert plan.schema_checker() is plan.schema_checker()


def test_the_run_reads_cases_from_the_revision_snapshot() -> None:
    snapshot = [
        case.snapshot()
        for case in prepare_cases([schema_case(name="A", expect="invalid"), exchange_case()], redact=identity)
    ]
    snapshot.append({**snapshot[0], "name": "Off", "enabled": False})
    cases, disabled = select_cases(snapshot, [])
    assert disabled == 1 and [case.kind for case in cases] == ["schema", "exchange"]
    assert has_schema_cases(cases) and not has_schema_cases(cases[1:])
    assert cases[0].exchange == {
        "format": FORMAT,
        "name": "A",
        "schema": "Order",
        "body": {"json": {"id": 1, "total": 12.5}},
        "expect": "invalid",
    }
    # A kind this server does not know is not guessed at: it reads as an exchange, as before.
    assert select_cases([{**snapshot[1], "kind": "other"}], [])[0][0].kind == "exchange"


def test_the_target_is_read_without_operations_only_for_schema_cases() -> None:
    contract = {"project": {"slug": "shop", "deleted": False}, "version_policy": "latest-published"}
    asked: List[Dict[str, Any]] = []

    def loader(ref: str, **options: Any) -> CheckSpec:
        asked.append(options)
        return CheckSpec(ref=ref, document=SCHEMAS_ONLY, coordinates={"revisionId": "r1", "versionLabel": "1"})

    resolve_target(contract, "t", object(), loader=loader)
    resolve_target(contract, "t", object(), loader=loader, schema_cases=True)
    assert "require_operations" not in asked[0] and asked[1]["require_operations"] is False


def test_exports_render_schema_entries() -> None:
    plan = plan_for(
        [
            schema_case(name="Fits"),
            schema_case(name="Breaks", body={"total": "12.50"}),
            schema_case("Gone", name="Removed"),
        ]
    )
    stored_cases = [{"entry": entry} for entry in entries_of(plan)]
    run = {
        "number": 1,
        "revision_number": 1,
        "spec_ref": "project/shop/1.0.0",
        "profile": "balanced",
        "mode": "provider",
        "trigger": "manual",
        "verdict": "failed",
        "counts": {"passed": 1, "failed": 2, "unchecked": 0, "disabled": 0},
        "report_extra": {},
    }
    report = run_report({"slug": "orders", "name": "Orders"}, run, stored_cases)
    assert report["summary"]["byVerdict"] == {"passed": 1, "failed": 2, "unchecked": 0}
    assert report["summary"]["unresolved"] == 0 and report["summary"]["byOperation"] == []
    markdown = render_markdown(report)
    assert "Breaks" in markdown and "payload.schema" in markdown and "payload.target" in markdown
    junit = render_junit(report)
    assert junit.count("<testcase") == 3 and junit.count("<failure") == 2
    sarif = json.loads(render_sarif(report))
    assert {result["ruleId"] for result in sarif["runs"][0]["results"]} == {
        "apiome-contract-check/payload.schema",
        "apiome-contract-check/payload.target",
    }


# ------------------------------------------------------------------ consumers that leave it out


def test_consumer_sync_leaves_schema_cases_out() -> None:
    """A consumer's declared surface is made of operations: a schema case names none (SCT-9.11 decides)."""
    plan = plan_for([exchange_case(), schema_case()])
    pairs = list(_checked_exchanges(plan.cases, entries_of(plan)))
    assert len(pairs) == 1 and pairs[0][0]["request"]["path"] == "/orders/1"
    only_schema = [RunCase(position=0, index=0, case_id=None, name="P", exchange={}, kind="schema")]
    assert list(_checked_exchanges(only_schema, [{}])) == []


def test_a_contract_file_refuses_a_contract_that_holds_schema_cases() -> None:
    """A file has no form for a schema case yet: an export would hide them and an import delete them."""
    _refuse_schema_cases(stored([exchange_case()]), importing=True)
    _refuse_schema_cases([], importing=False)
    current = stored([exchange_case()] + [schema_case(name=f"P{n}") for n in range(5)])
    for importing, hint in ((False, "cases route"), (True, "would delete them")):
        with pytest.raises(HTTPException) as caught:
            _refuse_schema_cases(current, importing=importing)
        detail = caught.value.detail
        assert caught.value.status_code == 409 and detail["code"] == CODE_FILE_SCHEMA_CASES
        assert detail["cases"] == ["P0", "P1", "P2", "P3", "P4"]
        assert "'P0', 'P1', 'P2' and 2 more" in detail["message"] and hint in detail["message"]
