"""Contract files over REST: text, zips and the mapping to a saved contract — SCT-3.5 (#7389).

:mod:`app.contract_file` (shared with apiome-cli) knows the ``apiome.contract/v1`` format as data.
This module holds what only the server does with it:

* **Text** (:func:`parse_text`, :func:`dump_yaml`): YAML or JSON in, canonical YAML or JSON out.
  YAML is read as the YAML 1.2 core schema reads it (``2026-12-31`` and ``on`` stay strings, only
  ``true`` / ``false`` are booleans), and a key given twice is refused with its pointer. YAML is
  written block style, keys in the format's order, long lines never wrapped, multi-line text as a
  literal block, behind a ``yaml-language-server`` comment naming the published schema.
* **Zips** (:func:`read_upload`, :func:`build_zip`): a contract file plus the files its ``$file``
  cases and the ``file`` of its schema cases name. The zip is read in memory (nothing is
  extracted), with member, size and path limits; the zip's root is the suite directory. Export
  writes the same entries in the same order with fixed timestamps, so the same contract always gives the same bytes.
* **Mapping** (:func:`contract_document`, :func:`settings_changes`, :func:`match_previous`): a
  stored contract and its cases as a file document, a file's settings as store changes, and each
  imported case paired with the stored case it keeps (so its id and its redactions survive).
* **Dry run** (:func:`plan_import`, SCT-6.3): what an import would create or change — settings, cases
  added / changed / removed, whether a revision is added — worked out without writing anything.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import yaml

from .contract_file import (
    FILE_KEY,
    KIND_SCHEMA,
    PAYLOAD_FILE_KEY,
    SCHEMA_URL,
    ContractFileError,
    build_document,
    externalize_cases,
    is_contract_file_name,
    json_pointer,
    location_pointer,
    read_document,
    resolve_cases,
)
from .contract_file import dump_json as dump_json_text
from .contract_model import ContractInvalidError
from .contract_service import resolve_project_id, resolve_team_id
from .revision_deprecation import is_uuid_string

__all__ = [
    "FORMATS",
    "MAX_UPLOAD_BYTES",
    "MAX_ZIP_FILES",
    "MAX_ZIP_UNPACKED_BYTES",
    "MEDIA_TYPES",
    "Upload",
    "build_zip",
    "commit_message",
    "contract_document",
    "create_body",
    "dump_yaml",
    "error_pointer",
    "export_contract",
    "match_previous",
    "parse_text",
    "plan_import",
    "read_upload",
    "settings_changes",
]

#: What ``GET …/file`` writes: a YAML file, a JSON file, or a zip with one file per case.
FORMATS = ("yaml", "json", "zip")

#: The media type of each export format.
MEDIA_TYPES = {"yaml": "application/yaml", "json": "application/json", "zip": "application/zip"}

#: The largest upload ``PUT …/file`` reads (a contract file or a zip).
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
#: The most files a zip may hold.
MAX_ZIP_FILES = 1000
#: The most bytes a zip may unpack to.
MAX_ZIP_UNPACKED_BYTES = 64 * 1024 * 1024

_ZIP_MAGIC = b"PK\x03\x04"
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)
_COMMIT = re.compile(r"^[0-9a-fA-F]{7,64}$")
_SETTING_POINTERS = {
    "version_policy": "versionPolicy",
    "owner_team": "owner",
    "owner_team_id": "owner",
    "project_id": "project",
    "consumer_id": "consumer",
}

Json = Dict[str, Any]
ExecuteQuery = Callable[..., Any]


# -------------------------------------------------------------------------------------------- YAML


class _Loader(yaml.SafeLoader):
    """YAML 1.2 core-schema scalars (no timestamps, only true / false); duplicate keys and aliases refused.

    Aliases are refused so an upload cannot expand into far more data than it sent (an "alias
    bomb"); a contract file never needs one, and an export never writes one.
    """

    def compose_node(self, parent: Any, index: Any) -> Any:
        """Compose a node, refusing an alias (``*name``).

        Raises:
            yaml.composer.ComposerError: Naming the alias's line.
        """
        if self.check_event(yaml.events.AliasEvent):
            event = self.peek_event()
            raise yaml.composer.ComposerError(
                None, None, "aliases (`*name`) are not allowed in a contract file", event.start_mark
            )
        return super().compose_node(parent, index)

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> Dict[Any, Any]:
        """Build a mapping, refusing a key given twice.

        Raises:
            yaml.constructor.ConstructorError: Naming the key and its line.
        """
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"the key `{key}` is given twice", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


_Loader.yaml_implicit_resolvers = {
    first: [
        (tag, regexp)
        for tag, regexp in resolvers
        if tag not in ("tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:bool")
    ]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)
_Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _Loader.construct_mapping)


class _Dumper(yaml.SafeDumper):
    """Block-style YAML with no anchors, multi-line strings as literal blocks."""

    def ignore_aliases(self, data: Any) -> bool:
        """Never write an anchor: a repeated value is written out again."""
        return True


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.ScalarNode:
    """Multi-line text as a ``|`` block (PyYAML falls back to quotes where a block cannot hold it)."""
    if "\n" in data:
        return dumper.represent_scalar("tag:yaml.org,2002:str", data, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", data)


_Dumper.add_representer(str, _represent_str)


def dump_yaml(document: Mapping[str, Any]) -> str:
    """Canonical YAML text of a contract file.

    Args:
        document: A canonical document (keys already in order).

    Returns:
        A ``yaml-language-server`` schema comment, then the document in block style.
    """
    body = yaml.dump(
        dict(document),
        Dumper=_Dumper,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
        width=2**31 - 1,
        indent=2,
    )
    return f"# yaml-language-server: $schema={SCHEMA_URL}\n{body}"


def parse_text(data: bytes, *, name: str = "") -> Any:
    """Read a contract file's text: JSON when it looks like JSON (or is named ``.json``), else YAML.

    Args:
        data: The file's bytes (UTF-8; a byte-order mark is dropped).
        name: The file's name, when it has one.

    Returns:
        The parsed value.

    Raises:
        ContractFileError: Not UTF-8, or not valid JSON / YAML (with the line).
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractFileError(f"the contract file is not UTF-8 text (byte {exc.start})", file=name or None) from exc
    text = text[1:] if text.startswith("﻿") else text
    if name.lower().endswith(".json") or text.lstrip().startswith("{"):
        try:
            return json.loads(text)
        except RecursionError as exc:
            raise ContractFileError("the contract file is nested too deeply", file=name or None) from exc
        except json.JSONDecodeError as exc:
            raise ContractFileError(
                f"line {exc.lineno}, column {exc.colno}: not valid JSON ({exc.msg})", file=name or None
            ) from exc
    try:
        return yaml.load(text, Loader=_Loader)  # noqa: S506 - _Loader is a SafeLoader
    except RecursionError as exc:
        raise ContractFileError("the contract file is nested too deeply", file=name or None) from exc
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        where = f"line {mark.line + 1}: " if mark is not None else ""
        problem = getattr(exc, "problem", None) or str(exc)
        raise ContractFileError(f"{where}not valid YAML ({problem})", file=name or None) from exc


# --------------------------------------------------------------------------------------------- zips


def _zip_files(data: bytes) -> Dict[str, bytes]:
    """A zip's files by their normalized path, read in memory within the limits.

    Raises:
        ContractFileError: Not a zip, too many files, too large unpacked, or a member path that is
            absolute or leaves the zip's root.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ContractFileError("the upload is not a readable zip") from exc
    members = [info for info in archive.infolist() if not info.is_dir()]
    if len(members) > MAX_ZIP_FILES:
        raise ContractFileError(f"the zip holds {len(members):,} files; at most {MAX_ZIP_FILES:,} are read")
    files: Dict[str, bytes] = {}
    total = 0
    for info in members:
        path = info.filename.replace("\\", "/")
        if path.startswith("__MACOSX/") or path.rsplit("/", 1)[-1] == ".DS_Store":
            continue
        parts = path.split("/")
        if path.startswith("/") or ".." in parts or re.match(r"^[A-Za-z]:", path):
            raise ContractFileError("a zip member's path leaves the zip", file=info.filename)
        total += info.file_size
        if total > MAX_ZIP_UNPACKED_BYTES:
            raise ContractFileError(f"the zip unpacks to more than {MAX_ZIP_UNPACKED_BYTES:,} bytes")
        with archive.open(info) as member:
            content = member.read(info.file_size + 1)
        if len(content) != info.file_size:
            raise ContractFileError("a zip member is not the size its header says", file=info.filename)
        files["/".join(part for part in parts if part not in ("", "."))] = content
    return files


def build_zip(slug: str, document: Mapping[str, Any]) -> bytes:
    """A zip of a contract: ``<slug>.contract.yaml`` naming one file per case, and those files.

    Entries are written in a fixed order with a fixed timestamp, so the same contract gives the
    same bytes.

    Args:
        slug: The contract's handle (the file's name).
        document: The canonical document (inline cases).

    Returns:
        The zip's bytes.
    """
    contract, files = externalize_cases(document)
    entries = [(f"{slug}.contract.yaml", dump_yaml(contract))] + sorted(files.items())
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path, text in entries:
            info = zipfile.ZipInfo(path, date_time=_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


# ------------------------------------------------------------------------------------------ uploads


@dataclass(frozen=True)
class Upload:
    """A contract file read from a ``PUT …/file`` body.

    Attributes:
        document: The checked document (:func:`app.contract_file.read_document`).
        cases: The resolved cases as the store takes them, file references read.
        origins: For each case, the index of the file case it came from.
        contract_path: The contract file's path in the zip (``""`` for a single file).
    """

    document: Json
    cases: List[Json]
    origins: List[int]
    contract_path: str


def _stored_form(case: Mapping[str, Any]) -> Json:
    """A resolved case as the store takes it.

    Args:
        case: A case of :func:`app.contract_file.resolve_cases`.

    Returns:
        The case; a schema case with its payload document under ``payload`` (SCT-9.6).
    """
    if case.get("kind") != KIND_SCHEMA:
        return dict(case)
    out: Json = {
        "kind": KIND_SCHEMA,
        "payload": {key: case[key] for key in ("name", "schema", "body", "expect") if key in case},
    }
    out.update({key: case[key] for key in ("tags", "enabled") if key in case})
    return out


def read_upload(data: bytes) -> Upload:
    """Read a ``PUT …/file`` body: a contract file (YAML or JSON), or a zip of one and its files.

    Args:
        data: The body.

    Returns:
        The upload.

    Raises:
        ContractFileError: An empty body; a zip with no contract file or more than one; a file that
            is not ``apiome.contract/v1``; a case sent without the file it names (send a zip).
    """
    if not data.strip():
        raise ContractFileError("send a contract file, or a zip of one and the files it names")
    if data.startswith(_ZIP_MAGIC):
        files = _zip_files(data)
        names = sorted(path for path in files if is_contract_file_name(path))
        if len(names) != 1:
            raise ContractFileError(
                "the zip holds no contract file (`*.contract.yaml`, `.yml` or `.json`)"
                if not names
                else f"the zip holds {len(names)} contract files ({', '.join(names[:5])}); import one at a time"
            )
        contract_path = names[0]
        document = read_document(parse_text(files[contract_path], name=contract_path))

        def read_file(path: str) -> bytes:
            return files[path]

    else:
        contract_path = ""
        document = read_document(parse_text(data))
        for index, case in enumerate(document["cases"]):
            for key in (FILE_KEY, PAYLOAD_FILE_KEY):
                if key in case:
                    raise ContractFileError(
                        f"a `{key}` case needs its file: send the contract file and its files as a zip",
                        pointer=json_pointer("cases", index, key),
                    )

        def read_file(path: str) -> bytes:
            raise FileNotFoundError(path)

    origins: List[int] = []
    cases = resolve_cases(document, read_file=read_file, contract_path=contract_path, origins=origins)
    return Upload(document, [_stored_form(case) for case in cases], origins, contract_path)


def error_pointer(exc: ContractInvalidError, origins: Sequence[int]) -> str:
    """The contract-file pointer of a store or model error.

    Args:
        exc: The error (its ``location`` is a store field or ``cases[i]…``).
        origins: The upload's case origins (a resolved case's index → its file case's index).

    Returns:
        The pointer (``/versionPolicy``, ``/cases/2/request/headers/0``, ``""`` when unknown).
    """
    location = exc.location or ""
    match = re.match(r"^cases\[(\d+)\](.*)$", location)
    if match:
        index = int(match.group(1))
        origin = origins[index] if index < len(origins) else index
        # A file writes a schema case's payload document into the case itself.
        inside = re.sub(r"^\.payload(?=\.|$)", "", match.group(2))
        return location_pointer(inside.lstrip("."), "cases", origin)
    head, _, rest = location.partition("[")
    head = _SETTING_POINTERS.get(head, head)
    return location_pointer(head + ("[" + rest if rest else "")) if location else ""


def commit_message(message: Optional[str], commit: Optional[str]) -> str:
    """The message of a revision an import creates: it names the commit when one is given.

    Args:
        message: The caller's message, or ``None``.
        commit: The commit the file comes from (7–64 hex characters), or ``None``.

    Returns:
        ``<message or "Imported from a contract file"> (commit <sha>)``, or without the commit.

    Raises:
        ContractInvalidError: A commit that is not a hex SHA (``location: commit``).
    """
    text = (message or "").strip() or "Imported from a contract file"
    if commit is None or not commit.strip():
        return text
    if not _COMMIT.match(commit.strip()):
        raise ContractInvalidError("a commit is its SHA: 7-64 hexadecimal characters", location="commit")
    return f"{text} (commit {commit.strip().lower()})"


# ------------------------------------------------------------------------------------------ mapping


def contract_document(contract: Mapping[str, Any], cases: Sequence[Mapping[str, Any]]) -> Json:
    """A stored contract and its cases as a canonical contract file.

    Args:
        contract: The contract as :func:`app.contract_store.read_contract` reads it.
        cases: Its cases as :func:`app.contract_store.list_cases` reads them.

    Returns:
        The document. The project and the owner team are named by slug (their id when they have
        none); the consumer by id.
    """
    project = contract.get("project") or {}
    owner = contract.get("owner_team") or {}
    consumer = contract.get("consumer") or {}
    settings = {
        "name": contract.get("name"),
        "description": contract.get("description"),
        "project": project.get("slug") or project.get("id"),
        "versionPolicy": contract.get("version_policy"),
        "profile": contract.get("profile"),
        "mode": contract.get("mode"),
        "owner": owner.get("slug") or owner.get("id"),
        "consumer": consumer.get("id"),
        "labels": list(contract.get("labels") or []),
        "ignore": list(contract.get("ignore") or []),
    }
    return build_document(settings, cases)


def export_contract(slug: str, document: Mapping[str, Any], fmt: str) -> bytes:
    """The bytes ``GET …/file`` answers.

    Args:
        slug: The contract's handle.
        document: Its canonical document.
        fmt: One of :data:`FORMATS`.

    Returns:
        UTF-8 YAML, UTF-8 JSON, or a zip.
    """
    if fmt == "zip":
        return build_zip(slug, document)
    if fmt == "json":
        return dump_json_text(document).encode("utf-8")
    return dump_yaml(document).encode("utf-8")


def _same(ref: Mapping[str, Any], value: str) -> bool:
    """Whether a file names the stored binding ``ref`` (by its id or its slug)."""
    return bool(ref) and value in (ref.get("id"), ref.get("slug"))


def settings_changes(execute_query: ExecuteQuery, tenant_id: str, document: Mapping[str, Any], contract: Json) -> Json:
    """A file's settings as store changes (the file states them all: what it leaves out is cleared).

    A project or owner the file names as the contract already has it is kept by id, even when it
    has been deleted since (it still reads ``project-deleted``); a new one must be live.

    Args:
        execute_query: The database's query function.
        tenant_id: The caller's tenant.
        document: The checked document.
        contract: The stored contract.

    Returns:
        ``{name, description, project_id, version_policy, profile, mode, ignore, owner_team_id,
        consumer_id, labels}``.

    Raises:
        ContractInvalidError: An unknown project or team, or a consumer not named by its id.
    """
    project = contract.get("project") or {}
    owner = contract.get("owner_team") or {}
    project_value = str(document["project"])
    project_id = (
        str(project["id"])
        if _same(project, project_value)
        else resolve_project_id(execute_query, tenant_id, project_value)
    )
    owner_value = document.get("owner")
    if owner_value is None:
        owner_id = None
    elif _same(owner, str(owner_value)):
        owner_id = str(owner["id"])
    else:
        owner_id = resolve_team_id(execute_query, tenant_id, owner_value)
    consumer = document.get("consumer")
    if consumer is not None and not is_uuid_string(str(consumer)):
        raise ContractInvalidError("a consumer is named by its id", location="consumer")
    return {
        "name": document["name"],
        "description": document.get("description"),
        "project_id": project_id,
        "version_policy": document["versionPolicy"],
        "profile": document["profile"],
        "mode": document["mode"],
        "ignore": tuple(document.get("ignore") or ()),
        "owner_team_id": owner_id,
        "consumer_id": consumer,
        "labels": tuple(document.get("labels") or ()),
    }


def match_previous(
    current: Sequence[Mapping[str, Any]], cases: Sequence[Mapping[str, Any]]
) -> Tuple[List[Json], List[Optional[Mapping[str, Any]]]]:
    """Pair each imported case with the stored case it keeps, by name, in order.

    A stored case keeps its id, and its stored redactions when its exchange is unchanged (see
    :func:`app.contract_service.build_case_redactor`). Each stored case is used at most once; a
    name the contract does not have is a new case.

    Args:
        current: The stored cases, in order.
        cases: The imported cases, in order.

    Returns:
        ``(cases, previous)``: the cases with ``id`` set where kept, and the stored case each keeps.
    """
    unused: Dict[str, List[Mapping[str, Any]]] = {}
    for case in current:
        unused.setdefault(str(case.get("name")), []).append(case)
    out: List[Json] = []
    previous: List[Optional[Mapping[str, Any]]] = []
    for case in cases:
        name = (case.get("payload") or {}).get("name") if case.get("kind") == KIND_SCHEMA else case.get("name")
        pool = unused.get(str(name or ""))
        kept = pool.pop(0) if pool else None
        out.append({**case, "id": kept["id"]} if kept is not None else dict(case))
        previous.append(kept)
    return out, previous


# ------------------------------------------------------------------------------------------ dry run

#: The settings a file states, as ``(store key, file key)``, in the file's order.
_PLAN_SETTINGS: Tuple[Tuple[str, str], ...] = (
    ("name", "name"),
    ("description", "description"),
    ("project_id", "project"),
    ("version_policy", "versionPolicy"),
    ("profile", "profile"),
    ("mode", "mode"),
    ("owner_team_id", "owner"),
    ("consumer_id", "consumer"),
    ("labels", "labels"),
    ("ignore", "ignore"),
)


def _stored_setting(contract: Mapping[str, Any], key: str) -> Any:
    """A stored contract's value of a store setting (bindings by id)."""
    if key == "project_id":
        return (contract.get("project") or {}).get("id")
    if key == "owner_team_id":
        return (contract.get("owner_team") or {}).get("id")
    if key == "consumer_id":
        return (contract.get("consumer") or {}).get("id")
    return contract.get(key)


