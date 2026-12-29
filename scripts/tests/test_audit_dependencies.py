"""The dependency audit (REL-4, #8084): ``scripts/audit_dependencies.py``.

The parsers run on small reports, the rules on small allowlists, and the committed allowlist and
Dependabot configuration are checked against the repository. Nothing here uses the network.

Run with:
``uv run --no-project --python 3.12 --with pyyaml python -m unittest scripts/tests/test_audit_dependencies.py``.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import audit_dependencies as audit  # noqa: E402  (path set up above)

TODAY = date(2027, 1, 10)
LATER = date(2027, 3, 31)
KEY = ("npm", "tar", "GHSA-aaaa-bbbb-cccc")

ENTRY = """
[[accepted]]
ecosystem = "npm"
package = "tar"
advisories = ["GHSA-aaaa-bbbb-cccc"]
expires = 2027-03-31
reason = "Only unpacks Node headers."
"""


def advisory(severity: str = "high") -> audit.Advisory:
    """An advisory with the key the allowlist entries use."""
    return audit.Advisory(*KEY, severity, "7.5.24 locked")


def yarn_line(severity: str | None = "high", url: str | None = "https://github.com/advisories/GHSA-aaaa-bbbb-cccc") -> str:
    """One line of ``yarn npm audit --json``."""
    children = {"ID": 1, "Issue": "Path traversal", "Vulnerable Versions": "<8.0.0", "Tree Versions": ["7.5.24"]}
    if severity:
        children["Severity"] = severity
    if url:
        children["URL"] = url
    return json.dumps({"value": "tar", "children": children})


def pip_report(**vulnerability: object) -> str:
    """A ``pip-audit --format json`` report with one vulnerable package."""
    vulns = [{"id": "CVE-2026-1", "aliases": ["GHSA-dddd-eeee-ffff"], "fix_versions": ["2.0"], **vulnerability}]
    return json.dumps({"dependencies": [{"name": "anyio", "version": "4.0", "vulns": []},
                                        {"name": "demo", "version": "1.0", "vulns": vulns}]})


class EvaluateTest(unittest.TestCase):
    """What fails, what warns and what passes."""

    def test_high_critical_and_unknown_severities_fail(self) -> None:
        for severity in ("high", "critical", "unknown"):
            with self.subTest(severity):
                errors, _ = audit.evaluate([advisory(severity)], {}, TODAY)
                self.assertEqual(len(errors), 1)
                self.assertIn("GHSA-aaaa-bbbb-cccc", errors[0])

    def test_lower_severities_pass(self) -> None:
        for severity in ("info", "low", "moderate"):
            with self.subTest(severity):
                self.assertEqual(audit.evaluate([advisory(severity)], {}, TODAY), ([], []))

    def test_an_accepted_advisory_passes_through_its_expiry_date(self) -> None:
        self.assertEqual(audit.evaluate([advisory()], {KEY: TODAY}, TODAY), ([], []))

    def test_an_expired_entry_fails_even_when_nothing_is_reported(self) -> None:
        expired = {KEY: TODAY - timedelta(days=1)}
        for reported in ([advisory()], []):
            errors, _ = audit.evaluate(reported, expired, TODAY)
            self.assertEqual(len(errors), 1)
            self.assertIn("expired on 2027-01-09", errors[0])

    def test_an_entry_cannot_be_accepted_for_years(self) -> None:
        errors, _ = audit.evaluate([advisory()], {KEY: date(2099, 1, 1)}, TODAY)
        self.assertIn("more than 180 days ahead", errors[0])

    def test_an_entry_covers_one_package_and_one_advisory(self) -> None:
        other = audit.Advisory("npm", "tar", "GHSA-xxxx-xxxx-xxxx", "high", "")
        errors, warnings = audit.evaluate([other], {KEY: LATER}, TODAY)
        self.assertEqual((len(errors), len(warnings)), (1, 1))
        self.assertIn("no longer needed", warnings[0])


class AllowlistTest(unittest.TestCase):
    """Reading the allowlist file."""

    def load(self, text: str) -> dict[tuple[str, str, str], date]:
        """Load an allowlist given as TOML text."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "allowlist.toml"
            path.write_text(text, encoding="utf-8")
            return audit.load_allowlist(path)

    def test_reads_an_entry(self) -> None:
        self.assertEqual(self.load(ENTRY), {KEY: LATER})

    def test_an_empty_file_accepts_nothing(self) -> None:
        self.assertEqual(self.load(""), {})

    def test_refuses_a_broken_entry(self) -> None:
        broken = {
            "no reason": ENTRY.replace('reason = "Only unpacks Node headers."', ""),
            "blank reason": ENTRY.replace("Only unpacks Node headers.", " "),
            "no expiry": ENTRY.replace("expires = 2027-03-31", ""),
            "expiry as text": ENTRY.replace("2027-03-31", '"2027-03-31"'),
            "no advisory": ENTRY.replace('"GHSA-aaaa-bbbb-cccc"', ""),
            "wrong ecosystem": ENTRY.replace('"npm"', '"cargo"'),
            "listed twice": ENTRY + ENTRY,
            "misspelled table": ENTRY.replace("[[accepted]]", "[[accept]]"),
            "not TOML": "[[accepted",
        }
        for name, text in broken.items():
            with self.subTest(name), self.assertRaises(audit.AuditError):
                self.load(text)


