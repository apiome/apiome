"""Ignore rules, expiry and the verdict of one exchange — SCT-2.4 (#7381).

Covers the acceptance criteria "an expired ignore rule stops ignoring and is reported" and
"findings for a negative case (``expect: invalid``) pass only when at least one error is found,
and say which", with real request / response checks against a small spec.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional

import pytest

from app.contract_check_findings import (
    PROFILE_LENIENT,
    PROFILE_STRICT,
    SEVERITY_ERROR,
    SEVERITY_INFO,
    VERDICT_FAILED,
    VERDICT_PASSED,
    VERDICT_UNCHECKED,
    Finding,
)
from app.contract_check_policy import (
    EXPECT_INVALID,
    CheckPolicy,
    IgnoreRule,
    PolicyError,
    judge_exchange,
    parse_ignore_rules,
    parse_policy,
)
from app.contract_check_request import RequestChecker
from app.contract_check_resolve import OperationIndex, OperationRef, resolve_exchange
from app.contract_check_response import ResponseChecker
from app.contract_exchange import normalize_exchange

TODAY = date(2026, 11, 30)

SPEC: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Pets", "version": "1"},
    "paths": {
        "/pets/{petId}": {
            "get": {
                "operationId": "getPet",
                "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id", "name"],
                                    "properties": {"id": {"type": "integer"}, "name": {"type": "string"}},
                                }
                            }
                        },
                    }
                },
            }
        }
    },
}

INDEX = OperationIndex.from_document(SPEC)
REQUESTS = RequestChecker(SPEC)
RESPONSES = ResponseChecker(SPEC)
GET_PET = OperationRef(method="get", path="/pets/{petId}", pointer="/paths/~1pets~1{petId}/get", operation_id="getPet")


def _exchange(path: str = "/pets/1", *, body: Optional[Dict[str, Any]] = None, expect: str = "valid") -> Dict[str, Any]:
    """A normalized exchange for GET ``path`` answered 200 with ``body``."""
    return normalize_exchange(
        {
            "expect": expect,
            "request": {"method": "GET", "url": f"https://api.example.com{path}"},
            "response": {
                "status": 200,
                "headers": [{"name": "Content-Type", "value": "application/json"}],
                "body": {"contentType": "application/json", "json": body or {"id": 1, "name": "Rex"}},
            },
        }
    )


def _judge(exchange: Dict[str, Any], policy: Optional[CheckPolicy] = None, today: date = TODAY):
    """Resolve, check both sides and judge one exchange."""
    resolution = resolve_exchange(INDEX, exchange)
    checks = []
    if resolution.resolved:
        checks = [REQUESTS.check(exchange, resolution), RESPONSES.check(exchange, resolution)]
    return judge_exchange(exchange, resolution, checks, policy, today=today)


def _rules(*rules: Dict[str, Any]) -> CheckPolicy:
    """A balanced policy with these ignore rules."""
    return parse_policy({"ignore": list(rules)})


# ===========================================================================
# Verdicts
# ===========================================================================


def test_a_fitting_exchange_passes() -> None:
    """No finding, something checked: passed."""
    verdict = _judge(_exchange())
    assert verdict.verdict == VERDICT_PASSED and verdict.findings == []
    assert verdict.to_dict()["expect"] == "valid" and "rejectedBy" not in verdict.to_dict()


def test_an_undeclared_query_parameter_is_a_warning_then_an_error_under_strict() -> None:
    """Balanced passes with a warning; strict fails; lenient reports an info."""
    exchange = _exchange("/pets/1?debug=1")
    assert _judge(exchange).verdict == VERDICT_PASSED
    assert _judge(exchange, CheckPolicy(profile=PROFILE_STRICT)).verdict == VERDICT_FAILED
    lenient = _judge(exchange, CheckPolicy(profile=PROFILE_LENIENT))
    assert [finding.severity for finding in lenient.findings] == [SEVERITY_INFO]


def test_an_unresolved_exchange_is_unchecked_with_its_reason() -> None:
    """No operation: unchecked, never passed — and the reason says why."""
    verdict = _judge(_exchange("/owners/1"))
    assert verdict.verdict == VERDICT_UNCHECKED
    assert verdict.reason


# ===========================================================================
# Ignore rules
# ===========================================================================


def test_an_ignored_error_stays_in_the_report_and_does_not_fail() -> None:
    """The finding is kept, marked ignored with the reason, and the exchange passes."""
    exchange = _exchange(body={"id": "one", "name": "Rex"})
    assert _judge(exchange).verdict == VERDICT_FAILED
    verdict = _judge(exchange, _rules({"code": "response.body.schema", "reason": "Ids become strings in v2"}))
    assert verdict.verdict == VERDICT_PASSED
    [finding] = verdict.findings
    assert finding.severity == SEVERITY_ERROR
    assert finding.to_dict()["ignored"] == {"reason": "Ids become strings in v2", "rule": 0}


def test_an_expired_rule_stops_ignoring_and_is_reported() -> None:
    """The day after ``expires`` the error counts again and the rule is listed in expiredIgnores."""
    exchange = _exchange(body={"id": "one", "name": "Rex"})
    policy = _rules({"code": "response.body.schema", "reason": "until v2", "expires": "2026-11-29"})
    verdict = _judge(exchange, policy, today=TODAY)
    assert verdict.verdict == VERDICT_FAILED
    assert all(finding.ignored is None for finding in verdict.findings)
    assert verdict.to_dict()["expiredIgnores"] == [
        {"rule": 0, "reason": "until v2", "code": "response.body.schema", "expires": "2026-11-29"}
    ]
    assert policy.expired_rules(TODAY) == list(policy.ignore)


def test_a_rule_still_ignores_on_its_expiry_day() -> None:
    """``expires`` is the last day the rule ignores."""
    exchange = _exchange(body={"id": "one", "name": "Rex"})
    policy = _rules({"code": "response.body.schema", "reason": "until v2", "expires": "2026-11-30"})
    verdict = _judge(exchange, policy, today=TODAY)
    assert verdict.verdict == VERDICT_PASSED and verdict.expired_ignores == []


def test_an_expired_rule_that_matches_nothing_is_not_reported_on_the_exchange() -> None:
    """expiredIgnores lists only rules that would have matched one of the exchange's findings."""
    policy = _rules({"code": "request.body.schema", "reason": "old", "expires": "2020-01-01"})
    assert _judge(_exchange(), policy).expired_ignores == []


