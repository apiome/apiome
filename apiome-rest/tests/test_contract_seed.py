"""Candidate cases from examples, a HAR, a mock capture and a Try-it call — SCT-3.6 (#7390).

Each source has a fixture in ``tests/fixtures/contract_seed/`` and the review it gives in
``tests/golden/contract_seed/``; regenerate the reviews with ``UPDATE_CONTRACT_SEED_GOLDENS=1``.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.contract_check_resolve import OperationIndex
from app.contract_check_service import CheckError, CheckSpec, check_exchanges
from app.contract_exchange import ExchangeParseError
from app.contract_exchange_har import HarFilters, iter_har_entries
from app.contract_model import ContractInvalidError
from app.contract_redaction import build_redactor
from app.contract_seed import (
    MAX_CANDIDATES,
    REVIEW_FORMAT,
    SKIP_REASONS,
    SOURCES,
    Harvest,
    candidates_from_capture,
    candidates_from_examples,
    candidates_from_har,
    candidates_from_tryit,
    keep_read_fields,
    review_candidates,
)
from app.pact_field_usage import read_steps

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contract_seed"
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_seed"
UPDATE = os.environ.get("UPDATE_CONTRACT_SEED_GOLDENS") == "1"

DOCUMENT: Dict[str, Any] = json.loads((FIXTURES / "spec.json").read_text(encoding="utf-8"))
SPEC = CheckSpec(ref="project/petstore/1.0.0", document=DOCUMENT)
INDEX = OperationIndex.from_document(DOCUMENT)
HAR = (FIXTURES / "browser.har").read_bytes()
CAPTURE: Dict[str, Any] = json.loads((FIXTURES / "capture.json").read_text(encoding="utf-8"))
TRYIT = (FIXTURES / "tryit.json").read_bytes()


def _harvest(source: str) -> Harvest:
    """The fixture of one source as a harvest."""
    if source == "examples":
        return candidates_from_examples(DOCUMENT)
    if source == "har":
        return candidates_from_har(HAR, INDEX)
    if source == "capture":
        return candidates_from_capture(CAPTURE["calls"], INDEX, CAPTURE["field_usage"], document=DOCUMENT)
    return candidates_from_tryit(TRYIT)


def _review(harvest: Harvest, **options: Any) -> Dict[str, Any]:
    """Review a harvest against the fixture spec with its own redactor."""
    redact = build_redactor(document=DOCUMENT, mock_settings=None)
    return review_candidates(harvest, spec=SPEC, redact=redact, **options)


def _skipped(review: Dict[str, Any]) -> Dict[str, int]:
    return {row["reason"]: row["count"] for row in review["summary"]["skipped"]}


def _names(review: Dict[str, Any]) -> List[str]:
    return [candidate["case"]["name"] for candidate in review["candidates"]]


# ---------------------------------------------------------------------------------------------
# Each source has a fixture and a review response.
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("source", SOURCES)
def test_each_source_has_a_fixture_and_a_review(source: str) -> None:
    """The acceptance criterion: the fixture's review is the stored one, byte for byte."""
    review = _review(_harvest(source))
    text = json.dumps(review, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    path = GOLDEN / f"{source}.review.json"
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text
    assert review["format"] == REVIEW_FORMAT and review["source"] == source
    assert review["summary"]["candidates"] == len(review["candidates"]) > 0
    for candidate in review["candidates"]:
        assert candidate["verdict"] == candidate["check"]["verdict"]
        assert candidate["check"]["resolution"]["outcome"]


@pytest.mark.parametrize("source", SOURCES)
def test_a_review_is_deterministic(source: str) -> None:
    assert _review(_harvest(source)) == _review(_harvest(source))


def test_every_skip_reason_a_builder_counts_is_described() -> None:
    for source in SOURCES:
        assert set(_harvest(source).skipped) <= set(SKIP_REASONS)


# ---------------------------------------------------------------------------------------------
# examples
# ---------------------------------------------------------------------------------------------


def test_examples_give_one_case_per_operation_and_example() -> None:
    review = _review(_harvest("examples"))
    assert _names(review) == [
        "listPets · 200",
        "addPet · 201 cat",
        "addPet · 201 dog",
        "addPet · request nameless",
        "getPet · 200",
        "getPet · 404",
        "deletePet · request",
        "health · 200",
    ]
    # The `default` response has an example and no status to record.
    assert _skipped(review) == {"no-status": 1}


def test_example_cases_pass_by_construction() -> None:
    """Every case built from a conforming example passes; the one built from a broken example fails."""
    review = _review(_harvest("examples"))
    verdicts = {candidate["case"]["name"]: candidate["verdict"] for candidate in review["candidates"]}
    assert verdicts.pop("addPet · request nameless") == "failed"
    assert set(verdicts.values()) == {"passed"}


def test_an_example_request_is_built_from_parameter_and_body_examples() -> None:
    by_name = {candidate.exchange["name"]: candidate for candidate in _harvest("examples").candidates}
    listed = by_name["listPets · 200"].exchange["request"]
    assert listed["path"] == "/pets" and listed["query"] == [{"name": "limit", "value": "2"}]
    # A path-level parameter example fills the template.
    assert by_name["getPet · 200"].exchange["request"]["path"] == "/pets/7"
    # The response example is paired with the request example of the same name.
    assert by_name["addPet · 201 cat"].exchange["request"]["body"]["json"] == {"name": "Tom", "tag": "cat"}
    assert by_name["addPet · 201 dog"].exchange["request"]["body"]["json"] == {"name": "Rex", "tag": "dog"}
    # A required response header is carried.
    assert {"name": "Location", "value": "/pets/7"} in by_name["addPet · 201 dog"].exchange["response"]["headers"]
    # Every case names its operation, so a renamed path is a finding, not a guess.
    assert by_name["getPet · 404"].exchange["operation"] == {"method": "GET", "path": "/pets/{petId}"}


def test_a_schema_example_behind_a_reference_is_a_body_example() -> None:
    by_name = {candidate.exchange["name"]: candidate for candidate in _harvest("examples").candidates}
    assert by_name["getPet · 200"].exchange["response"]["body"]["json"] == {"id": 7, "name": "Rex", "tag": "dog"}
    assert by_name["getPet · 200"].origin["pointer"] is None


def test_example_requests_carry_the_placeholder_credential_the_operation_requires() -> None:
    by_name = {candidate.exchange["name"]: candidate for candidate in _harvest("examples").candidates}
    bearer = by_name["listPets · 200"]
    assert {"name": "Authorization", "value": "Bearer redacted-token"} in bearer.exchange["request"]["headers"]
    assert bearer.origin["synthesized"] == ["a placeholder credential"]
    key = by_name["deletePet · request"].exchange["request"]["headers"]
    assert key == [{"name": "X-API-Key", "value": "redacted-credential"}]
    # `security: []` asks for nothing.
    assert by_name["health · 200"].exchange["request"]["headers"] == []
    assert "synthesized" not in by_name["health · 200"].origin


def test_what_no_example_gives_is_built_from_the_schema_and_listed() -> None:
    document = {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/orders/{orderId}/lines": {
                "post": {
                    "parameters": [
                        {"name": "orderId", "in": "path", "required": True, "schema": {"type": "integer"}},
                        {"name": "X-Tenant", "in": "header", "required": True, "schema": {"type": "string"}},
                        {"name": "dry", "in": "query", "schema": {"type": "boolean"}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["sku"],
                                    "properties": {
                                        "sku": {"type": "string"},
                                        "id": {"type": "integer", "readOnly": True},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "ok",
                            "content": {"application/json": {"example": {"id": 1, "sku": "A"}}},
                        }
                    },
                }
            }
        },
    }
    harvest = candidates_from_examples(document)
    (candidate,) = harvest.candidates
    request = candidate.exchange["request"]
    assert request["path"].startswith("/orders/") and "{" not in request["path"]
    assert "query" not in request  # an optional parameter without an example is left out
    assert [pair["name"] for pair in request["headers"]] == ["X-Tenant", "Content-Type"]
    assert set(request["body"]["json"]) == {"sku"}  # readOnly properties are not sent
    assert candidate.origin["synthesized"] == [
        "path parameter `orderId`",
        "header parameter `X-Tenant`",
        "the request body",
    ]
    assert "built from the schema" in harvest.notes[0]
    review = review_candidates(
        harvest,
        spec=CheckSpec(ref="x", document=document),
        redact=build_redactor(document=document, mock_settings=None),
    )
    assert review["summary"]["by_verdict"] == {"passed": 1}


