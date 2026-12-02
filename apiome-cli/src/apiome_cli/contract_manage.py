"""Saved contracts from the terminal — SCT-5.3 (#7398).

``apiome contract list | show | push | pull | runs | delete | restore`` manage the workspace's saved
contracts (SCT-3.2) through the REST API. This module holds what those commands share and what can be
tested without a terminal: the calls, the handle a contract file maps to, the case diff ``push``
prints, and the safe writing of what ``pull`` downloads. The commands themselves are in
:mod:`apiome_cli.commands.contract_saved`.

**Files and handles.** A contract file names its contract by its file name: ``checkout.contract.yaml``
is the saved contract ``checkout``. ``pull`` writes that name, so ``pull`` then ``push`` is a round
trip, and ``push`` creates the contract when the handle is free.

**The diff.** ``push`` reads the saved contract as a canonical file (``GET …/file?format=json``) and
compares it with the local file, both read the same way (:func:`apiome_cli.contract_file.read_document`
then :func:`~apiome_cli.contract_file.resolve_cases`), so a file just pulled — cases inline or as
``$file`` — reports no change. Cases are matched by name.
"""

from __future__ import annotations

import io
import json
import posixpath
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from apiome_cli.client import api_paths
from apiome_cli.contract_check import exit_code_for_refusal, refusal_message
from apiome_cli.contract_file import (
    CONTRACT_FILE_SUFFIXES,
    TOP_KEYS,
    ContractFileError,
    read_document,
    resolve_cases,
)
from apiome_cli.contract_file_local import LoadedContract

__all__ = [
    "CaseChange",
    "ContractDiff",
    "ManageError",
    "PULL_FORMATS",
    "PulledFile",
    "SETTING_KEYS",
    "create_body",
    "diff_contract",
    "list_contracts",
    "list_runs",
    "overwritten",
    "pull_targets",
    "push_document",
    "read_saved_document",
    "render_diff",
    "request",
    "slug_for_file",
    "stale_case_files",
    "write_pulled",
]

#: ``pull --format`` values: the file's format, or ``files`` (YAML with each exchange in a file of its own).
PULL_FORMATS = ("yaml", "json", "files")

#: The settings a contract file states (every top-level key but ``format`` and ``cases``).
SETTING_KEYS = tuple(key for key in TOP_KEYS if key not in ("format", "cases"))

#: The handle grammar of a saved contract (``app.contract_model.check_slug``).
_SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$")

#: The largest page the list routes take.
_PAGE = 100


class ManageError(Exception):
    """A request was refused, or a local file cannot be used; the message is for stderr.

    Attributes:
        exit_code: ``2`` for usage, input and credential problems; ``1`` when the server could not
            answer (413, 429, 5xx).
    """

    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = exit_code


# ------------------------------------------------------------------------------------------ calls


def request(client: Any, method: str, path: str, *, body: Any = None, accept: str = "application/json") -> Any:
    """Send one request and return the successful response.

    Args:
        client: The REST client (``ApiClient``).
        method: ``GET``, ``POST``, ``PUT`` or ``DELETE``.
        path: The path, query string included.
        body: The JSON body (``POST`` / ``PUT``).
        accept: The ``Accept`` header of a ``GET`` (an export asks for JUnit or Markdown).

    Returns:
        The ``httpx.Response``.

    Raises:
        ManageError: The request was refused, with the server's code and message.
    """
    if method == "GET":
        response = client.get_raw(path, headers={"Accept": accept})
    elif method == "POST":
        response = client.post_raw(path, json=body, headers={"Accept": "application/json"})
    elif method == "PUT":
        response = client.put_raw(path, json=body)
    elif method == "DELETE":
        response = client.delete_raw(path)
    else:  # pragma: no cover - a programming error
        raise ValueError(method)
    if response.is_success:
        return response
    raise ManageError(refusal_message(response), exit_code_for_refusal(response.status_code))


def _query(params: Mapping[str, Any]) -> str:
    """``?a=b`` from the values that are set (``""`` when none is)."""
    kept = {key: value for key, value in params.items() if value not in (None, "", False)}
    return f"?{urlencode(kept)}" if kept else ""


