"""The workflow guard (RCC-11, #7676): ``scripts/check_workflows.py``.

Each rule is exercised against small workflow documents, the baseline against scratch
directories, and the repository's own workflows against the committed baseline.

Run with:
``uv run --no-project --with pyyaml python -m unittest scripts/tests/test_check_workflows.py``.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_workflows as guard  # noqa: E402  (path set up above)

SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"

CONCURRENCY = """concurrency:
  group: ${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: false
"""

CLEAN = f"""
on:
  push:
    branches: [ main ]
permissions:
  contents: read
{CONCURRENCY}jobs:
  build:
    runs-on: self-hosted
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@{SHA} # v7
      - run: echo ok
"""


def check(text: str, baseline: set[str] | None = None, name: str = "wf.yml") -> tuple[list[str], set[str]]:
    """Run the guard over one workflow given as YAML text."""
    return guard.check_workflow(name, yaml.safe_load(text), baseline or set())


class RulesTest(unittest.TestCase):
    """One workflow document at a time."""

    def assert_one(self, findings: list[str], fragment: str) -> None:
        """Assert there is exactly one finding and it contains ``fragment``."""
        self.assertEqual(len(findings), 1, findings)
        self.assertIn(fragment, findings[0])

    def test_clean_workflow_passes(self) -> None:
        self.assertEqual(check(CLEAN), ([], set()))

    def test_not_a_mapping(self) -> None:
        self.assert_one(guard.check_workflow("wf.yml", ["a"], set())[0], "not a YAML mapping")

    def test_missing_permissions(self) -> None:
        findings, _ = check(CLEAN.replace("permissions:\n  contents: read\n", ""))
        self.assert_one(findings, "no top-level `permissions:`")

    def test_empty_permissions_block_passes(self) -> None:
        findings, _ = check(CLEAN.replace("permissions:\n  contents: read\n", "permissions: {}\n"))
        self.assertEqual(findings, [])

    def test_write_all_permissions(self) -> None:
        findings, _ = check(CLEAN.replace("permissions:\n  contents: read\n", "permissions: write-all\n"))
        self.assert_one(findings, "must be a mapping")

    def test_top_level_write_permission(self) -> None:
        findings, _ = check(CLEAN.replace("contents: read", "contents: write"))
        self.assert_one(findings, "`contents: write`")

    def test_job_level_write_permission_passes(self) -> None:
        text = CLEAN.replace("    timeout-minutes: 10\n", "    timeout-minutes: 10\n    permissions:\n      contents: write\n")
        self.assertEqual(check(text)[0], [])

    def test_missing_timeout(self) -> None:
        findings, _ = check(CLEAN.replace("    timeout-minutes: 10\n", ""))
        self.assert_one(findings, "job 'build': no `timeout-minutes`")

    def test_unpinned_actions(self) -> None:
        for ref in ("actions/checkout@v7", "actions/checkout@main", f"actions/checkout@{SHA[:12]}", "actions/checkout"):
            with self.subTest(ref=ref):
                findings, _ = check(CLEAN.replace(f"actions/checkout@{SHA}", ref))
                self.assert_one(findings, "not pinned to a commit SHA")

    def test_pinned_and_local_references_pass(self) -> None:
        for ref in (
            f"actions/cache/restore@{SHA}",
            "./contract-action",
            "docker://alpine@sha256:" + "a" * 64,
        ):
            with self.subTest(ref=ref):
                self.assertEqual(check(CLEAN.replace(f"actions/checkout@{SHA}", ref))[0], [])

    def test_unpinned_docker_action(self) -> None:
        findings, _ = check(CLEAN.replace(f"actions/checkout@{SHA}", "docker://alpine:3"))
        self.assert_one(findings, "not pinned")

    def test_reusable_workflow_must_be_pinned_and_needs_no_timeout(self) -> None:
        text = """
on: push
concurrency: {group: g}
permissions: {}
jobs:
  call:
    uses: octo/repo/.github/workflows/build.yml@v1
  local:
    uses: ./.github/workflows/build.yml
"""
        self.assert_one(check(text)[0], "job 'call': `uses: octo/repo/.github/workflows/build.yml@v1`")

    def test_event_data_inline_in_run(self) -> None:
        for expression in (
            "github.event.pull_request.title",
            "github.event.inputs.clients || 'cli'",
            "github.head_ref",
            "github.ref_name",
            "inputs.update && '--update' || ''",
        ):
            with self.subTest(expression=expression):
                findings, _ = check(CLEAN.replace("run: echo ok", f'run: echo "${{{{ {expression} }}}}"'))
                self.assert_one(findings, "is inline in `run:`")

    def test_event_data_through_env_passes(self) -> None:
        text = CLEAN.replace(
            "      - run: echo ok\n",
            '      - env:\n          TITLE: ${{ github.event.pull_request.title }}\n        run: echo "$TITLE ${{ github.sha }} ${{ steps.a.outputs.b }}"\n',
        )
        self.assertEqual(check(text)[0], [])

    def test_missing_concurrency_is_refused(self) -> None:
        bare = CLEAN.replace(CONCURRENCY, "")
        self.assertNotIn("concurrency", bare)
        for on in ("on:\n  push:\n    branches: [ main ]\n", "on:\n  pull_request:\n", "on: [push, workflow_dispatch]\n"):
            with self.subTest(on=on):
                text = bare.replace("on:\n  push:\n    branches: [ main ]\n", on).replace("self-hosted", "ubuntu-latest")
                self.assert_one(check(text)[0], "no top-level `concurrency:` rule")

    def test_concurrency_rule_passes_and_other_triggers_need_none(self) -> None:
        self.assertEqual(check(CLEAN)[0], [])
        scheduled = CLEAN.replace("  push:\n    branches: [ main ]\n", "  schedule:\n    - cron: '0 6 * * 1'\n")
        scheduled = scheduled.replace(CONCURRENCY, "")
        self.assertEqual(check(scheduled)[0], [])

    def test_called_only_workflow_needs_no_concurrency(self) -> None:
        text = CLEAN.replace(CONCURRENCY, "")
        text = text.replace("  push:\n    branches: [ main ]\n", "  workflow_call:\n  workflow_dispatch:\n").replace("self-hosted", "ubuntu-latest")
        self.assertEqual(check(text)[0], [])

    def test_reusable_workflow_that_runs_on_pull_requests_needs_concurrency(self) -> None:
        text = CLEAN.replace(CONCURRENCY, "")
        text = text.replace("  push:\n    branches: [ main ]\n", "  pull_request:\n  workflow_call:\n").replace("self-hosted", "ubuntu-latest")
        self.assert_one(check(text)[0], "no top-level `concurrency:` rule")

    def test_pull_request_target_is_refused(self) -> None:
        findings, _ = check(CLEAN.replace("  push:\n    branches: [ main ]\n", "  pull_request_target:\n").replace("self-hosted", "ubuntu-latest"))
        self.assert_one(findings, "pull_request_target")


class RunnerRuleTest(unittest.TestCase):
    """Pull-request code on persistent self-hosted runners."""

    PR = CLEAN.replace("  push:\n    branches: [ main ]\n", "  pull_request:\n")

    def test_persistent_runner_is_refused(self) -> None:
        for runs_on in ("self-hosted", "[self-hosted, high-memory]", "{ group: ci, labels: [Self-Hosted] }"):
            with self.subTest(runs_on=runs_on):
                findings, persistent = check(self.PR.replace("runs-on: self-hosted", f"runs-on: {runs_on}"))
                self.assertEqual(len(findings), 1, findings)
                self.assertIn("persistent self-hosted runner", findings[0])
                self.assertEqual(persistent, {"wf.yml:build"})

    def test_trigger_spellings(self) -> None:
        for on in ("on: pull_request", "on: [push, pull_request]"):
            with self.subTest(on=on):
                text = self.PR.replace("on:\n  pull_request:\n", on + "\n")
                self.assertEqual(check(text)[1], {"wf.yml:build"})

    def test_baselined_job_passes_but_is_reported(self) -> None:
        findings, persistent = check(self.PR, baseline={"wf.yml:build"})
        self.assertEqual(findings, [])
        self.assertEqual(persistent, {"wf.yml:build"})

    def test_hosted_and_ephemeral_runners_pass(self) -> None:
        for runs_on in ("ubuntu-latest", "[self-hosted, ephemeral]", "{ group: pr, labels: [self-hosted, ephemeral] }"):
            with self.subTest(runs_on=runs_on):
                self.assertEqual(check(self.PR.replace("runs-on: self-hosted", f"runs-on: {runs_on}")), ([], set()))

    def test_unreadable_runner_is_refused(self) -> None:
        for runs_on in ("${{ vars.RUNNER }}", "{ group: ci }"):
            with self.subTest(runs_on=runs_on):
                findings, persistent = check(self.PR.replace("runs-on: self-hosted", f"runs-on: {runs_on}"))
                self.assertEqual(len(findings), 1, findings)
                self.assertIn("cannot be read statically", findings[0])
                self.assertEqual(persistent, set())

    def test_push_workflow_may_use_persistent_runner(self) -> None:
        self.assertEqual(check(CLEAN), ([], set()))

    def test_jobs_that_never_run_for_a_pull_request_are_exempt(self) -> None:
        for condition in (
            "github.event_name == 'push'",
            "github.event_name == 'push' && github.ref == 'refs/heads/main'",
            "github.event_name == 'release' || github.event_name == 'workflow_dispatch'",
            "${{ github.event_name == 'push' }}",
        ):
            with self.subTest(condition=condition):
                text = self.PR.replace("    timeout-minutes: 10\n", f'    timeout-minutes: 10\n    if: "{condition}"\n')
                self.assertEqual(check(text), ([], set()))

    def test_jobs_that_may_run_for_a_pull_request_are_not_exempt(self) -> None:
        for condition in (
            "github.event_name == 'pull_request'",
            "github.event_name == 'push' || github.actor == 'someone'",
            "github.event_name == 'push' || github.event_name == 'pull_request'",
            "github.event_name != 'push'",
            "always()",
        ):
            with self.subTest(condition=condition):
                text = self.PR.replace("    timeout-minutes: 10\n", f'    timeout-minutes: 10\n    if: "{condition}"\n')
                self.assertEqual(check(text)[1], {"wf.yml:build"})


class DirectoryTest(unittest.TestCase):
    """The command line over scratch directories, and over the repository."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="workflow-guard-"))
        self.addCleanup(shutil.rmtree, self.dir)
        self.workflows = self.dir / "workflows"
        self.workflows.mkdir()
        self.baseline = self.dir / "baseline.json"

    def run_main(self, *extra: str) -> tuple[int, str]:
        """Run the guard's ``main`` and return ``(exit status, stdout)``."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            status = guard.main(["--workflows", str(self.workflows), "--baseline", str(self.baseline), *extra])
        return status, out.getvalue()

    def test_clean_directory(self) -> None:
        (self.workflows / "a.yml").write_text(CLEAN)
        (self.workflows / "b.yaml").write_text(CLEAN)
        status, out = self.run_main()
        self.assertEqual(status, 0, out)

    def test_findings_name_the_file(self) -> None:
        (self.workflows / "a.yml").write_text(CLEAN.replace("    timeout-minutes: 10\n", ""))
        status, out = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("::error title=Workflow guard::a.yml: job 'build': no `timeout-minutes`", out)

    def test_invalid_yaml(self) -> None:
        (self.workflows / "a.yml").write_text("on: [push\n")
        status, out = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("a.yml: invalid YAML", out)

    def test_stale_baseline_entry_fails_and_update_removes_it(self) -> None:
        (self.workflows / "a.yml").write_text(RunnerRuleTest.PR)
        guard.write_baseline(self.baseline, {"a.yml:build", "a.yml:gone"})
        status, out = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("baseline: `a.yml:gone` no longer runs", out)

        status, out = self.run_main("--update-baseline")
        self.assertEqual(status, 0, out)
        self.assertEqual(guard.load_baseline(self.baseline), {"a.yml:build"})

    def test_update_baseline_never_adds_a_job(self) -> None:
        (self.workflows / "a.yml").write_text(RunnerRuleTest.PR)
        status, out = self.run_main("--update-baseline")
        self.assertEqual(status, 1)
        self.assertIn("persistent self-hosted runner", out)
        self.assertEqual(json.loads(self.baseline.read_text())["persistent_pull_request_jobs"], [])

    def test_repository_workflows_pass(self) -> None:
        findings, _ = guard.check_directory(guard.DEFAULT_WORKFLOWS, guard.load_baseline(guard.DEFAULT_BASELINE))
        self.assertEqual(findings, [])

    def test_guard_workflow_runs_on_a_github_hosted_runner(self) -> None:
        document = yaml.safe_load((guard.DEFAULT_WORKFLOWS / "workflow-guard.yml").read_text())
        self.assertEqual(document["jobs"]["guard"]["runs-on"], "ubuntu-latest")


if __name__ == "__main__":
    unittest.main()
