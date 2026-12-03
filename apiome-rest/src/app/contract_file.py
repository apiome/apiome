"""The contract file, ``apiome.contract/v1`` — SCT-3.5 (#7389).

A saved contract written down so it can live in a repository next to the consumer's code, be
reviewed in a pull request and be checked in CI. A file is YAML or JSON::

    format: apiome.contract/v1
    name: Checkout flow
    project: petstore
    versionPolicy: latest-published        # or every-version, or pinned:<version>
    profile: balanced                      # strict | balanced | lenient
    mode: provider                         # provider | consumer
    owner: payments                        # optional: an owner team (slug or id)
    labels: [web]                          # optional
    ignore:                                # optional: ignore rules, as a check takes them
      - code: response.header.*
        reason: The gateway adds these
    cases:
      - name: Get one pet                  # an inline SCT-1.3 exchange …
        request: {method: GET, path: /pets/1}
        response: {status: 200}
      - $file: cases/create-pet.http       # … or a `.json`, `.har` or `.http` file beside it
        expect: invalid
        tags: [negative]
      - name: Checkout flow                # … or a trace of an Arazzo workflow run (SCT-4.3)
        kind: trace
        trace:
          workflow: {id: checkout, revision: project/checkout-flows/1.0.0}
          steps:
            - {request: {method: POST, path: /carts}, response: {status: 201}}
      - name: One order                    # … or a payload checked against a schema (SCT-9.7)
        kind: schema
        schema: Order                      # a component schema's name, or a JSON Pointer
        file: payloads/order.json          # or an inline `body`

A directory of such files is a **suite**. ``$file`` paths are relative to the contract file and can
never leave the suite directory.

A trace case is always inline; its ``trace`` (an ``apiome.contract.trace/v1`` document) is checked
for shape here and read in full by the server when the file is imported.

A schema case holds the keys of an ``apiome.contract.payload/v1`` document
(``contract_payload.py``). Its payload is an inline ``body``, or a ``.json`` file named by
``file`` under the path rules of ``$file``; the whole file is the payload, as JSON.

This module is pure (no I/O, no YAML): it validates a parsed document (:func:`read_document`),
resolves its cases into exchanges through a caller-supplied file reader (:func:`resolve_cases`),
builds the canonical document of a saved contract (:func:`build_document`), moves case exchanges
out into ``$file`` files for a zip (:func:`externalize_cases`) and writes canonical JSON
(:func:`dump_json`). ``apiome_cli/contract_file.py`` and ``apiome-rest/src/app/contract_file.py``
hold the same code; ``tests/test_contract_exchange_parity.py`` fails when they drift.

**Canonical form** (so a diff shows only what changed): top-level keys and case keys in a fixed
order, every default left out (``expect: valid``, ``enabled: true``, ``protocol: http``, empty
``headers``, ``tags``, ``labels`` and ``ignore``), exchanges in their SCT-1.3 canonical form.
"""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .contract_exchange import FORMAT as EXCHANGE_FORMAT
from .contract_exchange import PROTOCOL_GRPC, ExchangeParseError, normalize_exchange, parse_exchange_json
from .contract_exchange_har import parse_har
from .contract_exchange_http import parse_http_messages
from .contract_payload import MAX_NAME as MAX_PAYLOAD_NAME
from .contract_payload import parse_payload

__all__ = [
    "CASE_KEYS",
    "CONTRACT_FILE_SUFFIXES",
    "ContractFileError",
    "FILE_CASE_KEYS",
    "FILE_KEY",
    "TRACE_CASE_KEYS",
    "FORMAT",
    "IGNORE_KEYS",
    "KIND_SCHEMA",
    "MODES",
    "PROFILES",
    "PAYLOAD_FILE_KEY",
    "PAYLOAD_SUFFIXES",
    "REFERENCE_SUFFIXES",
    "SCHEMA_CASE_KEYS",
    "SCHEMA_URL",
    "TOP_KEYS",
    "build_document",
    "check_suite_path",
    "dump_json",
    "externalize_cases",
    "is_contract_file_name",
    "json_pointer",
    "location_pointer",
    "read_document",
    "resolve_cases",
]

#: The file's ``format`` value; a later, incompatible shape gets a new one.
FORMAT = "apiome.contract/v1"