def list_contracts(client: Any, tenant: str, filters: Mapping[str, Any], *, limit: int) -> dict[str, Any]:
    """Saved contracts, following ``next_cursor`` until ``limit`` rows are read.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        filters: The list route's filters (``q``, ``project``, ``owner``, ``label``, ``verdict``, ``state``).
        limit: The most rows to return.

    Returns:
        ``{items, next_cursor}``: ``next_cursor`` is set when more rows are left.
    """
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        params = dict(filters, limit=min(_PAGE, limit - len(items)), cursor=cursor)
        page = request(client, "GET", api_paths.saved_contracts(tenant) + _query(params)).json()
        items.extend(page.get("items") or [])
        cursor = page.get("next_cursor")
        if not cursor or len(items) >= limit:
            return {"items": items[:limit], "next_cursor": cursor}


def list_runs(client: Any, tenant: str, slug: str, filters: Mapping[str, Any], *, limit: int) -> dict[str, Any]:
    """A saved contract's runs, newest first, following ``next_before`` until ``limit`` rows are read.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        slug: The contract's handle.
        filters: ``verdict``, ``trigger``, ``version``.
        limit: The most rows to return.

    Returns:
        ``{items, next_before}``.
    """
    items: list[dict[str, Any]] = []
    before: int | None = None
    while True:
        params = dict(filters, limit=min(_PAGE, limit - len(items)), before=before)
        page = request(client, "GET", api_paths.saved_contract_runs(tenant, slug) + _query(params)).json()
        items.extend(page.get("items") or [])
        before = page.get("next_before")
        if not before or len(items) >= limit:
            return {"items": items[:limit], "next_before": before}


def _no_files(path: str) -> bytes:
    """A saved contract's file holds every case inline, so it names no ``$file`` to read."""
    raise KeyError(path)


def read_saved_document(client: Any, tenant: str, slug: str) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """A saved contract as a contract file: its document and its resolved cases.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        slug: The handle.

    Returns:
        ``(document, cases)``, or ``None`` when no live contract has the handle.

    Raises:
        ManageError: Any other refusal, or a file the CLI cannot read (a newer format).
    """
    response = client.get_raw(f"{api_paths.saved_contract_file(tenant, slug)}?format=json", headers={"Accept": "application/json"})
    if response.status_code == 404:
        return None
    if not response.is_success:
        raise ManageError(refusal_message(response), exit_code_for_refusal(response.status_code))
    try:
        document = read_document(response.json())
        return document, resolve_cases(document, read_file=_no_files)
    except ContractFileError as exc:
        raise ManageError(f"the saved contract {slug} cannot be read as a contract file: {exc}") from exc


# ------------------------------------------------------------------------------------------- push


def slug_for_file(path: Path) -> str:
    """The handle a contract file stands for: its name without ``.contract.yaml`` (``.yml``, ``.json``).

    Args:
        path: The contract file.

    Returns:
        The handle.

    Raises:
        ManageError: The name is not a valid handle (lower-case letters, digits and hyphens).
    """
    name = path.name
    for suffix in CONTRACT_FILE_SUFFIXES:
        if name.endswith(suffix):
            stem = name[: -len(suffix)]
            break
    else:
        stem = name
    if not _SLUG.match(stem):
        raise ManageError(
            f"{path}: the file name gives the contract's handle, and {stem!r} is not one "
            "(lower-case letters, digits and hyphens, e.g. checkout.contract.yaml)"
        )
    return stem


def push_document(loaded: LoadedContract) -> dict[str, Any]:
    """The document ``PUT …/file`` takes for a local file: its settings and every case inline.

    ``$file`` cases are read locally (so a refusal names the local file) and sent as the exchanges
    they hold; the server reads the result exactly as it would read the file and its files.

    Args:
        loaded: The file, read with :func:`apiome_cli.contract_file_local.load_contract_file`.

    Returns:
        An ``apiome.contract/v1`` document with inline cases.
    """
    document = {key: value for key, value in loaded.document.items() if key != "cases"}
    document["cases"] = [dict(case) for case in loaded.cases]
    return document


