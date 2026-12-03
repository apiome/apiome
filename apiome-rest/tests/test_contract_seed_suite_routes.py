"""``POST …/contracts/{slug}/cases/from?source=suite`` without a database — SCT-9.9 (#7484).

A Test bench suite's payloads become candidate schema cases. The store and the suite reads are
replaced with fixtures, and the database stand-in has no way to change a suite. The review is recorded
in ``golden/contract_seed/suite.review.json``, which the UI's dialog tests read; regenerate it with
``UPDATE_CONTRACT_SEED_GOLDENS=1``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pytest

from app import contract_seed_routes
from app.contract_check_policy import CheckPolicy
from app.contract_check_service import CheckError
from app.contract_seed import MAX_CANDIDATES, SKIP_REASONS
from app.contract_seed_suite import candidates_from_suite, review_schema_candidates, suite_problem
from app.contract_service import BoundVersion
from app.schema_reference import SchemaReferenceError
from tests.test_contract_seed_routes import CONTRACT, URL, _no_workspace_settings, client, seeded  # noqa: F401

SUITE_ID = "00000000-0000-4000-8000-00000000f001"
PROJECT = {"id": "p1", "slug": "petstore"}

#: A version with schemas and no operations: a suite needs nothing more.
DOCUMENT: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Petstore", "version": "1.0.0"},
    "components": {
        "schemas": {
            "Pet": {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string"}, "age": {"type": "integer", "minimum": 0}},
            },
            "Order": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}},
        }
    },
}

SUITE: Dict[str, Any] = {
    "id": SUITE_ID,
    "name": "Pets",
    "ref_kind": "project",
    "ref_artifact": "petstore",
    "ref_artifact_id": None,
    "ref_type": "Pet",
}


def payload(name: str, text: str, validity: str = "valid", **extra: Any) -> Dict[str, Any]:
    """One payload row of a suite."""
    return {"name": name, "payload_text": text, "media_type": "application/json", "validity_class": validity, **extra}


PAYLOADS: List[Dict[str, Any]] = [
    payload("A cat", '{"name": "Tom", "age": 3}'),
    payload("A pet without a name", '{"age": 3}', "invalid"),
    payload("A negative age", '{"name": "Tom", "age": -1}', "adversarial", notes="Found in QA", synthetic=True),
    payload("A pet that should fit", '{"name": 7}'),
    payload("Cut off", '{"name": ', "invalid"),
    payload("As XML", "<pet/>", media_type="application/xml"),
]


@pytest.fixture
def suited(seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:  # noqa: F811
    """``seeded``, plus one suite on the contract's project and a version without operations."""
    seeded["grants"].add(("types", "view"))
    seeded["bound"] = BoundVersion(
        reference="project/petstore/latest-published",
        version={"revision_id": "r1", "version_label": "1.0.0"},
        problem="The version has no operations.",
        schemas=DOCUMENT,
    )
    seeded["suite"] = dict(SUITE)
    seeded["payloads"] = PAYLOADS

    class _Db:
        execute_query = None

        def get_schema_test_suite(self, tenant_id: str, suite_id: str) -> Optional[Dict[str, Any]]:
            return seeded["suite"] if suite_id == SUITE_ID else None

        def list_schema_test_suite_payloads(self, tenant_id: str, suite_id: str) -> List[Dict[str, Any]]:
            return seeded["payloads"]

        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"cases/from touched db.{name}")

    monkeypatch.setattr(contract_seed_routes, "db", _Db())
    yield seeded


def _post(**params: Any) -> Any:
    return client.post(URL, params={"source": "suite", "suite": SUITE_ID, **params}, content=b"")


def _skipped(review: Dict[str, Any]) -> Dict[str, int]:
    return {row["reason"]: row["count"] for row in review["summary"]["skipped"]}


def test_a_suite_becomes_schema_cases_that_keep_names_and_expectations(suited: Dict[str, Any]) -> None:
    response = _post()
    assert response.status_code == 200, response.text
    review = response.json()
    assert review["source"] == "suite" and review["reference"] == "project/petstore/latest-published"
    cases = [candidate["case"] for candidate in review["candidates"]]
    assert {case["kind"] for case in cases} == {"schema"}
    assert [(case["payload"]["name"], case["payload"]["expect"]) for case in cases] == [
        ("A cat", "valid"),
        ("A pet without a name", "invalid"),
        ("A negative age", "invalid"),
        ("A pet that should fit", "valid"),
        ("Cut off", "invalid"),
    ]
    assert {case["payload"]["schema"] for case in cases} == {"Pet"}
    assert cases[0]["payload"]["body"] == {"json": {"name": "Tom", "age": 3}}
    assert cases[4]["payload"]["body"]["text"] == '{"name": '
    # The verdict is what a run of the saved case answers.
    assert [candidate["verdict"] for candidate in review["candidates"]] == [
        "passed",
        "passed",
        "passed",
        "failed",
        "unchecked",
    ]
    assert review["candidates"][3]["check"]["target"]["name"] == "Pet"
    assert review["candidates"][2]["origin"] == {
        "kind": "suite",
        "suite": SUITE_ID,
        "payload": "A negative age",
        "validity_class": "adversarial",
        "synthetic": True,
    }