def test_an_expired_rule_falls_through_to_a_live_one() -> None:
    """A later live rule still ignores a finding an earlier expired rule matched."""
    policy = _rules(
        {"code": "response.body.schema", "reason": "old", "expires": "2020-01-01"},
        {"pointer": "/response/body/**", "reason": "new"},
    )
    verdict = _judge(_exchange(body={"id": "one", "name": "Rex"}), policy)
    assert verdict.verdict == VERDICT_PASSED
    assert verdict.findings[0].ignored is not None and verdict.findings[0].ignored.rule == 1
    assert [rule.index for rule in verdict.expired_ignores] == [0]


@pytest.mark.parametrize(
    ("rule", "ignored"),
    [
        ({"schema": "Pet"}, False),
        ({"code": "response.body.*"}, True),
        ({"code": "request.*"}, False),
        ({"pointer": "/response/body/json/id"}, True),
        ({"pointer": "/response/body/*"}, False),
        ({"pointer": "/response/body/**"}, True),
        ({"pointer": "/response/body/json/i?"}, True),
        ({"operation": "getPet"}, True),
        ({"operation": "get /pets/{petId}"}, True),
        ({"operation": "GET /pets"}, False),
        ({"operation": "listPets"}, False),
        ({"code": "response.body.schema", "operation": "listPets"}, False),
        ({"code": "response.body.schema", "operation": "getPet", "pointer": "/response/**"}, True),
    ],
)
def test_selectors(rule: Dict[str, Any], ignored: bool) -> None:
    """Code globs, pointer globs and operations; every selector given must match."""
    verdict = _judge(_exchange(body={"id": "one", "name": "Rex"}), _rules({**rule, "reason": "r"}))
    assert [finding.exchange_pointer for finding in verdict.findings] == ["/response/body/json/id"]
    assert (verdict.findings[0].ignored is not None) is ignored


def test_the_first_matching_rule_is_shown() -> None:
    """With several live matches, the first rule in the list ignores the finding."""
    policy = _rules({"code": "response.body.schema", "reason": "first"}, {"operation": "getPet", "reason": "second"})
    verdict = _judge(_exchange(body={"id": "one", "name": "Rex"}), policy)
    assert verdict.findings[0].ignored is not None and verdict.findings[0].ignored.reason == "first"