def test_a_swagger_2_document_is_read_through_its_rewrite() -> None:
    document = {
        "swagger": "2.0",
        "info": {"title": "t", "version": "1"},
        "basePath": "/v1",
        "paths": {
            "/pets": {
                "get": {
                    "produces": ["application/json"],
                    "responses": {
                        "200": {
                            "description": "ok",
                            "schema": {"type": "array", "items": {"type": "string"}},
                            "examples": {"application/json": ["rex"]},
                        }
                    },
                }
            }
        },
    }
    harvest = candidates_from_examples(document)
    assert [candidate.exchange["response"]["body"]["json"] for candidate in harvest.candidates] == [["rex"]]


def test_a_document_without_examples_gives_no_case_and_says_so() -> None:
    document = {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": {"/a": {"get": {"responses": {}}}}}
    harvest = candidates_from_examples(document)
    assert harvest.candidates == [] and harvest.read == 0
    assert "no request, parameter or response examples" in harvest.notes[0]
    assert candidates_from_examples(None).candidates == []


def test_an_example_that_cannot_be_written_as_a_body_is_counted() -> None:
    document = {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/a": {
                "get": {
                    "responses": {
                        "200": {"description": "ok", "content": {"application/xml": {"example": {"a": 1}}}},
                        "2XX": {"description": "ok", "content": {"application/json": {"example": {"a": 1}}}},
                    }
                }
            }
        },
    }
    assert candidates_from_examples(document).skipped == {"unsupported-media": 1, "no-status": 1}


