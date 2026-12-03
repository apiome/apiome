"""Parameter deserialization and the shared request rules — SCT-2.2 (#7379)."""

from __future__ import annotations

import pytest

from app.contract_check_findings import (
    RULES,
    SEVERITIES,
    SEVERITY_OFF,
    VERDICT_FAILED,
    VERDICT_PASSED,
    VERDICT_UNCHECKED,
    Finding,
    render_value,
    rule_table,
    sort_findings,
    verdict_of,
)
from app.contract_check_styles import (
    SHAPE_ARRAY,
    SHAPE_OBJECT,
    SHAPE_PRIMITIVE,
    QueryPair,
    default_explode,
    deserialize_cookie,
    deserialize_header,
    deserialize_path,
    deserialize_query,
    parse_cookie_header,
    split_query_string,
    unencoded_reserved,
)
from app.contract_check_swagger import SwaggerPointers, is_swagger2
from app.openapi_request_rules import pick_media, range_matches, text_readings

# -------------------------------------------------------------------------------------------- path


@pytest.mark.parametrize(
    "raw,style,explode,shape,expected",
    [
        ("5", "simple", False, SHAPE_PRIMITIVE, "5"),
        ("caf%C3%A9", "simple", False, SHAPE_PRIMITIVE, "café"),
        ("3,4,5", "simple", False, SHAPE_ARRAY, ["3", "4", "5"]),
        ("a%2Cb,c", "simple", False, SHAPE_ARRAY, ["a,b", "c"]),
        ("role,admin,first,Alex", "simple", False, SHAPE_OBJECT, {"role": "admin", "first": "Alex"}),
        ("role=admin,first=Alex", "simple", True, SHAPE_OBJECT, {"role": "admin", "first": "Alex"}),
        (".5", "label", False, SHAPE_PRIMITIVE, "5"),
        (".3,4,5", "label", False, SHAPE_ARRAY, ["3", "4", "5"]),
        (".3.4.5", "label", True, SHAPE_ARRAY, ["3", "4", "5"]),
        (".role=admin.first=Alex", "label", True, SHAPE_OBJECT, {"role": "admin", "first": "Alex"}),
        (";id=5", "matrix", False, SHAPE_PRIMITIVE, "5"),
        (";id", "matrix", False, SHAPE_PRIMITIVE, ""),
        (";id=3,4,5", "matrix", False, SHAPE_ARRAY, ["3", "4", "5"]),
        (";id=3;id=4", "matrix", True, SHAPE_ARRAY, ["3", "4"]),
        (";id=role,admin", "matrix", False, SHAPE_OBJECT, {"role": "admin"}),
        (";role=admin;first=Alex", "matrix", True, SHAPE_OBJECT, {"role": "admin", "first": "Alex"}),
    ],
)
def test_path_styles(raw: str, style: str, explode: bool, shape: str, expected: object) -> None:
    """Every path style and explode combination of the OpenAPI style table."""
    parsed = deserialize_path(raw, "id", style, explode, shape)
    assert parsed.problem is None
    assert parsed.value == expected


@pytest.mark.parametrize(
    "raw,style,explode,shape",
    [
        ("5", "label", False, SHAPE_PRIMITIVE),
        ("id=5", "matrix", False, SHAPE_PRIMITIVE),
        (";other=5", "matrix", False, SHAPE_PRIMITIVE),
        (";id=3;other=4", "matrix", True, SHAPE_ARRAY),
        ("a,b,c", "simple", False, SHAPE_OBJECT),
        ("a=1,b", "simple", True, SHAPE_OBJECT),
        ("5", "form", False, SHAPE_PRIMITIVE),
    ],
)
def test_path_values_without_their_shape_have_a_problem(raw: str, style: str, explode: bool, shape: str) -> None:
    """A value that does not have its style's shape is reported, never guessed."""
    assert deserialize_path(raw, "id", style, explode, shape).problem


# ------------------------------------------------------------------------------------------- query


def test_split_query_string_keeps_order_and_raw_values() -> None:
    """Names are decoded, values kept raw for splitting."""
    pairs = split_query_string("a=1&b=x%2Cy&&flag&c%5B0%5D=z")
    assert [(pair.name, pair.raw) for pair in pairs] == [("a", "1"), ("b", "x%2Cy"), ("flag", ""), ("c[0]", "z")]
    assert pairs[1].value == "x,y"


def _pairs(query: str) -> list:
    """Pairs of a raw query string."""
    return split_query_string(query)