class ReportTest(unittest.TestCase):
    """Reading what the two tools print."""

    def test_yarn_advisory(self) -> None:
        (found,) = audit.parse_yarn_audit(yarn_line() + "\n")
        self.assertEqual((found.key, found.severity), (KEY, "high"))
        self.assertIn("7.5.24 locked", found.detail)

    def test_yarn_without_a_severity_is_unknown(self) -> None:
        self.assertEqual(audit.parse_yarn_audit(yarn_line(severity=None))[0].severity, "unknown")

    def test_yarn_deprecation_is_not_an_advisory(self) -> None:
        self.assertEqual(audit.parse_yarn_audit(yarn_line(url=None)), [])

    def test_yarn_garbage_is_no_clean_result(self) -> None:
        for output in ("Internal Error", "[]", '{"value": "tar"}'):
            with self.subTest(output), self.assertRaises(audit.AuditError):
                audit.parse_yarn_audit(output)

    def test_pip_audit_uses_the_github_id_for_the_severity(self) -> None:
        severity_of = mock.Mock(return_value="critical")
        (found,) = audit.parse_pip_audit(pip_report(), "apiome-rest", severity_of)
        severity_of.assert_called_once_with("GHSA-dddd-eeee-ffff")
        self.assertEqual((found.key, found.severity), (("python", "demo", "GHSA-dddd-eeee-ffff"), "critical"))

    def test_pip_audit_without_a_github_id_keeps_its_own(self) -> None:
        (found,) = audit.parse_pip_audit(pip_report(aliases=[], fix_versions=[]), "apiome-rest", lambda _: "unknown")
        self.assertEqual(found.id, "CVE-2026-1")
        self.assertIn("no release yet", found.detail)

    def test_pip_audit_that_skipped_a_package_is_no_clean_result(self) -> None:
        skipped = json.dumps({"dependencies": [{"name": "demo", "skip_reason": "not found"}]})
        for output in ("", "{}", skipped):
            with self.subTest(output), self.assertRaises(audit.AuditError):
                audit.parse_pip_audit(output, "apiome-rest", lambda _: "low")

    def test_osv_severity(self) -> None:
        def answer(body: str) -> mock.Mock:
            return mock.Mock(return_value=contextlib.nullcontext(io.StringIO(body)))

        with mock.patch("urllib.request.urlopen", answer('{"database_specific": {"severity": "HIGH"}}')):
            self.assertEqual(audit.osv_severity("GHSA-x"), "high")
        with mock.patch("urllib.request.urlopen", answer("{}")):
            self.assertEqual(audit.osv_severity("PYSEC-1"), "unknown")
        for code, raises in ((404, False), (503, True)):
            error = urllib.error.HTTPError("https://osv", code, "", None, None)  # type: ignore[arg-type]
            with mock.patch("urllib.request.urlopen", side_effect=error):
                if raises:
                    self.assertRaises(audit.AuditError, audit.osv_severity, "GHSA-x")
                else:
                    self.assertEqual(audit.osv_severity("GHSA-x"), "unknown")


