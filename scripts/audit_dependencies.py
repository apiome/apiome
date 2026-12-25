#!/usr/bin/env python3
"""Audit the locked production dependencies for known advisories (REL-4, #8084).

Fails on every high or critical advisory in a version Apiome locks, unless the allowlist
(``.github/dependency-allowlist.toml``) accepts it, with a reason and an expiry date:

* **npm**: ``yarn npm audit`` over ``yarn.lock``, every workspace, without ``devDependencies``.
  (``npm audit`` reads only ``package-lock.json``, which this repository does not use.)
* **Python**: ``pip-audit`` over what each ``uv.lock`` installs without its ``dev`` group.
  pip-audit reports no severity, so it is looked up at OSV by the advisory's GitHub id. An
  advisory with no severity counts as high: it is looked at, not passed over.

An allowlist entry past its expiry date fails the audit, whether or not its advisory is still
reported. An entry the audit no longer needs is a warning: remove it.

Usage, from the repository root, with Yarn 4 (through Corepack) and uv installed::

    uv run --no-project --python 3.12 python scripts/audit_dependencies.py

Exit status: 0 when nothing is open, 1 when there are findings, 2 when an audit could not run or the
allowlist cannot be read.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = ROOT / ".github" / "dependency-allowlist.toml"

# The packages with a uv.lock.
PYTHON_PROJECTS = ("apiome-cli", "apiome-mcp", "apiome-mock", "apiome-rest")
PIP_AUDIT = "pip-audit==2.10.0"
OSV_URL = "https://api.osv.dev/v1/vulns/"

ECOSYSTEMS = ("npm", "python")
# The severities that pass. Anything else, an unknown one included, fails.
PASSING_SEVERITIES = {"info", "low", "moderate", "medium"}
# The furthest ahead an entry may expire, so that accepting an advisory is never forever.
MAX_ACCEPTED_DAYS = 180


class AuditError(Exception):
    """An audit could not run, or the allowlist cannot be read: there is no result to trust."""


@dataclass(frozen=True)
class Advisory:
    """One advisory against one locked package.

    Attributes:
        ecosystem: ``npm`` or ``python``.
        package: The package's name.
        id: The GitHub advisory id (``GHSA-…``) when there is one, else the source's own id.
        severity: The severity in lower case; ``unknown`` when none is published.
        detail: Locked version, title or fixed versions, for the message.
    """

    ecosystem: str
    package: str
    id: str
    severity: str
    detail: str

    @property
    def key(self) -> tuple[str, str, str]:
        """What an allowlist entry is matched on."""
        return (self.ecosystem, self.package, self.id)


def load_allowlist(path: Path) -> dict[tuple[str, str, str], date]:
    """Read the allowlist.

    Args:
        path: The TOML file with its ``[[accepted]]`` entries.

    Returns:
        The expiry date of each accepted ``(ecosystem, package, advisory id)``.

    Raises:
        AuditError: The file is not TOML, or an entry lacks a field or has a wrong one.
    """
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise AuditError(f"{path.name}: {error}") from error
    if set(document) - {"accepted"}:
        raise AuditError(f"{path.name}: only [[accepted]] entries are allowed")

    accepted: dict[tuple[str, str, str], date] = {}
    for number, entry in enumerate(document.get("accepted", []), start=1):
        where = f"{path.name}: entry {number} ({entry.get('package', 'no package')})"
        ids = entry.get("advisories")
        if entry.get("ecosystem") not in ECOSYSTEMS:
            raise AuditError(f"{where}: `ecosystem` must be one of {', '.join(ECOSYSTEMS)}")
        if not isinstance(entry.get("package"), str) or not entry["package"]:
            raise AuditError(f"{where}: `package` is missing")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
            raise AuditError(f"{where}: `advisories` must list at least one advisory id")
        if type(entry.get("expires")) is not date:
            raise AuditError(f"{where}: `expires` must be a date such as 2027-03-31, without quotes")
        if not isinstance(entry.get("reason"), str) or not entry["reason"].strip():
            raise AuditError(f"{where}: `reason` is missing")
        for advisory_id in ids:
            key = (entry["ecosystem"], entry["package"], advisory_id)
            if key in accepted:
                raise AuditError(f"{where}: {advisory_id} is listed twice")
            accepted[key] = entry["expires"]
    return accepted


def evaluate(
    advisories: list[Advisory], accepted: dict[tuple[str, str, str], date], today: date
) -> tuple[list[str], list[str]]:
    """Compare what the audits report with what the allowlist accepts.

    Args:
        advisories: Every advisory reported, of any severity.
        accepted: The allowlist, from :func:`load_allowlist`.
        today: The date the expiry dates are compared with.

    Returns:
        ``(errors, warnings)``: open high or critical advisories, expired entries and entries that
        expire too far ahead; then the entries the audits no longer need.
    """
    failing = {a.key: a for a in advisories if a.severity not in PASSING_SEVERITIES}
    errors = [
        f"{a.package} ({a.ecosystem}): {a.severity} advisory {a.id}: {a.detail}"
        for key, a in sorted(failing.items())
        if key not in accepted
    ]
    warnings = []
    for key, expires in sorted(accepted.items()):
        ecosystem, package, advisory_id = key
        name = f"allowlist: {package} ({ecosystem}) {advisory_id}"
        if expires < today:
            errors.append(f"{name} expired on {expires}: upgrade the package, or review the reason and renew the date")
        elif expires > today + timedelta(days=MAX_ACCEPTED_DAYS):
            errors.append(f"{name} expires on {expires}, more than {MAX_ACCEPTED_DAYS} days ahead")
        if key not in failing:
            warnings.append(f"{name} is no longer needed: remove it")
    return errors, warnings


def parse_yarn_audit(output: str) -> list[Advisory]:
    """Read ``yarn npm audit --json``: one JSON object per line.

    Args:
        output: The command's standard output.

    Returns:
        The advisories; deprecation notices, which have no advisory URL, are left out.

    Raises:
        AuditError: A line is not an audit record.
    """
    advisories = []
    for line in filter(None, map(str.strip, output.splitlines())):
        try:
            record = json.loads(line)
            package, fields = record["value"], record["children"]
            url = fields.get("URL")
            if not url:
                continue
            advisories.append(
                Advisory(
                    "npm",
                    package,
                    url.rstrip("/").rsplit("/", 1)[-1],
                    str(fields.get("Severity") or "unknown").lower(),
                    f"{', '.join(fields['Tree Versions'])} locked, affected {fields['Vulnerable Versions']}: "
                    f"{fields['Issue']} ({url})",
                )
            )
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise AuditError(f"yarn npm audit printed something unexpected: {line[:200]}") from error
    return advisories


def parse_pip_audit(output: str, project: str, severity_of: Callable[[str], str]) -> list[Advisory]:
    """Read ``pip-audit --format json``.

    Args:
        output: The command's standard output.
        project: The project audited, for the message.
        severity_of: Returns the severity of an advisory id.

    Returns:
        The advisories.

    Raises:
        AuditError: The output is not a pip-audit report, or a package was skipped.
    """
    try:
        dependencies = json.loads(output)["dependencies"]
    except (ValueError, KeyError, TypeError) as error:
        raise AuditError(f"pip-audit printed no report for {project}") from error
    advisories = []
    for dependency in dependencies:
        if "skip_reason" in dependency:
            raise AuditError(f"pip-audit skipped {dependency['name']} in {project}: {dependency['skip_reason']}")
        for vulnerability in dependency["vulns"]:
            ids = [vulnerability["id"], *vulnerability["aliases"]]
            advisory_id = next((i for i in ids if i.startswith("GHSA-")), ids[0])
            fixed = ", ".join(vulnerability["fix_versions"]) or "no release yet"
            advisories.append(
                Advisory(
                    "python",
                    dependency["name"],
                    advisory_id,
                    severity_of(advisory_id),
                    f"{dependency['version']} locked in {project}, fixed in {fixed}",
                )
            )
    return advisories


def osv_severity(advisory_id: str) -> str:
    """Look an advisory's severity up at OSV.

    Args:
        advisory_id: The advisory's id; only GitHub's (``GHSA-…``) carry a severity word.

    Returns:
        The severity in lower case, or ``unknown`` when none is published.

    Raises:
        AuditError: OSV could not be reached.
    """
    try:
        with urllib.request.urlopen(OSV_URL + advisory_id, timeout=30) as response:
            record: dict[str, Any] = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return "unknown"
        raise AuditError(f"OSV answered {error.code} for {advisory_id}") from error
    except (OSError, ValueError) as error:
        raise AuditError(f"OSV could not be read for {advisory_id}: {error}") from error
    return str(record.get("database_specific", {}).get("severity") or "unknown").lower()


def run_audit(command: list[str]) -> str:
    """Run an audit command from the repository root.

    Both tools exit 1 for "advisories found" and for some failures; a failure prints no report.

    Args:
        command: The command and its arguments.

    Returns:
        Its standard output.

    Raises:
        AuditError: The command is missing, or it failed without a report.
    """
    try:
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    except OSError as error:
        raise AuditError(f"`{command[0]}` could not be started: {error}") from error
    if done.returncode not in (0, 1) or (done.returncode == 1 and not done.stdout.strip()):
        raise AuditError(f"`{' '.join(command)}` failed ({done.returncode}):\n{(done.stderr or done.stdout)[-2000:]}")
    return done.stdout


def audit_npm() -> list[Advisory]:
    """Audit every workspace's production dependencies in ``yarn.lock``."""
    return parse_yarn_audit(
        run_audit(["yarn", "npm", "audit", "--all", "--recursive", "--environment", "production", "--json"])
    )