def create_body(document: Mapping[str, Any], slug: str) -> dict[str, Any]:
    """The ``POST /contracts`` body that creates the contract a file describes, with no cases yet.

    The cases follow with ``PUT …/file`` (the import route only imports into an existing contract).

    Args:
        document: The local file's document.
        slug: The handle.

    Returns:
        The body.
    """
    body: dict[str, Any] = {
        "slug": slug,
        "name": document["name"],
        "project": document["project"],
        "version_policy": document["versionPolicy"],
        "profile": document["profile"],
        "mode": document["mode"],
    }
    for key, target in (("description", "description"), ("owner", "owner_team"), ("consumer", "consumer")):
        if document.get(key):
            body[target] = document[key]
    for key in ("labels", "ignore"):
        if document.get(key):
            body[key] = list(document[key])
    return body


@dataclass(frozen=True)
class CaseChange:
    """One case that differs between the saved contract and the file.

    Attributes:
        change: ``added``, ``removed`` or ``changed``.
        name: The case's name (``#n`` for an unnamed case).
    """

    change: str
    name: str


@dataclass
class ContractDiff:
    """How a local contract file differs from the saved contract.

    Attributes:
        created: No live contract has the handle: ``push`` creates it.
        settings: ``(key, saved, local)`` for each setting that differs.
        cases: Added, removed and changed cases, in file order (removed ones last).
        reordered: The cases both have are in a different order.
        case_count: The file's case count.
    """

    created: bool = False
    settings: list[tuple[str, Any, Any]] = field(default_factory=list)
    cases: list[CaseChange] = field(default_factory=list)
    reordered: bool = False
    case_count: int = 0

    @property
    def changed(self) -> bool:
        """Whether pushing the file would change anything."""
        return self.created or bool(self.settings or self.cases or self.reordered)

    def counts(self) -> dict[str, int]:
        """Cases by change (``added``, ``changed``, ``removed``), zeros left out."""
        out: dict[str, int] = {}
        for case in self.cases:
            out[case.change] = out.get(case.change, 0) + 1
        return out

    def as_dict(self) -> dict[str, Any]:
        """The diff as JSON (``--json``)."""
        return {
            "created": self.created,
            "changed": self.changed,
            "settings": [{"key": key, "saved": saved, "local": local} for key, saved, local in self.settings],
            "cases": [{"change": case.change, "name": case.name} for case in self.cases],
            "reordered": self.reordered,
            "case_count": self.case_count,
        }


def _keyed(cases: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """``(key, canonical text)`` per case: the key is the name, made unique by its occurrence."""
    seen: dict[str, int] = {}
    out: list[tuple[str, str]] = []
    for position, case in enumerate(cases):
        name = str(case.get("name") or f"#{position + 1}")
        seen[name] = seen.get(name, 0) + 1
        key = name if seen[name] == 1 else f"{name} ({seen[name]})"
        out.append((key, json.dumps(case, sort_keys=True, separators=(",", ":"))))
    return out


def diff_contract(
    saved: tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]] | None,
    local: tuple[Mapping[str, Any], Sequence[Mapping[str, Any]]],
) -> ContractDiff:
    """Compare a saved contract with a local file.

    Args:
        saved: ``(document, cases)`` of the saved contract (:func:`read_saved_document`), or ``None``
            when there is none.
        local: ``(document, cases)`` of the file: its checked document and resolved cases.

    Returns:
        The diff.
    """
    local_document, local_cases = local
    diff = ContractDiff(case_count=len(local_cases))
    if saved is None:
        diff.created = True
        diff.cases = [CaseChange("added", key) for key, _text in _keyed(local_cases)]
        return diff
    saved_document, saved_cases = saved
    for key in SETTING_KEYS:
        before, after = saved_document.get(key), local_document.get(key)
        if (before or None) != (after or None):
            diff.settings.append((key, before, after))
    old = dict(_keyed(saved_cases))
    new = _keyed(local_cases)
    for key, text in new:
        if key not in old:
            diff.cases.append(CaseChange("added", key))
        elif old[key] != text:
            diff.cases.append(CaseChange("changed", key))
    new_keys = {key for key, _text in new}
    diff.cases.extend(CaseChange("removed", key) for key in old if key not in new_keys)
    kept_old = [key for key in old if key in new_keys]
    kept_new = [key for key, _text in new if key in old]
    diff.reordered = kept_old != kept_new
    return diff


def _value(value: Any) -> str:
    """A setting's value as shown in a diff."""
    if value is None or value == [] or value == "":
        return "(none)"
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(", ", ": "), ensure_ascii=False)


_MARKS = {"added": "+", "removed": "-", "changed": "~"}


