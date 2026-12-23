#!/usr/bin/env python3
"""Guard for `.github/workflows/` (RCC-11, #7676).

The repository is public and its runners are self-hosted, so a workflow file is part of the
attack surface. This script fails when a workflow:

* has no top-level ``permissions:`` block, or grants a write permission there (a write
  permission belongs on the one job that needs it);
* has a job without ``timeout-minutes``;
* uses an action that is not pinned to a full commit SHA (``owner/repo@<40 hex>  # v1``);
* puts untrusted event data (``github.event.*``, ``github.head_ref``, ``github.ref_name``,
  ``inputs.*``) inline in a ``run:`` script instead of passing it through ``env:``;
* triggers on ``push`` or ``pull_request`` and has no top-level ``concurrency:`` rule (a reusable
  workflow with no ``push`` / ``pull_request`` trigger is exempt: its caller has the rule);
* triggers on ``pull_request_target``;
* triggers on ``pull_request`` and has a job on a persistent self-hosted runner (a
  ``self-hosted`` label without ``ephemeral``), unless that job is listed in the baseline.

The baseline (``.github/workflow-guard-baseline.json``) lists the jobs that ran pull-request
code on persistent runners when the guard was added. It can only shrink: a new job is refused,
and an entry that no longer applies must be removed.

Usage::

    uv run --no-project --with pyyaml python scripts/check_workflows.py
    uv run --no-project --with pyyaml python scripts/check_workflows.py --update-baseline

Exit status: 0 when every workflow passes, 1 when there are findings, 2 on a usage error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORKFLOWS = ROOT / ".github" / "workflows"
DEFAULT_BASELINE = ROOT / ".github" / "workflow-guard-baseline.json"

# Events that start a build per commit: such a workflow needs a `concurrency:` rule (#8131).
CONCURRENCY_TRIGGERS = {"push", "pull_request"}
# `owner/repo[/path]@<40 hex>`: a tag or branch can be moved, a commit SHA cannot.
PINNED_ACTION = re.compile(r"^[\w.-]+/[\w.-]+(/[^@]+)?@[0-9a-f]{40}$")
# `docker://image@sha256:<64 hex>`: the same rule for a container action.
PINNED_DOCKER = re.compile(r"^docker://[^@]+@sha256:[0-9a-f]{64}$")
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
# Values whoever opens a pull request, pushes a branch or dispatches a run can choose.
UNTRUSTED_CONTEXT = re.compile(r"\bgithub\.event\b|\bgithub\.head_ref\b|\bgithub\.ref_name\b|\binputs\.")
# `github.event_name == 'push'`: a job whose `if:` requires another event than a pull request
# never runs pull-request code.
EVENT_NAME_IS = re.compile(r"github\.event_name\s*==\s*'([\w-]+)'")


def _triggers(workflow: dict[Any, Any]) -> set[str]:
    """Return the event names a workflow triggers on.

    Args:
        workflow: The parsed workflow document.

    Returns:
        The set of event names. PyYAML reads the bare key ``on`` as the boolean ``True``
        (YAML 1.1), so both spellings are looked up.
    """
    on = workflow.get("on", workflow.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return {str(event) for event in on}
    if isinstance(on, dict):
        return {str(event) for event in on}
    return set()


def _runner_labels(runs_on: Any) -> list[str] | None:
    """Return a job's runner labels.

    Args:
        runs_on: The job's ``runs-on`` value: a label, a list of labels, or a
            ``{group, labels}`` mapping.

    Returns:
        The labels, lower-cased; ``None`` when they cannot be read statically (an
        expression, or a runner group with no labels).
    """
    if isinstance(runs_on, dict):
        runs_on = runs_on.get("labels")
    if isinstance(runs_on, str):
        runs_on = [runs_on]
    if not isinstance(runs_on, list) or not runs_on:
        return None
    labels = [str(label).strip().lower() for label in runs_on]
    if any("${{" in label for label in labels):
        return None
    return labels


def _never_runs_for_pull_request(job: dict[str, Any]) -> bool:
    """Tell whether a job's ``if:`` keeps it from running for a pull request.

    Args:
        job: The parsed job.

    Returns:
        ``True`` when every ``||`` alternative of the condition requires
        ``github.event_name == '<event>'`` for an event other than a pull request (for
        example ``github.event_name == 'push' && github.ref == 'refs/heads/main'``).
        Anything else, including no condition, counts as able to run for a pull request.
    """
    condition = str(job.get("if", "")).strip()
    if not condition:
        return False
    for alternative in condition.split("||"):
        events = EVENT_NAME_IS.findall(alternative)
        if not events or any(event.startswith("pull_request") for event in events):
            return False
    return True


def _check_permissions(workflow: dict[Any, Any]) -> list[str]:
    """Check the workflow's top-level ``permissions:`` block.

    Args:
        workflow: The parsed workflow document.

    Returns:
        Findings: the block is missing, is not a mapping (``write-all`` / ``read-all``), or
        grants a write permission to every job.
    """
    if "permissions" not in workflow:
        return ["no top-level `permissions:` block (add `permissions: {contents: read}`)"]
    permissions = workflow["permissions"]
    if not isinstance(permissions, dict):
        return [f"top-level `permissions: {permissions}` must be a mapping of scopes"]
    return [
        f"top-level permission `{scope}: write` (grant it on the job that needs it)"
        for scope, level in permissions.items()
        if level == "write"
    ]


def _check_concurrency(workflow: dict[Any, Any], triggers: set[str]) -> list[str]:
    """Check that a ``push`` / ``pull_request`` workflow has a top-level ``concurrency:`` rule.

    Args:
        workflow: The parsed workflow document.
        triggers: The workflow's event names.

    Returns:
        A finding when the workflow is started by ``push`` or ``pull_request`` and has no
        ``concurrency:`` rule. A workflow that only another workflow calls (``workflow_call``,
        no ``push`` or ``pull_request`` trigger of its own) is exempt: its caller has the rule
        (#8131). One that also starts on a pull request needs its own, with a group that
        differs from the caller's.
    """
    if not triggers & CONCURRENCY_TRIGGERS:
        return []
    if "concurrency" in workflow:
        return []
    return [
        "no top-level `concurrency:` rule (outdated builds pile up; add "
        "`group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}` and "
        "`cancel-in-progress: ${{ github.event_name == 'pull_request' }}`, or a different rule with a comment saying why)"
    ]


def _check_uses(where: str, uses: Any) -> list[str]:
    """Check that one ``uses:`` reference is pinned.

    Args:
        where: What holds the reference, for the message (``job 'build'``).
        uses: The ``uses:`` value.

    Returns:
        A finding when the reference is a remote action or reusable workflow that is not
        pinned to a commit SHA (or a container not pinned to a digest). A local reference
        (``./path``) is part of the checked-out commit and passes.
    """
    if not isinstance(uses, str) or uses.startswith("./"):
        return []
    if PINNED_ACTION.match(uses) or PINNED_DOCKER.match(uses):
        return []
    return [f"{where}: `uses: {uses}` is not pinned to a commit SHA"]


def _check_run(where: str, script: Any) -> list[str]:
    """Check that a ``run:`` script interpolates no untrusted event data.

    Args:
        where: What holds the script, for the message.
        script: The ``run:`` value.

    Returns:
        One finding per expression that expands event data into the shell text.
    """
    if not isinstance(script, str):
        return []
    return [
        f"{where}: `${{{{{expression}}}}}` is inline in `run:` (pass it through `env:`)"
        for expression in EXPRESSION.findall(script)
        if UNTRUSTED_CONTEXT.search(expression)
    ]


def check_workflow(name: str, workflow: Any, baseline: set[str]) -> tuple[list[str], set[str]]:
    """Check one workflow document.

    Args:
        name: The workflow's file name, used in baseline keys (``apiome-cli.yml``).
        workflow: The parsed YAML document.
        baseline: Baseline keys (``<file>:<job>``) of jobs allowed to run pull-request code
            on a persistent self-hosted runner.

    Returns:
        ``(findings, persistent)``: the findings, and the baseline keys of every job in this
        workflow that runs pull-request code on a persistent self-hosted runner (whether or
        not the baseline allows it).
    """
    if not isinstance(workflow, dict):
        return ["not a YAML mapping"], set()

    findings = _check_permissions(workflow)
    triggers = _triggers(workflow)
    if "pull_request_target" in triggers:
        findings.append("triggers on `pull_request_target` (it runs with secrets and a write token)")
    runs_pr_code = bool(triggers & {"pull_request", "pull_request_target"})
    findings += _check_concurrency(workflow, triggers)

    persistent: set[str] = set()
    jobs = workflow.get("jobs")
    for job_id, job in (jobs if isinstance(jobs, dict) else {}).items():
        where = f"job '{job_id}'"
        if not isinstance(job, dict):
            findings.append(f"{where}: not a YAML mapping")
            continue

        if "uses" in job:
            # A reusable workflow: its own jobs carry the runner and the timeout.
            findings += _check_uses(where, job["uses"])
            continue

        if "timeout-minutes" not in job:
            findings.append(f"{where}: no `timeout-minutes`")

        steps = job.get("steps")
        for index, step in enumerate(steps if isinstance(steps, list) else [], start=1):
            if not isinstance(step, dict):
                continue
            step_where = f"{where}, step {index} ({step.get('name', step.get('uses', 'run'))})"
            findings += _check_uses(step_where, step.get("uses"))
            findings += _check_run(step_where, step.get("run"))

        if runs_pr_code and not _never_runs_for_pull_request(job):
            labels = _runner_labels(job.get("runs-on"))
            key = f"{name}:{job_id}"
            if labels is None:
                findings.append(f"{where}: `runs-on` cannot be read statically in a pull-request workflow")
            elif "self-hosted" in labels and "ephemeral" not in labels:
                persistent.add(key)
                if key not in baseline:
                    findings.append(
                        f"{where}: runs pull-request code on a persistent self-hosted runner "
                        "(use a GitHub-hosted runner or `[self-hosted, ephemeral]`)"
                    )
    return findings, persistent


def check_directory(workflows: Path, baseline: set[str]) -> tuple[list[str], set[str]]:
    """Check every workflow file in a directory.

    Args:
        workflows: The directory holding ``*.yml`` / ``*.yaml`` workflow files.
        baseline: The allowed baseline keys (see :func:`check_workflow`).

    Returns:
        ``(findings, persistent)``: every finding prefixed with its file name, including
        stale baseline entries, and the baseline keys found across all workflows.
    """
    findings: list[str] = []
    persistent: set[str] = set()
    for path in sorted([*workflows.glob("*.yml"), *workflows.glob("*.yaml")]):
        try:
            document = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            findings.append(f"{path.name}: invalid YAML: {error}")
            continue
        file_findings, file_persistent = check_workflow(path.name, document, baseline)
        findings += [f"{path.name}: {finding}" for finding in file_findings]
        persistent |= file_persistent
    findings += [
        f"baseline: `{key}` no longer runs pull-request code on a persistent runner "
        "(remove it, or run with --update-baseline)"
        for key in sorted(baseline - persistent)
    ]
    return findings, persistent


def load_baseline(path: Path) -> set[str]:
    """Read the baseline file.

    Args:
        path: The baseline JSON file; a missing file is an empty baseline.

    Returns:
        The baseline keys (``<file>:<job>``).
    """
    if not path.exists():
        return set()
    return set(json.loads(path.read_text(encoding="utf-8"))["persistent_pull_request_jobs"])


def write_baseline(path: Path, keys: set[str]) -> None:
    """Write the baseline file.

    Args:
        path: The baseline JSON file to write.
        keys: The baseline keys to record.
    """
    document = {
        "_comment": (
            "Jobs that run pull-request code on a persistent self-hosted runner (#7676). "
            "This list only shrinks: move a job to a GitHub-hosted or ephemeral runner, then "
            "remove it here. scripts/check_workflows.py refuses any job not listed."
        ),
        "persistent_pull_request_jobs": sorted(keys),
    }
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Run the guard from the command line.

    Args:
        argv: Command-line arguments (default ``sys.argv[1:]``).

    Returns:
        The process exit status: 0 clean, 1 findings.
    """
    parser = argparse.ArgumentParser(description="Guard for .github/workflows/ (#7676).")
    parser.add_argument("--workflows", type=Path, default=DEFAULT_WORKFLOWS, help="workflow directory")
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE, help="baseline JSON file")
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="drop baseline entries that no longer apply (never adds one)",
    )
    args = parser.parse_args(argv)

    baseline = load_baseline(args.baseline)
    if args.update_baseline:
        _, persistent = check_directory(args.workflows, baseline)
        baseline &= persistent
        write_baseline(args.baseline, baseline)

    findings, _ = check_directory(args.workflows, baseline)
    for finding in findings:
        print(f"::error title=Workflow guard::{finding}")
    if findings:
        print(f"{len(findings)} finding(s) in {args.workflows}", file=sys.stderr)
        return 1
    print(f"Workflows in {args.workflows} pass the guard.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