@pytest.mark.parametrize(
    "query,style,explode,shape,expected",
    [
        ("id=5", "form", True, SHAPE_PRIMITIVE, ["5"]),
        ("id=3&id=4", "form", True, SHAPE_ARRAY, [["3", "4"]]),
        ("id=3,4", "form", False, SHAPE_ARRAY, [["3", "4"]]),
        ("id=3%2C4", "form", False, SHAPE_ARRAY, [["3,4"]]),
        ("id=3%204", "spaceDelimited", False, SHAPE_ARRAY, [["3", "4"]]),
        ("id=3+4", "spaceDelimited", False, SHAPE_ARRAY, [["3", "4"]]),
        ("id=3|4", "pipeDelimited", False, SHAPE_ARRAY, [["3", "4"]]),
        ("id=3%7C4", "pipeDelimited", False, SHAPE_ARRAY, [["3", "4"]]),
        ("id=role,admin", "form", False, SHAPE_OBJECT, [{"role": "admin"}]),
        (
            "id%5Brole%5D=admin&id%5Bfirst%5D=Alex",
            "deepObject",
            True,
            SHAPE_OBJECT,
            [{"role": "admin", "first": "Alex"}],
        ),
    ],
)
def test_query_styles(query: str, style: str, explode: bool, shape: str, expected: list) -> None:
    """Every query style of the OpenAPI style table."""
    result = deserialize_query(_pairs(query), "id", style, explode, shape, None)
    assert [parsed.value for parsed in result.parsed] == expected
    assert all(parsed.problem is None for parsed in result.parsed)


def test_exploded_form_object_takes_its_property_names() -> None:
    """An exploded form object reads its properties as separate names."""
    result = deserialize_query(
        _pairs("role=admin&first=Alex&other=1"), "id", "form", True, SHAPE_OBJECT, {"role", "first"}
    )
    assert result.parsed[0].value == {"role": "admin", "first": "Alex"}
    assert result.consumed == {"role", "first"}


def test_absent_query_parameter_reads_nothing() -> None:
    """No pair, no parsed value."""
    assert deserialize_query(_pairs("other=1"), "id", "form", True, SHAPE_PRIMITIVE, None).parsed == []


def test_nested_deep_object_has_a_problem() -> None:
    """deepObject nested more than one level is not read."""
    result = deserialize_query(_pairs("id%5Ba%5D%5Bb%5D=1"), "id", "deepObject", True, SHAPE_OBJECT, None)
    assert result.parsed[0].problem


def test_listed_query_pairs_are_not_decoded_again() -> None:
    """Pairs from the exchange's query list are already decoded."""
    pair = QueryPair(name="q", raw="100%", encoded=False)
    assert pair.value == "100%"
    result = deserialize_query([pair], "q", "form", True, SHAPE_PRIMITIVE, None)
    assert result.parsed[0].value == "100%"


def test_unencoded_reserved_ignores_the_style_delimiter() -> None:
    """The array delimiter of the style is allowed; other reserved characters are not."""
    assert unencoded_reserved("a,b", "form", False) == []
    assert unencoded_reserved("a,b", "form", True) == [","]
    assert unencoded_reserved("https://x", "form", True) == ["/", ":"]
    assert unencoded_reserved("a%2Fb", "form", True) == []


def test_default_explode() -> None:
    """form explodes by default; nothing else does."""
    assert default_explode("query", "form") is True
    assert default_explode("cookie", "form") is True
    assert default_explode("path", "simple") is False
    assert default_explode("query", "deepObject") is False


# ----------------------------------------------------------------------------------- header, cookie


def test_header_shapes() -> None:
    """Headers are simple: comma lists, k,v or k=v objects."""
    assert deserialize_header("3, 4", False, SHAPE_ARRAY).value == ["3", "4"]
    assert deserialize_header("a,1,b,2", False, SHAPE_OBJECT).value == {"a": "1", "b": "2"}
    assert deserialize_header("a=1, b=2", True, SHAPE_OBJECT).value == {"a": "1", "b": "2"}
    assert deserialize_header("x, y", False, SHAPE_PRIMITIVE).value == "x, y"


def test_cookie_shapes() -> None:
    """Cookies are form: repeated names for exploded arrays, commas otherwise."""
    assert parse_cookie_header("a=1; b=2;bad; c=") == [("a", "1"), ("b", "2"), ("c", "")]
    assert deserialize_cookie(["1", "2"], True, SHAPE_ARRAY).value == ["1", "2"]
    assert deserialize_cookie(["1,2"], False, SHAPE_ARRAY).value == ["1", "2"]
    assert deserialize_cookie(["x"], True, SHAPE_PRIMITIVE).value == "x"


# ------------------------------------------------------------------------------------ shared rules


@pytest.mark.parametrize(
    "declared,wanted,matches",
    [
        ("application/json", "application/json", True),
        ("application/*", "application/json", True),
        ("*/*", "text/plain", True),
        ("application/*+json", "application/problem+json", True),
        ("application/*+json", "application/json", False),
        ("application/*+json", "application/xml", False),
        ("text/*", "application/json", False),
    ],
)
def test_range_matches(declared: str, wanted: str, matches: bool) -> None:
    """Ranges and structured-suffix ranges."""
    assert range_matches(declared, wanted) is matches