# ---------------------------------------------------------------------------------------------
# har
# ---------------------------------------------------------------------------------------------


def test_a_har_is_collapsed_per_operation_and_status() -> None:
    review = _review(_harvest("har"))
    assert _names(review) == [
        "GET /pets · 200",
        "POST /pets · 201",
        "GET /pets/{petId} · 200",
        "GET /pets/{petId} · 404",
        "DELETE /pets/{petId} · 204",
    ]
    assert review["summary"]["read"] == 10
    # 10 entries = 5 kept + 2 duplicates + 2 on no operation + 1 unreadable (a data: URL).
    assert _skipped(review) == {"unreadable": 1, "no-operation": 2, "duplicate": 2}
    assert [candidate["calls"] for candidate in review["candidates"]] == [2, 1, 2, 1, 1]
    # The recorded DELETE carried no API key: the review says so instead of hiding the call.
    assert [candidate["verdict"] for candidate in review["candidates"]] == ["passed"] * 4 + ["failed"]
    assert review["candidates"][4]["check"]["findings"][0]["code"] == "request.security.missing"
    assert review["candidates"][0]["origin"] == {"kind": "har", "entry": 1}
    assert "2 calls land on no operation" in review["notes"][0]
    assert "GET https://shop.example.com/assets/app.js" in review["notes"][0]


def test_har_filters_are_counted() -> None:
    harvest = candidates_from_har(HAR, INDEX, HarFilters(urls=("*/v1/pets/*",), statuses=("2xx",)))
    assert [candidate.exchange["name"] for candidate in harvest.candidates] == [
        "GET /pets/{petId} · 200",
        "DELETE /pets/{petId} · 204",
    ]
    # A filter is applied before an entry is read, so the data: URL is `filtered`, not `unreadable`.
    assert harvest.skipped == {"filtered": 7, "duplicate": 1}


def test_redaction_applies_before_the_review() -> None:
    """The recorded bearer token never comes back; the verdict is the redacted case's."""
    review = _review(_harvest("har"))
    assert "eyJhbGciOiJIUzI1NiJ9" not in json.dumps(review)
    first = review["candidates"][0]
    assert {"name": "Authorization", "value": "Bearer redacted-token"} in first["case"]["request"]["headers"]
    assert first["redactions"] == ["/request/headers/0/value"]
    assert first["verdict"] == "passed"


def test_a_har_that_is_not_one_is_refused() -> None:
    with pytest.raises(ExchangeParseError):
        candidates_from_har(b'{"entries": []}', INDEX)
    with pytest.raises(ExchangeParseError) as caught:
        candidates_from_har(b'{"log": {"entries": [{"request": ', INDEX)
    assert caught.value.line == 1


def test_an_unreadable_entry_does_not_end_the_walk() -> None:
    entries = list(iter_har_entries(HAR))
    assert [entry.skipped for entry in entries if entry.exchange is None] == ["unreadable"]
    assert len(entries) == 10 and entries[2].message and "http(s)" in entries[2].message


def _big_har(megabytes: int) -> bytes:
    """A capture of about ``megabytes`` MB: API calls between large static downloads."""
    filler = "x" * 20_000
    api = {
        "request": {"method": "GET", "url": "https://api.example.com/v1/pets/%d", "headers": []},
        "response": {
            "status": 200,
            "headers": [],
            "content": {"mimeType": "application/json", "text": json.dumps({"id": 1, "name": "Rex"})},
        },
    }
    asset = {
        "request": {"method": "GET", "url": "https://cdn.example.com/bundle.js", "headers": []},
        "response": {"status": 200, "headers": [], "content": {"mimeType": "application/javascript", "text": filler}},
    }
    pair = json.dumps(api) + "," + json.dumps(asset)
    count = megabytes * 1024 * 1024 // len(pair) + 1
    body = ",".join(pair % index for index in range(count))
    return ('{"log": {"version": "1.2", "entries": [' + body + "]}}").encode("utf-8")


