"""Contract files on disk — SCT-3.5 (#7389).

A suite is a directory of ``apiome.contract/v1`` files; a ``$file`` case names a ``.json``, ``.har``
or ``.http`` file beside its contract file and can never leave the suite directory, by ``..`` or
through a symbolic link. The format itself is :mod:`apiome_cli.contract_file` (the same code as
apiome-rest's, which tests it in depth); these tests cover the disk.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from apiome_cli.contract_file import ContractFileError
from apiome_cli.contract_file_local import (
    discover_contract_files,
    load_contract_file,
    parse_contract_text,
)

_REST_FIXTURES = (
    Path(__file__).resolve().parents[2]
    / "apiome-rest"
    / "tests"
    / "fixtures"
    / "contract_files"
)

HTTP = b'POST /pets HTTP/1.1\r\nHost: api.example.com\r\nContent-Type: application/json\r\n\r\n{"name":"Rex"}'
EXCHANGE = {
    "format": "apiome.contract.exchange/v1",
    "exchanges": [
        {"request": {"method": "GET", "path": "/pets/1"}, "response": {"status": 200}}
    ],
}


def _write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode() if isinstance(text, str) else text)
    return path


def _contract(*cases: str) -> str:
    return (
        "format: apiome.contract/v1\nname: Checkout\nproject: pets\ncases:\n"
        + "".join(cases)
    )


def test_discover_finds_contract_files_recursively_once_each(tmp_path: Path) -> None:
    a = _write(tmp_path / "a.contract.yaml", _contract())
    b = _write(tmp_path / "team" / "b.contract.json", "{}")
    _write(tmp_path / "team" / "cases" / "x.json", "{}")
    _write(tmp_path / "notes.yaml", "x: 1")
    assert discover_contract_files([tmp_path, a]) == [a, b]


def test_load_reads_file_cases_beside_the_contract(tmp_path: Path) -> None:
    _write(tmp_path / "cases" / "create.http", HTTP)
    _write(tmp_path / "cases" / "get.json", json.dumps(EXCHANGE))
    path = _write(
        tmp_path / "checkout.contract.yaml",
        _contract(
            "  - $file: cases/create.http\n    name: Create\n    expect: invalid\n    tags: [neg]\n",
            "  - $file: cases/get.json\n    enabled: false\n",
            "  - request: {method: GET, path: /inline}\n",
        ),
    )
    loaded = load_contract_file(path)
    assert loaded.suite_root == tmp_path.resolve()
    assert [case.get("name") for case in loaded.cases] == ["Create", None, None]
    assert loaded.cases[0]["expect"] == "invalid" and loaded.cases[0]["tags"] == ["neg"]
    assert loaded.cases[0]["request"]["body"]["json"] == {"name": "Rex"}
    assert loaded.cases[1]["enabled"] is False
    assert loaded.cases[2]["request"]["path"] == "/inline"


def test_a_nested_contract_reaches_shared_files_inside_the_suite(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "shared" / "get.json", json.dumps(EXCHANGE))
    path = _write(
        tmp_path / "team" / "a.contract.yaml",
        _contract("  - $file: ../shared/get.json\n"),
    )
    assert len(load_contract_file(path, suite_root=tmp_path).cases) == 1


def test_a_file_reference_cannot_leave_the_suite(tmp_path: Path) -> None:
    suite = tmp_path / "suite"
    _write(tmp_path / "outside.json", json.dumps(EXCHANGE))
    path = _write(suite / "a.contract.yaml", _contract("  - $file: ../outside.json\n"))
    with pytest.raises(ContractFileError, match="cannot leave the suite") as caught:
        load_contract_file(path)
    assert caught.value.pointer == "/cases/0/$file"


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symbolic links")
def test_a_symbolic_link_cannot_lead_out_of_the_suite(tmp_path: Path) -> None:
    suite = tmp_path / "suite"
    outside = _write(tmp_path / "secret.json", json.dumps(EXCHANGE))
    (suite / "cases").mkdir(parents=True)
    (suite / "cases" / "link.json").symlink_to(outside)
    path = _write(suite / "a.contract.yaml", _contract("  - $file: cases/link.json\n"))
    with pytest.raises(ContractFileError, match="cannot leave the suite") as caught:
        load_contract_file(path)
    assert (caught.value.pointer, caught.value.file) == (
        "/cases/0/$file",
        "cases/link.json",
    )


def test_a_contract_outside_its_suite_root_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.contract.yaml", _contract())
    with pytest.raises(ContractFileError, match="not inside the suite"):
        load_contract_file(path, suite_root=tmp_path / "elsewhere")


def test_a_missing_file_names_the_case(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "a.contract.yaml", _contract("  - $file: cases/missing.json\n")
    )
    with pytest.raises(ContractFileError, match="does not have") as caught:
        load_contract_file(path)
    assert caught.value.file == "cases/missing.json"


def test_an_unknown_key_is_refused_with_its_pointer(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "a.contract.yaml",
        _contract("  - request: {method: GET, path: /}\n    tgas: [x]\n"),
    )
    with pytest.raises(ContractFileError) as caught:
        load_contract_file(path)
    assert caught.value.pointer == "/cases/0/tgas"


def test_yaml_dates_and_words_stay_strings() -> None:
    assert parse_contract_text(b"a: 2026-12-31\nb: on\nc: true\n") == {
        "a": "2026-12-31",
        "b": "on",
        "c": True,
    }


def test_unreadable_text_is_refused() -> None:
    with pytest.raises(ContractFileError):
        parse_contract_text(b"{nope", name="a.contract.json")
    with pytest.raises(ContractFileError):
        parse_contract_text(b"\xff\xfe")


def test_the_servers_canonical_fixture_loads_the_same_way() -> None:
    fixture = _REST_FIXTURES / "checkout.contract.yaml"
    if not fixture.exists():
        pytest.skip("apiome-rest is not checked out beside apiome-cli")
    loaded = load_contract_file(fixture)
    assert loaded.document["ignore"][0]["expires"] == "2026-12-31"
    assert [case["name"] for case in loaded.cases] == [
        "Get one pet",
        "List pets by tag",
        "Create a pet without a name",
        "Legacy lookup",
    ]
    assert loaded.cases[1]["request"]["query"][0] == {"name": "tag", "value": "on"}
    assert loaded.cases[2]["request"]["body"]["text"] == "line one\nline two\n"


def test_the_embedded_schema_validates_the_servers_canonical_fixture() -> None:
    from apiome_cli.contract_file_schema import file_schema, schema_errors

    fixture = _REST_FIXTURES / "checkout.contract.yaml"
    if not fixture.exists():
        pytest.skip("apiome-rest is not checked out beside apiome-cli")
    assert file_schema()["title"] == "apiome.contract/v1"
    assert schema_errors(parse_contract_text(fixture.read_bytes())) == []
    assert schema_errors({"format": "apiome.contract/v1", "name": "C", "project": "p", "nmae": 1})
