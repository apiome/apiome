"""A contract's live run, without a database or a network — SCT-8.4 (#7421).

The requests go through the shared ECA-2.1 runner into an ``httpx.MockTransport`` that stands for
the target. The acceptance criteria: mutating cases are refused without the opt-in; a target that
never answers ends the run *could not connect*, not failed; evidence carries both responses.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest

from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_service import CheckSpec
from app.contract_redaction import build_redactor
from app.contract_run_live import (
    CODE_LIVE_MUTATING_PRODUCTION,
    CODE_LIVE_PROTOCOL,
    EVIDENCE_BODY_BYTES,
    OUTCOME_ANSWERED,
    OUTCOME_MUTATING_BLOCKED,
    OUTCOME_MUTATING_REFUSED,
    OUTCOME_NO_ANSWER,
    OUTCOME_NOT_SENT,
    LiveNoAnswerError,
    LivePlan,
    LiveRefusedError,
    check_live_cases,
    live_out,
    refuse_live,
)
from app.contract_run_service import RunCase, RunPlan, check_cases, execute_run, run_report, select_cases, summary_of
from app.verification_target import ResolvedTarget, TargetAuthReference, VerificationPolicy

TODAY = date(2026, 12, 2)

PET = {
    "type": "object",
    "required": ["id", "name"],
    "properties": {
        "id": {"type": "integer"},
        "name": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "object", "properties": {"label": {"type": "string"}}}},
        "owner": {"type": "object", "properties": {"email": {"type": "string"}}},
    },
}
DOCUMENT: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Pets", "version": "1.0.0"},
    "servers": [{"url": "https://api.example.com/v1"}],
    "paths": {
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "parameters": [
                    {"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}},
                    {"name": "expand", "in": "query", "schema": {"type": "string"}},
                ],
                "responses": {
                    "200": {"description": "A pet", "content": {"application/json": {"schema": PET}}},
                    "404": {"description": "No such pet"},
                },
            },
            "delete": {
                "operationId": "deletePet",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {"204": {"description": "Gone"}},
            },
        },
        "/pets": {
            "post": {
                "operationId": "createPet",
                "requestBody": {"content": {"application/json": {"schema": PET}}},
                "responses": {"201": {"description": "Created", "content": {"application/json": {"schema": PET}}}},
            }
        },
    },
}
SPEC = CheckSpec(ref="project/pets/1.0.0", document=DOCUMENT, coordinates={"versionLabel": "1.0.0"})

STORED_PET = {"id": 1, "name": "Rex", "tags": [{"label": "good"}], "owner": {"email": "ada@example.com"}}


def _json_body(value: Any) -> Dict[str, Any]:
    return {"contentType": "application/json", "json": value}


def _get_case(name: str = "Get one pet", stored: Any = STORED_PET, status: int = 200) -> Dict[str, Any]:
    return {
        "name": name,
        "protocol": "http",
        "expect": "valid",
        "request": {
            "method": "GET",
            "url": "https://api.example.com/v1/pets/1?expand=owner",
            "headers": [
                {"name": "Accept", "value": "application/json"},
                {"name": "Authorization", "value": "Bearer redacted-token"},
                {"name": "Host", "value": "api.example.com"},
            ],
        },
        "response": {"status": status, "headers": [], "body": _json_body(stored)},
    }


POST_CASE = {
    "name": "Create a pet",
    "protocol": "http",
    "expect": "valid",
    "request": {
        "method": "POST",
        "path": "/v1/pets",
        "headers": [{"name": "Content-Type", "value": "application/json"}],
        "body": _json_body({"id": 2, "name": "Tom"}),
    },
    "response": {"status": 201, "headers": [], "body": _json_body({"id": 2, "name": "Tom"})},
}


def _run_cases(*exchanges: Dict[str, Any]) -> List[RunCase]:
    return [
        RunCase(position=index, index=index, case_id=None, name=str(exchange["name"]), exchange=exchange)
        for index, exchange in enumerate(exchanges)
    ]


def _target(
    *, environment: str = "staging", protocol: str = "http", allow_mutating_methods: bool = False
) -> ResolvedTarget:
    return ResolvedTarget(
        target_id="11111111-1111-1111-1111-111111111111",
        slug="staging",
        name="Staging",
        environment=environment,
        network_class="public",
        base_url="https://staging.example.test/api",
        protocol=protocol,
        policy=VerificationPolicy(allow_mutating_methods=allow_mutating_methods, retry_attempts=0),
        auth=TargetAuthReference(kind="none"),
        resolved_at=datetime.now(timezone.utc),
    )


class Target:
    """A fake deployment: records what it is sent and answers with ``handler``."""

    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: List[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return handler(request)

        self.client = httpx.Client(transport=httpx.MockTransport(handle))


def _live(target: Target, **kwargs: Any) -> LivePlan:
    resolved = kwargs.pop("resolved", None) or _target(
        allow_mutating_methods=kwargs.pop("target_allows_mutating", False)
    )
    return LivePlan(
        target=resolved,
        auth_headers={"Authorization": "Bearer real-token"},
        client=target.client,
        **kwargs,
    )


def _check(cases: List[RunCase], live: LivePlan, policy: Optional[CheckPolicy] = None) -> List[Dict[str, Any]]:
    return check_live_cases(cases, SPEC, live, policy=policy or CheckPolicy(), mode="provider", today=TODAY)


def _pet(_: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json=STORED_PET)


# ----------------------------------------------------------------------------------- the request


def test_the_stored_request_is_sent_to_the_target_with_the_targets_credential() -> None:
    target = Target(_pet)
    case = _get_case()
    case["request"]["url"] += "&api_key=redacted-credential"
    [entry] = _check(_run_cases(case), _live(target))
    [sent] = target.requests
    # The spec's base path (/v1) is replaced by the target's (/api); the query goes along.
    assert sent.method == "GET"
    assert sent.url.path == "/api/pets/1"
    assert dict(sent.url.params) == {"expand": "owner"}  # the redacted api_key is not replayed
    assert sent.headers["authorization"] == "Bearer real-token"  # the target's, not the placeholder
    assert sent.headers["accept"] == "application/json"
    assert sent.headers["host"] == "staging.example.test"
    assert entry["verdict"] == "passed"
    assert entry["live"]["outcome"] == OUTCOME_ANSWERED and entry["live"]["sent"] is True


def test_a_body_is_sent_as_stored() -> None:
    target = Target(lambda request: httpx.Response(201, json={"id": 2, "name": "Tom"}))
    [entry] = _check(_run_cases(POST_CASE), _live(target, allow_mutating=True, target_allows_mutating=True))
    [sent] = target.requests
    assert sent.url.path == "/api/pets"
    assert json.loads(sent.content) == {"id": 2, "name": "Tom"}
    assert sent.headers["content-type"] == "application/json"
    assert entry["verdict"] == "passed"


# ------------------------------------------------------------------------ acceptance: both checks


def test_evidence_carries_both_responses() -> None:
    live_pet = {"id": 9, "name": "Bo", "tags": [{"label": "new"}], "owner": {"email": "bo@example.com"}}
    target = Target(lambda request: httpx.Response(200, json=live_pet, headers={"X-Trace": "abc"}))
    [entry] = _check(_run_cases(_get_case()), _live(target))
    live = entry["live"]
    assert live["status"] == 200
    assert live["response"]["body"]["json"] == live_pet  # values differ; only shape is compared
    assert ("x-trace", "abc") in [(h["name"].lower(), h["value"]) for h in live["response"]["headers"]]
    assert live["storedResponse"] == _get_case()["response"]
    assert entry["verdict"] == "passed" and entry["findings"] == []
    assert entry["resolution"]["operation"]["operationId"] == "getPet"


def test_the_answer_is_checked_against_the_spec() -> None:
    target = Target(lambda request: httpx.Response(200, json={**STORED_PET, "name": 7}))
    [entry] = _check(_run_cases(_get_case()), _live(target))
    assert entry["verdict"] == "failed"
    codes = {finding["code"] for finding in entry["findings"]}
    assert any(code.startswith("response.body") for code in codes)
    assert "live.field.type" in codes  # and against the stored response


def test_a_field_the_stored_response_has_must_still_be_there() -> None:
    target = Target(lambda request: httpx.Response(200, json={"id": 1, "name": "Rex", "tags": [{}], "owner": {}}))
    [entry] = _check(_run_cases(_get_case()), _live(target))
    assert entry["verdict"] == "failed"
    missing = {f["exchangePointer"] for f in entry["findings"] if f["code"] == "live.field.missing"}
    assert missing == {"/response/body/json/tags/0/label", "/response/body/json/owner/email"}


def test_another_status_than_the_stored_one_fails() -> None:
    target = Target(lambda request: httpx.Response(404))
    [entry] = _check(_run_cases(_get_case()), _live(target))
    assert entry["verdict"] == "failed"
    assert {f["code"] for f in entry["findings"] if f["code"].startswith("live.")} == {
        "live.status.changed",  # 200 was stored
        "live.field.type",  # and a JSON body, which a 404 without one no longer has
    }


def test_live_findings_follow_the_profile_and_the_ignore_rules() -> None:
    target = Target(lambda request: httpx.Response(200, json={"id": 1, "name": "Rex", "tags": [], "owner": {}}))
    policy = CheckPolicy(
        ignore=parse_ignore_rules([{"code": "live.field.missing", "reason": "the owner is being moved"}])
    )
    [entry] = _check(_run_cases(_get_case()), _live(target), policy)
    assert entry["verdict"] == "passed"
    [finding] = entry["findings"]
    assert finding["ignored"]["reason"] == "the owner is being moved"


def test_a_case_without_a_stored_response_is_checked_against_the_spec_alone() -> None:
    case = _get_case()
    del case["response"]
    target = Target(_pet)
    [entry] = _check(_run_cases(case), _live(target))
    assert entry["verdict"] == "passed"
    assert entry["live"]["storedResponse"] is None


# -------------------------------------------------------------------- acceptance: mutating cases


def test_a_mutating_case_is_refused_without_the_opt_in() -> None:
    target = Target(_pet)
    get, post = _check(_run_cases(_get_case(), POST_CASE), _live(target, target_allows_mutating=True))
    assert [request.method for request in target.requests] == ["GET"]  # the POST never left
    assert post["verdict"] == "unchecked"
    assert post["live"] == {"sent": False, "outcome": OUTCOME_MUTATING_REFUSED, "reason": post["reason"]}
    assert "did not allow requests that change data" in post["reason"]
    assert get["verdict"] == "passed"


def test_the_opt_in_does_not_lift_the_targets_own_policy() -> None:
    target = Target(_pet)
    [post] = _check(_run_cases(POST_CASE), _live(target, allow_mutating=True, target_allows_mutating=False))
    assert target.requests == []
    assert post["verdict"] == "unchecked"
    assert post["live"]["outcome"] == OUTCOME_MUTATING_BLOCKED
    assert "allow_mutating_methods=false" in post["reason"]


def test_mutating_requests_are_never_sent_to_production() -> None:
    with pytest.raises(LiveRefusedError) as refused:
        refuse_live(_target(environment="production", allow_mutating_methods=True), allow_mutating=True)
    assert refused.value.code == CODE_LIVE_MUTATING_PRODUCTION and refused.value.status_code == 422
    refuse_live(_target(environment="production"), allow_mutating=False)  # read-only is fine
    refuse_live(_target(environment="staging", allow_mutating_methods=True), allow_mutating=True)


def test_a_grpc_target_is_refused() -> None:
    with pytest.raises(LiveRefusedError) as refused:
        refuse_live(_target(protocol="grpc"), allow_mutating=False)
    assert refused.value.code == CODE_LIVE_PROTOCOL


# ------------------------------------------------------------- acceptance: a target that is silent


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def test_a_target_that_never_answers_ends_the_probe() -> None:
    target = Target(_refuse)
    with pytest.raises(LiveNoAnswerError) as silent:
        _check(_run_cases(_get_case("One"), _get_case("Two"), _get_case("Three")), _live(target))
    assert len(target.requests) == 1  # one probe, not a timeout per case
    assert "Could not connect to target 'staging'" in str(silent.value)
    assert "'One'" in str(silent.value)


def test_a_case_that_gets_no_answer_after_the_target_answered_is_unchecked() -> None:
    def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/2"):
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json=STORED_PET)

    second = _get_case("Slow pet")
    second["request"]["url"] = "https://api.example.com/v1/pets/2"
    target = Target(flaky)
    first, slow = _check(_run_cases(_get_case(), second), _live(target))
    assert first["verdict"] == "passed"
    assert slow["verdict"] == "unchecked"  # never "failed"
    assert slow["live"]["outcome"] == OUTCOME_NO_ANSWER and slow["live"]["sent"] is True
    assert "request timed out" in slow["reason"]


class _Store:
    def __init__(self) -> None:
        self.rows: List[Dict[str, Any]] = []
        self.finished: Dict[str, Any] = {}
        self.failed: List[Dict[str, Any]] = []
        self.events: List[str] = []


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    fake = _Store()
    monkeypatch.setattr(
        "app.contract_run_service.record_run_cases", lambda db, t, r, rows: fake.rows.extend(rows) or len(fake.rows)
    )
    monkeypatch.setattr("app.contract_run_service.finish_run", lambda db, t, r, **kw: fake.finished.update(kw))
    monkeypatch.setattr(
        "app.contract_run_service.fail_run", lambda db, t, r, error, **kw: fake.failed.append({"error": error, **kw})
    )
    monkeypatch.setattr(
        "app.contract_run_service.record_run_completed", lambda db, t, r: fake.events.append("completed")
    )
    monkeypatch.setattr(
        "app.contract_run_service.record_verdict_change", lambda db, t, r: fake.events.append("verdict")
    )
    monkeypatch.setattr("app.contract_run_service.declare_run_surface", lambda *a, **kw: fake.events.append("surface"))
    return fake


def _run_plan(cases: List[RunCase], live: LivePlan) -> RunPlan:
    return RunPlan(
        spec=SPEC,
        target={"version_id": None, "version_label": "1.0.0", "spec_ref": SPEC.ref, "spec_sha256": "0" * 64},
        policy=CheckPolicy(),
        policy_out={"profile": "balanced", "mode": "provider", "ignore": []},
        cases=tuple(cases),
        disabled=0,
        today=TODAY,
        live=live,
    )


def test_a_silent_target_ends_the_run_could_not_connect_not_failed(store: _Store) -> None:
    target = Target(_refuse)
    execute_run(None, "t", "run", _run_plan(_run_cases(_get_case(), _get_case("Again")), _live(target)))
    assert store.finished == {}  # no verdict at all: the run is not "failed"
    assert store.rows == [] and store.events == []
    [failed] = store.failed
    assert failed["live_outcome"] == "could-not-connect"
    assert failed["error"].startswith("Could not connect to target 'staging'")


def test_a_live_run_finishes_with_a_verdict_and_stays_out_of_the_consumer_registry(store: _Store) -> None:
    target = Target(_pet)
    cases = _run_cases(_get_case(), POST_CASE)
    execute_run(None, "t", "run", _run_plan(cases, _live(target)), chunk_size=1)
    assert store.failed == []
    assert store.finished["verdict"] == "passed"
    assert store.finished["counts"] == {"passed": 1, "failed": 0, "unchecked": 1, "disabled": 0}
    assert [row["verdict"] for row in store.rows] == ["passed", "unchecked"]
    assert all("live" in row["entry"] for row in store.rows)
    assert "surface" not in store.events and "completed" in store.events


# ----------------------------------------------------------------------- what is not sent, and why


def test_cases_live_mode_cannot_send_are_unchecked_with_the_reason() -> None:
    no_request = {"name": "Only a response", "protocol": "http", "response": {"status": 200, "headers": []}}
    unknown = _get_case("Unknown path")
    unknown["request"]["url"] = "https://api.example.com/v1/owners/1"
    grpc = {
        "name": "A gRPC call",
        "protocol": "grpc",
        "operation": {"service": "acme.Pets", "method": "GetPet"},
        "request": {"headers": [], "body": {"json": {}}},
    }
    message = {"name": "An event", "protocol": "message", "message": {"channel": "pets/created"}}
    target = Target(_pet)
    entries = _check(_run_cases(no_request, unknown, grpc, message, _get_case()), _live(target))
    assert [entry["verdict"] for entry in entries] == ["unchecked"] * 4 + ["passed"]
    assert [entry["live"]["outcome"] for entry in entries[:4]] == [OUTCOME_NOT_SENT] * 4
    assert "stores no request" in entries[0]["reason"]
    assert entries[1]["reason"].startswith("Not sent: ")
    assert "gRPC" in entries[2]["reason"] and entries[2]["request"]["target"] == "/acme.Pets/GetPet"
    assert "event message" in entries[3]["reason"] and entries[3]["protocol"] == "message"
    assert len(target.requests) == 1
    summary = summary_of(entries)
    assert summary["byVerdict"] == {"passed": 1, "failed": 0, "unchecked": 4}


def test_an_http_case_is_not_sent_to_a_graphql_target() -> None:
    target = Target(_pet)
    [entry] = _check(_run_cases(_get_case()), _live(target, resolved=_target(protocol="graphql")))
    assert entry["verdict"] == "unchecked" and "needs an http target" in entry["reason"]
    assert target.requests == []


def test_a_trace_case_is_not_replayed() -> None:
    trace = RunCase(
        position=0,
        index=0,
        case_id="c1",
        name="Checkout",
        exchange={"workflow": {"id": "checkout"}, "steps": []},
        kind="trace",
    )
    target = Target(_pet)
    [row] = check_cases(_run_plan([trace], _live(target)), [trace])
    assert row["verdict"] == "unchecked" and row["entry"]["kind"] == "trace"
    assert row["entry"]["live"]["outcome"] == OUTCOME_NOT_SENT
    assert target.requests == []


# ------------------------------------------------------------------------------------- GraphQL

SDL = """
type Query { pet(id: ID!): Pet }
type Mutation { renamePet(id: ID!, name: String!): Pet }
type Pet { id: ID! name: String! }
"""
GRAPHQL_SPEC = CheckSpec(ref="project/pets-graph/1.0.0", document={"openapi": "3.0.3", "paths": {}}, graphql=SDL)


def _graphql_case(name: str, query: str, data: Any) -> Dict[str, Any]:
    return {
        "name": name,
        "protocol": "graphql",
        "request": {"headers": [], "body": {"json": {"query": query}}},
        "response": {"status": 200, "headers": [], "body": {"json": {"data": data}}},
    }


def test_a_graphql_query_is_posted_to_the_target_and_a_mutation_refused() -> None:
    target = Target(lambda request: httpx.Response(200, json={"data": {"pet": {"id": "1"}}}))
    live = _live(target, resolved=_target(protocol="graphql"))
    query = _graphql_case("One pet", '{ pet(id: "1") { id name } }', {"pet": {"id": "1", "name": "Rex"}})
    mutation = _graphql_case("Rename", 'mutation { renamePet(id: "1", name: "Bo") { id } }', {"renamePet": {"id": "1"}})
    asked, changed = check_live_cases(
        _run_cases(query, mutation), GRAPHQL_SPEC, live, policy=CheckPolicy(), mode="consumer", today=TODAY
    )
    [sent] = target.requests
    assert sent.method == "POST" and str(sent.url) == "https://staging.example.test/api"
    assert json.loads(sent.content)["query"].startswith("{ pet")
    # The consumer relied on `name`; the target no longer answers it.
    assert asked["verdict"] == "failed"
    assert [f["exchangePointer"] for f in asked["findings"] if f["code"] == "live.field.missing"] == [
        "/response/body/json/data/pet/name"
    ]
    assert changed["verdict"] == "unchecked" and changed["live"]["outcome"] == OUTCOME_MUTATING_REFUSED


# -------------------------------------------------------------------------- evidence and report


def test_the_live_response_is_redacted_before_it_is_stored() -> None:
    answer = {**STORED_PET, "owner": {"email": "bo@example.com"}}
    target = Target(
        lambda request: httpx.Response(200, json=answer, headers={"Set-Cookie": "session=s3cr3t-value; Path=/"})
    )
    live = _live(target, redact=build_redactor(document=DOCUMENT))
    [entry] = _check(_run_cases(_get_case()), live)
    kept = json.dumps(entry["live"]["response"])
    assert "s3cr3t-value" not in kept
    assert any(pointer.startswith("/response/headers/") for pointer in entry["live"]["redactions"])
    assert entry["verdict"] == "passed"


def test_an_oversized_body_is_named_by_its_size_in_the_evidence() -> None:
    big = {**STORED_PET, "name": "x" * (EVIDENCE_BODY_BYTES + 10)}
    target = Target(lambda request: httpx.Response(200, json=big))
    [entry] = _check(_run_cases(_get_case()), _live(target))
    body = entry["live"]["response"]["body"]
    assert body["omitted"] is True and body["bytes"] > EVIDENCE_BODY_BYTES
    assert entry["verdict"] == "passed"  # the check read all of it


def test_what_a_run_stores_about_its_target_holds_no_credential_or_policy() -> None:
    assert live_out(_target(), allow_mutating=True) == {
        "target": {
            "id": "11111111-1111-1111-1111-111111111111",
            "slug": "staging",
            "name": "Staging",
            "environment": "staging",
            "protocol": "http",
            "base_url": "https://staging.example.test/api",
        },
        "allow_mutating": True,
    }


def test_the_report_of_a_live_run_names_its_target() -> None:
    run = {
        "number": 3,
        "revision_number": 1,
        "spec_ref": SPEC.ref,
        "spec_sha256": "0" * 64,
        "profile": "balanced",
        "mode": "provider",
        "trigger": "manual",
        "verdict": "passed",
        "counts": {},
        "live": live_out(_target(), allow_mutating=False),
    }
    report = run_report({"slug": "pets", "name": "Pets"}, run, [])
    assert report["live"]["target"]["slug"] == "staging"
    assert "live" not in run_report({"slug": "pets", "name": "Pets"}, {**run, "live": None}, [])


def test_select_cases_feeds_a_live_run_like_any_other() -> None:
    snapshot = [
        {
            "name": "Get one pet",
            "expect": "valid",
            "enabled": True,
            "exchange": {k: _get_case()[k] for k in ("protocol", "request", "response")},
        }
    ]
    cases, disabled = select_cases(snapshot, [])
    target = Target(_pet)
    [row] = check_cases(_run_plan(cases, _live(target)), cases)
    assert disabled == 0 and row["verdict"] == "passed"
    assert row["operation"]["operationId"] == "getPet"
