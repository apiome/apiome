"""Serve pacts as a mock — the stub's rules (PFX-9.7, #7325).

The golden half proves the acceptance criterion *every interaction of a served pact is answered
exactly*: each pact of the corpus (real pact-js / pact-go / pact-jvm files and two edge-case pacts) is
compiled, each served interaction's own recorded request is sent to the stub, and the answer must be
that interaction with its recorded status, headers and body. What a stub answers and skips is pinned
in ``tests/golden/pact_stub/*.json``; regenerate with ``UPDATE_PACT_STUB_GOLDENS=1``.

The rest covers the sources, the selection and the matching rules one by one.
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple
from urllib.parse import urlencode

import pytest

from app.pact_interaction_reader import read_body, read_headers, read_query
from app.pact_selectors import PactCandidate
from app.pact_stub import (
    SCENARIO_HEADER,
    CompiledStub,
    StubPact,
    StubSource,
    StubSourceError,
    compile_stub,
    default_stub_name,
    match_request,
    name_problem,
    parse_source,
    parse_source_token,
    select_stub_pacts,
    source_label,
    source_token,
    stub_path,
)

TESTS = Path(__file__).resolve().parent
GOLDEN = TESTS / "golden" / "pact_stub"
CORPUS = sorted([*(TESTS / "fixtures" / "pact_verifier").glob("*.json"), *(GOLDEN / "pacts").glob("*.json")])
UPDATE = os.environ.get("UPDATE_PACT_STUB_GOLDENS") == "1"


def _load(path: Path) -> StubPact:
    document = json.loads(path.read_text(encoding="utf-8"))
    return StubPact(document["consumer"]["name"], "1.0.0", "a" * 64, document)


def _request_of(document: Mapping[str, Any], pointer: str) -> Tuple[str, str, str, Dict[str, str], bytes]:
    """The request an interaction records, as a client would send it."""
    v4 = str(document["metadata"]["pactSpecification"]["version"]).startswith("4")
    index = int(pointer.rsplit("/", 1)[1])
    request = document["interactions"][index]["request"]
    headers = {name: value for name, value in read_headers(request).values()}
    query = urlencode([(name, value) for name, values in read_query(request).items() for value in values])
    body = read_body(request, pointer, v4)
    content = b""
    if body.present:
        content = (body.value if isinstance(body.value, str) else json.dumps(body.value)).encode("utf-8")
    return request["method"], request["path"], query, headers, content


def _answer(stub: CompiledStub, document: Mapping[str, Any]) -> List[Dict[str, Any]]:
    answers = []
    for item in stub.interactions:
        method, path, query, headers, body = _request_of(document, item.pointer)
        if item.states:
            headers[SCENARIO_HEADER] = item.states[0]
        match = match_request(stub, method, path, query, headers, body)
        assert (
            match.interaction is item
        ), f"{item.label} was answered by {match.interaction and match.interaction.label}"
        text = item.body.decode("utf-8", errors="replace")
        answers.append(
            {
                "interaction": item.description,
                "states": list(item.states),
                "request": f"{method} {path}{'?' + query if query else ''}",
                "status": item.status,
                "headers": [list(pair) for pair in item.headers],
                "body": text if text.encode("utf-8") == item.body else {"base64": base64.b64encode(item.body).decode()},
                "other_scenarios": list(match.scenarios),
            }
        )
    return answers


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.stem)
def test_every_interaction_of_a_served_pact_is_answered_exactly(path: Path) -> None:
    pact = _load(path)
    stub = compile_stub([pact])
    snapshot = {
        "pacts": [list(entry) for entry in stub.pacts],
        "answers": _answer(stub, pact.content),
        "skipped": [item.as_json() for item in stub.skipped],
        "notes": stub.notes,
        "scenarios": stub.scenarios,
    }
    golden = GOLDEN / f"{path.stem}.json"
    if UPDATE:
        golden.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert snapshot == json.loads(golden.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.stem)
def test_nothing_is_silently_dropped(path: Path) -> None:
    pact = _load(path)
    stub = compile_stub([pact])
    entries = len(pact.content.get("interactions") or []) + len(pact.content.get("messages") or [])
    assert len(stub.interactions) + len(stub.skipped) == entries
    assert all(item.reason for item in stub.skipped)


def test_the_served_body_equals_the_recorded_example() -> None:
    pact = _load(GOLDEN / "pacts" / "edge-cases-v3.json")
    stub = compile_stub([pact])
    for item in stub.interactions:
        index = int(item.pointer.rsplit("/", 1)[1])
        recorded = pact.content["interactions"][index]["response"].get("body")
        if recorded is None:
            assert item.body == b""
        elif isinstance(recorded, str):
            assert item.body.decode() == recorded
        else:
            assert json.loads(item.body) == recorded


# --- sources ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("token", "source"),
    [
        ("main", StubSource("main")),
        ("deployed", StubSource("deployed")),
        ("deployed:production", StubSource("deployed", environment="production")),
        ("Orders UI@3.4.0", StubSource("version", consumer="Orders UI", version="3.4.0")),
        ("me@corp@1.0", StubSource("version", consumer="me@corp", version="1.0")),
    ],
)
def test_a_source_token_round_trips(token: str, source: StubSource) -> None:
    assert parse_source_token(token) == source
    assert source_token(source) == token
    assert parse_source(source.as_json()) == source


@pytest.mark.parametrize("token", ["latest", "@1.0", "Orders UI@", "deployed:", "x" * 201 + "@1"])
def test_a_bad_source_token_is_refused_with_a_reason(token: str) -> None:
    with pytest.raises(StubSourceError) as caught:
        parse_source_token(token)
    assert str(caught.value)


@pytest.mark.parametrize(
    "raw",
    [None, {"kind": "tag"}, {"kind": "main", "environment": "x"}, {"kind": "version", "consumer": "A"}, "main"],
)
def test_a_bad_source_object_is_refused(raw: Any) -> None:
    with pytest.raises(StubSourceError):
        parse_source(raw)


def test_names_and_labels() -> None:
    assert default_stub_name([StubSource("main")]) == "main"
    assert (
        default_stub_name([StubSource("main"), StubSource("deployed", environment="Prod EU")])
        == "main-deployed-prod-eu"
    )
    assert default_stub_name([StubSource("version", consumer="Orders UI", version="3.4.0")]) == "orders-ui-3-4-0"
    assert default_stub_name([StubSource("version", consumer="???", version="!!!")]) == "stub"
    assert len(default_stub_name([StubSource("version", consumer="a" * 100, version="1")])) <= 63
    assert name_problem("main") is None
    assert name_problem("Main") and name_problem("-x") and name_problem("a" * 64)
    assert source_label(StubSource("main")) == "All consumers · latest on main"
    assert source_label(StubSource("deployed", environment="production")) == "Whatever is deployed to production"
    assert source_label(StubSource("version", consumer="Orders UI", version="3.4.0")) == "Orders UI · 3.4.0"
    assert stub_path("acme", "billing-service", "main") == "/acme/~pacts/billing-service/main"


# --- selection -------------------------------------------------------------------------------------


def _candidate(consumer: str, version: str, seq: int, sha: str, **extra: Any) -> PactCandidate:
    return PactCandidate(
        consumer_id=f"id-{consumer}",
        consumer_slug=consumer.lower().replace(" ", "-"),
        consumer_name=consumer,
        consumer_main_branch="main",
        version_id=f"v-{consumer}-{version}",
        version_number=version,
        version_seq=seq,
        sha=sha,
        **extra,
    )


CANDIDATES = [
    _candidate("Orders UI", "3.3.0", 1, "1" * 64, branches=("main",), deployed_to=("production",)),
    _candidate("Orders UI", "3.4.0", 2, "2" * 64, branches=("main",)),
    _candidate("Reports Job", "1.0.0", 3, "3" * 64, branches=("feature",), deployed_to=("staging",)),
]


def test_main_selects_each_consumers_latest_pact_from_its_main_branch() -> None:
    pacts, skipped = select_stub_pacts([StubSource("main")], CANDIDATES)
    assert [(p.candidate.consumer_name, p.candidate.version_number) for p in pacts] == [("Orders UI", "3.4.0")]
    assert skipped == []


def test_deployed_selects_by_environment_and_merges_sources() -> None:
    pacts, skipped = select_stub_pacts(
        [StubSource("deployed", environment="production"), StubSource("deployed")], CANDIDATES
    )
    assert [(p.candidate.version_number, p.sources) for p in pacts] == [
        ("3.3.0", ("deployed:production", "deployed")),
        ("1.0.0", ("deployed",)),
    ]
    assert skipped == []


def test_a_consumer_version_is_found_by_name_or_handle() -> None:
    for consumer in ("Orders UI", "orders-ui", "ORDERS UI"):
        pacts, _ = select_stub_pacts([StubSource("version", consumer=consumer, version="3.3.0")], CANDIDATES)
        assert [p.candidate.sha for p in pacts] == ["1" * 64]


def test_a_source_that_chooses_nothing_is_reported() -> None:
    pacts, skipped = select_stub_pacts(
        [StubSource("deployed", environment="moon"), StubSource("version", consumer="Orders UI", version="9")],
        CANDIDATES,
    )
    assert pacts == []
    assert [item.source for item in skipped] == ["deployed:moon", "Orders UI@9"]
    assert "deployed to moon" in skipped[0].reason
    _, none = select_stub_pacts([StubSource("main")], [])
    assert "main branch" in none[0].reason


# --- matching --------------------------------------------------------------------------------------


@pytest.fixture(name="stub")
def _stub() -> CompiledStub:
    return compile_stub([_load(GOLDEN / "pacts" / "edge-cases-v3.json")])


JSON = {"Accept": "application/json"}


def test_an_unrecorded_query_parameter_is_not_a_match(stub: CompiledStub) -> None:
    assert match_request(stub, "GET", "/invoices", "status=open&limit=10", JSON, b"").interaction
    missed = match_request(stub, "GET", "/invoices", "status=open&limit=10&page=2", JSON, b"")
    assert missed.interaction is None
    assert "not with this query" in (missed.reason or "")


def test_a_query_rule_widens_the_value(stub: CompiledStub) -> None:
    assert match_request(stub, "GET", "/invoices", "status=open&limit=25", JSON, b"").interaction
    assert match_request(stub, "GET", "/invoices", "status=open&limit=all", JSON, b"").interaction is None
    assert match_request(stub, "GET", "/invoices", "status=paid&limit=10", JSON, b"").interaction is None


def test_a_recorded_header_must_be_sent(stub: CompiledStub) -> None:
    assert match_request(stub, "GET", "/invoices", "status=open&limit=10", {}, b"").interaction is None


def test_the_scenario_header_picks_the_provider_state(stub: CompiledStub) -> None:
    found = match_request(stub, "GET", "/invoices/inv-7", "", {SCENARIO_HEADER: "no invoice exists"}, b"")
    assert found.interaction and found.interaction.status == 404
    assert found.scenarios == ("invoice inv-7 exists",)
    default = match_request(stub, "GET", "/invoices/inv-7", "", {}, b"")
    assert default.interaction and default.interaction.status == 200
    unknown = match_request(stub, "GET", "/invoices/inv-7", "", {SCENARIO_HEADER: "on the moon"}, b"")
    assert unknown.interaction is None
    assert "on the moon" in (unknown.reason or "")
    assert unknown.scenarios == ("invoice inv-7 exists", "no invoice exists")


def test_a_path_rule_widens_the_path(stub: CompiledStub) -> None:
    found = match_request(stub, "GET", "/invoices/inv-99", "", {}, b"")
    assert found.interaction and found.interaction.description == "an invoice that exists"


def test_the_body_and_header_rules_judge_a_request(stub: CompiledStub) -> None:
    headers = {"Content-Type": "application/json", "Authorization": "Bearer other"}
    ok = json.dumps({"customer": 7, "amount": 99, "currency": "EUR", "note": "extra keys are fine"}).encode()
    assert match_request(stub, "POST", "/invoices", "", headers, ok).interaction
    wrong = json.dumps({"customer": 7, "amount": "99", "currency": "EUR"}).encode()
    assert match_request(stub, "POST", "/invoices", "", headers, wrong).interaction is None
    assert match_request(stub, "POST", "/invoices", "", {**headers, "Authorization": "Basic x"}, ok).interaction is None
    assert match_request(stub, "POST", "/invoices", "", headers, b"not json").interaction is None


def test_an_unknown_request_says_so(stub: CompiledStub) -> None:
    missed = match_request(stub, "PATCH", "/elsewhere", "", {}, b"")
    assert missed.interaction is None
    assert missed.reason == "No interaction of the served pacts answers PATCH /elsewhere."


def test_skipped_interactions_carry_their_reasons(stub: CompiledStub) -> None:
    reasons = {item.description: item.reason for item in stub.skipped}
    assert "answered by 'Orders UI 1.0.0: list open invoices', first" in reasons["list open invoices again"]
    assert "not an HTTP status" in reasons["a broken status"]
    assert "message" in reasons["an invoice was paid"]
    assert stub.notes == ["1 interaction(s) declare response generators; the stub answers with the recorded example."]


def test_a_v4_pact_serves_binary_and_skips_what_is_not_http() -> None:
    stub = compile_stub([_load(GOLDEN / "pacts" / "edge-cases-v4.json")])
    pdf = next(item for item in stub.interactions if item.description == "the invoice as a PDF")
    assert pdf.body == base64.b64decode("JVBERi0xLjQKJcOkw7zDtsOf")
    summary = next(item for item in stub.interactions if item.description == "the invoice summary")
    assert ("Content-Type", "application/json") in summary.headers
    text = next(item for item in stub.interactions if item.description == "the summary as JSON text")
    assert text.body == b'{"total": 1250}'
    reasons = {item.description: item.reason for item in stub.skipped}
    assert "Asynchronous/Messages" in reasons["an invoice was issued"]
    assert "grpc transport" in reasons["a gRPC call"]


def test_several_pacts_are_served_together_in_order() -> None:
    v3 = _load(GOLDEN / "pacts" / "edge-cases-v3.json")
    v4 = _load(GOLDEN / "pacts" / "edge-cases-v4.json")
    stub = compile_stub([v3, v4])
    assert [entry[0] for entry in stub.pacts] == ["Orders UI", "Reports Job"]
    assert "invoice inv-7 exists" in stub.scenarios
    found = match_request(stub, "GET", "/invoices/inv-7/pdf", "", {"Accept": "application/pdf"}, b"")
    assert found.interaction and found.interaction.consumer == "Reports Job"


def test_a_pact_that_is_not_a_document_serves_nothing_and_says_so() -> None:
    stub = compile_stub([StubPact("X", "1", "b" * 64, {"interactions": [None, {"request": {}}]})])
    assert stub.interactions == []
    assert [item.reason for item in stub.skipped] == [
        "It is not served: it records no request method.",
        "It is not served: it records no request method.",
    ]
