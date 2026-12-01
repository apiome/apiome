"""The steps around the saved-contract store — SCT-3.2 (#7386).

:mod:`app.contract_service` maps a version policy to the version it names, wraps the SCT-3.7
redactor so a case saved again unchanged keeps its redactions, resolves cases into advice, builds
the new case list of every case edit and reads ``If-Match``. All pure; no database.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from app.contract_check_service import CheckError, CheckSpec
from app.contract_model import ContractInvalidError, cases_hash, prepare_cases
from app.contract_service import (
    ADVICE_RESOLVED,
    ADVICE_UNAVAILABLE,
    BoundVersion,
    add_cases,
    build_case_redactor,
    case_advice,
    case_input,
    etag,
    load_bound_version,
    parse_if_match,
    policy_reference,
    remove_case,
    reorder_cases,
    resolve_project_id,
    resolve_team_id,
    update_case,
)

DOCUMENT: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Pets", "version": "1.0.0"},
    "paths": {
        "/pets/{id}": {
            "get": {
                "operationId": "getPet",
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {"200": {"description": "A pet"}},
            }
        }
    },
}

BOUND = BoundVersion(
    reference="project/pets/latest-published",
    document=DOCUMENT,
    version={"revision_id": "r1", "version_label": "1.0.0"},
)


def _exchange(name: str = "Get pet", path: str = "/pets/1", token: str = "Bearer s3cret") -> Dict[str, Any]:
    return {
        "name": name,
        "request": {"method": "GET", "path": path, "headers": [{"name": "Authorization", "value": token}]},
        "response": {"status": 200},
    }


def _stored(redact: Any, raws: List[Any]) -> List[Dict[str, Any]]:
    """Cases as the store would read them back after saving ``raws`` with ``redact``."""
    out = []
    for position, case in enumerate(prepare_cases(raws, redact=redact)):
        out.append(
            {
                "id": f"00000000-0000-4000-8000-00000000000{position}",
                "position": position,
                "name": case.name,
                "exchange": case.as_exchange(),
                "expect": case.expect,
                "operation": case.operation,
                "tags": list(case.tags),
                "enabled": case.enabled,
                "redactions": list(case.redactions),
            }
        )
    return out


# ------------------------------------------------------------------------- the bound version


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        ("latest-published", "project/pets/latest-published"),
        ("every-version", "project/pets/latest"),
        ("pinned:1.2.0", "project/pets/1.2.0"),
    ],
)
def test_the_policy_names_a_version_reference(policy: str, expected: str) -> None:
    contract = {"project": {"slug": "pets", "deleted": False}, "version_policy": policy}
    assert policy_reference(contract) == expected


def test_a_deleted_project_names_no_version() -> None:
    assert policy_reference({"project": {"slug": "pets", "deleted": True}, "version_policy": "every-version"}) is None
    bound = load_bound_version({"project": {"slug": "pets", "deleted": True}}, "t", object())
    assert bound.document is None and "deleted" in (bound.problem or "")


def test_a_version_that_cannot_be_read_is_a_problem_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(ref: str, **_: Any) -> Any:
        raise CheckError(404, "contracts-check-reference-not-found", "Project 'pets' has no published version yet.")

    monkeypatch.setattr("app.contract_service.load_spec", refuse)
    bound = load_bound_version({"project": {"slug": "pets"}, "version_policy": "latest-published"}, "t", object())
    assert bound.reference == "project/pets/latest-published"
    assert bound.problem == "Project 'pets' has no published version yet."
    advice = case_advice(bound, [])
    assert advice["status"] == ADVICE_UNAVAILABLE and advice["reason"] == bound.problem


def test_a_readable_version_brings_its_document_and_mock_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = CheckSpec(ref="x", document=DOCUMENT, coordinates={"revisionId": "rev-1", "versionLabel": "1.0.0"})
    monkeypatch.setattr("app.contract_service.load_spec", lambda ref, **_: spec)

    class Db:
        def execute_query(self, query: str, params: Any) -> List[Dict[str, Any]]:
            assert params == ("rev-1", "t")
            return [{"mock_settings": {"proxyCapture": {"redaction": {"headers": ["X-Session"]}}}}]

    bound = load_bound_version({"project": {"slug": "pets"}, "version_policy": "pinned:1.0.0"}, "t", Db())
    assert bound.document is DOCUMENT
    assert bound.version == {"revision_id": "rev-1", "version_label": "1.0.0"}
    assert bound.mock_settings["proxyCapture"]["redaction"]["headers"] == ["X-Session"]


# ---------------------------------------------------------------------------------- redaction


def test_new_cases_are_redacted() -> None:
    redact = build_case_redactor(BOUND, previous=[None])
    [case] = prepare_cases([_exchange()], redact=redact)
    assert "s3cret" not in str(case.exchange)
    assert "/request/headers/0/value" in case.redactions


def test_an_unchanged_case_keeps_its_stored_redactions_and_hash() -> None:
    first = _stored(build_case_redactor(BOUND, previous=[None]), [_exchange()])
    # Pretend redaction also restored a body value that a second pass would not recognise.
    first[0]["redactions"] = [*first[0]["redactions"], "/response/status"]
    again = prepare_cases([case_input(case) for case in first], redact=build_case_redactor(BOUND, previous=list(first)))
    assert list(again[0].redactions) == first[0]["redactions"]
    assert again[0].exchange["request"] == first[0]["exchange"]["request"]


def test_an_edited_case_keeps_the_pointers_whose_value_did_not_change() -> None:
    first = _stored(build_case_redactor(BOUND, previous=[None]), [_exchange()])
    first[0]["redactions"] = [*first[0]["redactions"], "/response/status"]
    edited = {**case_input(first[0]), "name": "Renamed"}
    edited["request"] = {**edited["request"], "path": "/pets/2"}
    [case] = prepare_cases([edited], redact=build_case_redactor(BOUND, previous=list(first)))
    assert case.name == "Renamed"
    assert "/response/status" in case.redactions  # same value as stored: still a replaced value
    assert "/request/headers/0/value" in case.redactions


def test_a_changed_value_drops_its_old_pointer() -> None:
    first = _stored(build_case_redactor(BOUND, previous=[None]), [_exchange()])
    first[0]["redactions"] = [*first[0]["redactions"], "/response/status"]
    edited = {**case_input(first[0]), "response": {"status": 404}}
    [case] = prepare_cases([edited], redact=build_case_redactor(BOUND, previous=list(first)))
    assert "/response/status" not in case.redactions


# ------------------------------------------------------------------------------------ advice


def test_advice_flags_a_case_that_resolves_to_no_operation() -> None:
    cases = _stored(build_case_redactor(BOUND), [_exchange(), _exchange("Orders", "/orders")])
    advice = case_advice(BOUND, cases)
    assert advice["status"] == ADVICE_RESOLVED
    assert advice["reference"] == BOUND.reference and advice["version"]["version_label"] == "1.0.0"
    assert advice["unresolved"] == 1
    good, bad = advice["cases"]
    assert good["resolved"] and good["outcome"] == "matched" and good["operation"]["operationId"] == "getPet"
    assert not bad["resolved"] and bad["outcome"] == "no-path" and bad["operation"] is None
    assert bad["id"] == cases[1]["id"] and bad["position"] == 1 and bad["reason"]


# --------------------------------------------------------------------------------- list edits


CURRENT = [
    {"id": "a", "exchange": _exchange("A"), "tags": ["x"], "enabled": True, "redactions": []},
    {"id": "b", "exchange": _exchange("B"), "tags": [], "enabled": False, "redactions": []},
]


def test_case_input_keeps_the_id_tags_and_enabled_flag() -> None:
    raw = case_input(CURRENT[1])
    assert raw["id"] == "b" and raw["enabled"] is False and raw["tags"] == [] and raw["name"] == "B"


def test_add_appends_or_inserts_at_a_position() -> None:
    cases, previous = add_cases(CURRENT, [_exchange("C")])
    assert [case.get("name") for case in cases] == ["A", "B", "C"]
    assert [p["id"] if p else None for p in previous] == ["a", "b", None]
    cases, previous = add_cases(CURRENT, [_exchange("C"), _exchange("D")], position=1)
    assert [case.get("name") for case in cases] == ["A", "C", "D", "B"]
    assert [p["id"] if p else None for p in previous] == ["a", None, None, "b"]
    cases, _ = add_cases(CURRENT, [_exchange("Z")], position=99)
    assert cases[-1]["name"] == "Z"


def test_add_refuses_an_id_or_a_negative_position() -> None:
    with pytest.raises(ContractInvalidError) as exc:
        add_cases(CURRENT, [{**_exchange(), "id": "a"}])
    assert exc.value.location == "cases[0].id"
    with pytest.raises(ContractInvalidError):
        add_cases(CURRENT, [_exchange()], position=-1)


def test_update_changes_only_the_fields_sent() -> None:
    cases, previous = update_case(CURRENT, "b", {"enabled": True, "operation": None})
    assert cases[1]["enabled"] is True and cases[1]["name"] == "B" and "operation" not in cases[1]
    assert cases[0] == case_input(CURRENT[0])
    assert previous == CURRENT
    cases, _ = update_case(CURRENT, "a", {"operation": {"operationId": "getPet"}, "tags": ["y"]})
    assert cases[0]["operation"] == {"operationId": "getPet"} and cases[0]["tags"] == ["y"]


def test_update_refuses_an_unknown_case_an_unknown_field_or_nothing() -> None:
    with pytest.raises(LookupError):
        update_case(CURRENT, "nope", {"enabled": True})
    with pytest.raises(ContractInvalidError) as exc:
        update_case(CURRENT, "a", {"id": "c"})
    assert exc.value.location == "id"
    with pytest.raises(ContractInvalidError):
        update_case(CURRENT, "a", {})


def test_reorder_takes_every_id_once() -> None:
    cases, previous = reorder_cases(CURRENT, ["b", "a"])
    assert [case["id"] for case in cases] == ["b", "a"] and [p["id"] for p in previous] == ["b", "a"]
    for order in (["a"], ["a", "a"], ["a", "b", "c"]):
        with pytest.raises(ContractInvalidError):
            reorder_cases(CURRENT, order)


def test_remove_drops_one_case() -> None:
    cases, previous = remove_case(CURRENT, "a")
    assert [case["id"] for case in cases] == ["b"] and previous == [CURRENT[1]]
    with pytest.raises(LookupError):
        remove_case(CURRENT, "nope")


def test_a_reorder_saves_the_same_cases_under_a_new_hash_only() -> None:
    redact = build_case_redactor(BOUND, previous=[None, None])
    stored = _stored(redact, [_exchange("A"), _exchange("B")])
    cases, previous = reorder_cases(stored, [stored[1]["id"], stored[0]["id"]])
    again = prepare_cases(cases, redact=build_case_redactor(BOUND, previous=previous))
    assert [case.name for case in again] == ["B", "A"]
    flipped = prepare_cases(
        [case_input(stored[1]), case_input(stored[0])],
        redact=build_case_redactor(BOUND, previous=[stored[1], stored[0]]),
    )
    assert cases_hash(again) == cases_hash(flipped)


# --------------------------------------------------------------------------------- concurrency


@pytest.mark.parametrize(
    ("header", "expected"),
    [(None, None), ("", None), ("*", None), ('"abc"', "abc"), ("abc", "abc"), ('W/"abc"', "abc")],
)
def test_if_match_names_one_hash(header: Optional[str], expected: Optional[str]) -> None:
    assert parse_if_match(header) == expected


def test_if_match_with_several_tags_is_refused() -> None:
    with pytest.raises(ContractInvalidError):
        parse_if_match('"a", "b"')


def test_etag_quotes_the_hash() -> None:
    assert etag("abc") == '"abc"' and etag(None) is None


# --------------------------------------------------------------------------------- references


def test_references_resolve_by_id_or_slug() -> None:
    calls: List[Any] = []

    def query(sql: str, params: Any) -> List[Dict[str, Any]]:
        calls.append((sql, params))
        return [{"id": "11111111-1111-4111-8111-111111111111"}] if params[1] == "pets" else []

    uuid = "22222222-2222-4222-8222-222222222222"
    assert resolve_project_id(query, "t", uuid) == uuid and calls == []
    assert resolve_project_id(query, "t", "pets") == "11111111-1111-4111-8111-111111111111"
    assert "apiome.projects" in calls[0][0]
    with pytest.raises(ContractInvalidError) as exc:
        resolve_team_id(query, "t", "ghosts")
    assert exc.value.location == "owner_team" and "apiome.teams" in calls[-1][0]
    with pytest.raises(ContractInvalidError):
        resolve_project_id(query, "t", "  ")
