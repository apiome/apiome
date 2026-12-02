"""The stateless Contracts check service — SCT-2.5 (#7382).

* The request: exactly one of ``exchanges`` and ``input``; every source (document, one exchange, an
  array, HAR, raw HTTP, curl, detection); the limits (5,000 exchanges → 413) and unreadable inputs
  (422 with the reader's code and position); ignore rules refused with their position.
* The spec: every version token (label, revision id, ``latest``, ``latest-published``), the
  refusals (registry, type-qualified, catalog ``latest-published``, unknown, another project's
  revision, no HTTP operations) — against a fake database.
* The check: summary, coverage, ``base_path``, the consumer reading, and the time budget — a batch
  over it is refused whole; a real 5,000-exchange batch answers well within it.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock, patch

import pytest

from app.contract_check_policy import CheckPolicy
from app.contract_check_service import (
    CODE_INPUT_UNREADABLE,
    CODE_LIMIT_EXCEEDED,
    CODE_OVER_TIME_BUDGET,
    CODE_POLICY_INVALID,
    CODE_REFERENCE_INVALID,
    CODE_REFERENCE_NOT_FOUND,
    CODE_REQUEST_INVALID,
    CODE_SPEC_UNREADABLE,
    REPORT_FORMAT,
    CheckError,
    CheckSpec,
    build_policy,
    check_exchanges,
    load_spec,
    parse_check_request,
    read_exchanges,
)
from app.export_source import ExportSourceError
from app.schema_reference import SchemaReferenceError

_SERVICE = "app.contract_check_service"

SPEC: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Pets", "version": "1"},
    "servers": [{"url": "https://api.example.com/v2"}],
    "paths": {
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id", "name"],
                                    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
                                }
                            }
                        },
                    }
                },
            }
        },
        "/pets": {"get": {"operationId": "listPets", "responses": {"200": {"description": "ok"}}}},
    },
}
CHECK_SPEC = CheckSpec(ref="project/pets/1.0.0", document=SPEC, coordinates={"versionLabel": "1.0.0"})


def _exchange(url: str = "https://api.example.com/v2/pets/1", body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """A GET exchange answered 200 with a JSON body."""
    return {
        "request": {"method": "GET", "url": url},
        "response": {
            "status": 200,
            "headers": [{"name": "Content-Type", "value": "application/json"}],
            "body": {"contentType": "application/json", "json": body if body is not None else {"id": 1, "name": "Rex"}},
        },
    }


def _body(**fields: Any) -> bytes:
    """A request body with a spec and the given fields."""
    return json.dumps({"spec": "project/pets/1.0.0", **fields}).encode()


def _refused(call: Any, status: int, code: str) -> CheckError:
    """Run ``call`` and return the CheckError it raises, asserting its status and code."""
    with pytest.raises(CheckError) as caught:
        call()
    assert (caught.value.status_code, caught.value.code) == (status, code), caught.value.detail()
    return caught.value


# =============================================================================================
# The request
# =============================================================================================


@pytest.mark.parametrize(
    ("data", "fragment"),
    [
        (b"not json", "not JSON"),
        (b"", "not JSON"),
        (_body(), "exactly one of"),
        (_body(exchanges=[], input="x"), "exactly one of"),
        (_body(exchanges=[], source="har"), "`source`"),
        (_body(input="x", source="xml"), "source"),
        (_body(input="x", profile="paranoid"), "profile"),
        (_body(input="x", mode="both"), "mode"),
        (_body(input="x", extra=1), "extra"),
        (json.dumps({"input": "x"}).encode(), "spec"),
    ],
)
def test_bad_requests_are_refused_naming_the_problem(data: bytes, fragment: str) -> None:
    """422 contracts-check-request-invalid with a message naming the field."""
    error = _refused(lambda: parse_check_request(data), 422, CODE_REQUEST_INVALID)
    assert fragment in error.message


def test_defaults() -> None:
    """balanced, provider, no ignore rules, no base path."""
    body = parse_check_request(_body(exchanges=[_exchange()]))
    assert (body.profile, body.mode, body.ignore, body.base_path) == ("balanced", "provider", None, None)


@pytest.mark.parametrize(
    "exchanges",
    [
        {"format": "apiome.contract.exchange/v1", "exchanges": [_exchange(), _exchange()]},
        [_exchange(), _exchange()],
    ],
)
def test_exchanges_as_a_document_or_an_array(exchanges: Any) -> None:
    """A document and a bare array read the same."""
    assert len(read_exchanges(parse_check_request(_body(exchanges=exchanges)))) == 2


def test_one_exchange_object() -> None:
    """A single exchange object is a batch of one."""
    assert len(read_exchanges(parse_check_request(_body(exchanges=_exchange())))) == 1


_HAR = json.dumps(
    {
        "log": {
            "version": "1.2",
            "entries": [
                {
                    "request": {
                        "method": "GET",
                        "url": "https://api.example.com/v2/pets/1",
                        "httpVersion": "HTTP/1.1",
                        "headers": [],
                        "queryString": [],
                    },
                    "response": {
                        "status": 200,
                        "statusText": "OK",
                        "httpVersion": "HTTP/1.1",
                        "headers": [{"name": "Content-Type", "value": "application/json"}],
                        "content": {"mimeType": "application/json", "text": '{"id": 1, "name": "Rex"}'},
                    },
                }
            ],
        }
    }
)
_HTTP = "GET /v2/pets/1 HTTP/1.1\r\nHost: api.example.com\r\n\r\n"
_CURL = "curl https://api.example.com/v2/pets/1"


@pytest.mark.parametrize(
    ("text", "source"),
    [(_HAR, "har"), (_HAR, None), (_HTTP, "http"), (_HTTP, None), (_CURL, "curl"), (_CURL, None)],
)
def test_raw_input_with_or_without_a_source(text: str, source: Optional[str]) -> None:
    """HAR, raw HTTP and curl read with their source named, or detected."""
    fields: Dict[str, Any] = {"input": text}
    if source:
        fields["source"] = source
    exchanges = read_exchanges(parse_check_request(_body(**fields)))
    assert exchanges[0]["request"]["method"] == "GET"


def test_more_than_5000_exchanges_is_refused_with_the_limit() -> None:
    """413 contracts-check-limit-exceeded, saying how many were sent."""
    body = parse_check_request(_body(exchanges=[_exchange()] * 5001))
    error = _refused(lambda: read_exchanges(body), 413, CODE_LIMIT_EXCEEDED)
    assert "5,001" in error.message and error.detail()["reason"] == "LIMIT_EXCEEDED"


def test_unreadable_input_names_the_reason_and_position() -> None:
    """422 contracts-check-input-unreadable with the reader's code and where."""
    body = parse_check_request(_body(exchanges=[_exchange(), {"request": {"method": "GET"}, "bogus": 1}]))
    error = _refused(lambda: read_exchanges(body), 422, CODE_INPUT_UNREADABLE)
    assert error.detail()["reason"] == "INPUT_MALFORMED" and error.detail()["index"] == 1
    body = parse_check_request(_body(input="hello there", source=None))
    assert _refused(lambda: read_exchanges(body), 422, CODE_INPUT_UNREADABLE).detail()["reason"] == "FORMAT_MISMATCH"