def audit_python(project: str) -> list[Advisory]:
    """Audit what one project's ``uv.lock`` installs in production.

    Args:
        project: The project's directory. Apiome's own packages in its lock are left out.
    """
    with tempfile.TemporaryDirectory() as directory:
        requirements = str(Path(directory) / "requirements.txt")
        # --frozen, not --locked: these lockfiles record the versions of Apiome's own packages, and
        # a version bump there must not fail the audit.
        export = ["uv", "export", "--quiet", "--project", project, "--frozen", "--no-dev"]
        run_audit([*export, "--no-emit-project", "--no-emit-local", "--output-file", requirements, "--no-header"])
        audit = ["uvx", "--quiet", "--python", "3.12", PIP_AUDIT, "--format", "json", "--progress-spinner", "off"]
        report = run_audit([*audit, "--disable-pip", "--require-hashes", "--requirement", requirements])
    return parse_pip_audit(report, project, osv_severity)


def main() -> int:
    """Run every audit and print the result.

    Returns:
        The process exit status: 0 nothing open, 1 findings, 2 no result.
    """
    try:
        accepted = load_allowlist(ALLOWLIST)
        advisories = audit_npm()
        for project in PYTHON_PROJECTS:
            advisories += audit_python(project)
    except AuditError as error:
        print(f"::error title=Dependency audit could not run::{str(error).replace(chr(10), '%0A')}")
        return 2

    errors, warnings = evaluate(advisories, accepted, date.today())
    for warning in warnings:
        print(f"::warning title=Dependency audit::{warning}")
    for error in errors:
        print(f"::error title=Dependency audit::{error}")
    if errors:
        print(f"{len(errors)} finding(s). What to do: apiome-docs/docs/admin/ci-workflow-security.mdx", file=sys.stderr)
        return 1
    print(f"No open high or critical advisory; the allowlist accepts {len(accepted)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
