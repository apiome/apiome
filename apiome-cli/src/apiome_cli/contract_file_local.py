"""Contract files on disk: find a suite's files and read one with its ``$file`` cases — SCT-3.5 (#7389).

:mod:`apiome_cli.contract_file` (the same code as apiome-rest's ``app/contract_file.py``) knows the
``apiome.contract/v1`` format as data. This module adds the disk: a **suite** is a directory of
contract files (``*.contract.yaml``, ``.yml`` or ``.json``), and a ``$file`` case names a file
relative to its contract file that must stay inside the suite directory — also when a symbolic
link points elsewhere. ``apiome contract test`` (SCT-5.2) runs what this module loads.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from apiome_cli.contract_file import (
    ContractFileError,
    is_contract_file_name,
    read_document,
    resolve_cases,
)
from apiome_cli.import_.yaml_load import safe_load

__all__ = [
    "LoadedContract",
    "discover_contract_files",
    "load_contract_file",
    "parse_contract_text",
]


@dataclass(frozen=True)
class LoadedContract:
    """A contract file read from disk.

    Attributes:
        path: The contract file.
        suite_root: The suite directory its ``$file`` references stay inside.
        document: The checked document (``$file`` cases as written).
        cases: The resolved cases: canonical exchanges with optional ``tags`` and ``enabled``.
    """

    path: Path
    suite_root: Path
    document: dict[str, Any]
    cases: list[dict[str, Any]]


def discover_contract_files(paths: Iterable[Path]) -> list[Path]:
    """The contract files named by ``paths``: a file as given, a directory searched recursively.

    Args:
        paths: Files and directories.

    Returns:
        The contract files, each once, sorted by path.
    """
    found = set()
    for path in paths:
        if path.is_dir():
            found.update(
                child
                for child in path.rglob("*")
                if child.is_file() and is_contract_file_name(child.name)
            )
        elif path.is_file():
            found.add(path)
    return sorted(found)


def parse_contract_text(data: bytes, *, name: str = "") -> Any:
    """Read a contract file's text: JSON for ``.json`` (or text starting ``{``), else YAML 1.2.

    Args:
        data: The file's bytes.
        name: Its name, for the error.

    Returns:
        The parsed value.

    Raises:
        ContractFileError: Not UTF-8, or not valid JSON / YAML.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ContractFileError(
            f"the contract file is not UTF-8 text (byte {exc.start})", file=name or None
        ) from exc
    try:
        if name.lower().endswith(".json") or text.lstrip().startswith("{"):
            return json.loads(text)
        return safe_load(text)
    except ValueError as exc:
        raise ContractFileError(
            f"not valid {'JSON' if name.endswith('.json') else 'YAML'}: {exc}",
            file=name or None,
        ) from exc


def load_contract_file(path: Path, *, suite_root: Path | None = None) -> LoadedContract:
    """Read a contract file and the files its ``$file`` cases name.

    Args:
        path: The contract file.
        suite_root: The suite directory; the contract file's own directory when ``None``. The
            contract file must be inside it.

    Returns:
        The loaded contract.

    Raises:
        ContractFileError: The file cannot be read, is not ``apiome.contract/v1``, or a ``$file``
            leaves the suite (by ``..`` or through a symbolic link), is missing or is not readable.
    """
    root = (suite_root or path.parent).resolve()
    real = path.resolve()
    if not real.is_relative_to(root):
        raise ContractFileError(
            "the contract file is not inside the suite directory", file=str(path)
        )
    contract_path = real.relative_to(root).as_posix()
    document = read_document(parse_contract_text(real.read_bytes(), name=path.name))

    def read_file(relative: str) -> bytes:
        target = (root / relative).resolve()
        if not target.is_relative_to(root):
            raise ContractFileError(
                "`$file` cannot leave the suite directory", file=relative
            )
        if not target.is_file():
            raise FileNotFoundError(relative)
        return target.read_bytes()

    cases = resolve_cases(document, read_file=read_file, contract_path=contract_path)
    return LoadedContract(path=path, suite_root=root, document=document, cases=cases)