#: Where the file's JSON Schema is published (``GET /v1/contracts/file-schema``; its ``$id``).
SCHEMA_URL = "https://api.apiome.dev/v1/contracts/file-schema"

#: The key of a case kept in a file of its own.
FILE_KEY = "$file"

#: Top-level keys, in canonical order.
TOP_KEYS = (
    "format",
    "name",
    "description",
    "project",
    "versionPolicy",
    "profile",
    "mode",
    "owner",
    "consumer",
    "labels",
    "ignore",
    "cases",
)

#: Keys of an inline case, in canonical order (the SCT-1.3 exchange keys plus ``tags`` / ``enabled``).
CASE_KEYS = ("name", "expect", "operation", "tags", "enabled", "protocol", "request", "response", "message")

#: Keys of a ``$file`` case, in canonical order.
FILE_CASE_KEYS = (FILE_KEY, "name", "expect", "operation", "tags", "enabled")

#: Keys of a trace case (``kind: trace``, SCT-4.3), in canonical order.
TRACE_CASE_KEYS = ("name", "kind", "tags", "enabled", "trace")
#: The ``kind`` of a trace case.
TRACE_KIND = "trace"

#: The key of a schema case whose payload is in a file beside the contract file.
PAYLOAD_FILE_KEY = "file"
#: Keys of a schema case (``kind: schema``, SCT-9.7), in canonical order.
SCHEMA_CASE_KEYS = ("name", "kind", "schema", "expect", "tags", "enabled", "body", PAYLOAD_FILE_KEY)
#: The ``kind`` of a schema case.
KIND_SCHEMA = "schema"

#: Keys of an ignore rule (the check request's own).
IGNORE_KEYS = ("code", "pointer", "operation", "schema", "reason", "expires")

#: Check strictness profiles (``app.contract_check_findings.PROFILES``).
PROFILES = ("strict", "balanced", "lenient")

#: How responses are read (``app.contract_check_response.MODES``).
MODES = ("provider", "consumer")

#: The files a ``$file`` may name, and how each is read.
REFERENCE_SUFFIXES = (".json", ".har", ".http")
#: The files a schema case's ``file`` may name.
PAYLOAD_SUFFIXES = (".json",)

#: The names a contract file has in a suite or a zip.
CONTRACT_FILE_SUFFIXES = (".contract.yaml", ".contract.yml", ".contract.json")

_DEFAULTS = {"versionPolicy": "latest-published", "profile": "balanced", "mode": "provider"}
_POLICY = re.compile(r"^(latest-published|every-version|pinned:\S(.*\S)?)$")
_LOCATION_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")
_UNKNOWN_FIELD = re.compile(r"unknown field `([^`]+)`")

Json = Dict[str, Any]

#: Reads a file of the suite by its suite-relative POSIX path; raises ``OSError`` (or ``KeyError``)
#: when there is none, or :class:`ContractFileError` when it may not be read.
FileReader = Callable[[str], bytes]


class ContractFileError(ValueError):
    """A contract file that cannot be read.

    Attributes:
        pointer: The RFC 6901 JSON pointer of the offending value in the contract file
            (``/cases/3/reqest``; ``""`` for the whole document).
        file: The suite-relative path of the file the problem is in, when it is not the contract
            file itself (a ``$file`` reference), else ``None``.
    """

    code = "contracts-file-invalid"

    def __init__(self, message: str, *, pointer: str = "", file: Optional[str] = None) -> None:
        super().__init__(message)
        self.pointer = pointer
        self.file = file

    def as_dict(self) -> Json:
        """The error as a JSON object: ``code``, ``message``, ``pointer`` and ``file`` when known."""
        out: Json = {"code": self.code, "message": str(self), "pointer": self.pointer}
        if self.file is not None:
            out["file"] = self.file
        return out


# ------------------------------------------------------------------------------------------ pointers


def json_pointer(*tokens: Any) -> str:
    """An RFC 6901 pointer from its tokens (``~`` and ``/`` escaped).

    Args:
        tokens: Keys and indexes, outermost first.

    Returns:
        ``/a/0/b`` (``""`` for no tokens).
    """
    return "".join("/" + str(token).replace("~", "~0").replace("/", "~1") for token in tokens)


