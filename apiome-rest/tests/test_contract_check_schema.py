"""A bare payload against a schema: verdict, strictness and reading — SCT-9.2 (#7477).

The extra-properties table is the epic's decision of 2026-12-02: the schema decides, ``strict``
refuses what the schema is silent about, and the consumer reading does so in every profile.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import pytest

from app import contract_check_extras, contract_check_schema
from app.contract_check_findings import PROFILES, RULES, VERDICT_FAILED, VERDICT_PASSED, VERDICT_UNCHECKED
from app.contract_check_policy import (
    EXPECT_INVALID,
    CheckPolicy,
    ExchangeVerdict,
    PolicyError,
    judge_schema,
    parse_ignore_rules,
)
from app.contract_check_schema import SchemaChecker

TODAY = date(2026, 12, 2)
Schema = Dict[str, Any]


def _document(schemas: Dict[str, Any], version: str = "3.1.0") -> Dict[str, Any]:
    """An OpenAPI document with these component schemas."""
    return {"openapi": version, "info": {"title": "t", "version": "1"}, "paths": {}, "components": {"schemas": schemas}}


def _judge(
    schemas: Dict[str, Any],
    payload: Any,
    *,
    target: str = "T",
    profile: str = "balanced",
    mode: str = "provider",
    ignore: Optional[List[Dict[str, Any]]] = None,
    expect: str = "valid",
    version: str = "3.1.0",
) -> ExchangeVerdict:
    """Check a payload against a schema and judge it."""
    check = SchemaChecker(_document(schemas, version)).check(target, payload, mode=mode)
    return judge_schema(
        check, CheckPolicy(profile=profile, ignore=parse_ignore_rules(ignore)), expect=expect, today=TODAY
    )


def _found(verdict: ExchangeVerdict) -> List[Tuple[str, str]]:
    """``(code, payload pointer)`` of each finding."""
    return [(finding.code, finding.exchange_pointer) for finding in verdict.findings]


# ===========================================================================
# Extra properties: each form × each profile × each reading × where it sits
# ===========================================================================

_INTEGER = {"type": "integer"}
#: Form → (keywords, extra value, outcome). ``allowed`` nowhere reported; ``refused`` always
#: ``payload.schema``; ``silent`` is the *Nothing* row of the table.
FORMS: Dict[str, Tuple[Schema, Any, str]] = {
    "additional-true": ({"additionalProperties": True}, "x", "allowed"),
    "additional-empty": ({"additionalProperties": {}}, {"deep": 1}, "allowed"),
    "additional-schema-fits": ({"additionalProperties": _INTEGER}, 1, "allowed"),
    "additional-schema-misfit": ({"additionalProperties": _INTEGER}, "x", "refused"),
    "additional-false": ({"additionalProperties": False}, "x", "refused"),
    "unevaluated-true": ({"unevaluatedProperties": True}, "x", "allowed"),
    "unevaluated-schema-fits": ({"unevaluatedProperties": _INTEGER}, 1, "allowed"),
    "unevaluated-schema-misfit": ({"unevaluatedProperties": _INTEGER}, "x", "refused"),
    "unevaluated-false": ({"unevaluatedProperties": False}, "x", "refused"),
    "nothing": ({}, "x", "silent"),
}


def _place(where: str, keywords: Schema, extra: Any) -> Tuple[Dict[str, Any], Any, str]:
    """Put a form at the top, in a property, in an array item or beside an ``allOf``.

    Returns:
        The component schemas, the payload and the pointer of the extra property.
    """
    base: Schema = {"type": "object", "properties": {"id": {"type": "string"}}, **keywords}
    value = {"id": "a", "extra": extra}
    if where == "top":
        return {"T": base}, value, "/extra"
    if where == "nested":
        return {"T": {"type": "object", "properties": {"o": base}}}, {"o": value}, "/o/extra"
    if where == "nested-ref":
        outer = {"type": "object", "properties": {"o": {"$ref": "#/components/schemas/O"}}}
        return {"T": outer, "O": base}, {"o": value}, "/o/extra"
    if where == "item":
        return {"T": {"type": "array", "items": base}}, [{"id": "b"}, value], "/1/extra"
    # unevaluatedProperties sees through allOf, so `name` of the other member is declared; the
    # additionalProperties forms sit in a member that declares everything the payload has.
    other: Schema = {"$ref": "#/components/schemas/Named"}
    named: Schema = {"type": "object", "properties": {"id": {"type": "string"}}}
    return {"T": {"allOf": [other], **base}, "Named": named}, value, "/extra"


@pytest.mark.parametrize("where", ["top", "nested", "nested-ref", "item", "all-of"])
@pytest.mark.parametrize("mode", ["provider", "consumer"])
@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("form", sorted(FORMS))
def test_extra_properties(form: str, profile: str, mode: str, where: str) -> None:
    """The schema decides; silence is refused under strict, and by the consumer reading."""
    keywords, extra, outcome = FORMS[form]
    schemas, payload, pointer = _place(where, keywords, extra)
    verdict = _judge(schemas, payload, profile=profile, mode=mode)
    expected: List[Tuple[str, str]] = []
    if outcome == "refused" or (outcome == "silent" and mode == "consumer"):
        expected = [("payload.schema", pointer)]
    elif outcome == "silent" and profile == "strict":
        expected = [("payload.undeclared", pointer)]
    assert _found(verdict) == expected
    assert verdict.verdict == (VERDICT_FAILED if expected else VERDICT_PASSED)
    assert all(finding.severity == "error" for finding in verdict.findings)


_BASE = {"type": "object", "properties": {"id": {"type": "string"}, "owner": {"properties": {"name": {}}}}}
_MORE = {"type": "object", "properties": {"tag": {"type": "string"}, "owner": {"properties": {"mail": {}}}}}


@pytest.mark.parametrize("mode", ["provider", "consumer"])
@pytest.mark.parametrize("keyword", ["allOf", "anyOf"])
def test_what_another_branch_declares_is_not_reported(keyword: str, mode: str) -> None:
    """Branches are read together, for the value itself and for an object they both describe."""
    schemas = {"T": {keyword: [_BASE, _MORE]}}
    fits: Dict[str, Any] = {"id": "a", "tag": "b", "owner": {"name": "n", "mail": "m"}}
    if keyword == "anyOf" and mode == "consumer":
        # The SCT-2.3 view closes an object inside one branch, so two branches cannot share one.
        del fits["owner"]
    assert _found(_judge(schemas, fits, profile="strict", mode=mode)) == []
    code = "payload.undeclared" if mode == "provider" else "payload.schema"
    assert _found(_judge(schemas, {**fits, "zzz": 1}, profile="strict", mode=mode)) == [(code, "/zzz")]


def test_every_undeclared_property_is_listed_at_every_level() -> None:
    """Strict lists them all, each at its own pointer, with what the object declares."""
    schemas = {"T": {"properties": {"a": {"type": "object", "properties": {"b": {"items": {"properties": {}}}}}}}}
    payload = {"x/y": 1, "a": {"b": [{"p": 1}, {"q": {"not": "searched"}}], "z": 1}}
    verdict = _judge(schemas, payload, profile="strict")
    pointers = ["/a/b/0/p", "/a/b/1/q", "/a/z", "/x~1y"]
    assert _found(verdict) == [("payload.undeclared", pointer) for pointer in pointers]
    assert verdict.findings[2].expected == ["b"]
    assert verdict.findings[2].spec_pointer == "/components/schemas/T/properties/a"


def test_one_of_branch_the_value_does_not_fit_declares_nothing() -> None:
    """Only the branch the payload fits counts; what only the other declares is undeclared."""
    cat = {"type": "object", "required": ["kind"], "properties": {"kind": {"const": "cat"}, "meow": {}}}
    dog = {"type": "object", "required": ["kind"], "properties": {"kind": {"const": "dog"}, "bark": {}}}
    schemas = {"T": {"oneOf": [cat, dog]}}
    assert _found(_judge(schemas, {"kind": "cat", "meow": 1}, profile="strict")) == []
    verdict = _judge(schemas, {"kind": "cat", "bark": 1}, profile="strict")
    assert _found(verdict) == [("payload.undeclared", "/bark")]


def test_conditions_patterns_and_dependent_schemas_declare_properties() -> None:
    """if/then/else, patternProperties and dependentSchemas rule on names too."""
    schemas = {
        "T": {
            "properties": {"kind": {"type": "string"}},
            "patternProperties": {"^x-": {}},
            "if": {"properties": {"kind": {"const": "a"}}, "required": ["kind"]},
            "then": {"properties": {"one": {}}},
            "else": {"properties": {"two": {}}},
            "dependentSchemas": {"one": {"properties": {"more": {}}}},
        }
    }
    assert _found(_judge(schemas, {"kind": "a", "one": 1, "more": 1, "x-y": 1}, profile="strict")) == []
    assert _found(_judge(schemas, {"kind": "b", "two": 1, "one": 1, "more": 1}, profile="strict")) == [
        ("payload.undeclared", "/one")
    ]


def test_a_recursive_schema_is_searched_to_the_end() -> None:
    """A schema that refers to itself ends with the payload."""
    node = {"properties": {"next": {"$ref": "#/components/schemas/T"}}}
    assert _found(_judge({"T": node}, {"next": {"next": {"x": 1}}}, profile="strict")) == [
        ("payload.undeclared", "/next/next/x")
    ]


def test_an_explicitly_free_value_is_not_searched() -> None:
    """Nothing below a ``true`` schema or a whole-object ``const`` is undeclared."""
    schemas = {"T": {"properties": {"free": True, "fixed": {"const": {"a": 1}}}}}
    assert _found(_judge(schemas, {"free": {"a": {"b": 1}}, "fixed": {"a": 1}}, profile="strict")) == []


# ===========================================================================
# What a finding says
# ===========================================================================

_ORDER = {
    "type": "object",
    "required": ["id", "total"],
    "properties": {"id": {"type": "string"}, "total": {"type": "number", "minimum": 0}},
}


def test_a_missing_property_is_named_with_what_the_schema_expects() -> None:
    """At the property's own pointer, one finding each."""
    verdict = _judge({"T": _ORDER}, {})
    assert _found(verdict) == [("payload.schema", "/id"), ("payload.schema", "/total")]
    finding = verdict.findings[1]
    assert finding.message == "the payload leaves out 'total' (number), which the schema requires"
    assert finding.expected == {"required": "total", "type": ["number"]}
    assert (finding.keyword, finding.spec_pointer) == ("required", "/components/schemas/T/required")