def test_the_review_matches_its_golden(suited: Dict[str, Any]) -> None:
    review = _post().json()
    path = Path(__file__).resolve().parent / "golden" / "contract_seed" / "suite.review.json"
    if os.environ.get("UPDATE_CONTRACT_SEED_GOLDENS") == "1":
        path.write_text(json.dumps(review, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert review == json.loads(path.read_text(encoding="utf-8"))


def test_the_review_says_what_it_could_not_bring(suited: Dict[str, Any]) -> None:
    review = _post().json()
    assert review["summary"]["read"] == 6 and review["summary"]["candidates"] == 5
    assert _skipped(review) == {"xml": 1}
    notes = " ".join(review["notes"])
    assert "“Pets”" in notes and "not changed" in notes
    assert "Not JSON, so kept as text: 1" in notes and "Payloads with notes: 1" in notes


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"ref_kind": "registry", "ref_artifact": "std/v0/primitives/email", "ref_type": None}, "registry-type"),
        ({"ref_kind": "catalog"}, "other-artifact"),
        ({"ref_artifact": "billing"}, "other-artifact"),
    ],
)
def test_a_suite_on_something_else_is_reported_whole(
    suited: Dict[str, Any], change: Dict[str, Any], reason: str
) -> None:
    suited["suite"].update(change)
    # Asking for a schema does not bring it either.
    for params in ({}, {"schema": "Pet"}):
        review = _post(**params).json()
        assert review["candidates"] == [] and _skipped(review) == {reason: 6}
        assert review["summary"]["skipped"][0]["message"] == SKIP_REASONS[reason]


def test_a_suite_is_matched_to_the_project_by_id_too(suited: Dict[str, Any]) -> None:
    suited["suite"].update(ref_artifact="old-handle", ref_artifact_id="p1")
    assert len(_post().json()["candidates"]) == 5
    assert suite_problem({"ref_kind": "project", "ref_artifact": None, "ref_artifact_id": None}, {}) == "other-artifact"


def test_a_suite_without_a_schema_needs_one(suited: Dict[str, Any]) -> None:
    suited["suite"]["ref_type"] = None
    assert _skipped(_post().json()) == {"no-schema": 6}
    named = _post(schema="Order").json()
    assert {candidate["case"]["payload"]["schema"] for candidate in named["candidates"]} == {"Order"}
    by_pointer = _post(schema="/components/schemas/Pet/properties/name").json()
    assert by_pointer["candidates"][0]["verdict"] == "failed"


def test_the_only_schema_of_a_version_needs_no_choice(suited: Dict[str, Any]) -> None:
    suited["suite"]["ref_type"] = None
    only = {**DOCUMENT, "components": {"schemas": {"Pet": DOCUMENT["components"]["schemas"]["Pet"]}}}
    suited["bound"] = BoundVersion(reference="project/petstore/1.0.0", version={"revision_id": "r1"}, schemas=only)
    assert _post().json()["candidates"][0]["case"]["payload"]["schema"] == "Pet"


