"""Saved contracts: what may be stored — SCT-3.1 (#7385).

The pure half of the store (:mod:`app.contract_model`): handles, version policies, settings, cases,
redaction and the revision hash. ``test_contract_store_db.py`` proves the database half.
"""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Tuple

import pytest

from app.contract_model import (
    MAX_CASES,
    ContractFields,
    ContractInvalidError,
    ContractTooLargeError,
    StoredCase,
    cases_hash,
    check_slug,
    parse_version_policy,
    pinned_version,
    prepare_case,
    prepare_cases,
    validate_fields,
)

PROJECT = "00000000-0000-0000-0000-000000000001"


def keep(exchange: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """A redactor that changes nothing."""
    return exchange, []


def strip_auth(exchange: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """A redactor that replaces the Authorization header, as SCT-3.7 will."""
    request = dict(exchange.get("request") or {})
    pointers = []
    headers = []
    for index, header in enumerate(request.get("headers") or []):
        if header["name"].lower() == "authorization":
            header = {"name": header["name"], "value": "<redacted:credential>"}
            pointers.append(f"/request/headers/{index}/value")
        headers.append(header)
    if request:
        request["headers"] = headers
        exchange = {**exchange, "request": request}
    return exchange, pointers


def _case(**extra: Any) -> Dict[str, Any]:
    case: Dict[str, Any] = {
        "request": {
            "method": "get",
            "path": "/pets/1",
            "headers": [{"name": "Authorization", "value": "Bearer s3cret"}],
        },
        "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": 1}}},
    }
    case.update(extra)
    return case


# ----------------------------------------------------------------------------------------- handles


@pytest.mark.parametrize("slug", ["checkout", "a", "orders-v2", "x" * 128])
def test_a_handle_is_lowercase_letters_digits_and_inner_hyphens(slug: str) -> None:
    assert check_slug(slug) == slug


@pytest.mark.parametrize("slug", ["", "Checkout", "-a", "a-", "a_b", "x" * 129, None, 7])
def test_a_malformed_handle_is_refused(slug: Any) -> None:
    with pytest.raises(ContractInvalidError) as caught:
        check_slug(slug)
    assert caught.value.location == "slug"


@pytest.mark.parametrize("slug", ["check", "check-trace", "settings", "runs"])
def test_the_route_handles_are_reserved(slug: str) -> None:
    with pytest.raises(ContractInvalidError, match="reserved"):
        check_slug(slug)


# -------------------------------------------------------------------------------- version policies


@pytest.mark.parametrize(
    "policy, pinned",
    [
        ("latest-published", None),
        ("every-version", None),
        ("pinned:1.0.0", "1.0.0"),
        ("pinned:release candidate 2", "release candidate 2"),
        ("pinned:0b6c2d38-2d8f-4d9e-9a51-0c2f3b9d7a11", "0b6c2d38-2d8f-4d9e-9a51-0c2f3b9d7a11"),
    ],
)
def test_the_three_version_policies(policy: str, pinned: Any) -> None:
    assert parse_version_policy(policy) == policy
    assert pinned_version(policy) == pinned


@pytest.mark.parametrize(
    "policy",
    ["latest", "pinned:", "pinned: 1.0", "pinned:1.0 ", "pinned:1\n0", "Pinned:1.0", None, "pinned:" + "x" * 256],
)
def test_any_other_version_policy_is_refused(policy: Any) -> None:
    with pytest.raises(ContractInvalidError) as caught:
        parse_version_policy(policy)
    assert caught.value.location == "version_policy"


# ---------------------------------------------------------------------------------------- settings


def test_settings_are_trimmed_and_ignore_rules_take_the_check_engines_form() -> None:
    clean = validate_fields(
        ContractFields(
            name="  Checkout  ",
            project_id=PROJECT,
            version_policy="pinned:2.0.0",
            profile="strict",
            mode="consumer",
            ignore=({"code": "response.*", "reason": "Known", "expires": "2027-01-31"},),
            description="  ",
            labels=("payments", " payments ", "web"),
        )
    )
    assert clean.name == "Checkout"
    assert clean.description is None
    assert clean.labels == ("payments", "web")
    assert clean.ignore == ({"reason": "Known", "code": "response.*", "expires": "2027-01-31"},)


@pytest.mark.parametrize(
    "change, location",
    [
        ({"name": " "}, "name"),
        ({"name": "x" * 256}, "name"),
        ({"project_id": ""}, "project"),
        ({"profile": "paranoid"}, "profile"),
        ({"mode": "both"}, "mode"),
        ({"ignore": ({"code": "x"},)}, "ignore"),
        ({"labels": tuple(f"l{i}" for i in range(51))}, "labels"),
        ({"labels": ("",)}, "labels[0]"),
        ({"description": "x" * 5001}, "description"),
        ({"version_policy": "latest"}, "version_policy"),
    ],
)
def test_a_setting_that_cannot_be_stored_is_refused_by_name(change: Dict[str, Any], location: str) -> None:
    fields = {"name": "Checkout", "project_id": PROJECT, **change}
    with pytest.raises(ContractInvalidError) as caught:
        validate_fields(ContractFields(**fields))
    assert caught.value.location == location