def test_a_wrong_type_names_the_property_and_the_type() -> None:
    """The value sent, the type expected and where the spec says so."""
    (finding,) = _judge({"T": _ORDER}, {"id": "a", "total": "12.50"}).findings
    assert (finding.exchange_pointer, finding.expected, finding.actual) == ("/total", "number", "12.50")
    assert "/total" in finding.message and "'number'" in finding.message
    assert finding.spec_pointer == "/components/schemas/T/properties/total/type"


def test_a_misspelled_required_property_names_both() -> None:
    """The missing one, what the schema expects of it, and the one sent in its place."""
    (finding,) = _judge({"T": _ORDER}, {"id": "a", "totl": 1}).findings
    assert finding.exchange_pointer == "/total"
    assert "'total' (number)" in finding.message and "'totl'" in finding.message
    consumer = _judge({"T": _ORDER}, {"id": "a", "totl": 1}, mode="consumer")
    assert _found(consumer) == [("payload.schema", "/totl")]
    assert "'id', 'total'" in consumer.findings[0].message
    assert consumer.findings[0].expected == ["id", "total"]


def test_a_failed_one_of_is_reported_by_its_closest_branch() -> None:
    """The branch that came closest, not "is not valid under any of the given schemas"."""
    schemas = {"T": {"oneOf": [{"$ref": "#/components/schemas/Order"}, {"type": "string"}]}, "Order": _ORDER}
    (finding,) = _judge(schemas, {"id": 1, "total": 1}).findings
    assert finding.exchange_pointer == "/id" and "branch 'Order' of the oneOf" in finding.message