def test_pick_media_prefers_the_most_specific_range() -> None:
    """Exact, then type/*+suffix, then type/*, then */*."""
    content = {"*/*": {}, "application/*": {}, "application/*+json": {}, "application/vnd.a+json": {}}
    assert pick_media(content, "application/vnd.a+json") == "application/vnd.a+json"
    assert pick_media(content, "application/problem+json") == "application/*+json"
    assert pick_media(content, "application/xml") == "application/*"
    assert pick_media(content, "text/plain") == "*/*"
    assert pick_media({"application/json": {}}, "text/plain") is None
    assert pick_media({"text/plain": {}, "application/json": {}}, None) == "application/json"


def test_text_readings() -> None:
    """Text is read by what the schema admits."""
    assert text_readings("10", {"integer"}) == [10]
    assert text_readings("10", {"string"}) == ["10"]
    assert text_readings("1.5", None) == [1.5, "1.5"]
    assert text_readings("true", {"boolean"}) == [True]
    assert text_readings("x" * 80, {"integer"}) == ["x" * 80]


# ------------------------------------------------------------------------------------------ swagger


def test_swagger_pointers_map_back() -> None:
    """Rewrite pointers land on the Swagger document's own nodes."""
    swagger = {
        "swagger": "2.0",
        "consumes": ["application/json"],
        "parameters": {"Body": {"name": "b", "in": "body", "schema": {"type": "object"}}},
        "paths": {
            "/a": {
                "parameters": [{"name": "h", "in": "header", "type": "string"}],
                "post": {
                    "parameters": [
                        {"name": "f", "in": "formData", "type": "string"},
                        {"name": "q", "in": "query", "type": "integer"},
                    ]
                },
                "put": {"parameters": [{"$ref": "#/parameters/Body"}]},
            }
        },
    }
    pointers = SwaggerPointers(swagger)
    assert is_swagger2(swagger)
    assert pointers.translate("/components/schemas/Pet/required") == "/definitions/Pet/required"
    assert pointers.translate("/components/securitySchemes/k") == "/securityDefinitions/k"
    assert pointers.translate("/components/parameters/L/schema/maximum") == "/parameters/L/maximum"
    assert pointers.translate("/paths/~1a/post/parameters/0/schema/type") == "/paths/~1a/post/parameters/1/type"
    assert pointers.translate("/paths/~1a/parameters/0/schema") == "/paths/~1a/parameters/0"
    assert (
        pointers.translate("/paths/~1a/post/requestBody/content/multipart~1form-data/schema/properties/f/maxLength")
        == "/paths/~1a/post/parameters/0/maxLength"
    )
    assert pointers.translate("/paths/~1a/post/requestBody/content") == "/consumes"
    assert (
        pointers.translate("/paths/~1a/put/requestBody/content/application~1json/schema/type")
        == "/parameters/Body/schema/type"
    )
    assert pointers.translate("/paths/~1a/put/requestBody/required") == "/parameters/Body/required"
    assert pointers.translate("/paths/~1a/post/responses/200") == "/paths/~1a/post/responses/200"


# ----------------------------------------------------------------------------------------- findings


def test_registry_is_well_formed() -> None:
    """Every rule has a known severity, a namespaced code and a summary."""
    for code, rule in RULES.items():
        assert rule.code == code
        assert rule.severity in (*SEVERITIES, SEVERITY_OFF)
        prefixes = ("request.", "response.", "workflow.", "message.", "graphql.", "grpc.", "live.")
        assert (code.count(".") >= 2 and code.startswith(prefixes)) or code.startswith("payload.")
        assert rule.summary.endswith(".")
    assert [row["code"] for row in rule_table()] == list(RULES)


def test_finding_of_uses_the_rule_defaults_and_renders_short() -> None:
    """Severity and part come from the registry; long values are cut."""
    finding = Finding.of(
        "request.query.undeclared", "m", exchange_pointer="/request/url", spec_pointer="/paths", actual="x" * 500
    )
    assert finding.severity == "warning" and finding.part == "query"
    assert isinstance(finding.actual, str) and len(finding.actual) == 200 and finding.actual.endswith("…")
    assert render_value({"a": 1}) == {"a": 1}
    with pytest.raises(KeyError):
        Finding.of("request.nope", "m", exchange_pointer="", spec_pointer="")


def test_findings_sort_and_verdict() -> None:
    """Deterministic order, duplicates dropped, verdict never guessed."""
    warn = Finding.of("request.header.undeclared", "w", exchange_pointer="/request/headers/1", spec_pointer="/p")
    error = Finding.of(
        "request.body.schema", "e", exchange_pointer="/request/body/json", spec_pointer="/p", expected=[1]
    )
    assert sort_findings([warn, error, warn]) == [error, warn]
    assert verdict_of([warn], checked=True) == VERDICT_PASSED
    assert verdict_of([warn, error], checked=True) == VERDICT_FAILED
    assert verdict_of([], checked=False) == VERDICT_UNCHECKED
    assert "expected" in error.to_dict() and "actual" not in error.to_dict()
