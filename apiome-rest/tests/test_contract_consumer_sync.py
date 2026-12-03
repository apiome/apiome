"""What a saved contract's run says its consumer uses — SCT-7.4 (#7415)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from app import contract_run_service
from app.change_taxonomy import classify_openapi_changes
from app.consumer_contract import (
    REASON_SCHEMA_WITHOUT_OPERATION,
    SOURCE_CONTRACT,
    ConsumerContractRecord,
    ConsumerContractSurface,
    ConsumerRecord,
    ConsumerSummary,
    SavedContractUse,
    UnresolvedInteraction,
    contract_pointers,
    declared_records,
    declares_use,
)
from app.consumer_impact import analyze_consumer_impact
from app.contract_consumer_sync import declare_run_surface, surface_of_run
from app.contract_run_service import RunCase

PET = "/components/schemas/Pet/properties"
GET_PET = "/paths/~1pets~1{petId}/get"
POST_PETS = "/paths/~1pets/post"

DOCUMENT: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Pets", "version": "1.0.0"},
    "paths": {
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "summary": "Read a pet",
                "parameters": [
                    {"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}},
                    {"name": "fields", "in": "query", "schema": {"type": "string"}},
                    {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                    {"name": "session", "in": "cookie", "schema": {"type": "string"}},
                    {"name": "unused", "in": "query", "schema": {"type": "string"}},
                ],
                "responses": {
                    "2XX": {
                        "description": "ok",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}},
                    }
                },
            }
        },
        "/pets": {
            "post": {
                "operationId": "addPet",
                "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}}},
                "responses": {"201": {"description": "created"}},
            }
        },
        "/search": {
            "get": {
                "parameters": [{"name": "filter", "in": "query", "style": "deepObject", "schema": {"type": "object"}}],
                "responses": {"200": {"description": "ok"}},
            }
        },
    },
    "components": {
        "schemas": {
            "Pet": {"type": "object", "properties": {"id": {"type": "integer"}, "name": {"type": "string"}}}
        }
    },
}


def _case(exchange: Dict[str, Any], kind: str = "exchange", name: str = "a case") -> RunCase:
    return RunCase(position=0, index=0, case_id=None, name=name, exchange=exchange, kind=kind)


def _entry(method: str, path: str, parameters: Optional[Dict[str, str]] = None, **extra: Any) -> Dict[str, Any]:
    return {
        "resolution": {"operation": {"method": method, "path": path}, "pathParameters": parameters or {}},
        **extra,
    }


def _read(**response: Any) -> Dict[str, Any]:
    return {
        "expect": "valid",
        "request": {
            "method": "GET",
            "path": "/pets/1?fields=name",
            "headers": [
                {"name": "x-trace", "value": "t"},
                {"name": "User-Agent", "value": "curl"},
                {"name": "Cookie", "value": "session=abc; other=1"},
            ],
        },
        "response": {
            "status": 200,
            "headers": [],
            "body": {"contentType": "application/json; charset=utf-8", "json": {"name": "Rex"}},
            **response,
        },
    }


READ_ENTRY = _entry("GET", "/pets/{petId}", {"petId": "1"}, responseKey="2XX")


def _paths(surface: Any, location: str) -> List[str]:
    return [f.path for op in surface.operations for f in op.fields if f.location == location]


def test_consumer_reading_declares_the_response_fields_a_case_reads() -> None:
    surface, unresolved = surface_of_run(DOCUMENT, [_case(_read())], [READ_ENTRY], mode="consumer")
    assert unresolved == []
    (operation,) = surface.operations
    assert (operation.method, operation.path, operation.operation_id) == ("get", "/pets/{petId}", "getPet")
    assert operation.pointer == GET_PET and operation.summary == "Read a pet"
    (field,) = [f for f in operation.fields if f.location == "response"]
    assert (field.path, field.status, field.schema_pointer) == ("name", "2XX", f"{PET}/name")
    assert f"{PET}/name" in contract_pointers(surface) and f"{PET}/id" not in contract_pointers(surface)


def test_provider_reading_declares_no_response_field() -> None:
    surface, _ = surface_of_run(DOCUMENT, [_case(_read())], [READ_ENTRY], mode="provider")
    assert _paths(surface, "response") == []
    assert sorted(_paths(surface, "parameter")) == ["X-Trace", "fields", "petId", "session"]


def test_request_body_keys_are_declared() -> None:
    exchange = {
        "request": {
            "method": "POST",
            "path": "/pets",
            "headers": [],
            "body": {"contentType": "application/json", "json": {"name": "Rex", "colour": "brown"}},
        }
    }
    surface, unresolved = surface_of_run(DOCUMENT, [_case(exchange)], [_entry("POST", "/pets")], mode="provider")
    assert _paths(surface, "request") == ["name"]
    assert [(u.reason, u.field_path, u.description) for u in unresolved] == [("field-not-found", "colour", None)]


def test_a_text_body_and_an_unknown_media_type_declare_what_they_can() -> None:
    text = _read(body={"contentType": "text/plain", "text": "Rex"})
    surface, unresolved = surface_of_run(DOCUMENT, [_case(text)], [READ_ENTRY], mode="consumer")
    assert _paths(surface, "response") == [] and unresolved == []
    vendor = _read(body={"contentType": "application/vnd.pets+json", "json": {"name": "Rex"}})
    surface, _ = surface_of_run(DOCUMENT, [_case(vendor)], [READ_ENTRY], mode="consumer")
    assert _paths(surface, "response") == ["name"]  # resolved under the declared JSON type


def test_an_undeclared_query_parameter_is_kept_as_unresolved() -> None:
    exchange = {"request": {"method": "GET", "path": "/pets/1", "query": [{"name": "page", "value": "2"}]}}
    _, unresolved = surface_of_run(DOCUMENT, [_case(exchange)], [READ_ENTRY], mode="provider")
    assert [(u.reason, u.field_path) for u in unresolved] == [("parameter-not-declared", "page")]


def test_a_deep_object_parameter_is_declared_under_its_own_name() -> None:
    exchange = {"request": {"method": "GET", "url": "https://x.test/search?filter%5Bname%5D=Rex"}}
    surface, unresolved = surface_of_run(DOCUMENT, [_case(exchange)], [_entry("GET", "/search")], mode="provider")
    assert _paths(surface, "parameter") == ["filter"] and unresolved == []


def test_a_case_that_expects_a_violation_declares_nothing() -> None:
    surface, unresolved = surface_of_run(
        DOCUMENT, [_case({**_read(), "expect": "invalid"})], [READ_ENTRY], mode="consumer"
    )
    assert surface.operations == [] and unresolved == []


def test_an_unresolved_operation_is_kept_once_without_the_case_name() -> None:
    exchange = {"request": {"method": "GET", "path": "/gone/1?x=1"}}
    cases = [_case(exchange, name="secret"), _case(exchange, name="secret 2")]
    surface, unresolved = surface_of_run(DOCUMENT, cases, [{"resolution": {"operation": None}}, {}], mode="consumer")
    assert surface.operations == []
    (entry,) = unresolved
    assert (entry.reason, entry.method, entry.path) == ("operation-not-found", "get", "/gone/1")
    assert "secret" not in entry.model_dump_json()


def test_a_trace_counts_each_step_that_was_not_superseded() -> None:
    trace = {"steps": [_read(), {"request": {"method": "POST", "path": "/pets"}}]}
    entry = {
        "steps": [
            {**READ_ENTRY, "exchange": 0, "superseded": False},
            {**_entry("POST", "/pets"), "exchange": 1, "superseded": True},
            {**_entry("POST", "/pets"), "exchange": 9, "superseded": False},
        ]
    }
    surface, _ = surface_of_run(DOCUMENT, [_case(trace, kind="trace")], [entry], mode="consumer")
    assert [op.pointer for op in surface.operations] == [GET_PET]
    assert _paths(surface, "response") == ["name"]


def _payload(schema: str = "Pet", expect: str = "valid", name: Any = "Pet") -> Any:
    """A schema case and its entry."""
    case = _case({"schema": schema, "expect": expect, "body": {"json": {"name": "Rex"}}}, kind="schema")
    return case, {"kind": "schema", "expect": expect, "target": {"name": name, "pointer": schema if not name else PET}}


def test_a_schema_case_is_left_out_and_the_surface_says_so() -> None:
    """SCT-9.11: a surface is made of operations, so a schema without one is kept as unresolved, once."""
    pairs = [(_case(_read()), READ_ENTRY), _payload(), _payload(), _payload("/a/schema", name=None)]
    pairs.append(_payload("Never", expect="invalid", name="Never"))
    cases, entries = [list(side) for side in zip(*pairs)]
    surface, unresolved = surface_of_run(DOCUMENT, cases, entries, mode="consumer")
    assert [op.pointer for op in surface.operations] == [GET_PET]
    assert {entry.reason for entry in unresolved} == {REASON_SCHEMA_WITHOUT_OPERATION}
    named, unnamed = unresolved
    assert "'Pet'" in named.message and "'/a/schema'" in unnamed.message


@pytest.mark.parametrize(("pairs", "declares"), [(["payload"], False), (["payload", "exchange"], True)])
def test_a_contract_of_schema_cases_only_declares_no_use(pairs: List[str], declares: bool) -> None:
    """Its revision says what was left out, and never makes the consumer read as unaffected."""
    made = [_payload() if kind == "payload" else (_case(_read()), READ_ENTRY) for kind in pairs]
    cases, entries = [list(side) for side in zip(*made)]
    db = FakeDb(_run())
    assert declare_run_surface(db, "t-1", "r-1", DOCUMENT, cases, entries) == 4
    (written,) = db.written
    record = ConsumerContractRecord(
        id="1",
        consumer_id="c-1",
        revision=4,
        surface=ConsumerContractSurface(**written["surface"]),
        unresolved=[UnresolvedInteraction(**entry) for entry in written["unresolved"]],
    )
    assert record.unresolved and declares_use(record) is declares
    consumer = ConsumerRecord(id="c-1", tenant_id="t-1", project_id="p-1", slug="checkout", name="Checkout")
    summary = ConsumerSummary(consumer=consumer, saved_contracts=[SavedContractUse(slug="pets", surface=record)])
    assert bool(declared_records(summary)) is declares
    report = analyze_consumer_impact(classify_openapi_changes(DOCUMENT, DOCUMENT), [summary])
    assert report.consumers[0].declared is declares and bool(report.consumers[0].saved_contracts) is declares


def test_a_revision_without_operations_or_schemas_still_counts_as_declared() -> None:
    """A published pact with no operation is what it was."""
    assert declares_use(ConsumerContractRecord(id="1", consumer_id="c", revision=1))


# ------------------------------------------------------------------------------------- declaring


class FakeDb:
    """Answers the run and current-surface reads, and keeps what was inserted."""

    def __init__(self, run: Optional[Dict[str, Any]], current: Optional[Dict[str, Any]] = None) -> None:
        self.run, self.current, self.written = run, current, []  # type: ignore[var-annotated]

    def execute_query(self, sql: str, params: Any) -> List[Dict[str, Any]]:
        row = self.run if "contract_run r" in sql else self.current
        return [row] if row else []

    def insert_consumer_contract(self, **fields: Any) -> Dict[str, Any]:
        self.written.append(fields)
        return {"revision": 4}


def _run(**over: Any) -> Dict[str, Any]:
    return {
        "number": 5,
        "verdict": "passed",
        "version_id": "v-1",
        "version_label": "1.0.0",
        "mode": "consumer",
        "actor_label": "ada@example.com",
        "contract_id": "k-1",
        "project_id": "p-1",
        "consumer_id": "c-1",
        **over,
    }


def _declare(db: FakeDb) -> Optional[int]:
    return declare_run_surface(db, "t-1", "r-1", DOCUMENT, [_case(_read())], [READ_ENTRY])


def test_a_passed_run_declares_its_surface() -> None:
    db = FakeDb(_run())
    assert _declare(db) == 4
    (written,) = db.written
    assert written["source"] == SOURCE_CONTRACT and written["saved_contract_id"] == "k-1"
    assert written["source_metadata"] == {"run": 5, "verdict": "passed", "mode": "consumer"}
    assert written["operation_count"] == 1 and f"{PET}/name" in written["surface_pointers"]
    assert written.get("note") is None


def test_nothing_is_declared_without_a_declaring_run() -> None:
    assert _declare(FakeDb(None)) is None


@pytest.mark.parametrize(
    ("verdict", "previous", "declares"),
    [
        ("failed", None, True),  # the first evidence there is
        ("failed", "failed", True),
        ("failed", "passed", False),  # a breaking draft must not erase what it breaks
        ("unchecked", "passed", False),
        ("passed", "failed", True),
        ("passed", "passed", True),
    ],
)
def test_which_verdict_replaces_which(verdict: str, previous: Optional[str], declares: bool) -> None:
    current = {"source_digest": "x", "version_id": "v-0", "source_metadata": {"run": 3, "verdict": previous}}
    db = FakeDb(_run(verdict=verdict), current if previous else None)
    assert (_declare(db) is not None) is declares


def test_an_unchanged_surface_adds_no_revision_and_an_older_run_never_wins() -> None:
    db = FakeDb(_run())
    _declare(db)
    current = {
        "source_digest": db.written[0]["source_digest"],
        "version_id": "v-1",
        "source_metadata": {"run": 4, "verdict": "passed"},
    }
    assert _declare(FakeDb(_run(), current)) is None
    assert _declare(FakeDb(_run(version_id="v-2"), current)) == 4
    newer = {**current, "version_id": "v-0", "source_metadata": {"run": 6, "verdict": "passed"}}
    assert _declare(FakeDb(_run(), newer)) is None


def test_a_fault_never_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: List[str] = []

    def boom(*_: Any) -> None:
        raise RuntimeError("registry down")

    monkeypatch.setattr(contract_run_service, "declare_run_surface", boom)
    monkeypatch.setattr(contract_run_service, "record_run_cases", lambda *a, **k: 0)
    monkeypatch.setattr(contract_run_service, "finish_run", lambda *a, **k: closed.append("finished"))
    monkeypatch.setattr(contract_run_service, "fail_run", lambda *a, **k: closed.append("error"))
    monkeypatch.setattr(contract_run_service, "record_run_completed", lambda *a: None)
    monkeypatch.setattr(contract_run_service, "record_verdict_change", lambda *a: None)
    from tests.test_contract_run_service import _plan

    contract_run_service.execute_run(object(), "t-1", "r-1", _plan([]))
    assert closed == ["finished"]
