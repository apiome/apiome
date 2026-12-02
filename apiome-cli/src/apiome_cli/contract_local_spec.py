"""Read a spec (or Arazzo) file from the working tree for a check — SCT-5.7 (#7402).

``apiome contract check|test|trace --spec FILE`` (and ``trace --arazzo FILE``) check against a file
that is not imported yet. The file travels with the request as a ``spec_document`` /
``workflow_document`` object; the server normalizes it in memory and stores nothing:

* a single file goes as text: ``{"name": "openapi.yaml", "content": "…"}``;
* a file whose ``$ref`` values point into sibling files goes as a zip of its folder, with the file
  as ``root`` — the server unpacks it with the import's archive intake;
* a folder goes as a zip of the folder (the server finds the root document);

(only the folder's ``.json`` / ``.yaml`` / ``.yml`` files are zipped)
* a ``.zip`` / ``.tar.gz`` / ``.tgz`` / ``.tar`` archive goes as it is.
"""

from __future__ import annotations

import base64
import io
import os
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional

from apiome_cli.contract_check import CheckInputError

__all__ = ["ARCHIVE_SUFFIXES", "is_local_path", "read_local_document"]

#: Archive names sent as they are.
ARCHIVE_SUFFIXES = (".zip", ".tar.gz", ".tgz", ".tar")
#: Folders never zipped (version control, dependencies, caches).
_SKIP_DIRS = frozenset(
    {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", ".idea", ".vscode"}
)
#: The files a zipped folder carries: the spec formats a check reads (no READMEs, sources or binaries).
_SPEC_SUFFIXES = (".json", ".yaml", ".yml")
#: A ``$ref`` to another file: not a local pointer (``#/…``) and not a URL.
_FILE_REF = re.compile(
    r"""["']?\$ref["']?\s*:\s*["']?(?!#|[a-zA-Z][a-zA-Z0-9+.-]*://)[^\s"'#]"""
)


def is_local_path(value: Optional[str]) -> bool:
    """Whether ``value`` names a file or folder that exists (so ``--spec`` reads it, not a reference).

    Args:
        value: A ``--spec`` value.

    Returns:
        True for an existing path.
    """
    return bool(value) and Path(str(value)).expanduser().exists()


def _zip_folder(folder: Path) -> bytes:
    """A zip of the JSON / YAML files under ``folder`` (paths relative to it), skipping VCS and dependency folders."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, files in os.walk(folder):
            dirs[:] = sorted(
                d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")
            )
            for name in sorted(files):
                if name.startswith(".") or not name.lower().endswith(_SPEC_SUFFIXES):
                    continue
                path = Path(root) / name
                archive.write(path, path.relative_to(folder).as_posix())
    return buffer.getvalue()


def _archive_document(
    name: str, raw: bytes, root: Optional[str] = None
) -> Dict[str, Any]:
    """The request object of an archive."""
    document: Dict[str, Any] = {
        "name": name,
        "archive": base64.b64encode(raw).decode("ascii"),
    }
    if root:
        document["root"] = root
    return document


def read_local_document(value: str, *, option: str = "--spec") -> Dict[str, Any]:
    """Read ``--spec`` / ``--arazzo`` into the request's document object.

    Args:
        value: A file, a folder or an archive.
        option: The option's name, for messages.

    Returns:
        ``{name, content}`` for one self-contained file; ``{name, archive, root?}`` for a file with
        relative ``$ref`` values (its folder, zipped), a folder (zipped) or an archive.

    Raises:
        CheckInputError: The path does not exist, or a file is not UTF-8 text.
    """
    path = Path(value).expanduser()
    if not path.exists():
        raise CheckInputError(f"{option} {value}: no such file or folder.")
    if path.is_dir():
        return _archive_document(f"{path.resolve().name}.zip", _zip_folder(path))
    raw = path.read_bytes()
    if path.name.lower().endswith(ARCHIVE_SUFFIXES):
        return _archive_document(path.name, raw)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CheckInputError(
            f"{option} {value}: not UTF-8 text (send an archive with .zip or .tar.gz)."
        ) from exc
    if _FILE_REF.search(text):
        # The spec reaches into sibling files: send its folder, rooted at the file.
        return _archive_document(
            path.name, _zip_folder(path.parent.resolve()), root=path.name
        )
    return {"name": path.name, "content": text}