def test_a_canonical_type_key_is_read_as_the_documents_name(
    suited: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    suited["suite"]["ref_type"] = "shop.Pet"
    asked: List[str] = []

    class _Resolved:
        coordinates = {"type_name": "Pet"}

    def resolve(reference: Any, *, tenant_id: str) -> Any:
        asked.append(reference.raw)
        return _Resolved()

    monkeypatch.setattr(contract_seed_routes, "resolve_schema_reference", resolve)
    assert _post().json()["candidates"][0]["case"]["payload"]["schema"] == "Pet"
    assert asked == ["project/petstore/r1/shop.Pet"]

    def gone(reference: Any, *, tenant_id: str) -> Any:
        raise SchemaReferenceError("no such type", status_code=404)

    monkeypatch.setattr(contract_seed_routes, "resolve_schema_reference", gone)
    assert _skipped(_post().json()) == {"no-schema": 6}


def test_a_schema_the_version_does_not_have_is_422(suited: Dict[str, Any]) -> None:
    response = _post(schema="Cat")
    assert response.status_code == 422
    assert response.json()["detail"]["location"] == "schema"


def test_a_payload_the_contract_holds_is_flagged(suited: Dict[str, Any]) -> None:
    case = _post().json()["candidates"][0]["case"]
    suited["cases"] = [{**case, "name": "Another name", "expect": "valid"}]
    assert [c["in_contract"] for c in _post().json()["candidates"]] == [True, False, False, False, False]
    # The same payload with the other expectation is another check.
    suited["cases"] = [{"kind": "schema", "payload": {**case["payload"], "expect": "invalid"}}]
    assert _post().json()["candidates"][0]["in_contract"] is False


def test_a_secret_in_a_payload_is_redacted(suited: Dict[str, Any]) -> None:
    secret = "sk_live_51Habcdefghijklmnop"
    suited["payloads"] = [payload("A leak", json.dumps({"name": secret}))]
    response = _post()
    assert secret not in response.text
    assert response.json()["candidates"][0]["redactions"] == ["/body/json/name"]


def test_permissions_and_missing_things(suited: Dict[str, Any]) -> None:
    suited["grants"].discard(("types", "view"))
    assert _post().status_code == 403
    suited["grants"].add(("types", "view"))
    unnamed = client.post(URL, params={"source": "suite"}, content=b"")
    assert unnamed.status_code == 422 and unnamed.json()["detail"]["location"] == "suite"
    unknown = client.post(URL, params={"source": "suite", "suite": "nope"}, content=b"")
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "contracts-cases-from-suite-not-found"


@pytest.mark.parametrize(("extra", "location"), [({"suite": SUITE_ID}, "suite"), ({"schema": "Pet"}, "schema")])
def test_suite_and_schema_belong_to_their_source(
    suited: Dict[str, Any], extra: Dict[str, str], location: str
) -> None:
    response = client.post(URL, params={"source": "examples", **extra}, content=b"")
    assert response.status_code == 422 and response.json()["detail"]["location"] == location


def test_a_version_that_cannot_be_read_is_409(suited: Dict[str, Any]) -> None:
    suited["bound"] = BoundVersion(reference="project/petstore/9.0.0", problem="No such version.")
    assert _post().status_code == 409


# ------------------------------------------------------------------------------- the pure half


def test_constants_python_reads_but_json_does_not_have_stay_text() -> None:
    harvest = candidates_from_suite(SUITE, [payload("NaN", '{"age": NaN}')], project=PROJECT, schema="Pet")
    assert harvest.candidates[0].exchange["payload"]["body"] == {"text": '{"age": NaN}'}


def test_past_what_a_contract_holds_is_counted() -> None:
    rows = [payload(f"p{index}", "{}") for index in range(MAX_CANDIDATES + 2)]
    harvest = candidates_from_suite(SUITE, rows, project=PROJECT, schema="Pet")
    assert len(harvest.candidates) == MAX_CANDIDATES and harvest.skipped == {"over-limit": 2}


def test_a_payload_that_cannot_be_stored_is_named_and_the_rest_come() -> None:
    harvest = candidates_from_suite(
        SUITE, [payload("   ", "{}"), payload("Fine", '{"name": "Tom"}')], project=PROJECT, schema="Pet"
    )
    review = review_schema_candidates(
        harvest, document=DOCUMENT, redact=lambda case: (case, []), policy=CheckPolicy()
    )
    assert _skipped(review) == {"unstorable": 1}
    assert [(c["index"], c["check"]["index"]) for c in review["candidates"]] == [(0, 0)]


def test_a_review_over_its_time_budget_answers_nothing() -> None:
    harvest = candidates_from_suite(SUITE, [payload("Fine", "{}")], project=PROJECT, schema="Pet")
    ticks = iter([0.0, 9.0])
    with pytest.raises(CheckError) as caught:
        review_schema_candidates(
            harvest,
            document=DOCUMENT,
            redact=lambda case: (case, []),
            policy=CheckPolicy(),
            time_budget_seconds=1,
            clock=lambda: next(ticks),
        )
    assert caught.value.status_code == 413


def test_the_source_is_in_the_openapi_document() -> None:
    from app.main import app

    operation = app.openapi()["paths"]["/v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/from"]["post"]
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}
    assert {"suite", "schema"} <= set(parameters)
    assert "suite" in parameters["source"]["schema"]["enum"]
    assert CONTRACT["project"]["slug"] == PROJECT["slug"]
