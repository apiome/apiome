"""The conformance corpus of the contract check engine — SCT-2.7 (#7384).

``tests/fixtures/contract_check/`` holds one small spec per feature for OpenAPI 3.0, OpenAPI 3.1
and Swagger 2.0, each with passing and failing exchanges; the harness is
:mod:`tests.contract_check_corpus` and the developer guide is the README beside the fixtures.

* **Goldens** — each fixture's report entries (verdict, findings with both pointers, unchecked
  parts) equal ``golden/<dialect>/<feature>.json``. Regenerate after an intended change with
  ``uv run pytest tests/test_contract_check_corpus.py --update-golden`` and review the diff.
* **Coverage** — every rule code of SCT-2.4 is produced by at least one fixture, every dialect has
  a fixture per feature, and every fixture has a passing and a failing case.
* **Stability** — two runs of the corpus give byte-identical goldens.
* **Budget** — the corpus and the performance fixture (5,000 exchanges × 2,000 operations) run
  within :data:`CORPUS_BUDGET_SECONDS`.
* **Cross-check lane** — where an independent validator (``openapi-core``) is installed, the same
  exchanges go through it; disagreements are reported against the triaged allowlist
  (``crosscheck-allowlist.json``), never failed.
"""

from __future__ import annotations

import json
import os
import time
import warnings
from pathlib import Path
from typing import Any, Dict, List

import contract_check_corpus as corpus
import pytest

from app.contract_check_findings import RULES
from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_exchange import FORMAT as EXCHANGE_FORMAT
from app.contract_exchange import MAX_EXCHANGES, parse_exchange_json

FIXTURES = corpus.load_fixtures()
IDS = [fixture.key for fixture in FIXTURES]

#: SCT-2.7: "the corpus runs in under 60 s in CI" — the fixtures and the performance fixture.
CORPUS_BUDGET_SECONDS = 60.0

#: The spec version each dialect directory holds.
_DIALECT_VERSIONS = {"oas30": ("openapi", "3.0."), "oas31": ("openapi", "3.1."), "swagger20": ("swagger", "2.0")}

#: Where the cross-check lane writes its report, when set (the CI workflow publishes it).
_REPORT_ENV = "APIOME_CONTRACT_CHECK_CROSSCHECK_REPORT"

_REPORTS: Dict[str, Dict[str, Any]] = {}