def location_pointer(location: Optional[str], *prefix: Any) -> str:
    """A dotted location (``cases[3].request.headers[1]``) as a pointer, under ``prefix``.

    Args:
        location: A location as the exchange and contract errors name it, or ``None``.
        prefix: Tokens to put in front.

    Returns:
        The pointer (``/cases/3/request/headers/1``).
    """
    tokens: List[Any] = list(prefix)
    for name, index in _LOCATION_TOKEN.findall(location or ""):
        tokens.append(name if name else int(index))
    return json_pointer(*tokens)


def _exchange_pointer(exc: ExchangeParseError) -> str:
    """The pointer of an exchange error: its location, and the unknown key itself when it names one."""
    tokens: List[Any] = []
    unknown = _UNKNOWN_FIELD.search(str(exc))
    if unknown:
        tokens.append(unknown.group(1))
    return location_pointer(exc.location) + json_pointer(*tokens)


# ------------------------------------------------------------------------------------------- reading


def _string(document: Mapping[str, Any], key: str, *, required: bool = False) -> Optional[str]:
    """A non-blank string at ``key`` (``None`` when absent and not required)."""
    value = document.get(key)
    if value is None:
        if required:
            raise ContractFileError(f"`{key}` is required", pointer=json_pointer(key))
        return None
    if not isinstance(value, str) or not value.strip():
        raise ContractFileError(f"`{key}` must be a non-empty string", pointer=json_pointer(key))
    return value


def _names(value: Any, *tokens: Any) -> List[str]:
    """A list of non-blank strings (labels or tags)."""
    if not isinstance(value, list):
        raise ContractFileError("must be a list of strings", pointer=json_pointer(*tokens))
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ContractFileError("must be a non-empty string", pointer=json_pointer(*tokens, index))
    return list(value)


def _unknown(value: Mapping[str, Any], allowed: Sequence[str], *tokens: Any) -> None:
    """Refuse the first key (in sorted order) that is not ``allowed``, with its pointer."""
    unknown = sorted(str(key) for key in value if key not in allowed)
    if unknown:
        raise ContractFileError(
            f"unknown key `{unknown[0]}`; a {'case' if tokens else 'contract file'} takes "
            f"{', '.join(f'`{key}`' for key in allowed)}",
            pointer=json_pointer(*tokens, unknown[0]),
        )


def _check_schema_case(case: Mapping[str, Any], *where: Any) -> None:
    """Check a schema case for shape: a ``schema``, and exactly one of ``body`` and ``file``.

    Args:
        case: The case; its keys are known to be a schema case's.
        where: Its tokens in the contract file.

    Raises:
        ContractFileError: Naming the pointer of the first problem.
    """
    if not isinstance(case.get("schema"), str):
        raise ContractFileError(
            "a schema case names its `schema`: a component schema's name, or a JSON Pointer to a schema",
            pointer=json_pointer(*where, "schema"),
        )
    if ("body" in case) == (PAYLOAD_FILE_KEY in case):
        raise ContractFileError(
            "a schema case has its payload in `body` or in `file`: give exactly one", pointer=json_pointer(*where)
        )
    if PAYLOAD_FILE_KEY in case and not isinstance(case[PAYLOAD_FILE_KEY], str):
        raise ContractFileError(
            "`file` is a path relative to the contract file", pointer=json_pointer(*where, PAYLOAD_FILE_KEY)
        )