def test_a_one_of_is_judged_as_json_schema_whatever_the_discriminator_says() -> None:
    """Provider reading: two matching branches break oneOf; the consumer reading follows the tag."""
    animal = {"type": "object", "properties": {"kind": {"type": "string"}}}
    schemas = {
        "T": {
            "oneOf": [{"$ref": "#/components/schemas/Cat"}, {"$ref": "#/components/schemas/Dog"}],
            "discriminator": {"propertyName": "kind"},
        },
        "Cat": animal,
        "Dog": copy.deepcopy(animal),
    }
    verdict = _judge(schemas, {"kind": "Cat"})
    assert verdict.verdict == VERDICT_FAILED and "more than one branch" in verdict.findings[0].message
    assert _judge(schemas, {"kind": "Cat"}, mode="consumer").verdict == VERDICT_PASSED


def test_the_consumer_reading_lifts_required_only() -> None:
    """Fields may be left out; a wrong type still fails."""
    assert _judge({"T": _ORDER}, {}, mode="consumer", profile="strict").verdict == VERDICT_PASSED
    assert _found(_judge({"T": _ORDER}, {"total": "1"}, mode="consumer")) == [("payload.schema", "/total")]


@pytest.mark.parametrize("mark", ["readOnly", "writeOnly"])
@pytest.mark.parametrize("mode", ["provider", "consumer"])
def test_access_marks_are_annotations(mark: str, mode: str) -> None:
    """A payload has no direction: a marked property may be sent, and is required when required."""
    schemas = {"T": {"type": "object", "required": ["id"], "properties": {"id": {"type": "string", mark: True}}}}
    assert _judge(schemas, {"id": "a"}, mode=mode, profile="strict").verdict == VERDICT_PASSED
    assert _judge(schemas, {}, mode=mode).verdict == (VERDICT_FAILED if mode == "provider" else VERDICT_PASSED)