def render_diff(label: str, slug: str, diff: ContractDiff, *, dry_run: bool) -> str:
    """The lines ``push`` prints for one file.

    Args:
        label: The file as shown.
        slug: The handle.
        diff: Its diff.
        dry_run: Whether nothing is saved (``would …``).

    Returns:
        The text, newline-terminated.
    """
    if not diff.changed:
        return f"{label} → {slug}: no change\n"
    if diff.created:
        verb = "would create" if dry_run else "created"
        head = f"{label} → {slug}: {verb} with {diff.case_count} case{'s' if diff.case_count != 1 else ''}"
    else:
        parts = [f"{count} case{'s' if count != 1 else ''} {change}" for change, count in diff.counts().items()]
        if diff.settings:
            parts.insert(0, f"{len(diff.settings)} setting{'s' if len(diff.settings) != 1 else ''} changed")
        if diff.reordered:
            parts.append("cases reordered")
        verb = "would change" if dry_run else "changed"
        head = f"{label} → {slug}: {verb}: {', '.join(parts)}"
    lines = [head]
    for key, saved, local in diff.settings:
        lines.append(f"  {key}: {_value(saved)} → {_value(local)}")
    lines.extend(f"  {_MARKS[case.change]} {case.name}" for case in diff.cases)
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------------------------------- pull


@dataclass(frozen=True)
class PulledFile:
    """One file ``pull`` writes.

    Attributes:
        path: Where.
        data: Its bytes.
    """

    path: Path
    data: bytes


def _safe_member(name: str) -> str:
    """A zip member's path, refused when it could leave the folder it is unpacked in."""
    normalized = posixpath.normpath(name)
    if (
        not name
        or name.startswith("/")
        or "\\" in name
        or ":" in name
        or normalized.startswith("..")
        or normalized != name
    ):
        raise ManageError(f"the export holds a file with an unsafe path: {name!r}", 1)
    return normalized


def pull_targets(slug: str, fmt: str, data: bytes, out: Path) -> list[PulledFile]:
    """The files ``pull`` writes for one contract.

    ``yaml`` / ``json`` write ``<out>/<slug>.contract.<ext>``. ``files`` unpacks the export's zip
    into ``<out>/<slug>/``: ``<slug>.contract.yaml`` and one ``cases/NNN-<name>.json`` per case, so the
    case files of two contracts never meet.

    Args:
        slug: The handle.
        fmt: One of :data:`PULL_FORMATS`.
        data: What ``GET …/file`` answered (the zip for ``files``).
        out: The folder.

    Returns:
        The files to write.

    Raises:
        ManageError: The zip is unreadable or holds a path that would leave its folder.
    """
    if fmt != "files":
        return [PulledFile(out / f"{slug}.contract.{fmt}", data)]
    folder = out / slug
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return [
                PulledFile(folder / _safe_member(info.filename), archive.read(info))
                for info in archive.infolist()
                if not info.is_dir()
            ]
    except zipfile.BadZipFile as exc:
        raise ManageError(f"the export of {slug} is not a readable zip: {exc}", 1) from exc


def stale_case_files(slug: str, out: Path, files: Sequence[PulledFile]) -> list[Path]:
    """Case files a previous ``pull --format files`` left that the new export no longer has.

    Args:
        slug: The handle.
        out: The folder.
        files: What this pull writes.

    Returns:
        The ``<out>/<slug>/cases/*.json`` files to remove.
    """
    cases = out / slug / "cases"
    if not cases.is_dir():
        return []
    written = {item.path for item in files}
    return sorted(path for path in cases.glob("*.json") if path not in written)


def overwritten(files: Sequence[PulledFile]) -> list[Path]:
    """The files that exist with other content (``pull`` asks before replacing them)."""
    return [item.path for item in files if item.path.is_file() and item.path.read_bytes() != item.data]


def write_pulled(files: Sequence[PulledFile], remove: Sequence[Path] = ()) -> None:
    """Write what ``pull`` downloaded, creating folders, and remove stale case files.

    Args:
        files: The files.
        remove: Files to delete (from :func:`stale_case_files`).
    """
    for item in files:
        item.path.parent.mkdir(parents=True, exist_ok=True)
        item.path.write_bytes(item.data)
    for path in remove:
        path.unlink(missing_ok=True)
