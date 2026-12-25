"""Tests for the license check (scripts/check_licenses.py, REL-28, #8133).

Run from the repository root::

    uv run --no-project --with pyyaml python -m unittest scripts/tests/test_check_licenses.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_licenses", ROOT / "scripts" / "check_licenses.py")
check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(check)

APACHE_PACKAGE = json.dumps({"name": "a", "license": "Apache-2.0"})
APACHE_LICENSE = {"name": "Apache 2.0", "identifier": "Apache-2.0"}
APACHE_LABEL = 'LABEL org.opencontainers.image.licenses="Apache-2.0"\n'


class RepositoryTest(unittest.TestCase):
    """The check over a whole work tree, built in a temporary directory."""

    def setUp(self) -> None:
        """Make a git work tree in which everything says Apache-2.0."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True)
        document = json.dumps({"info": {"license": APACHE_LICENSE}})
        self.write("apiome-rest/openapi.json", document)
        self.write("apiome-rest/openapi.yaml", document)
        self.write("package.json", APACHE_PACKAGE)
        self.write("svc/pyproject.toml", '[project]\nname = "svc"\nlicense = { text = "Apache-2.0" }\n')
        self.write("svc/Dockerfile", "FROM scratch\n" + APACHE_LABEL)

    def write(self, name: str, content: str) -> None:
        """Write one file of the work tree.

        Args:
            name: The path relative to the tree's root.
            content: The file's text.
        """
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def findings(self) -> list[str]:
        """Return what the check finds in the work tree."""
        return check.check_repository(self.root)

    def test_clean_tree_passes(self) -> None:
        self.assertEqual(self.findings(), [])

    def test_new_package_without_a_license_fails(self) -> None:
        self.write("new-thing/package.json", '{"name": "new-thing"}')
        self.write("new-tool/pyproject.toml", '[project]\nname = "new-tool"\n')
        self.write("new-image/Dockerfile", "FROM scratch\n")
        findings = self.findings()
        self.assertEqual(
            [finding.split(":", 1)[0] for finding in findings],
            ["new-image/Dockerfile", "new-thing/package.json", "new-tool/pyproject.toml"],
        )
        self.assertTrue(all("names no license" in finding for finding in findings), findings)

    def test_another_license_fails(self) -> None:
        self.write("package.json", '{"license": "MIT"}')
        self.write("apiome-rest/openapi.yaml", "info:\n  license:\n    name: Proprietary\n")
        findings = self.findings()
        self.assertEqual(len(findings), 2, findings)
        self.assertIn("Proprietary", findings[0])
        self.assertIn('"MIT"', findings[1])

    def test_missing_api_description_fails(self) -> None:
        (self.root / "apiome-rest/openapi.json").unlink()
        self.assertEqual(self.findings(), ["apiome-rest/openapi.json: is missing"])

    def test_ignored_and_third_party_files_are_left_alone(self) -> None:
        self.write(".gitignore", "dist/\n")
        self.write("dist/package.json", '{"license": "MIT"}')
        self.write("tests/fixtures/pkg/package.json", '{"license": "MIT"}')
        self.write("node_modules/dep/package.json", '{"license": "MIT"}')
        self.write("svc/Dockerfile.dockerignore", "node_modules\n")
        self.assertEqual(self.findings(), [])

    def test_unreadable_manifest_is_a_finding(self) -> None:
        self.write("package.json", "{")
        self.assertIn("package.json: cannot be read", self.findings()[0])

    def test_command_exit_status(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.main(["--root", str(self.root)]), 0)
            self.write("package.json", "{}")
            self.assertEqual(check.main(["--root", str(self.root)]), 1)


class ManifestTest(unittest.TestCase):
    """The rules for one ``package.json`` or ``pyproject.toml``."""

    def test_package_json_licenses_list_fails(self) -> None:
        text = json.dumps({"license": "Apache-2.0", "licenses": [{"type": "MIT"}]})
        self.assertEqual(len(check.check_package_json(text)), 1)

    def test_pyproject_accepts_an_expression(self) -> None:
        self.assertEqual(check.check_pyproject('[project]\nlicense = "Apache-2.0"\n'), [])

    def test_pyproject_rejects_other_declarations(self) -> None:
        for declared in ('"MIT"', '{ text = "MIT" }', '{ file = "LICENSE" }'):
            with self.subTest(declared=declared):
                self.assertEqual(len(check.check_pyproject(f"[project]\nlicense = {declared}\n")), 1)

    def test_pyproject_rejects_another_license_classifier(self) -> None:
        text = '[project]\nlicense = "Apache-2.0"\nclassifiers = ["License :: OSI Approved :: MIT License"]\n'
        self.assertEqual(len(check.check_pyproject(text)), 1)


class DockerfileTest(unittest.TestCase):
    """The rules for the images a Dockerfile builds."""

    def test_label_among_others_on_continued_lines(self) -> None:
        text = (
            "FROM scratch AS runtime\n"
            'LABEL org.opencontainers.image.title="a" \\\n'
            '      org.opencontainers.image.licenses="Apache-2.0"\n'
        )
        self.assertEqual(check.check_dockerfile(text), [])

    def test_label_of_a_build_stage_does_not_reach_the_image(self) -> None:
        text = "FROM node AS build\n" + APACHE_LABEL + "FROM nginx\nCOPY --from=build /a /a\n"
        self.assertEqual(len(check.check_dockerfile(text)), 1)

    def test_label_is_inherited_from_the_stage_built_on(self) -> None:
        text = "FROM --platform=$BUILDPLATFORM node AS base\n" + APACHE_LABEL + "FROM base AS runner\n"
        self.assertEqual(check.check_dockerfile(text), [])

    def test_another_license_fails(self) -> None:
        findings = check.check_dockerfile("FROM scratch\nLABEL org.opencontainers.image.licenses MIT\n")
        self.assertEqual(len(findings), 1)
        self.assertIn('"MIT"', findings[0])

    def test_heredoc_body_is_not_read_as_instructions(self) -> None:
        text = "FROM scratch\n" + APACHE_LABEL + "RUN python - <<'PY'\nfrom pathlib import Path\nPY\n"
        self.assertEqual(check.check_dockerfile(text), [])


class ApiDescriptionTest(unittest.TestCase):
    """The rule for ``info.license``."""

    def test_accepts_apache(self) -> None:
        self.assertEqual(check.check_api_description({"info": {"license": APACHE_LICENSE}}), [])

    def test_rejects_nothing_and_anything_else(self) -> None:
        for info in (
            {},
            {"license": {"name": "Proprietary"}},
            {"license": {"name": "Apache 2.0"}},
            {"license": {**APACHE_LICENSE, "url": "https://example.com/terms"}},
        ):
            with self.subTest(info=info):
                self.assertEqual(len(check.check_api_description({"info": info})), 1)


if __name__ == "__main__":
    unittest.main()
