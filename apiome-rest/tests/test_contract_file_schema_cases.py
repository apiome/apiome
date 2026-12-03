"""Schema cases in contract files (``kind: schema``) — SCT-9.7 (#7482).

Pure tests of :mod:`app.contract_file` and its REST mapping: the shape of a schema case, its payload
inline or in a ``file`` under the path rules of ``$file``, the canonical form, the zip, and where an
error points. The round trip over the fixtures is in ``test_contract_file.py``; over the real store,
in ``test_contract_schema_cases_db.py``.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping

import pytest

from app.contract_file import (
    FORMAT,
    SCHEMA_CASE_KEYS,
    ContractFileError,
    build_document,
    externalize_cases,
    read_document,
    resolve_cases,
)
from app.contract_file_schema import file_schema, schema_errors
from app.contract_file_service import error_pointer, export_contract, match_previous, read_upload
from app.contract_model import ContractInvalidError, prepare_cases


def document(*cases: Mapping[str, Any]) -> Dict[str, Any]:
    """A contract file holding ``cases``."""
    return {"format": FORMAT, "name": "Orders", "project": "shop", "cases": [dict(case) for case in cases]}


def schema_case(**fields: Any) -> Dict[str, Any]:
    """A schema case with an inline body; a field set to ``None`` is left out."""
    case = {"name": "One order", "kind": "schema", "schema": "Order", "body": {"json": {"id": 1}}, **fields}
    return {key: value for key, value in case.items() if value is not None}


def resolve(value: Mapping[str, Any], files: Mapping[str, bytes] = {}, path: str = "") -> List[Dict[str, Any]]:
    """The resolved cases of a file whose suite holds ``files``."""
    return resolve_cases(read_document(value), read_file=lambda name: files[name], contract_path=path)


def refused(value: Mapping[str, Any], files: Mapping[str, bytes] = {}) -> ContractFileError:
    """The error reading ``value`` ends in."""
    with pytest.raises(ContractFileError) as caught:
        resolve(value, files)
    return caught.value


def test_an_inline_payload_is_resolved_whole() -> None:
    assert resolve(document(schema_case(tags=["a"], enabled=False))) == [
        {
            "name": "One order",
            "kind": "schema",
            "schema": "Order",
            "expect": "valid",
            "body": {"json": {"id": 1}},
            "tags": ["a"],
            "enabled": False,
        }
    ]


def test_an_unnamed_case_is_named_as_the_server_names_it() -> None:
    case = resolve(document(schema_case(name=None)))[0]
    stored = prepare_cases([{"kind": "schema", "payload": {"schema": "Order", "body": {"json": 1}}}], redact=_same)[0]
    assert case["name"] == stored.name == "Payload for Order"


def _same(value: Dict[str, Any]) -> Any:
    """A redactor that changes nothing."""
    return value, []


@pytest.mark.parametrize("value", [{"id": 1, "note": "é"}, [1, 2], "text", 3.5, None, False])
def test_a_payload_file_is_the_payload_whatever_its_json(value: Any) -> None:
    data = json.dumps(value).encode()
    case = schema_case(body=None, file="payloads/order.json")
    for text in (data, b"\xef\xbb\xbf" + data):
        resolved = resolve(document(case), {"team/payloads/order.json": text}, path="team/orders.contract.yaml")
        assert resolved[0]["body"] == {"json": value} and "file" not in resolved[0]


@pytest.mark.parametrize(
    "reference",
    [
        "../order.json",
        "/etc/order.json",
        "C:/order.json",
        "a\\order.json",
        "https://x.test/o.json",
        "o.har",
        "o.yaml",
        " ",
    ],
)
def test_a_payload_file_follows_the_path_rules(reference: str) -> None:
    error = refused(document(schema_case(body=None, file=reference)))
    assert error.pointer == "/cases/0/file" and str(error).startswith("`file`")


def test_a_payload_file_that_is_missing_or_not_json_is_named() -> None:
    case = document(schema_case(body=None, file="o.json"))
    missing = refused(case)
    assert missing.file == "o.json" and "`file` names a file the suite does not have" in str(missing)
    for data in (b"{nope", b"\xff\xfe\x00"):
        error = refused(case, {"o.json": data})
        assert (error.pointer, error.file) == ("/cases/0/file", "o.json") and "not JSON" in str(error)
    large = refused(case, {"o.json": json.dumps("x" * (2 * 1024 * 1024)).encode()})
    assert (large.pointer, large.file) == ("/cases/0/file", "o.json") and "2 MiB" in str(large)


@pytest.mark.parametrize(
    ("case", "pointer"),
    [
        (schema_case(schema=None), "/cases/0/schema"),
        (schema_case(schema=7), "/cases/0/schema"),
        (schema_case(schema=" "), "/cases/0/schema"),
        (schema_case(schema="/a~b"), "/cases/0/schema"),
        (schema_case(body=None), "/cases/0"),
        (schema_case(file="o.json"), "/cases/0"),
        (schema_case(body=None, file=3), "/cases/0/file"),
        (schema_case(body={"json": 1, "text": "1"}), "/cases/0/body"),
        (schema_case(body={"jsn": 1}), "/cases/0/body/jsn"),
        (schema_case(expect="maybe"), "/cases/0/expect"),
        (schema_case(name="n" * 201), "/cases/0/name"),
        (schema_case(operation={"operationId": "x"}), "/cases/0/operation"),
        ({"$file": "o.json", "kind": "schema", "schema": "Order"}, "/cases/0/$file"),
        ({"request": {"method": "GET", "path": "/"}, "schema": "Order"}, "/cases/0/schema"),
    ],
)
def test_a_wrong_schema_case_is_refused_with_its_pointer(case: Dict[str, Any], pointer: str) -> None:
    assert refused(document(case)).pointer == pointer


def test_a_kind_the_reader_does_not_know_is_refused_never_dropped() -> None:
    """What an older reader does with a newer kind: it stops, so no case is lost on the way back."""
    error = refused(document(schema_case(), schema_case(kind="event")))
    assert error.pointer == "/cases/1/kind" and "`trace` or `schema`" in str(error)


def test_the_canonical_form_orders_keys_and_leaves_defaults_out() -> None:
    stored = {
        "kind": "schema",
        "name": "One order",
        "expect": "valid",
        "tags": [],
        "enabled": True,
        "exchange": {"format": "x", "schema": "Order", "body": {"json": 1, "contentType": "application/json"}},
    }
    plain, negative = build_document(
        {"name": "Orders", "project": "shop"},
        [stored, {**stored, "expect": "invalid", "tags": ["n"], "enabled": False}],
    )["cases"]
    assert list(plain) == ["name", "kind", "schema", "body"] and list(plain["body"]) == ["contentType", "json"]
    assert list(negative) == [key for key in SCHEMA_CASE_KEYS if key != "file"]


def test_a_zip_keeps_json_payloads_in_files_and_the_rest_inline() -> None:
    cases = [
        schema_case(),
        schema_case(name="Null", body={"json": None}),
        schema_case(name="Text", body={"text": "{}"}),
        schema_case(name="Typed", body={"contentType": "application/json", "json": {}}),
    ]
    contract, files = externalize_cases(document(*cases))
    assert files == {"cases/001-one-order.json": '{\n  "id": 1\n}\n', "cases/002-null.json": "null\n"}
    assert contract["cases"][0] == {
        "name": "One order",
        "kind": "schema",
        "schema": "Order",
        "file": "cases/001-one-order.json",
    }
    assert contract["cases"][2:] == cases[2:]
    assert schema_errors(contract) == []
    encoded = {path: text.encode() for path, text in files.items()}
    assert resolve(contract, encoded) == resolve(document(*cases))


def test_an_upload_is_handed_to_the_store_as_payload_documents() -> None:
    upload = read_upload(json.dumps(document(schema_case(tags=["a"], expect="invalid"))).encode())
    assert upload.cases == [
        {
            "kind": "schema",
            "payload": {"name": "One order", "schema": "Order", "body": {"json": {"id": 1}}, "expect": "invalid"},
            "tags": ["a"],
        }
    ]
    cases, previous = match_previous([{"id": "c-1", "name": "One order"}], upload.cases)
    assert cases[0]["id"] == "c-1" and previous[0] is not None


def test_a_single_file_upload_cannot_carry_a_payload_file_but_a_zip_can() -> None:
    with pytest.raises(ContractFileError) as caught:
        read_upload(json.dumps(document(schema_case(body=None, file="o.json"))).encode())
    assert caught.value.pointer == "/cases/0/file" and "as a zip" in str(caught.value)
    zipped = export_contract("orders", document(schema_case()), "zip")
    assert read_upload(zipped).cases[0]["payload"]["body"] == {"json": {"id": 1}}


@pytest.mark.parametrize(
    ("location", "pointer"),
    [
        ("cases[0].payload.body.json", "/cases/4/body/json"),
        ("cases[0].payload", "/cases/4"),
        ("cases[0].tags[1]", "/cases/4/tags/1"),
    ],
)
def test_a_store_error_points_into_the_file_case(location: str, pointer: str) -> None:
    assert error_pointer(ContractInvalidError("x", location=location), [4]) == pointer


def test_the_json_schema_describes_the_reader() -> None:
    assert set(file_schema()["$defs"]["schemaCase"]["properties"]) == set(SCHEMA_CASE_KEYS)
    good = [
        schema_case(),
        schema_case(schema="/components/schemas/Order", expect="invalid"),
        schema_case(body=None, file="p/o.json"),
    ]
    assert schema_errors(document(*good)) == []
    bad = [
        schema_case(schema=None),
        schema_case(body=None),
        schema_case(file="o.json"),
        schema_case(body=None, file="/o.json"),
        schema_case(body=None, file="o.har"),
        schema_case(request={}),
    ]
    for case in bad:
        assert schema_errors(document(case)), case