class CommandTest(unittest.TestCase):
    """Running the tools and the exit status."""

    def test_exit_1_without_a_report_is_a_failure(self) -> None:
        with self.assertRaises(audit.AuditError):
            audit.run_audit([sys.executable, "-c", "import sys; sys.exit('registry down')"])

    def test_exit_1_with_a_report_is_a_result(self) -> None:
        self.assertEqual(audit.run_audit([sys.executable, "-c", "print('report'); exit(1)"]).strip(), "report")

    def test_a_missing_command_is_a_failure(self) -> None:
        with self.assertRaises(audit.AuditError):
            audit.run_audit(["no-such-audit-tool"])

    def run_main(self, **patches: object) -> tuple[int, str]:
        """Run ``main`` with the audits replaced; return its status and what it printed."""
        output = io.StringIO()
        defaults = {"load_allowlist": mock.Mock(return_value={}), "audit_npm": mock.Mock(return_value=[]),
                    "audit_python": mock.Mock(return_value=[])}
        with (mock.patch.multiple(audit, **{**defaults, **patches}),
              contextlib.redirect_stdout(output), contextlib.redirect_stderr(output)):
            return audit.main(), output.getvalue()

    def test_status(self) -> None:
        self.assertEqual(self.run_main()[0], 0)
        status, output = self.run_main(audit_npm=mock.Mock(return_value=[advisory()]))
        self.assertEqual(status, 1)
        self.assertIn("::error title=Dependency audit::tar (npm): high advisory", output)
        status, output = self.run_main(audit_python=mock.Mock(side_effect=audit.AuditError("a\nb")))
        self.assertEqual(status, 2)
        self.assertIn("could not run::a%0Ab", output)


class RepositoryTest(unittest.TestCase):
    """The committed files cover the repository."""

    @classmethod
    def setUpClass(cls) -> None:
        listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        cls.files = [Path(name) for name in listed.splitlines()]
        config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
        cls.updates = {update["package-ecosystem"]: update for update in config["updates"]}

    def folders(self, name: str) -> set[str]:
        """The folders that hold a committed file called ``name``, as Dependabot writes them."""
        return {f"/{path.parent}" for path in self.files if path.name == name and (ROOT / path).exists()}

    def test_the_committed_allowlist_can_be_read(self) -> None:
        self.assertTrue(audit.load_allowlist(audit.ALLOWLIST))

    def test_every_uv_lock_is_audited_and_updated(self) -> None:
        self.assertEqual(self.folders("uv.lock"), {f"/{project}" for project in audit.PYTHON_PROJECTS})
        self.assertEqual(self.folders("uv.lock"), set(self.updates["uv"]["directories"]))

    def test_every_dockerfile_is_updated(self) -> None:
        dockerfiles = {folder for folder in self.folders("Dockerfile") if "/examples/" not in folder}
        self.assertEqual(dockerfiles, set(self.updates["docker"]["directories"]))

    def test_every_ecosystem_is_grouped(self) -> None:
        for ecosystem in ("npm", "uv", "docker"):
            # Order counts: a package goes to the first group that takes it.
            small, rest = self.updates[ecosystem]["groups"].values()
            self.assertEqual(small, {"update-types": ["minor", "patch"]}, ecosystem)
            self.assertEqual(rest, {"patterns": ["*"]}, ecosystem)

    def test_yarn_lock_is_the_only_npm_lockfile(self) -> None:
        self.assertEqual(self.folders("yarn.lock"), {"/."})
        npm_locks = {folder for folder in self.folders("package-lock.json") if "/examples/" not in folder}
        self.assertEqual(npm_locks, set(), "Dependabot and the audit read yarn.lock; do not commit an npm lockfile")


if __name__ == "__main__":
    unittest.main()