def _comparable(value: Any) -> str:
    """A setting value in a form two equal values share (empty text and lists read as none)."""
    if value in (None, "", [], ()):
        return "null"
    if isinstance(value, tuple):
        value = list(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _case_label(case: Mapping[str, Any], position: int) -> str:
    """How a case is named in a plan: its name, or ``#n`` (1-based) for an unnamed case."""
    name = case.get("name")
    return str(name) if name else f"#{position + 1}"


def create_body(slug: str, document: Mapping[str, Any], changes: Mapping[str, Any]) -> Json:
    """The ``POST /contracts`` body that creates the contract a file describes, with no cases.

    The file's cases follow with ``PUT …/file`` (the import route imports into a live contract), as
    ``apiome contract push`` does. Bindings are sent by the ids the dry run resolved.

    Args:
        slug: The handle.
        document: The checked file document.
        changes: :func:`settings_changes` of the file.

    Returns:
        The body.
    """
    body: Json = {
        "slug": slug,
        "name": changes["name"],
        "project": changes["project_id"],
        "version_policy": changes["version_policy"],
        "profile": changes["profile"],
        "mode": changes["mode"],
    }
    if changes.get("description"):
        body["description"] = changes["description"]
    if changes.get("owner_team_id"):
        body["owner_team"] = changes["owner_team_id"]
    if changes.get("consumer_id"):
        body["consumer"] = changes["consumer_id"]
    if changes.get("labels"):
        body["labels"] = list(changes["labels"])
    if document.get("ignore"):
        body["ignore"] = list(document["ignore"])
    return body


def plan_import(
    *,
    slug: str,
    document: Mapping[str, Any],
    changes: Mapping[str, Any],
    prepared: Sequence[Any],
    contract: Optional[Mapping[str, Any]],
    current: Sequence[Mapping[str, Any]] = (),
    previous: Sequence[Optional[Mapping[str, Any]]] = (),
    snapshots: Optional[Mapping[str, Json]] = None,
    content_hash: Optional[str] = None,
) -> Json:
    """What importing a file would do, without doing it — ``PUT …/file?dry_run=true`` (SCT-6.3).

    Args:
        slug: The handle the file is imported into.
        document: The checked file document.
        changes: :func:`settings_changes` of the file.
        prepared: The file's cases, validated and redacted (``StoredCase`` objects, in order).
        contract: The live contract, or ``None`` when no live contract has the handle (it would be
            created).
        current: The stored cases, in order (``list_cases``).
        previous: For each prepared case, the stored case it keeps (:func:`match_previous`).
        snapshots: The stored cases as a revision keeps them, by id (``case_snapshots``).
        content_hash: The prepared cases' revision hash (``cases_hash``).

    Returns:
        ``{dry_run, outcome, settings, cases, reordered, case_count, revision_created, create}`` —
        ``outcome`` is ``create``, ``change`` or ``no-change``; ``settings`` lists ``{key, saved,
        file}`` per file key that differs; ``cases`` lists ``{change, name}`` (added and changed in
        file order, removed last); ``create`` is the ``POST /contracts`` body for ``create``.
    """
    plan: Json = {
        "dry_run": True,
        "outcome": "create",
        "settings": [],
        "cases": [],
        "reordered": False,
        "case_count": len(prepared),
        "revision_created": True,
        "create": None,
    }
    if contract is None:
        plan["cases"] = [
            {"change": "added", "name": _case_label(case.snapshot(), index)} for index, case in enumerate(prepared)
        ]
        plan["create"] = create_body(slug, document, changes)
        return plan
    saved_document = contract_document(contract, [])
    for store_key, file_key in _PLAN_SETTINGS:
        if _comparable(_stored_setting(contract, store_key)) != _comparable(changes.get(store_key)):
            plan["settings"].append(
                {"key": file_key, "saved": saved_document.get(file_key), "file": document.get(file_key)}
            )
    known = snapshots or {}
    kept: List[str] = []
    for index, case in enumerate(prepared):
        before = previous[index] if index < len(previous) else None
        label = _case_label(case.snapshot(), index)
        if before is None:
            plan["cases"].append({"change": "added", "name": label})
            continue
        kept.append(str(before["id"]))
        if _comparable(known.get(str(before["id"]))) != _comparable(case.snapshot()):
            plan["cases"].append({"change": "changed", "name": label})
    kept_ids = set(kept)
    stored_order = [str(case["id"]) for case in current]
    plan["cases"].extend(
        {"change": "removed", "name": _case_label(case, position)}
        for position, case in enumerate(current)
        if str(case["id"]) not in kept_ids
    )
    plan["reordered"] = [case_id for case_id in stored_order if case_id in kept_ids] != kept
    head = ((contract.get("revision") or {}).get("content_hash") or "").strip() or None
    plan["revision_created"] = content_hash != head
    plan["outcome"] = "change" if plan["settings"] or plan["revision_created"] else "no-change"
    return plan