def _report(fixture: corpus.Fixture) -> Dict[str, Any]:
    """The fixture's report, computed once per session."""
    if fixture.key not in _REPORTS:
        _REPORTS[fixture.key] = corpus.check_fixture(fixture)
    return _REPORTS[fixture.key]


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_fixture_matches_its_golden(fixture: corpus.Fixture, request: pytest.FixtureRequest) -> None:
    """Each case lands on its declared verdict, and the report entries equal the golden."""
    report = _report(fixture)
    for case, entry in zip(fixture.cases, report["exchanges"]):
        assert entry["verdict"] == case["verdict"], (
            f"{fixture.key}: {case['name']!r} is {entry['verdict']}, the fixture says {case['verdict']}:\n"
            + json.dumps(entry.get("findings"), indent=1)
        )
    text = corpus.dump_golden(corpus.golden_document(fixture, report))
    path = fixture.golden_path
    if request.config.getoption("--update-golden"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.exists(), f"no golden for {fixture.key}; run with --update-golden"
    assert path.read_text(encoding="utf-8") == text, f"{fixture.key} drifted; regenerate with --update-golden"


@pytest.mark.parametrize("fixture", FIXTURES, ids=IDS)
def test_fixture_is_well_formed(fixture: corpus.Fixture) -> None:
    """A fixture names a known feature, holds its dialect's spec, and passes and fails something."""
    assert fixture.feature in corpus.FEATURES, f"{fixture.key}: add the feature to FEATURES or rename the file"
    assert fixture.data.get("description"), f"{fixture.key}: describe what the fixture pins"
    key, prefix = _DIALECT_VERSIONS[fixture.dialect]
    assert str(fixture.data["spec"].get(key, "")).startswith(prefix), f"{fixture.key}: not a {key} {prefix} spec"
    names = [case["name"] for case in fixture.cases]
    assert len(names) == len(set(names)), f"{fixture.key}: case names must be unique (they key the allowlist)"
    verdicts = {case["verdict"] for case in fixture.cases}
    assert verdicts <= set(corpus.CASE_VERDICTS)
    assert verdicts == set(corpus.CASE_VERDICTS), f"{fixture.key}: needs a passing and a failing case"


def test_every_dialect_has_a_fixture_per_feature() -> None:
    """oas30, oas31 and swagger20 each hold one fixture for every feature of the corpus."""
    for dialect in corpus.DIALECTS:
        features = sorted(fixture.feature for fixture in FIXTURES if fixture.dialect == dialect)
        assert features == sorted(corpus.FEATURES), dialect


def test_every_rule_code_is_produced_by_a_fixture() -> None:
    """SCT-2.7 acceptance: each SCT-2.4 rule code is reported by at least one fixture.

    The ``workflow.*`` codes belong to a trace check (SCT-4.2), which the corpus of single
    exchanges cannot produce; ``tests/test_contract_trace_check.py`` holds their fixtures. The
    ``message.*`` codes belong to an event message checked against an AsyncAPI document
    (SCT-8.1); ``tests/test_contract_check_message.py`` holds theirs. The ``graphql.*`` codes belong
    to a GraphQL call (SCT-8.2); ``tests/test_contract_check_graphql.py`` holds theirs. The ``grpc.*`` codes
    belong to a gRPC call (SCT-8.3); ``tests/test_contract_check_grpc.py`` holds theirs. The ``live.*``
    codes compare a stored response with a target's answer in a live run (SCT-8.4);
    ``tests/test_contract_live_compare.py`` holds theirs. The ``payload.*`` codes belong to a bare payload
    checked against a schema (SCT-9.2); ``tests/test_contract_check_schema.py`` holds theirs.
    """
    produced = corpus.produced_codes([_report(fixture) for fixture in FIXTURES])
    elsewhere = ("workflow.", "message.", "graphql.", "grpc.", "live.", "payload.")
    missing = sorted(code for code in set(RULES) - set(produced) if not code.startswith(elsewhere))
    assert not missing, f"no fixture produces {missing}; add a case that does"
    assert set(produced) <= set(RULES), f"unregistered codes: {sorted(set(produced) - set(RULES))}"


def test_every_golden_has_a_fixture() -> None:
    """No golden is left behind by a renamed or removed fixture."""
    goldens = {f"{path.parent.name}/{path.stem}" for path in corpus.GOLDEN.glob("*/*.json")}
    assert goldens == set(IDS)


def test_goldens_are_stable_across_two_runs() -> None:
    """SCT-2.7 acceptance: two fresh runs of the corpus give byte-identical goldens."""
    first = [corpus.dump_golden(corpus.golden_document(f, corpus.check_fixture(f))) for f in FIXTURES]
    second = [corpus.dump_golden(corpus.golden_document(f, corpus.check_fixture(f))) for f in FIXTURES]
    assert first == second


def test_corpus_and_performance_fixture_run_within_budget() -> None:
    """SCT-2.7 acceptance: the corpus plus 5,000 exchanges × 2,000 operations within 60 s."""
    started = time.monotonic()
    for fixture in FIXTURES:
        corpus.check_fixture(fixture)
    corpus_seconds = time.monotonic() - started

    spec = corpus.perf_spec()
    document = parse_exchange_json(json.dumps({"format": EXCHANGE_FORMAT, "exchanges": corpus.perf_exchanges()}))
    perf_started = time.monotonic()
    report = check_exchanges(CheckSpec(ref="corpus/performance", document=spec), document["exchanges"])
    perf_seconds = time.monotonic() - perf_started

    assert corpus.PERF_EXCHANGES == MAX_EXCHANGES, "the fixture is the largest batch one check takes"
    assert report["coverage"]["total"] == corpus.PERF_OPERATIONS
    assert report["coverage"]["touched"] == corpus.PERF_OPERATIONS
    assert report["summary"]["exchanges"] == corpus.PERF_EXCHANGES
    assert report["summary"]["byVerdict"] == {"passed": 4_000, "failed": 1_000, "unchecked": 0}
    assert [row["code"] for row in report["summary"]["byCode"]] == ["response.body.schema"]
    total = corpus_seconds + perf_seconds
    assert total < CORPUS_BUDGET_SECONDS, (
        f"the corpus took {corpus_seconds:.1f}s and the performance fixture {perf_seconds:.1f}s; "
        f"the budget is {CORPUS_BUDGET_SECONDS:.0f}s"
    )


def test_perf_fixture_generators_honour_their_shape() -> None:
    """Smaller shapes generate the same structure (guards the generator's arithmetic)."""
    spec = corpus.perf_spec(10)
    assert sum(len([m for m in item if m != "parameters"]) for item in spec["paths"].values()) == 10
    exchanges = corpus.perf_exchanges(20, 10)
    assert len(exchanges) == 20
    assert sum(1 for item in exchanges if isinstance(item["response"]["body"]["json"]["id"], str)) == 4


# --- Cross-check lane ----------------------------------------------------------------------------


def test_allowlist_entries_are_triaged_and_point_at_cases() -> None:
    """Every allowlist entry names a real case side, says which way it disagrees, and why."""
    data = json.loads(corpus.ALLOWLIST.read_text(encoding="utf-8"))
    entries: List[Dict[str, Any]] = data["disagreements"]
    keys = [entry["key"] for entry in entries]
    assert keys == sorted(keys) and len(keys) == len(set(keys)), "keep the allowlist sorted and unique"
    valid = set(corpus.allowlist_keys(FIXTURES))
    for entry in entries:
        assert entry["key"] in valid, f"{entry['key']} names no case side of the corpus"
        assert isinstance(entry["ours"], bool) and isinstance(entry["theirs"], bool)
        assert entry["ours"] != entry["theirs"], entry["key"]
        reason = str(entry.get("reason", "")).strip()
        assert reason and reason != corpus.UNTRIAGED, f"{entry['key']}: triage the disagreement (give a reason)"


def test_triage_and_rewrite_keep_reasons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Triage splits untriaged from stale; a rewrite keeps reasons only for the same direction."""
    previous = {
        "a/x#kept/request": {"key": "a/x#kept/request", "ours": True, "theirs": False, "reason": "known"},
        "a/x#flipped/response": {"key": "a/x#flipped/response", "ours": True, "theirs": False, "reason": "old"},
        "a/x#gone/request": {"key": "a/x#gone/request", "ours": False, "theirs": True, "reason": "fixed"},
    }
    found = [
        corpus.Disagreement("a/x#kept/request", True, False, "request.body.undeclared"),
        corpus.Disagreement("a/x#flipped/response", False, True, "InvalidData"),
        corpus.Disagreement("a/x#new/request", False, True, "InvalidParameter"),
    ]
    untriaged, stale = corpus.triage(found, previous)
    assert [item.key for item in untriaged] == ["a/x#flipped/response", "a/x#new/request"]
    assert stale == ["a/x#gone/request"]

    monkeypatch.setattr(corpus, "ALLOWLIST", tmp_path / "allowlist.json")
    corpus.write_allowlist(found, previous, validator="openapi-core 0.0.0")
    written = corpus.load_allowlist()
    assert list(written) == sorted(item.key for item in found)
    assert written["a/x#kept/request"]["reason"] == "known"
    assert written["a/x#flipped/response"]["reason"] == corpus.UNTRIAGED
    assert written["a/x#new/request"] == {
        "key": "a/x#new/request",
        "ours": False,
        "theirs": True,
        "reason": corpus.UNTRIAGED,
    }


def test_crosscheck_lane_reports_disagreements(request: pytest.FixtureRequest) -> None:
    """Run every exchange through ``openapi-core`` and report disagreements — never fail on them.

    With ``--update-golden`` the allowlist is rewritten: a disagreement it already explains keeps
    its reason, a new one is added as ``untriaged`` (which the allowlist test then refuses until
    someone writes the reason), and an entry the lane no longer disagrees on is dropped.
    """
    openapi_core = corpus.crosscheck_validator()
    if openapi_core is None:
        pytest.skip("no independent validator installed (pip install openapi-core to run the lane)")
    found: List[corpus.Disagreement] = []
    for fixture in FIXTURES:
        found.extend(corpus.crosscheck_fixture(openapi_core, fixture, _report(fixture)))
    allowlist = corpus.load_allowlist()
    if request.config.getoption("--update-golden"):
        corpus.write_allowlist(found, allowlist, validator=corpus.validator_label(openapi_core))
        allowlist = corpus.load_allowlist()
    untriaged, stale = corpus.triage(found, allowlist)
    summary = {
        "validator": corpus.validator_label(openapi_core),
        "disagreements": len(found),
        "triaged": len(found) - len(untriaged),
        "untriaged": [{"key": d.key, "ours": d.ours, "theirs": d.theirs, "detail": d.detail} for d in untriaged],
        "stale": stale,
    }
    target = os.environ.get(_REPORT_ENV)
    if target:
        Path(target).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if untriaged or stale:
        warnings.warn(
            f"contract check cross-check: {len(untriaged)} untriaged and {len(stale)} stale "
            f"disagreement(s) with {summary['validator']}; run with --update-golden and triage "
            f"crosscheck-allowlist.json:\n{json.dumps(summary, indent=1)}",
            stacklevel=1,
        )
