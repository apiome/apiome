"""Tests for OpenAPI structural validation (openapi-spec-validator).

Covers:
- Valid OpenAPI 3.0.x, 3.1.x, and 3.2.x documents pass validation
- Swagger 2.0 detection and validation
- Version detection metadata (keyword, raw version, family)
- Invalid specs raise OpenApiStructureError with validator message
- OpenApiStructureError uses EXIT_USAGE (2) for CLI mapping
- load_and_validate_openapi_file integrates parse + validate
- Unsupported or missing version fields
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from unittest.mock import patch

import pytest

from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.import_.openapi import (
    OpenApiStructureError,
    OpenApiVersionInfo,
    detect_openapi_version,
    load_and_validate_openapi_file,
    validate_openapi_structure,
)
from helpers import utf8_stdin

# ---------------------------------------------------------------------------
# Helpers — minimal valid specs per OpenAPI minor version
# ---------------------------------------------------------------------------


def _openapi_doc(openapi_version: str) -> dict:
    return {
        "openapi": openapi_version,
        "info": {"title": "Test API", "version": "1.0.0"},
        "paths": {},
    }


def _swagger_doc() -> dict:
    return {
        "swagger": "2.0",
        "info": {"title": "Test API", "version": "1.0.0"},
        "paths": {},
    }


_INVALID_MISSING_INFO_VERSION = {
    "openapi": "3.1.0",
    "info": {"title": "Test API"},
    "paths": {},
}


# ---------------------------------------------------------------------------
# Valid specs — 3.0.x / 3.1.x / 3.2.x
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "openapi_version,family",
    [
        ("3.0.0", "3.0.x"),
        ("3.0.3", "3.0.x"),
        ("3.1.0", "3.1.x"),
        ("3.2.0", "3.2.x"),
    ],
)
def test_validate_openapi_structure_accepts_supported_versions(
    openapi_version: str,
    family: str,
) -> None:
    """Supported OpenAPI 3.x minor versions pass structural validation."""
    spec = _openapi_doc(openapi_version)

    version_info = validate_openapi_structure(spec)

    assert version_info == OpenApiVersionInfo(
        keyword="openapi",
        version=openapi_version,
        family=family,
    )


def test_validate_swagger_2_0() -> None:
    """Swagger 2.0 documents validate with the 2.0 schema."""
    spec = _swagger_doc()

    version_info = validate_openapi_structure(spec)

    assert version_info == OpenApiVersionInfo(
        keyword="swagger",
        version="2.0",
        family="2.0",
    )


def test_detect_openapi_version_returns_metadata() -> None:
    """detect_openapi_version returns keyword, raw version, and family."""
    spec = _openapi_doc("3.1.0")

    version_info = detect_openapi_version(spec)

    assert version_info.keyword == "openapi"
    assert version_info.version == "3.1.0"
    assert version_info.family == "3.1.x"


# ---------------------------------------------------------------------------
# Invalid specs — validator message and exit code
# ---------------------------------------------------------------------------


def test_invalid_spec_raises_structure_error_with_validator_message() -> None:
    """Invalid specs raise OpenApiStructureError including validator detail."""
    with pytest.raises(OpenApiStructureError, match="version.*required") as exc_info:
        validate_openapi_structure(_INVALID_MISSING_INFO_VERSION)

    assert "'version' is a required property" in exc_info.value.message


def test_structure_error_exit_code_is_usage() -> None:
    """OpenApiStructureError maps to EXIT_USAGE (2) for CLI commands."""
    with pytest.raises(OpenApiStructureError) as exc_info:
        validate_openapi_structure(_INVALID_MISSING_INFO_VERSION)

    assert exc_info.value.exit_code == EXIT_USAGE


def test_missing_version_field_raises_structure_error() -> None:
    """Documents without openapi/swagger raise OpenApiStructureError."""
    spec = {"info": {"title": "T", "version": "1"}, "paths": {}}

    with pytest.raises(OpenApiStructureError, match="version field"):
        detect_openapi_version(spec)


def test_unsupported_openapi_version_raises_structure_error() -> None:
    """Unsupported openapi version strings are rejected before validation."""
    spec = _openapi_doc("3.3.0")

    with pytest.raises(OpenApiStructureError, match="Unsupported openapi version"):
        detect_openapi_version(spec)


def test_swagger_invalid_missing_paths_raises_structure_error() -> None:
    """Incomplete Swagger 2.0 documents fail validation with a clear message."""
    spec = {
        "swagger": "2.0",
        "info": {"title": "T", "version": "1"},
    }

    with pytest.raises(OpenApiStructureError, match="paths.*required"):
        validate_openapi_structure(spec)


def test_validate_openapi_structure_preserves_yaml_parameter_name_on() -> None:
    from apiome_cli.import_.openapi import validate_openapi_structure

    spec = {
        "openapi": "3.0.1",
        "info": {"title": "Demo", "version": "1.0.0"},
        "paths": {
            "/items/microsoft.graph.filterByCurrentUser(on='{on}')": {
                "get": {
                    "parameters": [
                        {
                            "name": "on",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {"200": {"description": "OK"}},
                }
            }
        },
    }
    validate_openapi_structure(spec)
    parameter = spec["paths"]["/items/microsoft.graph.filterByCurrentUser(on='{on}')"]["get"][
        "parameters"
    ][0]
    assert parameter["name"] == "on"


def test_validate_openapi_structure_resolves_sibling_file_refs(tmp_path: Path) -> None:
    """Relative file $ref values resolve from the spec path during validation."""
    from apiome_cli.import_.openapi import load_openapi_file

    sibling = tmp_path / "routeFilter.json"
    sibling.write_text(
        json.dumps(
            {
                "definitions": {
                    "RouteFilter": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    spec_path = tmp_path / "swagger.yaml"
    spec_path.write_text(
        textwrap.dedent(
            """\
            swagger: "2.0"
            info:
              title: External Ref Test
              version: "1.0.0"
            paths: {}
            definitions:
              ExpressRouteCrossConnection:
                type: object
                properties:
                  routeFilter:
                    $ref: './routeFilter.json#/definitions/RouteFilter'
            """
        ),
        encoding="utf-8",
    )

    spec = load_openapi_file(str(spec_path))
    validate_openapi_structure(spec, source=str(spec_path))


def test_validate_openapi_structure_warns_on_missing_external_file_ref() -> None:
    """Missing external file refs become warnings during import prep, not crashes."""
    from apiome_cli.import_.openapi import load_openapi_file

    path = Path(
        "/home/kenji/Development/openapi-directory/APIs/azure.com/"
        "network-expressRouteCrossConnection/2018-02-01/swagger.yaml"
    )
    if not path.is_file():
        pytest.skip("Azure expressRouteCrossConnection fixture not available locally")

    spec = load_openapi_file(str(path))
    warnings: list = []
    version_info = validate_openapi_structure(
        spec,
        source=str(path),
        notices=warnings,
    )

    assert version_info.keyword == "swagger"
    assert any(warning.code == "external_ref_not_followed" for warning in warnings)


def test_validate_openapi_structure_missing_external_ref_raises_without_warnings(
    tmp_path: Path,
) -> None:
    """Direct validation without notices still fails on missing external refs."""
    spec_path = tmp_path / "swagger.yaml"
    spec_path.write_text(
        textwrap.dedent(
            """\
            swagger: "2.0"
            info:
              title: External Ref Test
              version: "1.0.0"
            paths:
              /items:
                get:
                  responses:
                    "200":
                      schema:
                        $ref: './routeFilter.json#/definitions/RouteFilter'
            """
        ),
        encoding="utf-8",
    )
    from apiome_cli.import_.openapi import load_openapi_file

    spec = load_openapi_file(str(spec_path))
    with pytest.raises(OpenApiStructureError, match=r"routeFilter\.json"):
        validate_openapi_structure(spec, source=str(spec_path))


# ---------------------------------------------------------------------------
# load_and_validate_openapi_file
# ---------------------------------------------------------------------------


def test_load_and_validate_json_file(tmp_path: Path) -> None:
    """load_and_validate_openapi_file parses and validates a JSON spec."""
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(
        json.dumps(_openapi_doc("3.1.0")),
        encoding="utf-8",
    )

    spec, version_info = load_and_validate_openapi_file(str(spec_path))

    assert spec["openapi"] == "3.1.0"
    assert version_info.family == "3.1.x"


def test_load_and_validate_yaml_file(tmp_path: Path) -> None:
    """load_and_validate_openapi_file works for YAML files."""
    spec_path = tmp_path / "spec.yaml"
    spec_path.write_text(
        textwrap.dedent(
            """\
            openapi: "3.2.0"
            info:
              title: Test API
              version: "1.0.0"
            paths: {}
            """
        ),
        encoding="utf-8",
    )

    _spec, version_info = load_and_validate_openapi_file(str(spec_path))

    assert version_info.version == "3.2.0"
    assert version_info.family == "3.2.x"


def test_load_and_validate_invalid_file_raises_structure_error(
    tmp_path: Path,
) -> None:
    """Invalid on-disk specs raise OpenApiStructureError after parsing."""
    spec_path = tmp_path / "bad.json"
    spec_path.write_text(json.dumps(_INVALID_MISSING_INFO_VERSION), encoding="utf-8")

    with pytest.raises(OpenApiStructureError, match="required"):
        load_and_validate_openapi_file(str(spec_path))


def test_load_and_validate_stdin() -> None:
    """stdin specs are parsed and validated when path is '-'."""
    content = json.dumps(_openapi_doc("3.0.0"))
    with patch("apiome_cli.import_.source.sys.stdin", utf8_stdin(content)):
        _spec, version_info = load_and_validate_openapi_file("-")

    assert version_info.family == "3.0.x"


def test_validate_raises_on_structural_error_when_strict() -> None:
    """Without a ``notices`` list every schema failure is an error."""
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Demo"},  # missing required 'version' -> structural
        "paths": {},
        "components": {
            "schemas": {
                "X": {
                    "type": "string",
                    "enum": ["a"],
                    "default": "not-in-enum",
                }
            }
        },
    }

    with pytest.raises(OpenApiStructureError):
        validate_openapi_structure(spec)


# ---------------------------------------------------------------------------
# Read-only validation (#7685): the document is uploaded as written
# ---------------------------------------------------------------------------

_LOOKALIKE_EXAMPLES = [
    {"name": "README.md", "type": "file"},
    {"type": "card", "default": None},
    {"type": "image/png", "width": 10},
    {"type": "integer", "default": "100", "enum": ["1", "1"], "required": []},
]

_QUIRKY_SCHEMAS = [
    {"type": "integer", "default": "100"},
    {"type": "boolean", "default": "true"},
    {"type": "string", "default": None},
    {"type": "string", "enum": ["a", "a"]},
    {"type": "string", "enum": ["a"], "default": "b"},
    {"type": "string", "pattern": "^\\p{L}+$", "default": "x"},
    {"type": "object", "required": ["missing"], "properties": {"a": {"type": "string"}}},
    {"type": "file"},
    {"type": {"type": "string"}},
]


def _document(*, schema: object = None, example: object = None, path: str = "/items") -> dict:
    """A small OpenAPI 3.0 document holding *schema* and *example* where given."""
    media: dict = {"schema": {"type": "object"}}
    if example is not None:
        media["example"] = example
        media["schema"]["example"] = example
        media["schema"]["x-sample"] = example
    document: dict = {
        "openapi": "3.0.3",
        "info": {"title": "Demo", "version": "1.0.0"},
        "paths": {
            path: {
                "get": {
                    "responses": {
                        "200": {"description": "OK", "content": {"application/json": media}}
                    }
                }
            }
        },
    }
    if schema is not None:
        document["components"] = {"schemas": {"Subject": schema}}
    return document


@pytest.mark.parametrize("example", _LOOKALIKE_EXAMPLES)
def test_validation_leaves_examples_untouched(example: dict) -> None:
    """An example that looks like a schema is data: it is never rewritten (#7685)."""
    spec = _document(example=example)
    as_written = json.dumps(spec, sort_keys=True)
    notices: list = []

    validate_openapi_structure(spec, notices=notices)

    assert json.dumps(spec, sort_keys=True) == as_written
    assert notices == []


@pytest.mark.parametrize("schema", _QUIRKY_SCHEMAS)
def test_validation_never_changes_a_quirky_schema(schema: dict) -> None:
    """Quirks the CLI used to rewrite are left for the server; at most they are reported."""
    spec = _document(schema=schema)
    as_written = json.dumps(spec, sort_keys=True)
    notices: list = []

    validate_openapi_structure(spec, notices=notices)

    assert json.dumps(spec, sort_keys=True) == as_written
    assert {notice.code for notice in notices} <= {"local_validation_failed"}


@pytest.mark.parametrize(
    "path",
    [
        "/items?format=json&id={id}",
        "/users/{userId}",
        "/users/{id}",
    ],
)
def test_validation_never_rewrites_path_keys(path: str) -> None:
    """Path keys are uploaded as written: no query split, no template merge (#7687)."""
    spec = _document(path=path)
    spec["paths"]["/users/{other}/x"] = {"get": {"responses": {"200": {"description": "OK"}}}}
    keys = list(spec["paths"])

    validate_openapi_structure(spec, notices=[])

    assert list(spec["paths"]) == keys


def test_schema_failure_is_a_notice_when_notices_are_collected() -> None:
    """With ``notices`` a document that fails the OpenAPI schema is reported, not refused."""
    spec = _document(schema={"type": "integer", "default": "100"})
    notices: list = []

    version_info = validate_openapi_structure(spec, notices=notices)

    assert version_info.family == "3.0.x"
    assert [notice.code for notice in notices] == ["local_validation_failed"]
    assert "is uploaded as written" in notices[0].message
    # One line: the validator's schema dump is not part of the message.
    assert "\n" not in notices[0].message


def test_schema_failure_raises_without_notices() -> None:
    """The strict form (no ``notices``) still refuses the same document."""
    spec = _document(schema={"type": "integer", "default": "100"})

    with pytest.raises(OpenApiStructureError):
        validate_openapi_structure(spec)


def test_missing_version_is_fatal_even_with_notices() -> None:
    """Notices never make a document without a version field acceptable."""
    with pytest.raises(OpenApiStructureError):
        validate_openapi_structure({"info": {"title": "x", "version": "1"}}, notices=[])


def test_removed_normaliser_modules_are_gone() -> None:
    """The CLI ships no document rewriting: the server owns normalisation (#7685)."""
    import importlib

    for name in (
        "schema_type_coercion",
        "openapi_path_query_string",
        "openapi_path_template_dedup",
    ):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(f"apiome_cli.import_.{name}")