def test_pointers_name_schemas_and_swagger_pointers_are_the_users() -> None:
    """An inline schema is checked by pointer; a Swagger finding points into ``/definitions``."""
    verdict = _judge({"T": _ORDER}, 1, target="/components/schemas/T/properties/id")
    assert verdict.findings[0].spec_pointer == "/components/schemas/T/properties/id/type"
    swagger = {"swagger": "2.0", "info": {"title": "t", "version": "1"}, "paths": {}, "definitions": {"T": _ORDER}}
    check = SchemaChecker(swagger).check("T", {"id": 1, "total": 1})
    assert check.schema.pointer == "/definitions/T"
    assert check.findings[0].spec_pointer == "/definitions/T/properties/id/type"


def test_an_unknown_reading_is_refused_and_findings_are_deterministic() -> None:
    """A bad mode is a ValueError; checking twice gives the same bytes; nothing is mutated."""
    document = _document({"T": _ORDER})
    before = copy.deepcopy(document)
    checker = SchemaChecker(document)
    with pytest.raises(ValueError, match="provider, consumer"):
        checker.check("T", {}, mode="reader")
    texts = {
        json.dumps(judge_schema(checker.check("T", {"z": 1, "a": 2}), CheckPolicy("strict")).to_dict())
        for _ in range(2)
    }
    assert len(texts) == 1 and document == before


# ===========================================================================
# Never a pass: schemas that cannot be used, and schemas that are gone
# ===========================================================================


@pytest.mark.parametrize("mode", ["provider", "consumer"])
@pytest.mark.parametrize(
    ("schemas", "reason"),
    [
        ({"T": {"type": "object", "required": "id"}}, "/components/schemas/T/required"),
        ({"T": {"properties": {"a": {"$ref": "#/components/schemas/Bad"}}}, "Bad": {"type": "strng"}}, "schemas/Bad"),
        ({"T": {"$ref": "https://example.com/other.json"}}, "could not be resolved"),
        ({"T": {"$ref": "#/components/schemas/Gone"}}, "Gone"),
    ],
)
def test_a_schema_that_cannot_be_used_is_unchecked(schemas: Dict[str, Any], reason: str, mode: str) -> None:
    """The reason names what is wrong, and a negative case does not pass on it either."""
    verdict = _judge(schemas, {"a": 1}, mode=mode, profile="strict")
    assert verdict.verdict == VERDICT_UNCHECKED and verdict.findings == []
    assert reason in (verdict.reason or "") and verdict.unchecked[0].reason == verdict.reason
    assert _judge(schemas, {"a": 1}, mode=mode, expect=EXPECT_INVALID).verdict == VERDICT_UNCHECKED


def test_data_that_looks_like_a_reference_is_not_one() -> None:
    """A ``$ref`` in an example, or a property called ``$ref``, does not make a schema unusable."""
    text = {"type": "string"}
    schemas = {"T": {"properties": {"$ref": text, "example": text}, "example": {"$ref": "#/x"}}}
    assert _judge(schemas, {"$ref": "a", "example": "b"}, profile="strict").verdict == VERDICT_PASSED


def test_a_schema_the_version_no_longer_has_is_payload_target() -> None:
    """It fails in every profile, names the closest schema, and no negative case passes on it."""
    for profile in PROFILES:
        verdict = _judge({"Order": _ORDER}, {}, target="Ordr", profile=profile)
        assert verdict.verdict == VERDICT_FAILED
        assert _found(verdict) == [("payload.target", "")]
        assert "'Order'" in verdict.findings[0].message and verdict.findings[0].expected == ["Order"]
    negative = _judge({"Order": _ORDER}, {}, target="Ordr", expect=EXPECT_INVALID)
    assert negative.verdict == VERDICT_FAILED and negative.rejected_by == []
    assert _judge({"Order": _ORDER}, {}, target="/components/schemas/Gone").verdict == VERDICT_FAILED