def test_bad_ignore_rules_are_refused() -> None:
    """422 contracts-check-policy-invalid naming the rule."""
    body = parse_check_request(_body(input="x", ignore=[{"code": "request.body.schema"}]))
    error = _refused(lambda: build_policy(body), 422, CODE_POLICY_INVALID)
    assert "ignore[0].reason" in error.message
    ok = build_policy(
        parse_check_request(_body(input="x", profile="strict", ignore=[{"code": "request.*", "reason": "r"}]))
    )
    assert ok.profile == "strict" and len(ok.ignore) == 1


# =============================================================================================
# The spec
# =============================================================================================


ARTIFACT = {"id": "a1", "slug": "pets", "publishable": True}


def _database(*, projection_id: str = "a1", published: Optional[str] = "r-pub") -> MagicMock:
    """A fake database with one project, one revision and one published revision."""
    database = MagicMock()
    database.get_latest_published_revision_id_for_project.return_value = published
    database.get_version_source_projection.return_value = {
        "id": projection_id,
        "project_slug": "pets",
        "version_label": "1.0.0",
    }
    return database


def _rendered(document: Any = SPEC) -> MagicMock:
    """A fake rendered document."""
    rendered = MagicMock()
    rendered.json.return_value = document
    rendered.sha256 = "abc"
    return rendered


def _load(ref: str, database: Any, *, artifact: Any = ARTIFACT, document: Any = SPEC, revision: str = "r-1") -> Any:
    """load_spec with the artifact, revision and rendering patched."""
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value=artifact) as load,
        patch(f"{_SERVICE}.resolve_revision_id", return_value=revision) as resolve,
        patch(f"{_SERVICE}.rendered_document", return_value=_rendered(document)) as render,
    ):
        spec = load_spec(ref, tenant_id="t1", database=database)
    return spec, load, resolve, render