def _read_case(value: Any, index: int) -> Json:
    """One case, checked for shape: an inline exchange, a ``$file`` reference, a trace or a payload."""
    where = ("cases", index)
    if not isinstance(value, Mapping):
        raise ContractFileError("a case is an object", pointer=json_pointer(*where))
    if "kind" in value and value["kind"] not in (TRACE_KIND, KIND_SCHEMA):
        raise ContractFileError(
            "`kind` is `trace` or `schema`, or left out for an exchange", pointer=json_pointer(*where, "kind")
        )
    if value.get("kind") == TRACE_KIND:
        allowed: Sequence[str] = TRACE_CASE_KEYS
    elif value.get("kind") == KIND_SCHEMA:
        allowed = SCHEMA_CASE_KEYS
    else:
        allowed = FILE_CASE_KEYS if FILE_KEY in value else CASE_KEYS
    _unknown(value, allowed, *where)
    if value.get("kind") == TRACE_KIND and not isinstance(value.get("trace"), Mapping):
        raise ContractFileError(
            "a trace case holds a `trace` object (an apiome.contract.trace/v1 document)",
            pointer=json_pointer(*where, "trace"),
        )
    if value.get("kind") == KIND_SCHEMA:
        _check_schema_case(value, *where)
    case = dict(value)
    if FILE_KEY in case and not isinstance(case[FILE_KEY], str):
        raise ContractFileError(
            "`$file` is a path relative to the contract file", pointer=json_pointer(*where, FILE_KEY)
        )
    if "tags" in case:
        case["tags"] = _names(case["tags"], *where, "tags")
    if "enabled" in case and not isinstance(case["enabled"], bool):
        raise ContractFileError("must be true or false", pointer=json_pointer(*where, "enabled"))
    if "expect" in case and case["expect"] not in ("valid", "invalid"):
        raise ContractFileError("`expect` is `valid` or `invalid`", pointer=json_pointer(*where, "expect"))
    if "name" in case and (not isinstance(case["name"], str) or not case["name"].strip()):
        raise ContractFileError("must be a non-empty string", pointer=json_pointer(*where, "name"))
    return case


def read_document(value: Any) -> Json:
    """Check a parsed contract file for shape, before its cases are resolved.

    Every key is checked against the format: an unknown key anywhere in the file, the case keys or
    an ignore rule is refused with its pointer. Values the server judges (the project, the owner
    team, ignore-rule codes, exchange fields) are checked when the file is imported.

    Args:
        value: The file as parsed from YAML or JSON.

    Returns:
        The document with the defaults filled in (``versionPolicy``, ``profile``, ``mode``,
        ``cases``).

    Raises:
        ContractFileError: Naming the pointer of the first problem.
    """
    if not isinstance(value, Mapping):
        raise ContractFileError("a contract file is an object (a YAML mapping)")
    _unknown(value, TOP_KEYS)
    if value.get("format") != FORMAT:
        raise ContractFileError(f"`format` must be `{FORMAT}`", pointer=json_pointer("format"))
    document: Json = {"format": FORMAT}
    document["name"] = _string(value, "name", required=True)
    for key in ("description", "owner", "consumer"):
        text = _string(value, key)
        if text is not None:
            document[key] = text
    document["project"] = _string(value, "project", required=True)
    for key, default in _DEFAULTS.items():
        document[key] = _string(value, key) or default
    if not _POLICY.match(document["versionPolicy"]):
        raise ContractFileError(
            "`versionPolicy` is `latest-published`, `every-version` or `pinned:<version>`",
            pointer=json_pointer("versionPolicy"),
        )
    if document["profile"] not in PROFILES:
        raise ContractFileError(f"`profile` is one of {', '.join(PROFILES)}", pointer=json_pointer("profile"))
    if document["mode"] not in MODES:
        raise ContractFileError(f"`mode` is one of {', '.join(MODES)}", pointer=json_pointer("mode"))
    if value.get("labels") is not None:
        document["labels"] = _names(value["labels"], "labels")
    if value.get("ignore") is not None:
        rules = value["ignore"]
        if not isinstance(rules, list):
            raise ContractFileError("`ignore` is a list of rules", pointer=json_pointer("ignore"))
        for index, rule in enumerate(rules):
            if not isinstance(rule, Mapping):
                raise ContractFileError("an ignore rule is an object", pointer=json_pointer("ignore", index))
            unknown = sorted(str(key) for key in rule if key not in IGNORE_KEYS)
            if unknown:
                raise ContractFileError(
                    f"unknown key `{unknown[0]}`; an ignore rule takes {', '.join(f'`{k}`' for k in IGNORE_KEYS)}",
                    pointer=json_pointer("ignore", index, unknown[0]),
                )
        document["ignore"] = [dict(rule) for rule in rules]
    cases = value.get("cases", [])
    if not isinstance(cases, list):
        raise ContractFileError("`cases` is a list", pointer=json_pointer("cases"))
    document["cases"] = [_read_case(case, index) for index, case in enumerate(cases)]
    return document


# ----------------------------------------------------------------------------------- suite paths


def is_contract_file_name(path: str) -> bool:
    """Whether a file name is a contract file's (``*.contract.yaml``, ``.yml`` or ``.json``)."""
    return path.lower().endswith(CONTRACT_FILE_SUFFIXES)


