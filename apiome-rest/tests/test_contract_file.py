"""The contract file, ``apiome.contract/v1`` — SCT-3.5 (#7389).

Pure tests of the format (:mod:`app.contract_file`), its text, zips and mapping
(:mod:`app.contract_file_service`) and its JSON Schema (:mod:`app.contract_file_schema`):

* import → export → import is **byte-stable** (YAML, JSON and zip), and a canonical file exports as
  itself;
* an **unknown key** anywhere is refused with its JSON pointer;
* ``$file`` paths **cannot leave the suite directory**;
* the schema **validates the examples in the docs** and agrees with the reader.

The routes over the real store are in ``tests/test_contract_file_routes_db.py``.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Mapping

import pytest

from app import contract_file_service
from app.contract_check_findings import PROFILES
from app.contract_check_response import MODES
from app.contract_exchange_schema import exchange_schema
from app.contract_file import (
    FORMAT,
    ContractFileError,
    build_document,
    check_suite_path,
    dump_json,
    externalize_cases,
    json_pointer,
    location_pointer,
    read_document,
    resolve_cases,
)
from app.contract_file_schema import file_schema, schema_errors
from app.contract_file_service import (
    MAX_ZIP_FILES,
    commit_message,
    contract_document,
    dump_yaml,
    error_pointer,
    export_contract,
    match_previous,
    parse_text,
    read_upload,
    settings_changes,
)
from app.contract_model import ContractInvalidError, prepare_cases

FIXTURES = Path(__file__).parent / "fixtures" / "contract_files"
DOCS_PAGE = Path(__file__).resolve().parents[2] / "apiome-docs" / "docs" / "ship" / "contracts" / "contract-files.mdx"


def _identity(exchange: Dict[str, Any]) -> Any:
    """A redactor that changes nothing (redaction is tested in test_contract_redaction)."""
    return exchange, []


def _store(upload: contract_file_service.Upload) -> Dict[str, Any]:
    """What the store would keep of an upload, as ``read_contract`` / ``list_cases`` read it."""
    stored = prepare_cases(upload.cases, redact=_identity)
    document = upload.document
    contract = {
        "name": document["name"],
        "description": document.get("description"),
        "project": {"id": "p-1", "slug": document["project"]},
        "version_policy": document["versionPolicy"],
        "profile": document["profile"],
        "mode": document["mode"],
        "owner_team": {"id": "t-1", "slug": document["owner"]} if document.get("owner") else None,
        "consumer": {"id": document["consumer"]} if document.get("consumer") else None,
        "labels": document.get("labels") or [],
        "ignore": [
            {"reason": rule["reason"], **{k: v for k, v in rule.items() if k != "reason"}}
            for rule in document.get("ignore") or []
        ],
    }
    cases = [{**case.snapshot(), "id": f"c-{index}"} for index, case in enumerate(stored)]
    return {"contract": contract, "cases": cases}


def _export(data: bytes, fmt: str = "yaml") -> bytes:
    """Import ``data`` and export what the store would keep."""
    kept = _store(read_upload(data))
    return export_contract("checkout", contract_document(kept["contract"], kept["cases"]), fmt)


# ----------------------------------------------------------------------------------- round trip


@pytest.mark.parametrize("fmt", ["yaml", "json", "zip"])
def test_import_export_import_is_byte_stable(fmt: str) -> None:
    """A loosely written file settles on its canonical form after one import, then never moves."""
    loose = (FIXTURES / "loose.contract.yaml").read_bytes()
    first = _export(loose, fmt)
    second = _export(first, fmt)
    third = _export(second, fmt)
    assert first == second == third
    assert _store(read_upload(first))["cases"] == _store(read_upload(loose))["cases"]


def test_a_canonical_file_exports_as_itself() -> None:
    canonical = (FIXTURES / "checkout.contract.yaml").read_bytes()
    assert _export(canonical) == canonical


def test_the_loose_file_settles_on_the_canonical_fixture() -> None:
    """The loose fixture is the canonical one written by hand: defaults spelled out, flow style, a JSON body."""
    assert (
        _export((FIXTURES / "loose.contract.yaml").read_bytes()) == (FIXTURES / "checkout.contract.yaml").read_bytes()
    )


def test_json_and_yaml_and_zip_hold_the_same_cases() -> None:
    canonical = (FIXTURES / "checkout.contract.yaml").read_bytes()
    cases = read_upload(canonical).cases
    assert read_upload(_export(canonical, "json")).cases == cases
    assert read_upload(_export(canonical, "zip")).cases == cases


def test_canonical_form_leaves_defaults_out_and_orders_keys() -> None:
    document = build_document(
        {"name": "C", "project": "pets", "labels": [], "ignore": [{"reason": "r", "schema": "Pet", "code": "x.*"}]},
        [
            {
                "name": "Get",
                "expect": "valid",
                "operation": None,
                "tags": [],
                "enabled": True,
                "exchange": {"protocol": "http", "request": {"method": "get", "path": "/p", "headers": []}},
            }
        ],
    )
    assert list(document) == ["format", "name", "project", "versionPolicy", "profile", "mode", "ignore", "cases"]
    assert document["ignore"] == [{"code": "x.*", "schema": "Pet", "reason": "r"}]
    assert document["cases"] == [{"name": "Get", "request": {"method": "GET", "path": "/p"}}]


def test_disabled_negative_tagged_cases_keep_their_keys() -> None:
    document = build_document(
        {"name": "C", "project": "pets"},
        [
            {
                "name": "Bad",
                "expect": "invalid",
                "operation": {"operationId": "addPet"},
                "tags": ["neg"],
                "enabled": False,
                "exchange": {"request": {"method": "POST", "path": "/p"}},
            }
        ],
    )
    assert list(document["cases"][0]) == ["name", "expect", "operation", "tags", "enabled", "request"]


def test_yaml_keeps_dates_and_yes_no_words_as_strings() -> None:
    value = parse_text(b"a: 2026-12-31\nb: on\nc: yes\nd: true\ne: False\n")
    assert value == {"a": "2026-12-31", "b": "on", "c": "yes", "d": True, "e": False}


def test_yaml_dump_quotes_what_would_read_back_differently() -> None:
    document = {"format": FORMAT, "a": "2026-12-31", "b": "on", "c": "123", "d": "multi\nline\n", "e": "null"}
    assert parse_text(dump_yaml(document).encode()) == document


def test_yaml_starts_with_the_schema_comment() -> None:
    text = dump_yaml({"format": FORMAT})
    assert text.splitlines()[0] == "# yaml-language-server: $schema=https://api.apiome.dev/v1/contracts/file-schema"


def test_zip_export_is_deterministic_and_readable() -> None:
    canonical = (FIXTURES / "checkout.contract.yaml").read_bytes()
    first, second = _export(canonical, "zip"), _export(canonical, "zip")
    assert first == second
    names = zipfile.ZipFile(io.BytesIO(first)).namelist()
    assert names[0] == "checkout.contract.yaml"
    assert all(re.match(r"^cases/\d{3}-[a-z0-9-]+\.json$", name) for name in names[1:])


def test_externalized_cases_keep_their_case_keys_in_the_contract_file() -> None:
    document = read_document(parse_text((FIXTURES / "checkout.contract.yaml").read_bytes()))
    contract, files = externalize_cases(document)
    negative = next(case for case in contract["cases"] if case.get("expect") == "invalid")
    assert set(negative) >= {"$file", "name", "expect", "tags"}
    assert "request" not in negative and negative["$file"] in files
    exchange_file = json.loads(files[negative["$file"]])
    assert exchange_file["format"] == "apiome.contract.exchange/v1"
    assert "name" not in exchange_file["exchanges"][0] and "expect" not in exchange_file["exchanges"][0]


# ------------------------------------------------------------------------------------ unknown keys


@pytest.mark.parametrize(
    ("text", "pointer"),
    [
        ("nmae: x\n", "/nmae"),
        ("cases:\n  - request: {method: GET, path: /}\n    tgas: [a]\n", "/cases/0/tgas"),
        ("cases:\n  - $file: a.json\n    request: {}\n", "/cases/0/request"),
        ("cases:\n  - request: {method: GET, path: /, hedaers: []}\n", "/cases/0/request/hedaers"),
        ("cases:\n  - response: {status: 200, body: {json: 1, jsno: 2}}\n", "/cases/0/response/body/jsno"),
        ("ignore:\n  - code: x\n    reason: y\n    expiry: 2026-01-01\n", "/ignore/0/expiry"),
        # Every key is checked before any exchange is: the second case's key is named first.
        ("cases:\n  - {}\n  - request: {method: GET, path: /}\n    x~y/z: 1\n", "/cases/1/x~0y~1z"),
    ],
)
def test_an_unknown_key_is_refused_with_its_pointer(text: str, pointer: str) -> None:
    head = f"format: {FORMAT}\nname: C\nproject: pets\n"
    with pytest.raises(ContractFileError) as caught:
        read_upload((head + text).encode())
    assert caught.value.pointer == pointer
    assert caught.value.as_dict()["code"] == "contracts-file-invalid"


def test_an_escaped_key_has_an_escaped_pointer() -> None:
    with pytest.raises(ContractFileError) as caught:
        read_document({"format": FORMAT, "name": "C", "project": "p", "x~y/z": 1})
    assert caught.value.pointer == "/x~0y~1z"


@pytest.mark.parametrize(
    ("change", "pointer"),
    [
        ({"format": "apiome.contract/v2"}, "/format"),
        ({"name": None}, "/name"),
        ({"project": ""}, "/project"),
        ({"versionPolicy": "pinned:"}, "/versionPolicy"),
        ({"profile": "loose"}, "/profile"),
        ({"mode": "reader"}, "/mode"),
        ({"labels": "web"}, "/labels"),
        ({"labels": ["ok", 3]}, "/labels/1"),
        ({"ignore": {}}, "/ignore"),
        ({"ignore": ["x"]}, "/ignore/0"),
        ({"cases": {}}, "/cases"),
        ({"cases": [[]]}, "/cases/0"),
        ({"cases": [{"$file": 3}]}, "/cases/0/$file"),
        ({"cases": [{"request": {"method": "GET", "path": "/"}, "enabled": "no"}]}, "/cases/0/enabled"),
        ({"cases": [{"request": {"method": "GET", "path": "/"}, "expect": "maybe"}]}, "/cases/0/expect"),
        ({"cases": [{"request": {"method": "GET", "path": "/"}, "tags": [""]}]}, "/cases/0/tags/0"),
        ({"cases": [{"request": {"method": "GET", "path": "/"}, "name": ""}]}, "/cases/0/name"),
    ],
)
def test_a_wrong_value_is_refused_with_its_pointer(change: Dict[str, Any], pointer: str) -> None:
    with pytest.raises(ContractFileError) as caught:
        read_document({"format": FORMAT, "name": "C", "project": "pets", **change})
    assert caught.value.pointer == pointer


def test_read_document_fills_the_defaults() -> None:
    document = read_document({"format": FORMAT, "name": "C", "project": "pets"})
    assert document == {
        "format": FORMAT,
        "name": "C",
        "project": "pets",
        "versionPolicy": "latest-published",
        "profile": "balanced",
        "mode": "provider",
        "cases": [],
    }


def test_a_duplicate_yaml_key_is_refused_with_its_line() -> None:
    with pytest.raises(ContractFileError, match="line 3: .*`name` is given twice"):
        parse_text(f"format: {FORMAT}\nname: a\nname: b\n".encode())


def test_yaml_aliases_are_refused() -> None:
    """An alias could make a small upload expand into a huge document."""
    with pytest.raises(ContractFileError, match="aliases"):
        parse_text(b"a: &x [1, 2]\nb: *x\n")


def test_deep_nesting_is_refused() -> None:
    with pytest.raises(ContractFileError, match="nested too deeply"):
        parse_text(b"[" * 100_000 + b"]" * 100_000)
    with pytest.raises(ContractFileError):
        parse_text(b"a: " + b"[" * 100_000)


@pytest.mark.parametrize("data", [b"", b"   \n", b"\xff\xfe", b"{not json", b"a: [1,\n"])
def test_unreadable_text_is_refused(data: bytes) -> None:
    with pytest.raises(ContractFileError):
        read_upload(data)


def test_a_non_mapping_is_refused() -> None:
    with pytest.raises(ContractFileError, match="is an object"):
        read_upload(b"- a\n- b\n")


def test_the_formats_vocabularies_are_the_check_engines() -> None:
    from app import contract_file

    assert contract_file.PROFILES == PROFILES
    assert contract_file.MODES == MODES


# ------------------------------------------------------------------------------------- suite paths


@pytest.mark.parametrize(
    "reference",
    [
        "../outside.json",
        "cases/../../outside.json",
        "/etc/passwd.json",
        "C:/x.json",
        "c:x.json",
        "cases\\a.json",
        "https://example.com/a.json",
        "file:///a.json",
        "a.json\x00.http",
        "",
        "cases/a.yaml",
        "cases/a",
    ],
)
def test_a_file_reference_cannot_leave_the_suite_or_be_another_kind(reference: str) -> None:
    with pytest.raises(ContractFileError) as caught:
        check_suite_path("contract.contract.yaml", reference, pointer="/cases/0/$file")
    assert caught.value.pointer == "/cases/0/$file"


def test_a_nested_contract_may_reach_a_sibling_folder_but_not_past_the_root() -> None:
    assert check_suite_path("team/a.contract.yaml", "../shared/x.http") == "shared/x.http"
    assert check_suite_path("team/a.contract.yaml", "./cases/./x.HAR") == "team/cases/x.HAR"
    with pytest.raises(ContractFileError, match="cannot leave the suite"):
        check_suite_path("team/a.contract.yaml", "../../x.json")


def test_the_schema_refuses_the_same_references() -> None:
    for reference in ("/etc/x.json", "a\\b.json", "C:/x.json", "https://x/a.json", "a.yaml"):
        document = {"format": FORMAT, "name": "C", "project": "p", "cases": [{"$file": reference}]}
        assert schema_errors(document), reference
    assert schema_errors({"format": FORMAT, "name": "C", "project": "p", "cases": [{"$file": "../x.json"}]}) == []


# ------------------------------------------------------------------------------------- $file cases


def _suite(files: Mapping[str, bytes]) -> Any:
    def read(path: str) -> bytes:
        return files[path]

    return read


HTTP_FILE = b'POST /pets HTTP/1.1\r\nHost: api.example.com\r\nContent-Type: application/json\r\n\r\n{"name":"Rex"}'
HAR_FILE = json.dumps(
    {
        "log": {
            "version": "1.2",
            "creator": {"name": "t", "version": "1"},
            "entries": [
                {
                    "request": {
                        "method": "GET",
                        "url": f"https://api.example.com/pets/{n}",
                        "httpVersion": "HTTP/1.1",
                        "headers": [],
                        "queryString": [],
                        "cookies": [],
                        "headersSize": -1,
                        "bodySize": 0,
                    },
                    "response": {
                        "status": 200,
                        "statusText": "OK",
                        "httpVersion": "HTTP/1.1",
                        "headers": [],
                        "cookies": [],
                        "content": {"size": 0, "mimeType": "application/json"},
                        "redirectURL": "",
                        "headersSize": -1,
                        "bodySize": 0,
                    },
                    "startedDateTime": "2026-01-01T00:00:00Z",
                    "time": 1,
                    "cache": {},
                    "timings": {"send": 0, "wait": 1, "receive": 0},
                }
                for n in (1, 2)
            ],
        }
    }
).encode()


def test_file_cases_read_json_har_and_http_with_the_case_keys_applied() -> None:
    document = read_document(
        {
            "format": FORMAT,
            "name": "C",
            "project": "p",
            "cases": [
                {"$file": "cases/create.http", "name": "Create", "expect": "invalid", "tags": ["neg"]},
                {"$file": "cases/browse.har", "operation": {"operationId": "getPet"}, "enabled": False},
                {"request": {"method": "GET", "path": "/inline"}},
            ],
        }
    )
    origins: List[int] = []
    cases = resolve_cases(
        document,
        read_file=_suite({"suite/cases/create.http": HTTP_FILE, "suite/cases/browse.har": HAR_FILE}),
        contract_path="suite/a.contract.yaml",
        origins=origins,
    )
    assert origins == [0, 1, 1, 2]
    assert cases[0]["name"] == "Create" and cases[0]["expect"] == "invalid" and cases[0]["tags"] == ["neg"]
    assert cases[0]["request"]["body"]["json"] == {"name": "Rex"}
    assert [case["operation"] for case in cases[1:3]] == [{"operationId": "getPet"}] * 2
    assert [case["enabled"] for case in cases[1:3]] == [False, False]
    assert cases[3]["request"]["path"] == "/inline" and "tags" not in cases[3]


def test_a_name_applies_only_to_a_file_holding_one_exchange() -> None:
    document = read_document(
        {"format": FORMAT, "name": "C", "project": "p", "cases": [{"$file": "b.har", "name": "x"}]}
    )
    with pytest.raises(ContractFileError, match="holds 2") as caught:
        resolve_cases(document, read_file=_suite({"b.har": HAR_FILE}))
    assert caught.value.pointer == "/cases/0/name" and caught.value.file == "b.har"


def test_a_missing_or_unreadable_file_names_the_case_and_the_file() -> None:
    document = read_document({"format": FORMAT, "name": "C", "project": "p", "cases": [{"$file": "x.json"}]})
    with pytest.raises(ContractFileError, match="does not have") as caught:
        resolve_cases(document, read_file=_suite({}))
    assert (caught.value.pointer, caught.value.file) == ("/cases/0/$file", "x.json")
    with pytest.raises(ContractFileError, match="x.json: ") as caught:
        resolve_cases(document, read_file=_suite({"x.json": b"{nope"}))
    assert caught.value.file == "x.json"


def test_a_reader_refusal_gets_the_cases_pointer() -> None:
    document = read_document({"format": FORMAT, "name": "C", "project": "p", "cases": [{"$file": "x.json"}]})

    def refuse(path: str) -> bytes:
        raise ContractFileError("`$file` cannot leave the suite directory")

    with pytest.raises(ContractFileError) as caught:
        resolve_cases(document, read_file=refuse)
    assert (caught.value.pointer, caught.value.file) == ("/cases/0/$file", "x.json")


def test_a_single_file_upload_cannot_carry_file_cases() -> None:
    with pytest.raises(ContractFileError, match="as a zip") as caught:
        read_upload(f"format: {FORMAT}\nname: C\nproject: p\ncases:\n  - $file: a.json\n".encode())
    assert caught.value.pointer == "/cases/0/$file"


# -------------------------------------------------------------------------------------------- zips


def _zip(entries: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


CONTRACT = f"format: {FORMAT}\nname: C\nproject: p\ncases:\n  - $file: cases/a.http\n".encode()


def test_a_zip_in_a_folder_reads_files_beside_the_contract() -> None:
    upload = read_upload(_zip({"suite/c.contract.yaml": CONTRACT, "suite/cases/a.http": HTTP_FILE, "__MACOSX/x": b""}))
    assert upload.contract_path == "suite/c.contract.yaml" and len(upload.cases) == 1


@pytest.mark.parametrize(
    ("entries", "message"),
    [
        ({"cases/a.http": HTTP_FILE}, "no contract file"),
        ({"a.contract.yaml": CONTRACT, "b.contract.json": b"{}", "cases/a.http": HTTP_FILE}, "2 contract files"),
        ({"../c.contract.yaml": CONTRACT}, "leaves the zip"),
        ({"/abs/c.contract.yaml": CONTRACT}, "leaves the zip"),
        ({"c.contract.yaml": CONTRACT}, "does not have"),
    ],
)
def test_a_zip_is_refused_when_it_cannot_be_one_contract(entries: Mapping[str, bytes], message: str) -> None:
    with pytest.raises(ContractFileError, match=message):
        read_upload(_zip(entries))


def test_a_zip_with_too_many_files_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contract_file_service, "MAX_ZIP_FILES", 2)
    with pytest.raises(ContractFileError, match="3 files"):
        read_upload(_zip({"c.contract.yaml": CONTRACT, "cases/a.http": HTTP_FILE, "x.json": b"{}"}))
    assert MAX_ZIP_FILES == 1000


def test_a_zip_that_unpacks_too_large_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contract_file_service, "MAX_ZIP_UNPACKED_BYTES", 100)
    with pytest.raises(ContractFileError, match="unpacks to more"):
        read_upload(_zip({"c.contract.yaml": CONTRACT, "cases/a.http": HTTP_FILE + b" " * 200}))


def test_a_corrupt_zip_is_refused() -> None:
    with pytest.raises(ContractFileError, match="not a readable zip"):
        read_upload(b"PK\x03\x04garbage")


# ------------------------------------------------------------------------------------------ mapping


def test_commit_message_names_the_commit() -> None:
    assert commit_message(None, None) == "Imported from a contract file"
    assert commit_message("Sync", "ABCDEF1") == "Sync (commit abcdef1)"
    assert commit_message("  ", "  ") == "Imported from a contract file"
    with pytest.raises(ContractInvalidError) as caught:
        commit_message(None, "main; rm -rf")
    assert caught.value.location == "commit"


def test_error_pointer_maps_store_locations_to_the_file() -> None:
    origins = [0, 1, 1, 2]
    assert error_pointer(ContractInvalidError("x", location="cases[2].request.headers[0]"), origins) == (
        "/cases/1/request/headers/0"
    )
    assert error_pointer(ContractInvalidError("x", location="version_policy"), origins) == "/versionPolicy"
    assert error_pointer(ContractInvalidError("x", location="ignore[3]"), origins) == "/ignore/3"
    assert error_pointer(ContractInvalidError("x", location="owner_team"), origins) == "/owner"
    assert error_pointer(ContractInvalidError("x"), origins) == ""
    assert error_pointer(ContractInvalidError("x", location="cases[9]"), origins) == "/cases/9"


def test_match_previous_keeps_ids_by_name_once_each() -> None:
    current = [{"id": "a", "name": "Get"}, {"id": "b", "name": "Get"}, {"id": "c", "name": "Other"}]
    cases, previous = match_previous(current, [{"name": "Get"}, {"name": "New"}, {"name": "Get"}, {"name": "Get"}])
    assert [case.get("id") for case in cases] == ["a", None, "b", None]
    assert [case["id"] if case else None for case in previous] == ["a", None, "b", None]


def test_settings_changes_keep_the_stored_bindings_without_a_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable(*_: Any) -> str:
        raise AssertionError("looked up")

    monkeypatch.setattr(contract_file_service, "resolve_project_id", unreachable)
    monkeypatch.setattr(contract_file_service, "resolve_team_id", unreachable)
    contract = {"project": {"id": "p-1", "slug": "pets", "deleted": True}, "owner_team": {"id": "t-1", "slug": "pay"}}
    document = read_document({"format": FORMAT, "name": "C", "project": "pets", "owner": "t-1"})
    changes = settings_changes(None, "tenant", document, contract)
    assert changes == {
        "name": "C",
        "description": None,
        "project_id": "p-1",
        "version_policy": "latest-published",
        "profile": "balanced",
        "mode": "provider",
        "ignore": (),
        "owner_team_id": "t-1",
        "consumer_id": None,
        "labels": (),
    }


def test_settings_changes_resolve_new_bindings_and_refuse_a_consumer_slug(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contract_file_service, "resolve_project_id", lambda q, t, v: f"id-of-{v}")
    monkeypatch.setattr(contract_file_service, "resolve_team_id", lambda q, t, v: f"team-{v}")
    contract = {"project": {"id": "p-1", "slug": "pets"}, "owner_team": None}
    document = read_document({"format": FORMAT, "name": "C", "project": "orders", "owner": "ops"})
    changes = settings_changes(None, "tenant", document, contract)
    assert (changes["project_id"], changes["owner_team_id"]) == ("id-of-orders", "team-ops")
    with pytest.raises(ContractInvalidError) as caught:
        settings_changes(None, "tenant", {**document, "consumer": "web-app"}, contract)
    assert caught.value.location == "consumer"


def test_contract_document_names_bindings_by_slug_else_id() -> None:
    document = contract_document(
        {
            "name": "C",
            "project": {"id": "p-1", "slug": None},
            "version_policy": "every-version",
            "profile": "strict",
            "mode": "consumer",
            "owner_team": {"id": "t-1", "slug": "pay"},
            "consumer": {"id": "00000000-0000-4000-8000-000000000001"},
        },
        [],
    )
    assert (document["project"], document["owner"], document["consumer"]) == (
        "p-1",
        "pay",
        "00000000-0000-4000-8000-000000000001",
    )


def test_pointers() -> None:
    assert json_pointer("a", 0, "b/c", "d~e") == "/a/0/b~1c/d~0e"
    assert location_pointer("cases[3].request.headers[1]") == "/cases/3/request/headers/1"
    assert location_pointer(None, "x") == "/x"


def test_dump_json_is_indented_utf8_with_a_newline() -> None:
    assert dump_json({"a": "é"}) == '{\n  "a": "é"\n}\n'


# ------------------------------------------------------------------------------------------- schema


def test_the_schemas_exchange_definitions_are_the_exchange_schemas() -> None:
    exchange_defs = {key: value for key, value in exchange_schema()["$defs"].items() if key != "exchange"}
    for key, value in exchange_defs.items():
        assert file_schema()["$defs"][key] == value, key


def test_the_schema_describes_the_reader() -> None:
    from app.contract_file import CASE_KEYS, FILE_CASE_KEYS, IGNORE_KEYS, TOP_KEYS

    defs = file_schema()["$defs"]
    assert tuple(file_schema()["properties"]) == TOP_KEYS
    assert set(defs["inlineCase"]["properties"]) == set(CASE_KEYS)
    assert set(defs["fileCase"]["properties"]) == set(FILE_CASE_KEYS)
    assert set(defs["ignoreRule"]["properties"]) == set(IGNORE_KEYS)


def test_the_schema_validates_the_canonical_fixture() -> None:
    """The loose fixture writes ``get`` in lower case, which the reader accepts and the schema does not."""
    assert schema_errors(parse_text((FIXTURES / "checkout.contract.yaml").read_bytes())) == []


def test_the_schema_refuses_an_unknown_key() -> None:
    assert schema_errors({"format": FORMAT, "name": "C", "project": "p", "nmae": 1})
    case = {"request": {"method": "GET", "path": "/"}, "tgas": []}
    assert schema_errors({"format": FORMAT, "name": "C", "project": "p", "cases": [case]})


def _docs_examples() -> List[str]:
    if not DOCS_PAGE.exists():
        pytest.skip("apiome-docs is not checked out beside apiome-rest")
    blocks = re.findall(r"```ya?ml[^\n]*\n(.*?)```", DOCS_PAGE.read_text(encoding="utf-8"), flags=re.S)
    return [block for block in blocks if f"format: {FORMAT}" in block]


def test_the_schema_validates_the_examples_in_the_docs() -> None:
    examples = _docs_examples()
    assert len(examples) >= 2
    for example in examples:
        value = parse_text(example.encode())
        assert schema_errors(value) == [], example
        read_document(value)