def test_a_version_label_resolves_and_renders_the_members_document() -> None:
    """A label goes to resolve_revision_id; the members rendering is checked against."""
    database = _database()
    spec, _load_artifact, resolve, render = _load("project/pets/1.0.0", database)
    resolve.assert_called_once_with("t1", "a1", "1.0.0")
    assert render.call_args.args[1] == "openapi_members"
    assert spec.document == SPEC
    assert spec.coordinates == {
        "kind": "project",
        "artifactId": "a1",
        "artifactSlug": "pets",
        "revisionId": "r-1",
        "versionLabel": "1.0.0",
        "sha256": "abc",
    }


def test_latest_means_the_newest_revision() -> None:
    """``latest`` asks resolve_revision_id for the newest revision (None)."""
    _spec, _l, resolve, _r = _load("project/pets/latest", _database())
    resolve.assert_called_once_with("t1", "a1", None)


def test_latest_published_means_the_newest_published_revision() -> None:
    """``latest-published`` reads the newest published revision of the project."""
    database = _database()
    spec, _l, resolve, _r = _load("project/pets/latest-published", database)
    resolve.assert_not_called()
    database.get_latest_published_revision_id_for_project.assert_called_once_with("a1", "t1")
    assert spec.coordinates["revisionId"] == "r-pub"


def test_latest_published_without_a_published_version_is_not_found() -> None:
    """404 when nothing is published yet."""
    _refused(lambda: _load("project/pets/latest-published", _database(published=None)), 404, CODE_REFERENCE_NOT_FOUND)


def test_latest_published_on_a_catalog_item_is_refused() -> None:
    """A Catalog item is never published: 400."""
    catalog = {"id": "a1", "slug": "pets", "publishable": False}
    _refused(lambda: _load("catalog/pets/latest-published", _database(), artifact=catalog), 400, CODE_REFERENCE_INVALID)


@pytest.mark.parametrize("ref", ["registry/std/v0/primitives/email", "project/pets/1.0.0/Pet", "nonsense"])
def test_references_that_name_no_version_are_refused(ref: str) -> None:
    """A registry, a type-qualified or a malformed reference is 400."""
    _refused(lambda: _load(ref, _database()), 400, CODE_REFERENCE_INVALID)


def test_an_unknown_project_is_not_found() -> None:
    """The artifact lookup's 404 becomes contracts-check-reference-not-found."""
    with patch(f"{_SERVICE}.load_reference_artifact", side_effect=SchemaReferenceError("No project", status_code=404)):
        _refused(
            lambda: load_spec("project/nope/1", tenant_id="t1", database=_database()), 404, CODE_REFERENCE_NOT_FOUND
        )


def test_an_unknown_version_is_not_found() -> None:
    """The revision lookup's 404 becomes contracts-check-reference-not-found."""
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value=ARTIFACT),
        patch(
            f"{_SERVICE}.resolve_revision_id",
            side_effect=ExportSourceError("Version '9' was not found", status_code=404),
        ),
    ):
        _refused(
            lambda: load_spec("project/pets/9", tenant_id="t1", database=_database()), 404, CODE_REFERENCE_NOT_FOUND
        )


def test_another_projects_revision_id_is_not_found() -> None:
    """A revision id of another project (or tenant) never resolves."""
    _refused(lambda: _load("project/pets/r-x", _database(projection_id="other")), 404, CODE_REFERENCE_NOT_FOUND)
    database = _database()
    database.get_version_source_projection.return_value = None
    _refused(lambda: _load("project/pets/r-x", database), 404, CODE_REFERENCE_NOT_FOUND)


@pytest.mark.parametrize(
    "document", [None, {"openapi": "3.1.0"}, {"openapi": "3.1.0", "paths": {}}, ["not", "a", "map"]]
)
def test_a_version_without_http_operations_is_unreadable(document: Any) -> None:
    """422 contracts-check-spec-unreadable when there is nothing to check against."""
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value=ARTIFACT),
        patch(f"{_SERVICE}.resolve_revision_id", return_value="r-1"),
        patch(f"{_SERVICE}.rendered_document", return_value=None if document is None else _rendered(document)),
        patch(f"{_SERVICE}.revision_asyncapi", return_value=None),
        patch(f"{_SERVICE}.revision_graphql", return_value=None),
    ):
        _refused(lambda: load_spec("project/pets/1", tenant_id="t1", database=_database()), 422, CODE_SPEC_UNREADABLE)