def test_negative_cases() -> None:
    """A payload the schema must reject passes when it does, and fails when nothing is found."""
    rejected = _judge({"T": _ORDER}, {"id": "a"}, expect=EXPECT_INVALID)
    assert rejected.verdict == VERDICT_PASSED and [f.code for f in rejected.rejected_by] == ["payload.schema"]
    accepted = _judge({"T": _ORDER}, {"id": "a", "total": 1, "x": 1}, expect=EXPECT_INVALID)
    assert accepted.verdict == VERDICT_FAILED and "reject the payload" in (accepted.reason or "")
    strict = _judge({"T": _ORDER}, {"id": "a", "total": 1, "x": 1}, expect=EXPECT_INVALID, profile="strict")
    assert strict.verdict == VERDICT_PASSED


# ===========================================================================
# Limits
# ===========================================================================


def test_limits_are_said_out_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undeclared properties, schema problems and branch checks past their limit are noted."""
    monkeypatch.setattr(contract_check_schema, "MAX_UNDECLARED", 2)
    verdict = _judge({"T": {"type": "object"}}, {"a": 1, "b": 2, "c": 3}, profile="strict")
    assert len(verdict.findings) == 2 and "first 2 of 3" in verdict.unchecked[0].reason
    balanced = _judge({"T": {"type": "object"}}, {"a": 1, "b": 2, "c": 3})
    assert balanced.verdict == VERDICT_PASSED and balanced.unchecked == []
    many = _judge({"T": {"items": {"type": "string"}}}, list(range(30)))
    assert "first 20 of 30" in many.unchecked[0].reason
    monkeypatch.setattr(contract_check_extras, "MAX_BRANCH_CHECKS", 1)
    branches = _judge({"T": {"anyOf": [{"properties": {"a": {}}}, {"type": "string"}]}}, {"a": 1}, profile="strict")
    assert "after 1 branch checks" in branches.unchecked[0].reason


@pytest.mark.parametrize("mode", ["provider", "consumer"])
def test_a_reference_the_search_does_not_follow_hides_nothing(mode: str) -> None:
    """An anchor is followed by the validator only: the consumer reading keeps the validator's word."""
    schemas = {"T": {"$ref": "#named"}, "Named": {"$anchor": "named", "type": "object", "properties": {"a": {}}}}
    verdict = _judge(schemas, {"a": 1, "b": 2}, mode=mode, profile="strict")
    assert verdict.verdict != VERDICT_PASSED or verdict.unchecked


# ===========================================================================
# Ignore rules
# ===========================================================================


@pytest.mark.parametrize(
    ("rule", "ignored"),
    [
        ({"schema": "T"}, True),
        ({"schema": "/components/schemas/T"}, True),
        ({"schema": "Other"}, False),
        ({"schema": "T", "code": "payload.schema", "pointer": "/total"}, True),
        ({"schema": "T", "pointer": "/id"}, False),
        ({"code": "payload.*"}, True),
        ({"code": "payload.*", "operation": "GET /pets"}, False),
        ({"operation": "T"}, False),
    ],
)
def test_ignore_selectors(rule: Dict[str, Any], ignored: bool) -> None:
    """``schema`` takes a name or a pointer; ``operation`` never matches a schema finding."""
    verdict = _judge({"T": _ORDER}, {"id": "a", "total": "x"}, ignore=[{**rule, "reason": "known"}])
    assert (verdict.findings[0].ignored is not None) is ignored
    assert verdict.verdict == (VERDICT_PASSED if ignored else VERDICT_FAILED)


def test_an_expired_schema_rule_is_reported_and_its_json_keeps_the_selector() -> None:
    """Expiry works as for an exchange, and ``schema`` round-trips."""
    rule = {"schema": "T", "reason": "r", "expires": "2026-12-01"}
    verdict = _judge({"T": _ORDER}, {"id": "a", "total": "x"}, ignore=[rule])
    assert verdict.verdict == VERDICT_FAILED
    assert [expired.to_dict() for expired in verdict.expired_ignores] == [{"rule": 0, **rule}]


def test_a_rule_that_matches_only_unreported_findings_is_not_expired() -> None:
    """A finding the profile leaves out is neither ignored nor a reason to renew a rule."""
    rule = {"code": "payload.undeclared", "reason": "r", "expires": "2026-12-01"}
    assert _judge({"T": _ORDER}, {"id": "a", "total": 1, "x": 1}, ignore=[rule]).expired_ignores == []


def test_an_empty_schema_selector_is_refused() -> None:
    """As every other selector."""
    with pytest.raises(PolicyError, match="schema must be a non-empty string"):
        parse_ignore_rules([{"schema": " ", "reason": "r"}])


def test_the_payload_codes_are_registered() -> None:
    """Exactly four (``payload.convention`` came with the Protobuf types of SCT-9.10)."""
    assert [code for code in RULES if code.startswith("payload.")] == [
        "payload.schema",
        "payload.undeclared",
        "payload.convention",
        "payload.target",
    ]