def test_a_50_mb_har_is_walked_and_capped_with_a_count_of_what_was_skipped() -> None:
    """The acceptance criterion: every entry is counted, one candidate is kept, the rest say why."""
    data = _big_har(50)
    assert len(data) >= 50 * 1024 * 1024
    started = time.monotonic()
    harvest = candidates_from_har(data, INDEX)
    elapsed = time.monotonic() - started
    pairs = harvest.read // 2
    assert harvest.read == pairs * 2 > 5000
    assert [candidate.exchange["name"] for candidate in harvest.candidates] == ["GET /pets/{petId} · 200"]
    assert harvest.candidates[0].calls == pairs
    assert harvest.skipped == {"no-operation": pairs, "duplicate": pairs - 1}
    assert f"{pairs:,} calls land on no operation" in harvest.notes[0]
    assert elapsed < 20, f"walking a 50 MB capture took {elapsed:.1f}s"


def test_candidates_past_the_cap_are_counted_not_returned() -> None:
    paths = {
        f"/r{number}": {"get": {"responses": {"200": {"description": "ok"}}}} for number in range(MAX_CANDIDATES + 25)
    }
    document = {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths}
    entries = [
        {"request": {"method": "GET", "url": f"https://x.test/r{number}", "headers": []}, "response": {"status": 200}}
        for number in range(MAX_CANDIDATES + 25)
    ]
    harvest = candidates_from_har(json.dumps({"log": {"entries": entries}}), OperationIndex.from_document(document))
    assert len(harvest.candidates) == MAX_CANDIDATES
    assert harvest.skipped == {"over-limit": 25}
    assert harvest.read == MAX_CANDIDATES + 25


# ---------------------------------------------------------------------------------------------
# capture
# ---------------------------------------------------------------------------------------------


def test_a_capture_keeps_real_calls_and_counts_the_rest() -> None:
    review = _review(_harvest("capture"))
    assert _names(review) == ["GET /pets · 200", "GET /pets/{petId} · 200", "POST /pets · 201"]
    assert review["summary"]["read"] == 8
    assert _skipped(review) == {"protocol": 1, "chaos": 1, "rejected": 1, "off-spec": 1, "duplicate": 1}
    second = review["candidates"][1]
    assert second["calls"] == 2
    assert second["origin"] == {
        "kind": "capture",
        "call": "2",
        "answered_from": "spec",
        "restored": ["header authorization"],
        "fields_removed": 3,
    }


def test_a_credential_the_mock_dropped_comes_back_as_its_placeholder() -> None:
    """The mock never stores `Authorization`; without a placeholder every secured operation would fail."""
    review = _review(_harvest("capture"))
    for candidate in review["candidates"]:
        assert {"name": "authorization", "value": "Bearer redacted-token"} in candidate["case"]["request"]["headers"]
        assert candidate["verdict"] == "passed"
    bare = candidates_from_capture(CAPTURE["calls"], INDEX)  # without the document the scheme word is Bearer
    assert bare.candidates[0].origin["restored"] == ["header authorization"]


def test_field_usage_switches_to_consumer_reading_and_trims_the_response() -> None:
    review = _review(_harvest("capture"), mode="provider")
    assert review["reading"] == {"mode": "consumer", "contract_mode": "provider", "from_field_usage": True}
    assert review["summary"]["trimmed"] == 1
    trimmed = review["candidates"][1]["case"]["response"]["body"]["json"]
    # `$.id` and `$.owner.name` were read: `name`, `tag` and `owner.email` are gone.
    assert trimmed == {"id": 7, "owner": {"name": "Ann"}}
    # Trimmed, the response lacks the required `name`: only the consumer reading passes it.
    assert review["candidates"][1]["verdict"] == "passed"
    assert "Set the contract's reading to consumer" in " ".join(review["notes"])
    # An operation without a report keeps its whole response.
    assert "tag" in review["candidates"][0]["case"]["response"]["body"]["json"][0]


def test_without_field_usage_the_contract_reading_is_used_and_nothing_is_trimmed() -> None:
    harvest = candidates_from_capture(CAPTURE["calls"], INDEX, document=DOCUMENT)
    assert harvest.mode is None and harvest.trimmed == 0
    review = _review(harvest, mode="provider")
    assert review["reading"] == {"mode": "provider", "contract_mode": "provider", "from_field_usage": False}
    assert review["candidates"][1]["case"]["response"]["body"]["json"]["owner"] == {
        "name": "Ann",
        "email": "ann@example.com",
    }