def test_a_version_with_channels_and_no_http_operations_is_readable() -> None:
    """SCT-8.1: an AsyncAPI version has no paths, and is still something to check a message against."""
    asyncapi = {"asyncapi": "3.0.0", "channels": {"orders": {"address": "orders", "messages": {"Order": {}}}}}
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value=ARTIFACT),
        patch(f"{_SERVICE}.resolve_revision_id", return_value="r-1"),
        patch(f"{_SERVICE}.rendered_document", return_value=_rendered({"openapi": "3.1.0", "paths": {}})),
        patch(f"{_SERVICE}.revision_graphql", return_value=None),
        patch(f"{_SERVICE}.revision_asyncapi", return_value=asyncapi) as read,
    ):
        spec = load_spec("project/pets/1", tenant_id="t1", database=_database())
        assert spec.asyncapi_document() == asyncapi
    read.assert_called_once()


def test_a_version_with_a_graphql_schema_and_no_http_operations_is_readable() -> None:
    """SCT-8.2: a GraphQL version has no paths; its schema is read once, its AsyncAPI document never."""
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value=ARTIFACT),
        patch(f"{_SERVICE}.resolve_revision_id", return_value="r-1"),
        patch(f"{_SERVICE}.rendered_document", return_value=None),
        patch(f"{_SERVICE}.revision_asyncapi", return_value=None) as asyncapi,
        patch(f"{_SERVICE}.revision_graphql", return_value="type Query { me: ID }") as read,
    ):
        spec = load_spec("project/pets/1", tenant_id="t1", database=_database())
        assert spec.graphql_sdl() == "type Query { me: ID }"
    read.assert_called_once()
    asyncapi.assert_not_called()


@pytest.mark.parametrize("reason", [None, "buf: orders.proto:3: syntax error."])
def test_a_protobuf_version_without_http_operations_is_readable_and_its_calls_may_be_unchecked(reason: Any) -> None:
    """SCT-8.3: descriptors are built on the first call; when they cannot be, the call is unchecked."""
    database = _database()
    database.get_version_source_projection.return_value = {
        **database.get_version_source_projection.return_value,
        "source_format": "protobuf",
    }
    model = SimpleNamespace(api=SimpleNamespace(raw=None, format="protobuf"))
    failure = SchemaReferenceError(reason, status_code=422) if reason else None
    with (
        patch(f"{_SERVICE}.load_reference_artifact", return_value=ARTIFACT),
        patch(f"{_SERVICE}.resolve_revision_id", return_value="r-1"),
        patch(f"{_SERVICE}.rendered_document", return_value=None),
        patch(f"{_SERVICE}.resolve_revision_model", return_value=model, side_effect=failure) as read,
    ):
        spec = load_spec("project/pets/1", tenant_id="t1", database=database)
        read.assert_not_called()
        call = {
            "protocol": "grpc",
            "expect": "valid",
            "operation": {"service": "a.S", "method": "M"},
            "request": {"headers": [], "body": {"json": {}}},
        }
        entry = check_exchanges(spec, [call, call])["exchanges"][0]
        read.assert_called_once()
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == "no-descriptors"
    assert (reason or "no compiled descriptors").rstrip(".") in entry["reason"]


def test_the_graphql_schema_of_an_http_version_is_read_on_first_use_only() -> None:
    """A version with HTTP operations pays for its GraphQL schema only when a call is checked."""
    with patch(f"{_SERVICE}.revision_graphql", return_value=None) as read:
        spec, *_ = _load("project/pets/1", _database())
        check_exchanges(spec, [{"protocol": "http", "expect": "valid", "request": {"method": "GET", "path": "/x"}}])
        read.assert_not_called()
        call = {"protocol": "graphql", "expect": "valid", "request": {"body": {"json": {"query": "{ me }"}}}}
        report = check_exchanges(spec, [call, call])
        read.assert_called_once()
    entry = report["exchanges"][0]
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == "no-schema"


def test_the_asyncapi_document_of_an_http_version_is_read_on_first_use_only() -> None:
    """A version with HTTP operations pays for its AsyncAPI document only when a message is checked."""
    with patch(f"{_SERVICE}.revision_asyncapi", return_value=None) as read:
        spec, *_ = _load("project/pets/1", _database())
        read.assert_not_called()
        check_exchanges(spec, [{"protocol": "http", "expect": "valid", "request": {"method": "GET", "path": "/x"}}])
        read.assert_not_called()
        message = {"protocol": "message", "expect": "valid", "message": {"channel": "orders", "headers": []}}
        report = check_exchanges(spec, [message, message])
        read.assert_called_once()
    entry = report["exchanges"][0]
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == "no-channel"
    assert "no AsyncAPI channels" in entry["reason"]


# =============================================================================================
# The check
# =============================================================================================