# ------------------------------------------------------------------------------------------- cases


def test_a_case_is_split_into_its_columns_and_redacted_before_it_is_stored() -> None:
    case = prepare_case(
        _case(name="Get pet", expect="valid", operation={"operationId": "getPet"}, tags=["smoke", "smoke"]),
        redact=strip_auth,
    )
    assert case.name == "Get pet"
    assert case.operation == {"operationId": "getPet"}
    assert case.tags == ("smoke",)
    assert case.enabled is True
    assert set(case.exchange) == {"protocol", "request", "response"}
    assert case.exchange["request"]["method"] == "GET"
    assert case.exchange["request"]["headers"] == [{"name": "Authorization", "value": "<redacted:credential>"}]
    assert case.redactions == ("/request/headers/0/value",)
    assert "s3cret" not in str(case.snapshot())


def test_a_case_without_a_name_is_named_after_its_request() -> None:
    assert prepare_case(_case(), redact=keep).name == "GET /pets/1"
    response_only = prepare_case({"response": {"status": 204}}, redact=keep, index=3)
    assert response_only.name == "Case 4"


def test_as_exchange_gives_back_the_sct_1_3_exchange() -> None:
    case = prepare_case(
        _case(name="Get", expect="invalid", operation={"method": "GET", "path": "/pets/{id}"}), redact=keep
    )
    exchange = case.as_exchange()
    assert exchange["name"] == "Get"
    assert exchange["expect"] == "invalid"
    assert exchange["operation"] == {"method": "GET", "path": "/pets/{id}"}
    assert exchange["request"]["path"] == "/pets/1"


def test_a_body_over_2_mib_is_refused_as_too_large() -> None:
    big = base64.b64encode(b"x" * (2 * 1024 * 1024 + 1)).decode("ascii")
    with pytest.raises(ContractTooLargeError) as caught:
        prepare_case({"response": {"status": 200, "body": {"base64": big}}}, redact=keep, index=2)
    assert caught.value.code == "contracts-contract-too-large"
    assert "cases[2]" in (caught.value.location or "")


def test_a_redactor_that_breaks_the_exchange_is_refused() -> None:
    def broken(exchange: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        return {"nonsense": True}, []

    with pytest.raises(ContractInvalidError):
        prepare_case(_case(), redact=broken)

    def bad_pointers(exchange: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
        return exchange, [7]  # type: ignore[list-item]

    with pytest.raises(ContractInvalidError, match="pointers"):
        prepare_case(_case(), redact=bad_pointers)


@pytest.mark.parametrize(
    "raw, location",
    [
        ("GET /", "cases[0]"),
        ({"request": {"method": "GET", "path": "/"}, "enabled": "yes"}, "cases[0].enabled"),
        ({"request": {"method": "GET", "path": "/"}, "id": 7}, "cases[0].id"),
        ({"request": {"method": "GET", "path": "/"}, "tags": "smoke"}, "cases[0].tags"),
        ({"request": {"method": "GET", "path": "/"}, "extra": 1}, "cases[0]"),
    ],
)
def test_a_case_that_is_not_an_exchange_is_refused(raw: Any, location: str) -> None:
    with pytest.raises(ContractInvalidError) as caught:
        prepare_case(raw, redact=keep)
    assert caught.value.location == location


def test_a_contract_holds_at_most_500_cases() -> None:
    assert len(prepare_cases([{"response": {"status": 200}}] * MAX_CASES, redact=keep)) == MAX_CASES
    with pytest.raises(ContractTooLargeError, match="501"):
        prepare_cases([{"response": {"status": 200}}] * (MAX_CASES + 1), redact=keep)


def test_a_case_id_given_twice_is_refused() -> None:
    same = {"id": "a", "response": {"status": 200}}
    with pytest.raises(ContractInvalidError, match="twice"):
        prepare_cases([same, same], redact=keep)


# ---------------------------------------------------------------------------------------- the hash


def test_the_hash_names_the_content_and_the_order_not_the_ids() -> None:
    one = prepare_case(_case(name="one"), redact=keep)
    two = prepare_case(_case(name="two"), redact=keep)
    assert cases_hash([one, two]) == cases_hash([one, two])
    assert len(cases_hash([one])) == 64
    assert cases_hash([one, two]) != cases_hash([two, one])
    renamed = StoredCase(**{**one.__dict__, "id": "some-row"})
    assert cases_hash([renamed]) == cases_hash([one])
    disabled = StoredCase(**{**one.__dict__, "enabled": False})
    assert cases_hash([disabled]) != cases_hash([one])
    assert cases_hash([]) == cases_hash(())
