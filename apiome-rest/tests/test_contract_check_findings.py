"""Rule codes, strictness profiles and the generated codes table — SCT-2.4 (#7381).

* The registry test: every code has a profile row, its ``balanced`` severity is its default, and
  the docs page has a hand-written entry for it.
* The drift gate: the codes × profiles table on *Contract findings* and the published JSON file
  are regenerated in memory and must equal the committed files.
* "Changing a profile changes severities and nothing else", against the real engine: every
  request and response golden fixture is checked, then re-read under each profile.
"""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.contract_check_findings import (
    DEFAULT_PROFILE,
    PROFILE_BALANCED,
    PROFILE_LENIENT,
    PROFILE_SEVERITIES,
    PROFILE_STRICT,
    PROFILES,
    RULE_TABLE_SCHEMA,
    RULES,
    SEVERITIES,
    SEVERITY_ERROR,
    SEVERITY_OFF,
    SEVERITY_WARNING,
    VERDICT_FAILED,
    VERDICT_PASSED,
    Finding,
    Ignored,
    apply_profile,
    profile_table,
    rule_table,
    severity_for,
    verdict_of,
)
from app.contract_check_request import RequestChecker
from app.contract_check_resolve import OperationIndex, resolve_exchange
from app.contract_check_response import ResponseChecker
from app.contract_check_rules_doc import (
    BEGIN_MARKER,
    END_MARKER,
    RULES_JSON_PATH,
    RULES_PAGE,
    apply_rules_table,
    render_rules_json,
    render_rules_table,
)
from app.contract_exchange import normalize_exchange

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).resolve().parent / "golden"


def _page() -> str:
    """The committed docs page."""
    return (REPO_ROOT / RULES_PAGE).read_text(encoding="utf-8")


# ===========================================================================
# Registry
# ===========================================================================


def test_every_code_has_a_profile_row_and_nothing_else_does() -> None:
    """A code added to RULES without a row in PROFILE_SEVERITIES (or the reverse) fails here."""
    assert set(PROFILE_SEVERITIES) == set(RULES)


@pytest.mark.parametrize("code", sorted(RULES))
def test_profile_row_is_complete_and_balanced_is_the_default(code: str) -> None:
    """Each row gives every profile a known severity; balanced is the rule's default severity."""
    row = PROFILE_SEVERITIES[code]
    assert set(row) == set(PROFILES)
    assert set(row.values()) <= {*SEVERITIES, SEVERITY_OFF}
    assert row[PROFILE_BALANCED] == RULES[code].severity


@pytest.mark.parametrize("code", sorted(RULES))
def test_profiles_are_ordered_by_strictness(code: str) -> None:
    """strict is never less severe than balanced, and balanced never less severe than lenient."""
    rank = {severity: index for index, severity in enumerate((*SEVERITIES, SEVERITY_OFF))}
    row = PROFILE_SEVERITIES[code]
    assert rank[row[PROFILE_STRICT]] <= rank[row[PROFILE_BALANCED]] <= rank[row[PROFILE_LENIENT]]


def _hand_written(text: str) -> str:
    """The page with the generated region cut out."""
    return text[: text.index(BEGIN_MARKER)] + text[text.index(END_MARKER) :]


@pytest.mark.parametrize("code", sorted(RULES))
def test_every_code_has_a_hand_written_docs_entry(code: str) -> None:
    """Outside the generated table, the page has a row explaining the code."""
    assert re.search(rf"^\| `{re.escape(code)}` \| \S", _hand_written(_page()), re.MULTILINE), code


def test_codes_are_namespaced_by_side_and_part() -> None:
    """Every code reads ``<side>.<part-ish>.<rule>``, or ``payload.<rule>``."""
    for code in RULES:
        sided = r"(request|response|workflow|message|graphql|grpc|live)\.[a-z-]+\.[a-z-]+"
        assert re.fullmatch(sided + r"|payload\.[a-z-]+", code), code


# ===========================================================================
# Generated docs table and JSON file
# ===========================================================================


def test_the_docs_table_is_up_to_date() -> None:
    """Regenerating the page's table changes nothing (run the generator script if this fails)."""
    page = _page()
    assert apply_rules_table(page) == page


def test_the_published_json_is_up_to_date() -> None:
    """The published JSON file equals a fresh rendering."""
    assert (REPO_ROOT / RULES_JSON_PATH).read_text(encoding="utf-8") == render_rules_json()


def test_the_docs_table_says_what_the_engine_does() -> None:
    """Each generated row holds the engine's severity for its code in each profile, in order."""
    rows = [line for line in render_rules_table().splitlines() if line.startswith("| `")]
    assert len(rows) == len(RULES)
    for line in rows:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        code = cells[0].strip("`")
        assert cells[1:] == [severity_for(code, profile) for profile in PROFILES]


def test_the_json_table_matches_the_registry() -> None:
    """The JSON names its schema, the profiles, the default, and every code once, sorted."""
    table = json.loads(render_rules_json())
    assert table["schema"] == RULE_TABLE_SCHEMA
    assert table["profiles"] == list(PROFILES)
    assert table["defaultProfile"] == DEFAULT_PROFILE == PROFILE_BALANCED
    codes = [row["code"] for row in table["rules"]]
    assert codes == sorted(RULES)
    for row in table["rules"]:
        assert row["severities"] == PROFILE_SEVERITIES[row["code"]]
        assert row["part"] == RULES[row["code"]].part
        assert row["summary"] == RULES[row["code"]].summary
    assert profile_table() == table


