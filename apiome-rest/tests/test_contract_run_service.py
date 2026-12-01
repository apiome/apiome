"""Running a saved contract, without a database — SCT-3.3 (#7387).

The golden batch of the SCT-2.5 check report (``tests/golden/contract_check_report/input.json``) is
run as a contract: checked in chunks, stored as rows, rebuilt into a report and exported. Goldens in
``tests/golden/contract_runs/``; regenerate them with ``UPDATE_CONTRACT_RUN_GOLDENS=1``.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_report import render_junit, render_markdown, render_sarif
from app.contract_check_service import CheckError, CheckSpec, check_exchanges
from app.contract_exchange import parse_exchange_json
from app.contract_run_service import (
    RunPlan,
    RunRefusedError,
    build_policy,
    check_cases,
    execute_run,
    overall_verdict,
    resolve_target,
    run_report,
    select_cases,
    spec_stamp,
    summary_of,
)

GOLDEN_IN = Path(__file__).resolve().parent / "golden" / "contract_check_report" / "input.json"
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_runs"
UPDATE = os.environ.get("UPDATE_CONTRACT_RUN_GOLDENS") == "1"

DATA = json.loads(GOLDEN_IN.read_text(encoding="utf-8"))
SPEC = CheckSpec(ref=DATA["spec"]["ref"], document=DATA["spec"]["document"], coordinates=DATA["spec"]["coordinates"])
EXCHANGES = parse_exchange_json(json.dumps(DATA["exchanges"]))["exchanges"]
TODAY = date.fromisoformat(DATA["today"])


def _snapshot(exchanges: List[Dict[str, Any]], disabled: tuple = ()) -> List[Dict[str, Any]]:
    """A revision snapshot holding the exchanges as cases."""
    out = []
    for index, exchange in enumerate(exchanges):
        out.append(
            {
                "name": exchange.get("name") or f"Case {index + 1}",
                "expect": exchange.get("expect", "valid"),
                "operation": exchange.get("operation"),
                "tags": [],
                "enabled": index not in disabled,
                "exchange": {key: exchange[key] for key in ("protocol", "request", "response") if key in exchange},
                "redactions": [],
            }
        )
    return out


SNAPSHOT = _snapshot(EXCHANGES)
CONTRACT = {
    "slug": "golden",
    "name": "Golden",
    "profile": DATA["profile"],
    "mode": DATA["mode"],
    "ignore": DATA["ignore"],
    "version_policy": "latest-published",
    "project": {"slug": "pets", "deleted": False},
}


def _plan(cases: Any, disabled: int = 0) -> RunPlan:
    policy, policy_out = build_policy(CONTRACT)
    target = {"version_id": None, "version_label": "1.0.0", "spec_ref": SPEC.ref, "spec_sha256": spec_stamp(SPEC)}
    return RunPlan(
        spec=SPEC,
        target=target,
        policy=policy,
        policy_out=policy_out,
        cases=tuple(cases),
        disabled=disabled,
        today=TODAY,
    )


class FakeRunDb:
    """Records what :func:`execute_run` writes, in place of the store."""

    def __init__(self) -> None:
        self.cases: List[Dict[str, Any]] = []
        self.progress: List[int] = []
        self.finished: Dict[str, Any] = {}
        self.failed: List[str] = []


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch) -> FakeRunDb:
    fake = FakeRunDb()

    def record(db: Any, tenant_id: str, run_id: str, rows: List[Dict[str, Any]]) -> int:
        fake.cases.extend(rows)
        fake.progress.append(len(fake.cases))
        return len(fake.cases)

    monkeypatch.setattr("app.contract_run_service.record_run_cases", record)
    monkeypatch.setattr("app.contract_run_service.finish_run", lambda db, t, r, **kw: fake.finished.update(kw))
    monkeypatch.setattr("app.contract_run_service.fail_run", lambda db, t, r, error, **kw: fake.failed.append(error))
    return fake


def _stored_run(fake: FakeRunDb) -> Dict[str, Any]:
    return {
        "number": 7,
        "revision_number": 3,
        "spec_ref": SPEC.ref,
        "version_id": None,
        "version_label": "1.0.0",
        "spec_sha256": spec_stamp(SPEC),
        "profile": DATA["profile"],
        "mode": DATA["mode"],
        "trigger": "manual",
        "state": "complete",
        "verdict": fake.finished["verdict"],
        "counts": fake.finished["counts"],
        "report_extra": fake.finished["report_extra"],
    }


# --------------------------------------------------------------------------------------- runs


def test_a_chunked_run_agrees_with_one_check_of_the_whole_batch(fake_store: FakeRunDb) -> None:
    cases, disabled = select_cases(SNAPSHOT, [])
    execute_run(None, "t", "run", _plan(cases, disabled), chunk_size=2)
    assert fake_store.failed == []
    assert fake_store.progress == [2, 4, 6]  # progress after every chunk
    whole = check_exchanges(
        SPEC,
        [case.exchange for case in cases],
        policy=CheckPolicy(profile=DATA["profile"], ignore=parse_ignore_rules(DATA["ignore"])),
        mode=DATA["mode"],
        today=TODAY,
    )
    entries = [row["entry"] for row in fake_store.cases]
    assert summary_of(entries) == whole["summary"]
    assert fake_store.finished["verdict"] == whole["verdict"]
    assert fake_store.finished["report_extra"]["coverage"] == whole["coverage"]
    assert fake_store.finished["report_extra"]["expiredIgnores"] == whole["expiredIgnores"]
    for entry, expected in zip(entries, whole["exchanges"]):
        assert {k: v for k, v in entry.items() if k not in ("caseIndex", "caseId")} == expected


def test_the_same_revision_and_stamp_give_the_same_verdicts_and_findings() -> None:
    cases, _ = select_cases(SNAPSHOT, [])
    first = check_cases(_plan(cases), cases)
    second = check_cases(_plan(cases), cases)
    assert first == second


def test_disabled_cases_are_counted_not_checked(fake_store: FakeRunDb) -> None:
    cases, disabled = select_cases(_snapshot(EXCHANGES, disabled=(1, 3)), [])
    assert disabled == 2 and len(cases) == len(EXCHANGES) - 2
    assert [case.index for case in cases] == [0, 2, 4, 5] and [case.position for case in cases] == [0, 1, 2, 3]
    execute_run(None, "t", "run", _plan(cases, disabled))
    assert fake_store.finished["counts"]["disabled"] == 2
    assert sum(fake_store.finished["counts"][v] for v in ("passed", "failed", "unchecked")) == 4
    assert [row["entry"]["caseIndex"] for row in fake_store.cases] == [0, 2, 4, 5]


def test_a_run_that_breaks_is_closed_as_error(fake_store: FakeRunDb, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_: Any, **__: Any) -> Any:
        raise RuntimeError("engine exploded")

    monkeypatch.setattr("app.contract_run_service.check_exchanges", boom)
    cases, _ = select_cases(SNAPSHOT, [])
    execute_run(None, "t", "run", _plan(cases))
    assert fake_store.failed == ["The run failed unexpectedly."] and fake_store.finished == {}


def test_overall_verdict() -> None:
    assert overall_verdict({"failed": 1, "passed": 5}) == "failed"
    assert overall_verdict({"passed": 1, "unchecked": 2}) == "passed"
    assert overall_verdict({"unchecked": 2}) == "unchecked" and overall_verdict({}) == "unchecked"


# ----------------------------------------------------------------------------------- selection


def test_select_by_id_or_name_keeps_revision_order() -> None:
    current = [{"id": f"id-{i}", "name": case["name"]} for i, case in enumerate(SNAPSHOT)]
    cases, _ = select_cases(SNAPSHOT, current, [SNAPSHOT[3]["name"], "id-1"])
    assert [case.index for case in cases] == [1, 3]
    assert [case.case_id for case in cases] == ["id-1", "id-3"]


def test_select_refuses_an_unknown_case_or_an_empty_filter() -> None:
    with pytest.raises(RunRefusedError) as exc:
        select_cases(SNAPSHOT, [], ["no such case"])
    assert exc.value.status_code == 422 and exc.value.location == "cases"
    with pytest.raises(RunRefusedError):
        select_cases(SNAPSHOT, [], [])


def test_case_ids_are_only_trusted_when_the_rows_match_the_snapshot() -> None:
    mismatched = [{"id": "x", "name": "something else"}] + [{"id": "y", "name": c["name"]} for c in SNAPSHOT[1:]]
    cases, _ = select_cases(SNAPSHOT, mismatched)
    assert cases[0].case_id is None and cases[1].case_id == "y"
    shorter, _ = select_cases(SNAPSHOT, mismatched[:2])
    assert all(case.case_id is None for case in shorter)


# ---------------------------------------------------------------------------------- the target


def test_the_target_follows_the_policy_or_the_override() -> None:
    seen: List[str] = []

    def loader(ref: str, **_: Any) -> CheckSpec:
        seen.append(ref)
        return CheckSpec(ref=ref, document=SPEC.document, coordinates={"revisionId": "rev", "versionLabel": "2.0.0"})

    spec, target = resolve_target(CONTRACT, "t", None, loader=loader)
    assert seen == ["project/pets/latest-published"]
    assert target["version_id"] == "rev" and target["version_label"] == "2.0.0"
    assert target["spec_sha256"] == spec_stamp(spec) and len(target["spec_sha256"]) == 64
    resolve_target(CONTRACT, "t", None, version=" 3.1.0 ", loader=loader)
    assert seen[-1] == "project/pets/3.1.0"


def test_the_stamp_is_the_rendered_hash_when_there_is_one() -> None:
    stamped = CheckSpec(ref="x", document={}, coordinates={"sha256": "A" * 64})
    assert spec_stamp(stamped) == "a" * 64
    assert spec_stamp(CheckSpec(ref="x", document={"a": 1})) == spec_stamp(CheckSpec(ref="y", document={"a": 1}))


def test_a_deleted_project_or_an_unreadable_version_refuses_the_run() -> None:
    with pytest.raises(RunRefusedError) as exc:
        resolve_target({**CONTRACT, "project": {"slug": "pets", "deleted": True}}, "t", None)
    assert exc.value.status_code == 409

    def missing(ref: str, **_: Any) -> CheckSpec:
        raise CheckError(404, "contracts-check-reference-not-found", "no such version")

    with pytest.raises(CheckError):
        resolve_target(CONTRACT, "t", None, loader=missing)


def test_a_profile_override_and_bad_ignore_rules() -> None:
    policy, stored = build_policy(CONTRACT, profile="strict")
    assert policy.profile == "strict" and stored["profile"] == "strict" and stored["ignore"] == DATA["ignore"]
    with pytest.raises(RunRefusedError) as exc:
        build_policy({**CONTRACT, "ignore": [{"code": "x"}]})
    assert exc.value.location == "ignore"


# ------------------------------------------------------------------------------------- exports


def _golden_report(fake: FakeRunDb) -> Dict[str, Any]:
    cases, disabled = select_cases(SNAPSHOT, [])
    execute_run(None, "t", "run", _plan(cases, disabled), chunk_size=4)
    return run_report(CONTRACT, _stored_run(fake), fake.cases)


@pytest.mark.parametrize(
    ("name", "render"),
    [
        ("run.json", lambda report: json.dumps(report, indent=2, ensure_ascii=False) + "\n"),
        ("run.junit.xml", lambda report: render_junit(report) + "\n"),
        ("run.md", render_markdown),
        ("run.sarif.json", lambda report: render_sarif(report) + "\n"),
    ],
)
def test_exports_match_goldens(fake_store: FakeRunDb, name: str, render: Any) -> None:
    text = render(_golden_report(fake_store))
    path = GOLDEN / name
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text, f"{name} drifted; regenerate with UPDATE_CONTRACT_RUN_GOLDENS=1"


def test_the_report_names_the_run_revision_and_stamp(fake_store: FakeRunDb) -> None:
    report = _golden_report(fake_store)
    assert report["run"] == {"number": 7, "revision": 3, "trigger": "manual", "counts": fake_store.finished["counts"]}
    assert report["spec"]["sha256"] == spec_stamp(SPEC) and report["spec"]["versionLabel"] == "1.0.0"
    assert report["contract"] == {"slug": "golden", "name": "Golden"}