def check_suite_path(
    contract_path: str,
    reference: Any,
    *,
    pointer: str = "",
    key: str = FILE_KEY,
    suffixes: Sequence[str] = REFERENCE_SUFFIXES,
) -> str:
    """Resolve a file reference to a suite-relative path, refusing one that leaves the suite.

    Args:
        contract_path: The contract file's own suite-relative POSIX path (``contracts/a.contract.yaml``;
            ``""`` or a bare name for a file at the suite's root).
        reference: The value: a relative POSIX path with one of ``suffixes``.
        pointer: The reference's pointer, for an error.
        key: The key that holds it (``$file``, or ``file`` in a schema case), for an error.
        suffixes: The kinds of file it may name.

    Returns:
        The normalized suite-relative path (``contracts/cases/get-pet.json``).

    Raises:
        ContractFileError: Not a string, absolute, a URL, with a backslash or a NUL, another kind of
            file, or a path that leaves the suite directory (``..`` past its root).
    """
    if not isinstance(reference, str) or not reference.strip():
        raise ContractFileError(f"`{key}` is a path relative to the contract file", pointer=pointer)
    if "\x00" in reference or "\\" in reference:
        raise ContractFileError(f"`{key}` is a POSIX path: no backslashes", pointer=pointer)
    if reference.startswith("/") or re.match(r"^[A-Za-z]:", reference) or "://" in reference:
        raise ContractFileError(f"`{key}` is relative to the contract file, not absolute", pointer=pointer)
    if not reference.lower().endswith(tuple(suffixes)):
        raise ContractFileError(f"`{key}` names a {', '.join(suffixes)} file", pointer=pointer, file=reference)
    base = posixpath.dirname(contract_path.replace("\\", "/"))
    joined = posixpath.normpath(posixpath.join(base, reference))
    if joined == ".." or joined.startswith("../") or joined.startswith("/"):
        raise ContractFileError(f"`{key}` cannot leave the suite directory", pointer=pointer, file=reference)
    return joined


# ------------------------------------------------------------------------------------- resolving


def _parse_reference(path: str, data: bytes) -> List[Json]:
    """The exchanges of a referenced file, read by its suffix."""
    lower = path.lower()
    if lower.endswith(".har"):
        document = parse_har(data)
    elif lower.endswith(".http"):
        document = parse_http_messages(data)
    else:
        document = parse_exchange_json(data)
    return list(document["exchanges"])


def _with_case_keys(exchange: Mapping[str, Any], case: Mapping[str, Any]) -> Json:
    """An exchange with the case's ``tags`` and ``enabled`` beside it (as the store takes a case)."""
    out = dict(exchange)
    if "tags" in case:
        out["tags"] = list(case["tags"])
    if "enabled" in case:
        out["enabled"] = case["enabled"]
    return out


def _read_suite_file(read_file: FileReader, path: str, *, pointer: str, key: str) -> bytes:
    """Read a file a case names.

    Args:
        read_file: Reads a suite file by its suite-relative path.
        path: The path (:func:`check_suite_path`).
        pointer: The reference's pointer, for an error.
        key: The key that holds it, for an error.

    Returns:
        The file's bytes.

    Raises:
        ContractFileError: The suite does not have the file, or it may not be read.
    """
    try:
        return read_file(path)
    except ContractFileError as exc:
        raise ContractFileError(str(exc), pointer=exc.pointer or pointer, file=exc.file or path) from exc
    except (OSError, KeyError) as exc:
        raise ContractFileError(
            f"`{key}` names a file the suite does not have: {path}", pointer=pointer, file=path
        ) from exc


