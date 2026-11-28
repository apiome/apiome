"""Golden corpus and property tests of the pact generator (PFX-9.2, #7320).

* **Golden corpus.** Each case under ``tests/golden/pact_generate/<case>/`` holds a mocked spec
  (``spec.json``), a capture session (``calls.json``) and overrides (``options.json``); the
  expected pact and report for each matching mode are ``expected.<mode>.json``. Regenerate with
  ``UPDATE_PACT_GENERATE_GOLDENS=1 uv run pytest tests/test_pact_generate_corpus.py`` and review the
  diff.
* **Property.** For seeded random capture sessions whose answers are instances of the spec's
  schemas (as the mock answers), the generated pact is always compatible with the mocked spec
  revision, accounts for every call, and — in the ``type`` and ``spec`` modes — is satisfied by
  every captured response it was derived from.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Any, Dict, List

import pytest
from pact_generate_support import GOLDEN_DIR, load_json, mismatches, random_session

from app.pact_generate import MATCHING_MODES, FieldOverride, GenerateOptions, generate_pact
from app.pact_generate_spec import SpecView
from app.pact_oas_compare import compare_pact_to_oas
from app.pact_publication import validate_pact_document

CASES = sorted(path.name for path in GOLDEN_DIR.iterdir() if path.is_dir())
UPDATE = os.environ.get("UPDATE_PACT_GENERATE_GOLDENS") == "1"


def _generate(case: str, mode: str) -> Dict[str, Any]:
    folder = GOLDEN_DIR / case
    spec = load_json(folder / "spec.json")
    overrides = tuple(FieldOverride(**row) for row in load_json(folder / "options.json")["overrides"])
    generation = generate_pact(
        load_json(folder / "calls.json"),
        spec=SpecView(spec),
        consumer="Orders UI",
        provider="Billing Service",
        options=GenerateOptions(matching=mode, overrides=overrides),
    )
    return {
        "pact": generation.pact,
        "interactions": generation.interactions,
        "excluded": generation.excluded,
        "overrides": generation.overrides,
        "empty_reason": generation.empty_reason,
    }


def test_the_corpus_has_cases() -> None:
    assert len(CASES) >= 3


@pytest.mark.parametrize("mode", MATCHING_MODES)
@pytest.mark.parametrize("case", CASES)
def test_the_corpus_generates_the_expected_pact(case: str, mode: str) -> None:
    produced = _generate(case, mode)
    expected_path: Path = GOLDEN_DIR / case / f"expected.{mode}.json"
    if UPDATE:
        expected_path.write_text(json.dumps(produced, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assert expected_path.exists(), f"run with UPDATE_PACT_GENERATE_GOLDENS=1 to create {expected_path.name}"
    assert produced == load_json(expected_path)


@pytest.mark.parametrize("mode", MATCHING_MODES)
@pytest.mark.parametrize("case", CASES)
def test_every_corpus_pact_is_a_valid_pact_compatible_with_its_spec(case: str, mode: str) -> None:
    produced = _generate(case, mode)
    assert produced["pact"] is not None
    assert validate_pact_document(produced["pact"]) == len(produced["interactions"])
    result = compare_pact_to_oas(produced["pact"], load_json(GOLDEN_DIR / case / "spec.json"))
    assert result.success, [finding.message for finding in result.failures]


@pytest.mark.parametrize("case", CASES)
def test_nothing_in_the_corpus_is_dropped_silently(case: str) -> None:
    calls = load_json(GOLDEN_DIR / case / "calls.json")
    produced = _generate(case, "type")
    included = [call_id for row in produced["interactions"] for call_id in row["call_ids"]]
    excluded = [row["call_id"] for row in produced["excluded"]]
    assert sorted(included + excluded, key=int) == [str(call["id"]) for call in calls]
    assert all(row["reason"] for row in produced["excluded"])


def test_generation_is_deterministic() -> None:
    for case in CASES:
        first = json.dumps(_generate(case, "spec"), sort_keys=True)
        assert json.dumps(_generate(case, "spec"), sort_keys=True) == first


# --- property ---------------------------------------------------------------------------------

SEEDS = range(40)


def _spec() -> Dict[str, Any]:
    return load_json(GOLDEN_DIR / "billing-invoices" / "spec.json")


@pytest.mark.parametrize("seed", SEEDS)
def test_a_generated_pact_is_always_compatible_with_the_mocked_spec(seed: int) -> None:
    spec = _spec()
    calls = random_session(spec, random.Random(seed))
    for mode in MATCHING_MODES:
        generation = generate_pact(
            calls, spec=SpecView(spec), consumer="c", provider="p", options=GenerateOptions(matching=mode)
        )
        if generation.pact is None:
            assert generation.empty_reason
            continue
        result = compare_pact_to_oas(generation.pact, spec)
        assert result.success, (seed, mode, [finding.message for finding in result.failures])
        accounted = sum(row["calls"] for row in generation.interactions) + len(generation.excluded)
        assert accounted == len(calls)


@pytest.mark.parametrize("seed", SEEDS)
def test_every_captured_response_satisfies_the_interaction_it_made(seed: int) -> None:
    spec = _spec()
    calls = random_session(spec, random.Random(1000 + seed))
    by_id = {str(call["id"]): call for call in calls}
    for mode in ("type", "spec"):
        generation = generate_pact(
            calls, spec=SpecView(spec), consumer="c", provider="p", options=GenerateOptions(matching=mode)
        )
        if generation.pact is None:
            continue
        for index, row in enumerate(generation.interactions):
            for call_id in row["call_ids"]:
                stored = by_id[call_id]
                if stored["redactions"]:
                    continue  # the provider returns what redaction removed; the capture does not
                found: List[str] = mismatches(generation.pact, index, stored)
                assert found == [], (seed, mode, row["description"], call_id, found)


def test_exact_matching_is_satisfied_by_the_first_call() -> None:
    spec = _spec()
    calls = random_session(spec, random.Random(7))
    by_id = {str(call["id"]): call for call in calls}
    generation = generate_pact(calls, spec=SpecView(spec), consumer="c", provider="p", options=GenerateOptions("exact"))
    assert generation.pact is not None
    for index, row in enumerate(generation.interactions):
        first = by_id[row["call_ids"][0]]
        if not first["redactions"]:
            assert mismatches(generation.pact, index, first) == []
