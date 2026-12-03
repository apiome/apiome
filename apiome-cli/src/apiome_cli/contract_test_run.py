"""``apiome contract test`` — the calls to Apiome (SCT-5.2, #7397).

Two ways to run a suite, both ending in a :class:`~apiome_cli.contract_test.SuiteResult`:

* **Contract files** (:func:`load_suite`, :func:`check_contract_file`): each
  ``apiome.contract/v1`` file is read locally with its ``$file`` cases
  (:mod:`apiome_cli.contract_file_local`), its exchange and schema cases are checked in one
  ``POST …/contracts/check`` (SCT-2.5, SCT-9.7) and each trace case with ``POST …/contracts/check-trace``
  (SCT-4.3). Nothing is stored.
* **Saved contracts** (:func:`run_saved_contract`): ``POST …/contracts/{slug}/runs`` (SCT-3.3,
  trigger ``cli``) starts a stored run; a run answered ``202`` is read again until it finishes.
  With ``--live TARGET`` (SCT-8.4) the run is a **live run**: the server sends each case's stored
  request to that verification target and checks the answer. A target that never answers ends the
  run *could not connect* — the contract's ``error`` (exit 1), never a failed case.

``--record`` (:func:`record_contract_file`) stores a contract file's check as a run of the saved
contract with the same project and name: the server runs that contract's saved cases (trigger
``cli``, the commit and build URL in the run's message). When the saved cases are not the file's,
the run still happens and a warning says so — push the file first to record exactly what was
checked. (The REST API has no route that takes results checked elsewhere.)

Every request that fails is turned into a contract's ``error`` (the suite goes on), except a
rejected credential (401 / 403), which ends the command: no other contract would fare better.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from apiome_cli.client import api_paths
from apiome_cli.contract_check import (
    build_request_body,
    exit_code_for_refusal,
    refusal_message,
)
from apiome_cli.contract_file import ContractFileError, read_document, resolve_cases
from apiome_cli.contract_file_local import (
    LoadedContract,
    discover_contract_files,
    load_contract_file,
)
from apiome_cli.contract_test import (
    ContractResult,
    SelectedCase,
    case_from_entry,
    case_from_trace_report,
    disabled_case,
    exchange_batch,
    payload_batch,
    policy_version,
    record_message,
    select_cases,
    trace_body,
)
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_USAGE

__all__ = [
    "SuiteAborted",
    "SuiteFile",
    "SuiteOptions",
    "check_contract_file",
    "list_project_contracts",
    "load_suite",
    "record_contract_file",
    "run_saved_contract",
]

#: Statuses that end the whole command: the credential is wrong for every contract alike.
_FATAL = frozenset({401, 403})

#: ``live.outcome`` of a live run whose target never answered (SCT-8.4).
LIVE_COULD_NOT_CONNECT = "could-not-connect"

#: The largest page of saved contracts the list route answers.
_PAGE = 100


class SuiteAborted(Exception):
    """A failure that ends the command (a rejected credential).

    Attributes:
        exit_code: The code to exit with.
    """

    def __init__(self, message: str, exit_code: int = EXIT_USAGE) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class _Refused(Exception):
    """A request Apiome refused; becomes the contract's ``error``.

    Attributes:
        exit_code: 1 (could not run) or 2 (refused).
    """

    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass
class SuiteOptions:
    """What the command line asked for, shared by every contract.

    Attributes:
        version: ``--version`` (overrides each contract's policy), or ``None``.
        spec_document: ``--spec FILE`` (SCT-5.7): every contract is checked against this file instead
            of a version; ``None`` to follow each contract's policy.
        workflow_document: ``--arazzo FILE`` (SCT-5.7): trace cases read their workflow from it.
        profile: ``--profile`` (overrides each contract's strictness), or ``None``.
        live: ``--live TARGET`` (SCT-8.4): the verification target saved contracts' requests are sent
            to, or ``None`` to check the stored cases.
        allow_mutating: ``--allow-mutating``: a live run also sends requests that change data.
        tags: ``--tag`` values.
        names: ``--case`` values.
        commit: The commit stored runs are tagged with, or ``None``.
        build_url: The CI build's URL, or ``None``.
        poll_interval: Seconds between reads of a running stored run.
        timeout: Seconds to wait for a stored run before giving up on it.
        progress: Called with a line of progress (a no-op off a terminal).
        sleep: Waits between polls (tests replace it).
        clock: Reads the time for the timeout (tests replace it).
    """

    version: str | None = None
    spec_document: dict[str, Any] | None = None
    workflow_document: dict[str, Any] | None = None
    profile: str | None = None
    live: str | None = None
    allow_mutating: bool = False
    tags: Sequence[str] = ()
    names: Sequence[str] = ()
    commit: str | None = None
    build_url: str | None = None
    poll_interval: float = 2.0
    timeout: float = 900.0
    progress: Callable[[str], None] = lambda _line: None
    sleep: Callable[[float], None] = lambda seconds: time.sleep(seconds)
    clock: Callable[[], float] = lambda: time.monotonic()
    #: Names ``--case`` matched anywhere in the suite, so an unmatched one can be reported.
    matched_names: set = field(default_factory=set)


@dataclass(frozen=True)
class SuiteFile:
    """A contract file of the suite.

    Attributes:
        label: Its path as the command shows it (relative to the working directory when inside it).
        contract: The file as read.
    """

    label: str
    contract: LoadedContract


# ------------------------------------------------------------------------------------- requests


def _expect(response: Any) -> Any:
    """The response when it succeeded; else raise.

    Raises:
        SuiteAborted: 401 / 403.
        _Refused: Any other refusal, with its message and exit code.
    """
    if response.is_success:
        return response
    message = refusal_message(response)
    if response.status_code in _FATAL:
        raise SuiteAborted(message, EXIT_USAGE)
    raise _Refused(message, exit_code_for_refusal(response.status_code))


def _get_json(client: Any, path: str) -> dict[str, Any]:
    """GET ``path`` as JSON."""
    return _expect(client.get_raw(path, headers={"Accept": "application/json"})).json()


def _post_json(client: Any, path: str, body: Mapping[str, Any]) -> Any:
    """POST ``body`` to ``path``; the successful response."""
    return _expect(client.post_raw(path, json=dict(body), headers={"Accept": "application/json"}))


# ---------------------------------------------------------------------------------------- files


def _label(path: Path) -> str:
    """A path as shown: relative to the working directory when it is inside it, with ``/``."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_suite(paths: Sequence[Path]) -> list[SuiteFile]:
    """Find and read the contract files ``paths`` name.

    A directory is searched recursively and is the suite root of the files under it (their
    ``$file`` references stay inside it); a file given directly is its own directory's.

    Args:
        paths: Files and directories.

    Returns:
        The files, each once, sorted by label.

    Raises:
        ContractFileError: A path that does not exist, or a file that cannot be read — the
            message names the file and the pointer of the problem.
    """
    found: dict[Path, Path] = {}
    for path in paths:
        if not path.exists():
            raise ContractFileError(f"{path}: no such file or directory")
        root = path if path.is_dir() else path.parent
        for file in discover_contract_files([path]):
            found.setdefault(file.resolve(), root)
    suite: list[SuiteFile] = []
    for file, root in found.items():
        label = _label(file)
        try:
            contract = load_contract_file(file, suite_root=root)
        except ContractFileError as exc:
            where = f" at {exc.pointer}" if exc.pointer else ""
            inner = f" ({exc.file})" if exc.file and exc.file != str(file) else ""
            raise ContractFileError(f"{label}{where}{inner}: {exc}") from exc
        except OSError as exc:
            raise ContractFileError(f"{label}: cannot be read ({exc.strerror or exc})") from exc
        suite.append(SuiteFile(label=label, contract=contract))
    return sorted(suite, key=lambda item: item.label)


def _select(cases: Sequence[Mapping[str, Any]], options: SuiteOptions) -> tuple[list[SelectedCase], list[SelectedCase]]:
    """:func:`select_cases` with the options, remembering which ``--case`` names matched."""
    to_check, disabled = select_cases(cases, tags=options.tags, names=options.names)
    options.matched_names.update(item.name for item in (*to_check, *disabled))
    return to_check, disabled


def check_contract_file(client: Any, tenant: str, item: SuiteFile, options: SuiteOptions) -> ContractResult:
    """Check one contract file locally; nothing is stored.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        item: The file.
        options: The command's options.

    Returns:
        The contract's result; a refused request is its ``error``.

    Raises:
        SuiteAborted: The credential was rejected.
    """
    document = item.contract.document
    spec = f"project/{document['project']}/{policy_version(document['versionPolicy'], options.version)}"
    local = options.spec_document
    result = ContractResult(
        label=item.label, name=document["name"], source="file", spec=f"local/{local['name']}" if local else spec
    )
    to_check, disabled = _select(item.contract.cases, options)
    exchanges = [case for case in to_check if case.kind == "exchange"]
    schemas = [case for case in to_check if case.kind == "schema"]
    traces = [case for case in to_check if case.kind == "trace"]
    cases = [disabled_case(case) for case in disabled]
    if to_check:
        options.progress(f"Checking {item.label} ({len(to_check)} case{'s' if len(to_check) != 1 else ''})…")
    try:
        if exchanges or schemas:
            body = build_request_body(
                spec=spec,
                exchanges=exchange_batch(exchanges),
                profile=options.profile or document["profile"],
                mode=document["mode"],
                ignore=document.get("ignore"),
                base_path=None,
                spec_document=local,
                payloads=payload_batch(schemas),
            )
            report = _post_json(client, api_paths.contract_check(tenant), body).json()
            result.version_label = (report.get("spec") or {}).get("versionLabel")
            entries = list(report.get("exchanges") or [])
            # The report lists the exchanges first, then the payloads.
            for index, case in enumerate([*exchanges, *schemas]):
                entry = entries[index] if index < len(entries) else {"verdict": "unchecked", "reason": "No answer."}
                cases.append(case_from_entry(entry, position=case.position, name=case.name))
        for case in traces:
            body = trace_body(
                case.case,
                spec=spec,
                profile=options.profile or document["profile"],
                mode=document["mode"],
                ignore=document.get("ignore"),
                spec_document=local,
                workflow_document=options.workflow_document,
            )
            report = _post_json(client, api_paths.contract_check_trace(tenant), body).json()
            result.version_label = result.version_label or (report.get("spec") or {}).get("versionLabel")
            cases.append(case_from_trace_report(report, position=case.position, name=case.name))
    except _Refused as exc:
        result.error, result.error_exit = str(exc), exc.exit_code
    result.cases = sorted(cases, key=lambda case: case.position)
    return result


# ------------------------------------------------------------------------------------- record


def _find_saved(client: Any, tenant: str, project: str, name: str) -> list[dict[str, Any]]:
    """The live saved contracts of ``project`` named exactly ``name``."""
    query = urlencode({"project": project, "q": name, "limit": _PAGE})
    page = _get_json(client, f"{api_paths.saved_contracts(tenant)}?{query}")
    return [item for item in page.get("items") or [] if item.get("name") == name]


def _canonical(cases: Sequence[Mapping[str, Any]]) -> str:
    """Cases as comparable text (sorted keys)."""
    return json.dumps(list(cases), sort_keys=True, separators=(",", ":"))


def _no_files(path: str) -> bytes:
    """A saved contract's file holds every case inline, so it names no ``$file`` to read."""
    raise KeyError(path)


def _drift(client: Any, tenant: str, slug: str, item: SuiteFile, *, profile: str | None = None) -> str | None:
    """Why the saved contract is not the file (cases or version policy), or ``None``.

    ``profile`` is ``--profile``: the run uses it whatever either side says, so a profile that
    differs is not reported then.
    """
    saved = read_document(_get_json(client, f"{api_paths.saved_contract_file(tenant, slug)}?format=json"))
    saved_cases = resolve_cases(saved, read_file=_no_files)
    differences = []
    if _canonical(saved_cases) != _canonical(item.contract.cases):
        differences.append("cases")
    for key in ("versionPolicy", "profile", "mode"):
        if key == "profile" and profile:
            continue
        if saved.get(key) != item.contract.document.get(key):
            differences.append(key)
    if not differences:
        return None
    return (
        f"the saved contract's {', '.join(differences)} differ from {item.label}, so the run checks what is saved "
        "(push the file first to record what was checked)"
    )


def record_contract_file(
    client: Any, tenant: str, item: SuiteFile, result: ContractResult, options: SuiteOptions
) -> None:
    """``--record``: store a run of the saved contract that matches a file (trigger ``cli``).

    The saved contract is the one bound to the file's ``project`` with the file's ``name``. The
    run checks the same version the file was checked against when ``--version`` was given (else
    the saved policy's), with the same strictness when ``--profile`` was given, only the selected cases when ``--tag`` / ``--case`` were given, and
    carries the commit and build URL in its message. The outcome goes to ``result.recorded``.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        item: The file.
        result: Its local result; ``recorded`` is set.
        options: The command's options.

    Raises:
        SuiteAborted: The credential was rejected.
    """
    document = item.contract.document
    try:
        matches = _find_saved(client, tenant, document["project"], document["name"])
        if len(matches) != 1:
            reason = "no saved contract" if not matches else f"{len(matches)} saved contracts"
            result.recorded = {
                "slug": None,
                "run": None,
                "warning": f"{reason} in project {document['project']} named {document['name']!r}",
            }
            return
        slug = str(matches[0]["slug"])
        warning = _drift(client, tenant, slug, item, profile=options.profile)
        body: dict[str, Any] = {
            "trigger": "cli",
            "message": record_message(commit=options.commit, build_url=options.build_url, source=item.label),
        }
        if options.version:
            body["version"] = options.version
        if options.profile:
            body["profile"] = options.profile
        if options.tags or options.names:
            body["cases"] = [case.name for case in result.cases if case.verdict != "disabled"]
        run = _post_json(client, api_paths.saved_contract_runs(tenant, slug), body).json()
    except _Refused as exc:
        result.recorded = {"slug": None, "run": None, "warning": f"recording failed: {exc}", "exit": exc.exit_code}
        return
    except ContractFileError as exc:
        result.recorded = {"slug": None, "run": None, "warning": f"the saved contract cannot be read: {exc}"}
        return
    result.recorded = {
        "slug": slug,
        "run": run.get("number"),
        "state": run.get("state"),
        "verdict": run.get("verdict"),
        "warning": warning,
    }


# --------------------------------------------------------------------------------------- saved


def list_project_contracts(client: Any, tenant: str, project: str) -> list[str]:
    """The handles of every live saved contract of ``project`` (``--all``), sorted.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        project: A project slug or id.

    Returns:
        The handles.

    Raises:
        SuiteAborted: The list was refused (with its exit code).
    """
    slugs: list[str] = []
    cursor: str | None = None
    while True:
        params = {"project": project, "limit": _PAGE}
        if cursor:
            params["cursor"] = cursor
        try:
            page = _get_json(client, f"{api_paths.saved_contracts(tenant)}?{urlencode(params)}")
        except _Refused as exc:
            raise SuiteAborted(str(exc), exc.exit_code) from exc
        slugs.extend(str(item["slug"]) for item in page.get("items") or [])
        cursor = page.get("next_cursor")
        if not cursor:
            return sorted(slugs)


def _wait(client: Any, tenant: str, slug: str, number: int, options: SuiteOptions) -> dict[str, Any]:
    """Read a run until it is no longer ``running``; its detail (``run``, ``report``).

    Raises:
        _Refused: The run did not finish within ``options.timeout`` (exit 1).
    """
    path = api_paths.saved_contract_run(tenant, slug, number)
    deadline = options.clock() + options.timeout
    while True:
        detail = _get_json(client, path)
        run = detail.get("run") or {}
        if run.get("state") != "running":
            return detail
        if options.clock() >= deadline:
            raise _Refused(
                f"run #{number} was still running after {int(options.timeout)} s "
                f"({run.get('cases_done', 0)} of {run.get('case_count', '?')} cases); it goes on, read it later",
                EXIT_ERROR,
            )
        options.progress(f"  {slug} run #{number}: {run.get('cases_done', 0)} of {run.get('case_count', '?')} cases…")
        options.sleep(options.poll_interval)


def _saved_case_ids(client: Any, tenant: str, slug: str, options: SuiteOptions) -> list[str] | None:
    """The ids of the saved cases ``--tag`` / ``--case`` select (``None`` without filters)."""
    if not options.tags and not options.names:
        return None
    listed = _get_json(client, api_paths.saved_contract_cases(tenant, slug)).get("items") or []
    to_check, disabled = _select([dict(case, kind=case.get("kind") or "exchange") for case in listed], options)
    return [str(listed[case.position]["id"]) for case in (*to_check, *disabled)]


def run_saved_contract(client: Any, tenant: str, slug: str, options: SuiteOptions) -> ContractResult:
    """Run a saved contract on the server (trigger ``cli``) and wait for it to finish.

    With ``options.live`` the run is live: its requests are sent to that target. A run that ended
    because the target never answered (``live.outcome: could-not-connect``) is the contract's
    ``error`` with the server's sentence — it could not run, which is not a failed case.

    Args:
        client: The REST client.
        tenant: The tenant slug.
        slug: The contract's handle.
        options: The command's options.

    Returns:
        The contract's result, with ``run`` (the stored run) set; a refused request or a run that
        ended in ``error`` is its ``error``.

    Raises:
        SuiteAborted: The credential was rejected.
    """
    result = ContractResult(label=slug, name=slug, source="saved")
    try:
        body: dict[str, Any] = {"trigger": "cli"}
        message = record_message(commit=options.commit, build_url=options.build_url)
        if options.commit or options.build_url:
            body["message"] = message
        if options.version:
            body["version"] = options.version
        if options.profile:
            body["profile"] = options.profile
        if options.live:
            body["live"] = {"target": options.live, "allow_mutating": bool(options.allow_mutating)}
        case_ids = _saved_case_ids(client, tenant, slug, options)
        if case_ids is not None:
            if not case_ids:
                return result
            body["cases"] = case_ids
        options.progress(f"Running {slug} live against {options.live}…" if options.live else f"Running {slug}…")
        run = _post_json(client, api_paths.saved_contract_runs(tenant, slug), body).json()
        detail = _wait(client, tenant, slug, int(run["number"]), options)
    except _Refused as exc:
        result.error, result.error_exit = str(exc), exc.exit_code
        return result
    run = detail.get("run") or {}
    report = detail.get("report") or {}
    result.run = {key: run.get(key) for key in ("number", "state", "verdict", "trigger", "revision_number", "counts")}
    live = run.get("live")
    if live:
        result.run["live"] = live
    result.spec = str(run.get("spec_ref") or "")
    result.version_label = run.get("version_label")
    result.name = str((report.get("contract") or {}).get("name") or slug)
    if run.get("state") == "error":
        if (live or {}).get("outcome") == LIVE_COULD_NOT_CONNECT:
            target = ((live or {}).get("target") or {}).get("slug") or options.live
            result.error = str(run.get("error") or f"Could not connect to target '{target}'.")
            return result
        result.error = f"run #{run.get('number')} ended in error: {run.get('error') or 'no reason given'}"
        return result
    for index, entry in enumerate(report.get("exchanges") or []):
        position = int(entry.get("position", index))
        result.cases.append(case_from_entry(entry, position=position, name=f"case {position + 1}"))
    return result