def test_a_rule_built_directly_compiles_its_pointer() -> None:
    """IgnoreRule(pointer=...) matches without going through the parser."""
    rule = IgnoreRule(reason="r", pointer="/request/query/*")
    finding = Finding.of("request.query.undeclared", "m", exchange_pointer="/request/query/0", spec_pointer="/paths")
    assert rule.matches(finding, GET_PET)
    assert not IgnoreRule(reason="r", operation="getPet").matches(finding, None)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("nope", "must be a list"),
        (["nope"], r"ignore\[0\] must be an object"),
        ([{"code": "request.body.schema"}], "reason is required"),
        ([{"code": "request.body.schema", "reason": "  "}], "reason is required"),
        ([{"code": "request.body.schema", "reason": "x" * 501}], "longer than 500"),
        ([{"reason": "r"}], "at least one of code, pointer, operation or schema"),
        ([{"code": "request.bodyy.*", "reason": "r"}], "matches no rule code"),
        ([{"pointer": "request/body", "reason": "r"}], "starting with '/'"),
        ([{"code": "request.body.schema", "reason": "r", "expires": "31/03/2027"}], "YYYY-MM-DD"),
        ([{"code": "request.body.schema", "reason": "r", "expires": "20270331"}], "YYYY-MM-DD"),
        ([{"code": "request.body.schema", "reason": "r", "expires": "2027-02-30"}], "YYYY-MM-DD"),
        ([{"code": "request.body.schema", "reason": "r", "expires": 20270331}], "YYYY-MM-DD"),
        ([{"code": "request.body.schema", "reason": "r", "until": "2027-01-01"}], "unknown key"),
        ([{"code": 3, "reason": "r"}], "non-empty string"),
    ],
)
def test_unusable_rules_are_refused(value: Any, message: str) -> None:
    """Every refusal names the rule and what to fix."""
    with pytest.raises(PolicyError, match=message):
        parse_ignore_rules(value)


def test_parse_policy() -> None:
    """Defaults, an explicit profile, and refusals of unknown keys and profiles."""
    assert parse_policy(None) == CheckPolicy()
    assert parse_policy({"profile": "strict"}).profile == PROFILE_STRICT
    with pytest.raises(PolicyError, match="strict, balanced, lenient"):
        parse_policy({"profile": "paranoid"})
    with pytest.raises(PolicyError, match="unknown key"):
        parse_policy({"profiles": "strict"})
    with pytest.raises(PolicyError, match="must be an object"):
        parse_policy(["strict"])
    rule = parse_ignore_rules([{"code": "request.body.schema", "reason": " r ", "expires": "2027-01-01"}])[0]
    assert rule.to_dict() == {"rule": 0, "reason": "r", "code": "request.body.schema", "expires": "2027-01-01"}


# ===========================================================================
# Negative cases
# ===========================================================================


def test_a_negative_case_passes_when_an_error_is_found_and_says_which() -> None:
    """``expect: invalid`` with an error: passed, and rejectedBy names the error."""
    verdict = _judge(_exchange(body={"id": "one", "name": "Rex"}, expect=EXPECT_INVALID))
    assert verdict.verdict == VERDICT_PASSED
    data = verdict.to_dict()
    assert data["rejectedBy"] == [{"code": "response.body.schema", "exchangePointer": "/response/body/json/id"}]
    assert "response.body.schema" in data["reason"]


def test_a_negative_case_fails_when_no_error_is_found() -> None:
    """``expect: invalid`` that fits the spec: failed, with an empty rejectedBy."""
    verdict = _judge(_exchange(expect=EXPECT_INVALID))
    assert verdict.verdict == VERDICT_FAILED
    assert verdict.to_dict()["rejectedBy"] == []
    assert "no error was found" in (verdict.reason or "")


def test_a_negative_case_does_not_pass_on_warnings_or_ignored_errors() -> None:
    """A warning is not a rejection, and neither is an ignored error."""
    assert _judge(_exchange("/pets/1?debug=1", expect=EXPECT_INVALID)).verdict == VERDICT_FAILED
    strict = _judge(_exchange("/pets/1?debug=1", expect=EXPECT_INVALID), CheckPolicy(profile=PROFILE_STRICT))
    assert strict.verdict == VERDICT_PASSED
    ignored = _judge(
        _exchange(body={"id": "one", "name": "Rex"}, expect=EXPECT_INVALID),
        _rules({"code": "response.body.schema", "reason": "r"}),
    )
    assert ignored.verdict == VERDICT_FAILED and ignored.rejected_by == []


def test_a_negative_case_that_cannot_be_checked_is_unchecked() -> None:
    """No operation, or nothing checked: unchecked, never guessed."""
    assert _judge(_exchange("/owners/1", expect=EXPECT_INVALID)).verdict == VERDICT_UNCHECKED
    resolution = resolve_exchange(INDEX, _exchange(expect=EXPECT_INVALID))
    nothing = judge_exchange(_exchange(expect=EXPECT_INVALID), resolution, [None, None], today=TODAY)
    assert nothing.verdict == VERDICT_UNCHECKED and "could not be checked" in (nothing.reason or "")


def test_judging_twice_is_byte_identical() -> None:
    """The same exchange and policy give the same report."""
    policy = _rules({"pointer": "/request/**", "reason": "r"})
    exchange = _exchange("/pets/1?b=1&a=2", body={"id": "one"})
    first = _judge(exchange, policy).to_dict()
    assert first == _judge(exchange, policy).to_dict()
    assert [f["exchangePointer"] for f in first["findings"]] == sorted(f["exchangePointer"] for f in first["findings"])