def _resolve_schema_case(case: Mapping[str, Any], index: int, *, read_file: FileReader, contract_path: str) -> Json:
    """A schema case with its payload inline.

    Args:
        case: The case, from :func:`read_document`.
        index: Its position in the contract file.
        read_file: Reads a suite file by its suite-relative path.
        contract_path: The contract file's suite-relative path.

    Returns:
        ``{name, kind, schema, expect, body}`` with optional ``tags`` and ``enabled``. An unnamed case
        is named as the server names it, so a file and its saved contract compare equal.

    Raises:
        ContractFileError: A payload that is not valid, or a file that cannot be read.
    """
    where = ("cases", index)
    fields = {key: case[key] for key in ("name", "schema", "body", "expect") if key in case}
    path: Optional[str] = None
    if PAYLOAD_FILE_KEY in case:
        pointer = json_pointer(*where, PAYLOAD_FILE_KEY)
        path = check_suite_path(
            contract_path, case[PAYLOAD_FILE_KEY], pointer=pointer, key=PAYLOAD_FILE_KEY, suffixes=PAYLOAD_SUFFIXES
        )
        data = _read_suite_file(read_file, path, pointer=pointer, key=PAYLOAD_FILE_KEY)
        try:
            fields["body"] = {"json": json.loads(data.decode("utf-8-sig"))}
        except (ValueError, RecursionError) as exc:
            raise ContractFileError(f"{path}: the payload is not JSON ({exc})", pointer=pointer, file=path) from exc
    try:
        payload = parse_payload(fields)
    except ExchangeParseError as exc:
        inside = _exchange_pointer(exc)
        if path is not None and inside.startswith("/body"):
            raise ContractFileError(f"{path}: {exc}", pointer=pointer, file=path) from exc
        raise ContractFileError(str(exc), pointer=json_pointer(*where) + inside) from exc
    resolved: Json = {
        "name": payload.get("name") or f"Payload for {payload['schema']}"[:MAX_PAYLOAD_NAME],
        "kind": KIND_SCHEMA,
        "schema": payload["schema"],
        "expect": payload["expect"],
        "body": payload["body"],
    }
    return _with_case_keys(resolved, case)


def resolve_cases(
    document: Mapping[str, Any],
    *,
    read_file: FileReader,
    contract_path: str = "",
    origins: Optional[List[int]] = None,
) -> List[Json]:
    """The cases of a checked document as exchanges, ``$file`` references read.

    An inline case is its own exchange. A ``$file`` case is every exchange in the file it names
    (exchange JSON, a HAR capture or HTTP messages); the case's ``expect`` and ``operation`` apply
    to each of them, its ``name`` only when the file holds exactly one, and its ``tags`` and
    ``enabled`` to all.

    Args:
        document: A document from :func:`read_document`.
        read_file: Reads a suite file by its suite-relative path.
        contract_path: The contract file's suite-relative path (``$file`` is relative to it).
        origins: When given, receives for each returned case the index of the file case it came
            from (a ``$file`` case can stand for many), so a later error can name the file's pointer.

    Returns:
        The cases in order: canonical exchanges with optional ``tags`` and ``enabled``; a trace case
        as it is written (the server reads its trace); a schema case with its payload in ``body``.

    Raises:
        ContractFileError: An exchange that is not valid, a reference that leaves the suite, is
            missing or cannot be read — with the case's pointer and the file.
    """
    out: List[Json] = []
    for index, case in enumerate(document.get("cases") or []):
        where = ("cases", index)
        if case.get("kind") == TRACE_KIND:
            out.append(dict(case))
            if origins is not None:
                origins.append(index)
            continue
        if case.get("kind") == KIND_SCHEMA:
            out.append(_resolve_schema_case(case, index, read_file=read_file, contract_path=contract_path))
            if origins is not None:
                origins.append(index)
            continue
        if FILE_KEY not in case:
            exchange_in = {key: value for key, value in case.items() if key not in ("tags", "enabled")}
            try:
                exchange = normalize_exchange(exchange_in, where=f"cases[{index}]", index=index)
            except ExchangeParseError as exc:
                raise ContractFileError(str(exc), pointer=_exchange_pointer(exc) or json_pointer(*where)) from exc
            out.append(_with_case_keys(exchange, case))
            if origins is not None:
                origins.append(index)
            continue
        pointer = json_pointer(*where, FILE_KEY)
        path = check_suite_path(contract_path, case[FILE_KEY], pointer=pointer)
        data = _read_suite_file(read_file, path, pointer=pointer, key=FILE_KEY)
        try:
            exchanges = _parse_reference(path, data)
        except ExchangeParseError as exc:
            raise ContractFileError(f"{path}: {exc}", pointer=pointer, file=path) from exc
        if "name" in case and len(exchanges) != 1:
            raise ContractFileError(
                f"`name` applies to a file holding one exchange; {path} holds {len(exchanges)}",
                pointer=json_pointer(*where, "name"),
                file=path,
            )
        for exchange in exchanges:
            merged = dict(exchange)
            for key in ("name", "expect", "operation"):
                if key in case:
                    merged[key] = case[key]
            try:
                normalized = normalize_exchange(merged, where=f"cases[{index}]", index=index)
            except ExchangeParseError as exc:
                raise ContractFileError(f"{path}: {exc}", pointer=_exchange_pointer(exc), file=path) from exc
            out.append(_with_case_keys(normalized, case))
            if origins is not None:
                origins.append(index)
    return out


