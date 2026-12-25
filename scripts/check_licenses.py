#!/usr/bin/env python3
"""Check that every part of Apiome says it is Apache-2.0 (REL-28, #8133).

Apiome is licensed under Apache 2.0 (``LICENSE``), and a company's legal review reads what each
part says about itself. This script fails when one of these says another license, or none:

* every ``pyproject.toml`` (``project.license``) and ``package.json`` (``license``);
* every Dockerfile: the image it builds carries
  ``org.opencontainers.image.licenses="Apache-2.0"``;
* the REST API's description, ``apiome-rest/openapi.json`` and ``openapi.yaml``
  (``info.license``).

The files are those git knows or would add (ignored files, such as installed dependencies, are
left out), so a new package is checked without being listed here. Files under a ``fixtures`` or
``node_modules`` directory are not Apiome's and are skipped.

Usage::

    uv run --no-project --with pyyaml python scripts/check_licenses.py

Exit status: 0 when everything says Apache-2.0, 1 when there are findings, 2 on a usage error.
Needs Python 3.11 or later (``tomllib``).
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]

SPDX_ID = "Apache-2.0"
# What `info.license.name` may read, and where `info.license.url` may point.
LICENSE_NAMES = {"Apache 2.0", SPDX_ID}
LICENSE_URL = "apache.org/licenses/LICENSE-2.0"
IMAGE_LABEL = "org.opencontainers.image.licenses"
# The API descriptions Apiome publishes about itself. Other OpenAPI files are examples and
# test documents, whose licenses are their own.
API_DESCRIPTIONS = ("apiome-rest/openapi.json", "apiome-rest/openapi.yaml")
# Directories that hold other people's files.
NOT_APIOME = {"fixtures", "node_modules"}
# The word that opens a here-document (`RUN <<EOF`); `<<<` is a here-string, not one.
HEREDOC = re.compile(r"(?<!<)<<-?[\"']?([A-Za-z_]\w*)")


def repository_files(root: Path) -> list[str]:
    """List the files of a git work tree that are tracked or would be added.

    Args:
        root: The repository's root directory.

    Returns:
        Paths relative to ``root``, with ``/`` separators, sorted. Ignored files and files
        deleted from the work tree are left out, as are those under :data:`NOT_APIOME`.

    Raises:
        subprocess.CalledProcessError: ``root`` is not a git work tree.
    """
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return sorted(
        name
        for name in set(listed.split("\0"))
        if name and not NOT_APIOME & set(PurePosixPath(name).parts[:-1]) and (root / name).is_file()
    )


def is_dockerfile(name: str) -> bool:
    """Tell whether a path names a Dockerfile.

    Args:
        name: A path with ``/`` separators.

    Returns:
        ``True`` for ``Dockerfile``, ``Dockerfile.<variant>`` and ``<name>.Dockerfile``; a
        ``.dockerignore`` file beside one is not a Dockerfile.
    """
    base = PurePosixPath(name).name
    if base.endswith(".dockerignore"):
        return False
    return base == "Dockerfile" or base.startswith("Dockerfile.") or base.endswith(".Dockerfile")


def check_package_json(text: str) -> list[str]:
    """Check the license an npm package declares.

    Args:
        text: The content of a ``package.json``.

    Returns:
        Findings: no ``license``, another one, or the obsolete ``licenses`` list.

    Raises:
        ValueError: The text is not JSON.
    """
    manifest = json.loads(text)
    findings = []
    if "licenses" in manifest:
        findings.append(f'has a `licenses` list: declare only `"license": "{SPDX_ID}"`')
    declared = manifest.get("license")
    if declared is None:
        findings.append(f'names no license: add `"license": "{SPDX_ID}"`')
    elif declared != SPDX_ID:
        findings.append(f'`license` is {json.dumps(declared)}, not "{SPDX_ID}"')
    return findings


def check_pyproject(text: str) -> list[str]:
    """Check the license a Python package declares.

    Args:
        text: The content of a ``pyproject.toml``.

    Returns:
        Findings: no ``project.license``, one that is not ``"Apache-2.0"`` (as a string or as
        ``{ text = ... }``), or a ``License ::`` classifier for another license.

    Raises:
        ValueError: The text is not TOML.
    """
    project = tomllib.loads(text).get("project", {})
    findings = []
    declared = project.get("license")
    if declared is None:
        findings.append(f'names no license: add `license = {{ text = "{SPDX_ID}" }}` to `[project]`')
    elif declared not in (SPDX_ID, {"text": SPDX_ID}):
        findings.append(f"`project.license` is {declared!r}, not {SPDX_ID}")
    findings += [
        f"classifier {classifier!r} names another license"
        for classifier in project.get("classifiers", [])
        if classifier.startswith("License ::") and "Apache Software License" not in classifier
    ]
    return findings


def _instructions(text: str) -> list[tuple[str, str]]:
    """Split a Dockerfile into its instructions.

    Args:
        text: The Dockerfile's content.

    Returns:
        ``(INSTRUCTION, arguments)`` pairs, with continuation lines joined. Comments and the
        bodies of here-documents are left out.
    """
    instructions: list[tuple[str, str]] = []
    pending = ""
    waiting_for: list[str] = []
    for line in text.splitlines():
        if waiting_for:
            if line.strip() == waiting_for[0]:
                waiting_for.pop(0)
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            pending += stripped[:-1] + " "
            continue
        whole, pending = pending + stripped, ""
        keyword, _, arguments = whole.partition(" ")
        instructions.append((keyword.upper(), arguments.strip()))
        waiting_for = HEREDOC.findall(whole)
    return instructions


def _license_label(arguments: str) -> str | None:
    """Read the license a ``LABEL`` instruction sets.

    Args:
        arguments: What follows ``LABEL``: ``key=value`` pairs, or the older ``key value``.

    Returns:
        The value of :data:`IMAGE_LABEL`, or ``None`` when the instruction does not set it.

    Raises:
        ValueError: The arguments have an unclosed quote.
    """
    words = shlex.split(arguments)
    if words and "=" not in words[0]:
        return " ".join(words[1:]) if words[0] == IMAGE_LABEL else None
    pairs = dict(word.split("=", 1) for word in words if "=" in word)
    return pairs.get(IMAGE_LABEL)


def check_dockerfile(text: str) -> list[str]:
    """Check the license label of the images a Dockerfile builds.

    Args:
        text: The Dockerfile's content.

    Returns:
        Findings: a stage labels another license, or the final stage (the image that is
        published) has no license label, of its own or from the stage it is built on.

    Raises:
        ValueError: A ``LABEL`` instruction cannot be read.
    """
    findings = []
    stages: dict[str, str | None] = {}
    name = ""
    label: str | None = None
    for instruction, arguments in _instructions(text):
        if instruction == "FROM":
            words = [word for word in arguments.split() if not word.startswith("--")]
            name = words[2].lower() if len(words) > 2 and words[1].lower() == "as" else ""
            # A stage built on an earlier one inherits its labels.
            label = stages.get(words[0].lower()) if words else None
        elif instruction == "LABEL":
            value = _license_label(arguments)
            if value is None:
                continue
            label = value
            if value != SPDX_ID:
                findings.append(f'`{IMAGE_LABEL}` is "{value}", not "{SPDX_ID}"')
        if name:
            stages[name] = label
    if label is None:
        findings.append(f'the image names no license: add `LABEL {IMAGE_LABEL}="{SPDX_ID}"` to the final stage')
    return findings


def check_api_description(document: Any) -> list[str]:
    """Check the license an API description names.

    Args:
        document: A parsed OpenAPI document.

    Returns:
        Findings: no ``info.license``, or one that does not say Apache-2.0 in its ``name``
        and ``identifier`` (and ``url``, when it has one).
    """
    info = document.get("info") if isinstance(document, dict) else None
    declared = info.get("license") if isinstance(info, dict) else None
    if not isinstance(declared, dict):
        return ["names no license: `info.license` is missing"]
    if (
        declared.get("name") in LICENSE_NAMES
        and declared.get("identifier") == SPDX_ID
        and LICENSE_URL in declared.get("url", LICENSE_URL)
    ):
        return []
    return [f"`info.license` is {json.dumps(declared)}, not {SPDX_ID}"]


def check_file(root: Path, name: str) -> list[str]:
    """Check one file, choosing the rule by its name.

    Args:
        root: The repository's root directory.
        name: The file's path relative to ``root``.

    Returns:
        The file's findings; empty for a file that declares no license by nature. A file that
        cannot be parsed is a finding.
    """
    base = PurePosixPath(name).name
    try:
        if name in API_DESCRIPTIONS:
            text = (root / name).read_text(encoding="utf-8")
            if name.endswith(".json"):
                return check_api_description(json.loads(text))
            # The C loader, where PyYAML has it: the description is large.
            return check_api_description(yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)))
        if base == "package.json":
            return check_package_json((root / name).read_text(encoding="utf-8"))
        if base == "pyproject.toml":
            return check_pyproject((root / name).read_text(encoding="utf-8"))
        if is_dockerfile(name):
            return check_dockerfile((root / name).read_text(encoding="utf-8"))
    except (ValueError, yaml.YAMLError) as error:
        return [f"cannot be read: {error}"]
    return []


def check_repository(root: Path) -> list[str]:
    """Check every package, image and API description of a repository.

    Args:
        root: The repository's root directory.

    Returns:
        Every finding, prefixed with its file's path. A missing API description is one.

    Raises:
        subprocess.CalledProcessError: ``root`` is not a git work tree.
    """
    files = repository_files(root)
    findings = [f"{name}: is missing" for name in API_DESCRIPTIONS if name not in files]
    findings += [f"{name}: {finding}" for name in files for finding in check_file(root, name)]
    return findings


def main(argv: list[str] | None = None) -> int:
    """Run the check from the command line.

    Args:
        argv: Command-line arguments (default ``sys.argv[1:]``).

    Returns:
        The process exit status: 0 clean, 1 findings.
    """
    parser = argparse.ArgumentParser(description="Every part of Apiome says Apache-2.0 (#8133).")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository to check")
    args = parser.parse_args(argv)

    findings = check_repository(args.root)
    for finding in findings:
        print(f"::error title=License check::{finding}")
    if findings:
        print(f"{len(findings)} finding(s): Apiome is {SPDX_ID}", file=sys.stderr)
        return 1
    print(f"Every package, image and API description says {SPDX_ID}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