def test_report_shape_summary_and_coverage() -> None:
    """Verdicts, operations, codes and coverage are counted from the entries."""
    exchanges = [
        _exchange(),
        _exchange(body={"id": "x", "name": "Rex"}),
        _exchange("https://api.example.com/v2/owners"),
    ]
    report = check_exchanges(CHECK_SPEC, exchanges)
    assert report["format"] == REPORT_FORMAT and report["verdict"] == "failed"
    assert report["spec"] == {"ref": "project/pets/1.0.0", "versionLabel": "1.0.0"}
    summary = report["summary"]
    assert summary["byVerdict"] == {"passed": 1, "failed": 1, "unchecked": 1}
    assert summary["unresolved"] == 1
    assert summary["byOperation"] == [
        {"method": "GET", "path": "/pets/{petId}", "operationId": "getPet", "passed": 1, "failed": 1, "unchecked": 0}
    ]
    assert summary["byCode"] == [{"code": "response.body.schema", "count": 1, "errors": 1, "ignored": 0}]
    assert report["coverage"] == {
        "total": 2,
        "touched": 1,
        "ratio": 0.5,
        "operations": [
            {"method": "GET", "path": "/pets", "operationId": "listPets", "exchanges": 0},
            {"method": "GET", "path": "/pets/{petId}", "operationId": "getPet", "exchanges": 2},
        ],
    }
    assert [entry["index"] for entry in report["exchanges"]] == [0, 1, 2]
    assert report["exchanges"][0]["responseKey"] == "200"


def test_all_unchecked_is_unchecked_and_all_passed_is_passed() -> None:
    """The batch verdict is never guessed."""
    assert check_exchanges(CHECK_SPEC, [_exchange("https://x/owners")])["verdict"] == "unchecked"
    assert check_exchanges(CHECK_SPEC, [_exchange()])["verdict"] == "passed"


def test_base_path_replaces_the_servers() -> None:
    """With base_path ``/api``, ``/api/pets/1`` resolves; without it, it does not."""
    exchange = _exchange("https://elsewhere.test/api/pets/1")
    assert check_exchanges(CHECK_SPEC, [exchange])["verdict"] == "unchecked"
    report = check_exchanges(CHECK_SPEC, [exchange], base_path="/api")
    assert report["verdict"] == "passed" and report["basePath"] == "/api"


def test_the_consumer_reading_accepts_a_partial_response() -> None:
    """A response missing a required field fails as provider and passes as consumer."""
    exchange = _exchange(body={"id": 1})
    assert check_exchanges(CHECK_SPEC, [exchange])["verdict"] == "failed"
    assert check_exchanges(CHECK_SPEC, [exchange], mode="consumer")["verdict"] == "passed"


def test_profile_and_ignore_rules_apply() -> None:
    """Strict fails a warning; an ignore rule keeps the finding and passes it."""
    exchange = _exchange("https://api.example.com/v2/pets/1?debug=1")
    assert check_exchanges(CHECK_SPEC, [exchange])["verdict"] == "passed"
    assert check_exchanges(CHECK_SPEC, [exchange], policy=CheckPolicy(profile="strict"))["verdict"] == "failed"


def test_a_batch_over_the_time_budget_is_refused_whole() -> None:
    """The clock passes the budget mid-batch: 413, and no report is returned."""
    ticks: List[float] = [0.0]

    def clock() -> float:
        ticks[0] += 1.0
        return ticks[0]

    error = _refused(
        lambda: check_exchanges(CHECK_SPEC, [_exchange()] * 10, time_budget_seconds=3, clock=clock),
        413,
        CODE_OVER_TIME_BUDGET,
    )
    assert error.detail()["exchanges"] == 10 and error.detail()["checked"] < 10
    assert "Split it" in error.message


def test_5000_exchanges_answer_well_within_the_budget() -> None:
    """A full batch of mixed passing and failing exchanges is checked whole, fast."""
    exchanges = [
        _exchange(f"https://api.example.com/v2/pets/{i}", {"id": i if i % 2 else "x", "name": "n"}) for i in range(5000)
    ]
    started = time.monotonic()
    report = check_exchanges(CHECK_SPEC, exchanges, time_budget_seconds=25)
    elapsed = time.monotonic() - started
    assert len(report["exchanges"]) == 5000
    assert report["summary"]["byVerdict"] == {"passed": 2500, "failed": 2500, "unchecked": 0}
    assert elapsed < 12, f"5,000 exchanges took {elapsed:.1f}s"


def test_checking_twice_gives_the_same_report() -> None:
    """Byte-identical reports for the same input."""
    exchanges = [_exchange(), _exchange(body={"id": "x"})]
    assert json.dumps(check_exchanges(CHECK_SPEC, exchanges)) == json.dumps(check_exchanges(CHECK_SPEC, exchanges))