# -------------------------------------------------------------------------------------- writing


def _compact_exchange(exchange: Mapping[str, Any]) -> Json:
    """A canonical exchange's sides with the defaults left out (empty ``headers``). An event
    message (``protocol: message``, SCT-8.1) has one side, ``message``."""
    out: Json = {}
    for side in ("request", "response", "message"):
        if side not in exchange:
            continue
        part = dict(exchange[side])
        if not part.get("headers"):
            part.pop("headers", None)
        out[side] = part
    return out


def _compact_trace(trace: Mapping[str, Any]) -> Json:
    """A stored trace with its defaults left out: no ``format``, empty ``inputs`` or headers, and
    each step's ``protocol: http`` / ``expect: valid``."""
    out: Json = {}
    workflow = trace.get("workflow") or {}
    out["workflow"] = workflow.get("id") if set(workflow) == {"id"} else dict(workflow)
    if trace.get("inputs"):
        out["inputs"] = dict(trace["inputs"])
    if trace.get("recorded"):
        out["recorded"] = trace["recorded"]
    steps: List[Json] = []
    for step in trace.get("steps") or []:
        entry: Json = {key: step[key] for key in ("stepId", "name", "operation") if key in step}
        if step.get("expect", "valid") != "valid":
            entry["expect"] = step["expect"]
        if step.get("protocol", "http") != "http":
            entry["protocol"] = step["protocol"]
        entry.update(_compact_exchange(step))
        steps.append(entry)
    out["steps"] = steps
    return out


def _schema_entry(case: Mapping[str, Any]) -> Json:
    """One stored schema case as a canonical inline case.

    Args:
        case: ``{kind: "schema", name, expect, tags, enabled, payload: {schema, body}}`` as cases are
            listed, or with ``exchange`` in place of ``payload`` as a revision keeps them.

    Returns:
        The case, keys in the order of :data:`SCHEMA_CASE_KEYS` and defaults left out.
    """
    stored = case.get("payload") or case.get("exchange") or {}
    payload = parse_payload({"schema": stored.get("schema"), "body": stored.get("body")})
    entry: Json = {"name": case["name"], "kind": KIND_SCHEMA, "schema": payload["schema"]}
    if case.get("expect", "valid") != "valid":
        entry["expect"] = case["expect"]
    if case.get("tags"):
        entry["tags"] = list(case["tags"])
    if case.get("enabled", True) is not True:
        entry["enabled"] = False
    entry["body"] = payload["body"]
    return entry


def _case_entry(case: Mapping[str, Any]) -> Json:
    """One stored case as a canonical inline case.

    Args:
        case: ``{name, expect, operation, tags, enabled, exchange: {protocol, request, response}}``,
            or a trace case ``{kind: "trace", name, tags, enabled, trace}``, or a schema case
            (:func:`_schema_entry`).
    """
    if case.get("kind") == KIND_SCHEMA:
        return _schema_entry(case)
    if case.get("kind") == TRACE_KIND:
        trace_entry: Json = {"name": case["name"], "kind": TRACE_KIND}
        if case.get("tags"):
            trace_entry["tags"] = list(case["tags"])
        if case.get("enabled", True) is not True:
            trace_entry["enabled"] = False
        trace_entry["trace"] = _compact_trace(case.get("trace") or {})
        return trace_entry
    hint = {"operation": case["operation"]} if case.get("operation") else {}
    exchange = normalize_exchange({**(case.get("exchange") or {}), **hint})
    entry: Json = {"name": case["name"]}
    if case.get("expect", "valid") != "valid":
        entry["expect"] = case["expect"]
    if case.get("operation"):
        entry["operation"] = dict(case["operation"])
    if case.get("tags"):
        entry["tags"] = list(case["tags"])
    if case.get("enabled", True) is not True:
        entry["enabled"] = False
    if exchange.get("protocol", "http") != "http":
        entry["protocol"] = exchange["protocol"]
    entry.update(_compact_exchange(exchange))
    return entry