def test_keep_read_fields() -> None:
    body = {"id": 1, "lines": [{"sku": "a", "price": 2, "tax": {"rate": 1, "code": "x"}}], "note": "n"}
    kept, removed = keep_read_fields(body, read_steps(["$.id", "$.lines[*].tax.rate", "$.lines[0].sku"]))
    assert kept == {"id": 1, "lines": [{"sku": "a", "tax": {"rate": 1}}]}
    assert removed == 3
    # Reading an object keeps everything under it; reading the root keeps everything.
    assert keep_read_fields(body, read_steps(["$.lines"]))[0] == {"lines": body["lines"]}
    assert keep_read_fields(body, read_steps(["$"])) == (body, 0)
    assert keep_read_fields([{"a": 1}], read_steps(["$.b"])) == ([], 1)


def test_a_text_body_of_a_capture_is_kept_as_text() -> None:
    call = {
        "id": 1,
        "method": "GET",
        "path": "/health",
        "path_template": "/health",
        "status": 200,
        "origin": "spec",
        "request": {"method": "GET", "path": "/health", "query": [], "headers": {}, "body": None},
        "response": {"status": 200, "headers": {"content-type": "text/plain"}, "body": "ok"},
    }
    (candidate,) = candidates_from_capture([call], INDEX).candidates
    assert candidate.exchange["response"]["body"] == {"contentType": "text/plain", "text": "ok"}
    assert "body" not in candidate.exchange["request"]


# ---------------------------------------------------------------------------------------------
# tryit
# ---------------------------------------------------------------------------------------------


def test_a_tryit_call_is_one_candidate_with_its_key_redacted() -> None:
    review = _review(_harvest("tryit"))
    (candidate,) = review["candidates"]
    assert candidate["case"]["name"] == "Delete pet 7 (Try it)"
    assert candidate["case"]["request"]["headers"] == [{"name": "X-API-Key", "value": "redacted-credential"}]
    assert candidate["operation"]["operationId"] == "deletePet" and candidate["verdict"] == "passed"
    assert "fixture-api-key" not in json.dumps(review)


def test_tryit_takes_exchange_json_only() -> None:
    with pytest.raises(ExchangeParseError):
        candidates_from_tryit(b"curl https://api.example.com/v1/pets")
    assert len(candidates_from_tryit(json.dumps([json.loads(TRYIT), json.loads(TRYIT)])).candidates) == 2


# ---------------------------------------------------------------------------------------------
# The review
# ---------------------------------------------------------------------------------------------


def test_a_candidate_the_contract_already_holds_is_flagged() -> None:
    first = _review(_harvest("tryit"))["candidates"][0]["case"]
    stored = {"exchange": {key: first[key] for key in ("protocol", "request", "response") if key in first}}
    again = _review(_harvest("tryit"), existing=[stored])
    assert again["candidates"][0]["in_contract"] is True
    assert _review(_harvest("tryit"))["candidates"][0]["in_contract"] is False


def test_a_candidate_that_cannot_be_stored_is_counted_and_explained() -> None:
    def redact(exchange: Dict[str, Any]) -> Any:
        if exchange["request"]["method"] == "POST":
            raise ContractInvalidError("something credential-shaped survived redaction", location="cases[1]")
        return exchange, []

    review = review_candidates(_harvest("har"), spec=SPEC, redact=redact)
    assert _skipped(review)["unstorable"] == 1
    assert "POST /pets · 201" not in _names(review)
    assert [candidate["index"] for candidate in review["candidates"]] == [0, 1, 2, 3]
    assert any("could not be stored" in note for note in review["notes"])


def test_the_time_budget_refuses_the_whole_review() -> None:
    ticks = iter(range(0, 1000, 10))

    def slow_check(spec: CheckSpec, exchanges: Any, **options: Any) -> Dict[str, Any]:
        return check_exchanges(spec, exchanges, clock=lambda: next(ticks), **options)

    with pytest.raises(CheckError) as caught:
        review_candidates(
            _harvest("har"),
            spec=SPEC,
            redact=build_redactor(document=DOCUMENT, mock_settings=None),
            time_budget_seconds=5,
            check=slow_check,
        )
    assert caught.value.status_code == 413


def test_an_empty_harvest_reviews_to_nothing() -> None:
    review = _review(Harvest(source="examples"))
    assert review["candidates"] == [] and review["summary"]["by_verdict"] == {}