def test_the_page_links_the_json_file() -> None:
    """The page links the published file at its site path."""
    assert "](/contracts/contract-check-rules.json)" in _page()


def test_apply_rules_table_keeps_the_prose_and_refuses_a_page_without_markers() -> None:
    """Only the region between the markers is replaced; a page without them is refused."""
    page = f"before\n\n{BEGIN_MARKER}\nold\n{END_MARKER}\n\nafter\n"
    rendered = apply_rules_table(page)
    assert rendered.startswith("before\n\n") and rendered.endswith("\n\nafter\n")
    assert "old" not in rendered
    with pytest.raises(ValueError):
        apply_rules_table("no markers here")
    with pytest.raises(ValueError):
        apply_rules_table(f"{END_MARKER}\n{BEGIN_MARKER}")


def test_rule_table_rows_carry_profiles() -> None:
    """rule_table keeps registry order and adds each profile's severity."""
    rows = rule_table()
    assert [row["code"] for row in rows] == list(RULES)
    assert all(row["profiles"] == PROFILE_SEVERITIES[row["code"]] for row in rows)


# ===========================================================================
# Profiles against the real engine
# ===========================================================================


def _engine_findings() -> List[List[Finding]]:
    """Every golden request and response case, checked at the default profile."""
    out: List[List[Finding]] = []
    for folder, checker_cls in (
        ("contract_check_request", RequestChecker),
        ("contract_check_response", ResponseChecker),
    ):
        for path in sorted((GOLDEN / folder).glob("*.json")):
            fixture: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            checker = checker_cls(fixture["spec"])
            index = OperationIndex.from_document(fixture["spec"])
            for case in fixture["cases"]:
                exchange = normalize_exchange(case["exchange"])
                resolution = resolve_exchange(index, exchange)
                if not resolution.resolved:
                    continue
                if checker_cls is ResponseChecker:
                    if exchange.get("response") is None:
                        continue
                    check = checker.check(exchange, resolution, mode=case.get("mode", "provider"))
                else:
                    check = checker.check(exchange, resolution)
                out.append(list(check.findings))
    return out


ENGINE_FINDINGS = _engine_findings()


def test_the_engine_reports_balanced_severities() -> None:
    """A check reports each code at its balanced (default) severity."""
    findings = [finding for case in ENGINE_FINDINGS for finding in case]
    assert findings, "the golden fixtures produced no findings"
    assert all(finding.severity == PROFILE_SEVERITIES[finding.code][PROFILE_BALANCED] for finding in findings)


@pytest.mark.parametrize("profile", PROFILES)
def test_changing_the_profile_changes_severities_and_nothing_else(profile: str) -> None:
    """Every field but severity, and the order, survive a profile change; severity is the table's."""
    for findings in ENGINE_FINDINGS:
        reread = apply_profile(findings, profile)
        assert len(reread) == len(findings)
        for before, after in zip(findings, reread):
            assert dataclasses.replace(after, severity=before.severity) == before
            assert after.severity == PROFILE_SEVERITIES[after.code][profile]


def test_profiles_are_not_cumulative() -> None:
    """Applying strict then lenient is the same as applying lenient."""
    for findings in ENGINE_FINDINGS:
        assert apply_profile(apply_profile(findings, PROFILE_STRICT), PROFILE_LENIENT) == apply_profile(
            findings, PROFILE_LENIENT
        )


def test_the_profile_decides_a_warning_only_verdict() -> None:
    """An undeclared query parameter passes under balanced and fails under strict."""
    finding = Finding.of("request.query.undeclared", "m", exchange_pointer="/request/query/0", spec_pointer="/paths")
    assert finding.severity == SEVERITY_WARNING
    assert verdict_of([finding], checked=True) == VERDICT_PASSED
    assert verdict_of(apply_profile([finding], PROFILE_STRICT), checked=True) == VERDICT_FAILED


def test_an_unknown_profile_is_refused() -> None:
    """severity_for and apply_profile refuse a profile that does not exist."""
    with pytest.raises(ValueError, match="strict, balanced, lenient"):
        severity_for("request.body.schema", "paranoid")
    with pytest.raises(KeyError):
        severity_for("request.nope.nope")


def test_an_ignored_error_does_not_fail_and_is_reported() -> None:
    """An ignored error stays in the JSON with its marker and no longer fails the verdict."""
    finding = Finding.of("request.body.schema", "m", exchange_pointer="/request/body/json", spec_pointer="/paths")
    ignored = dataclasses.replace(finding, ignored=Ignored(reason="known", rule=0, expires="2027-01-01"))
    assert finding.severity == SEVERITY_ERROR
    assert verdict_of([ignored], checked=True) == VERDICT_PASSED
    assert ignored.to_dict()["ignored"] == {"reason": "known", "rule": 0, "expires": "2027-01-01"}
    assert "ignored" not in finding.to_dict()