def build_document(settings: Mapping[str, Any], cases: Sequence[Mapping[str, Any]]) -> Json:
    """The canonical contract file of a saved contract.

    Args:
        settings: ``name``, ``project`` (slug or id), ``versionPolicy``, ``profile``, ``mode`` and
            optionally ``description``, ``owner``, ``consumer``, ``labels``, ``ignore``.
        cases: The cases in order, each ``{name, expect, operation, tags, enabled, exchange}``.

    Returns:
        The document, keys in canonical order and defaults left out.
    """
    document: Json = {"format": FORMAT}
    for key in TOP_KEYS[1:-1]:
        value = settings.get(key)
        if value is None or value == [] or value == "":
            continue
        if key == "ignore":
            value = [{name: rule[name] for name in IGNORE_KEYS if rule.get(name) is not None} for rule in value]
        document[key] = value
    for key, default in _DEFAULTS.items():
        document.setdefault(key, default)
    ordered = {key: document[key] for key in TOP_KEYS if key in document}
    ordered["cases"] = [_case_entry(case) for case in cases]
    return ordered


def _file_stem(name: str) -> str:
    """A file-name-safe stem from a case name (``Get one pet`` → ``get-one-pet``)."""
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return stem[:60].rstrip("-") or "case"


def externalize_cases(document: Mapping[str, Any], *, directory: str = "cases") -> Tuple[Json, Dict[str, str]]:
    """Move each inline case's exchange into a file of its own, for a zip.

    A trace case stays inline. A schema case's JSON payload becomes the ``.json`` file its ``file``
    names; a payload the file could not hold as it is (``text``, ``base64``, or with a
    ``contentType``) stays inline. The contract file keeps each other case's ``name``, ``expect``,
    ``operation``, ``tags`` and ``enabled``, plus a ``$file`` naming ``<directory>/NNN-<name>.json``:
    an exchange document holding the case's request and response. :func:`resolve_cases` reads the pair back into the
    same case.

    Args:
        document: A canonical document (from :func:`build_document`).
        directory: The suite-relative folder of the case files.

    Returns:
        ``(document, files)``: the contract file with ``$file`` cases, and the case files' text by
        suite-relative path.
    """
    files: Dict[str, str] = {}
    cases: List[Json] = []
    width = max(3, len(str(len(document.get("cases") or []))))
    for index, case in enumerate(document.get("cases") or []):
        if FILE_KEY in case or case.get("kind") == TRACE_KIND:
            cases.append(dict(case))
            continue
        path = f"{directory}/{index + 1:0{width}d}-{_file_stem(str(case.get('name') or ''))}.json"
        if case.get("kind") == KIND_SCHEMA:
            payload_entry = dict(case)
            if set(case.get("body") or {}) == {"json"}:
                files[path] = dump_json(payload_entry.pop("body")["json"])
                payload_entry[PAYLOAD_FILE_KEY] = path
            cases.append(payload_entry)
            continue
        exchange: Json = {}
        if case.get("protocol"):
            exchange["protocol"] = case["protocol"]
        # A gRPC call (SCT-8.3) is no exchange without the method it names, so the file keeps it.
        own_keys = ("operation",) if case.get("protocol") == PROTOCOL_GRPC else ()
        exchange.update({key: case[key] for key in own_keys if key in case})
        for side in ("request", "response", "message"):
            if side in case:
                exchange[side] = case[side]
        files[path] = dump_json({"format": EXCHANGE_FORMAT, "exchanges": [exchange]})
        entry: Json = {FILE_KEY: path}
        for key in FILE_CASE_KEYS[1:]:
            if key in case and key not in own_keys:
                entry[key] = case[key]
        cases.append(entry)
    out = {key: value for key, value in document.items() if key != "cases"}
    out["cases"] = cases
    return out, files


def dump_json(document: Any) -> str:
    """Canonical JSON text: two-space indent, UTF-8 (not escaped), a trailing newline.

    Args:
        document: A contract file or an exchange document, keys already in canonical order, or a payload.

    Returns:
        The text.
    """
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
