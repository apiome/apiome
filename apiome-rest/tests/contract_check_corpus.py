"""The conformance corpus of the contract check engine — SCT-2.7 (#7384).

``tests/fixtures/contract_check/`` holds, for OpenAPI 3.0 (``oas30/``), OpenAPI 3.1 (``oas31/``)
and Swagger 2.0 (``swagger20/``), one small spec per feature (:data:`FEATURES`) with passing and
failing exchanges. Each fixture's report entries are pinned by a golden file in ``golden/`` (the
same relative path), regenerated with ``pytest tests/test_contract_check_corpus.py --update-golden``.

This module loads the fixtures, runs them through the whole engine
(:func:`app.contract_check_service.check_exchanges`), builds the golden documents, the
performance fixture and the cross-check lane against an independent validator. The tests live in
``tests/test_contract_check_corpus.py``; the README beside the fixtures is the developer guide.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import parse_qsl, urlsplit

from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_check_swagger import is_swagger2, upgrade_for_check
from app.contract_exchange import FORMAT as EXCHANGE_FORMAT
from app.contract_exchange import body_bytes, parse_exchange_json

#: The corpus directory.
CORPUS = Path(__file__).resolve().parent / "fixtures" / "contract_check"
#: Where the golden findings live (``golden/<dialect>/<feature>.json``).
GOLDEN = CORPUS / "golden"
#: The triaged disagreements of the cross-check lane.
ALLOWLIST = CORPUS / "crosscheck-allowlist.json"

#: The dialect directories, in report order.
DIALECTS = ("oas30", "oas31", "swagger20")

#: The features every dialect has a fixture for. The first nine are the ones SCT-2.7 names; the
#: last three hold the rules none of those reach (parameter locations, body handling, responses).
FEATURES = (
    "styles",
    "composition",
    "discriminator",
    "nullable",
    "formats",
    "additional-properties",
    "recursive-ref",
    "content-negotiation",
    "security",
    "parameters",
    "bodies",
    "responses",
)

#: The day every corpus check runs on, so an ignore rule's expiry never moves a golden.
CORPUS_DAY = date(2026, 11, 30)

#: The verdicts a case may declare.
CASE_VERDICTS = ("passed", "failed")

#: Report entry keys left out of a golden: the position and the request echo restate the
#: fixture, and the profile is the run's (always ``balanced``).
_ENTRY_NOISE = ("index", "request", "profile")


@dataclass(frozen=True)
class Fixture:
    """One corpus fixture.

    Attributes:
        dialect: ``oas30``, ``oas31`` or ``swagger20``.
        feature: The feature it exercises (one of :data:`FEATURES`).
        path: The fixture file.
        data: Its parsed content: ``description``, ``spec``, ``cases`` and optionally ``mode``.
    """

    dialect: str
    feature: str
    path: Path
    data: Mapping[str, Any]

    @property
    def key(self) -> str:
        """``<dialect>/<feature>``, the fixture's id in tests and the allowlist."""
        return f"{self.dialect}/{self.feature}"

    @property
    def golden_path(self) -> Path:
        """The golden file pinning this fixture's findings."""
        return GOLDEN / self.dialect / f"{self.feature}.json"

    @property
    def cases(self) -> List[Mapping[str, Any]]:
        """The fixture's cases: ``name``, ``verdict`` (the expectation) and ``exchange``."""
        return list(self.data["cases"])

    @property
    def mode(self) -> str:
        """How responses are read: ``provider`` (the default) or ``consumer``."""
        return str(self.data.get("mode", "provider"))


def load_fixtures() -> List[Fixture]:
    """Every corpus fixture, by dialect then feature name.

    Returns:
        The fixtures; files outside :data:`DIALECTS` directories are not read.
    """
    fixtures = []
    for dialect in DIALECTS:
        for path in sorted((CORPUS / dialect).glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            fixtures.append(Fixture(dialect=dialect, feature=path.stem, path=path, data=data))
    return fixtures


def case_exchanges(fixture: Fixture) -> List[Dict[str, Any]]:
    """The fixture's exchanges in canonical form, each named after its case.

    Args:
        fixture: The fixture.

    Returns:
        The exchanges, read through the exchange document parser (so a malformed case fails
        loudly rather than being checked as something else).
    """
    exchanges = [{"name": case["name"], **case["exchange"]} for case in fixture.cases]
    document = parse_exchange_json(json.dumps({"format": EXCHANGE_FORMAT, "exchanges": exchanges}))
    return list(document["exchanges"])


def check_fixture(fixture: Fixture) -> Dict[str, Any]:
    """Check every case of a fixture through the whole engine.

    Args:
        fixture: The fixture.

    Returns:
        The check report (balanced profile, no ignore rules, the fixture's mode).
    """
    spec = CheckSpec(ref=f"corpus/{fixture.key}", document=fixture.data["spec"])
    return check_exchanges(spec, case_exchanges(fixture), mode=fixture.mode, today=CORPUS_DAY)


def golden_document(fixture: Fixture, report: Mapping[str, Any]) -> Dict[str, Any]:
    """The golden document of a fixture: each case's report entry without the noise.

    Args:
        fixture: The fixture.
        report: Its report from :func:`check_fixture`.

    Returns:
        ``{"fixture", "verdict", "cases": [entry, …]}``; an entry keeps its name, resolution,
        verdict, findings (code, severity, both pointers, message, expected / actual), the parts
        left unchecked and the response key.
    """
    cases = [{key: value for key, value in entry.items() if key not in _ENTRY_NOISE} for entry in report["exchanges"]]
    return {"fixture": fixture.key, "verdict": report["verdict"], "cases": cases}


def dump_golden(document: Mapping[str, Any]) -> str:
    """A golden document as committed: two-space JSON, keys in report order, a final newline."""
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def produced_codes(reports: Sequence[Mapping[str, Any]]) -> Dict[str, List[str]]:
    """Which fixtures produce each rule code.

    Args:
        reports: The reports of the fixtures, each with a ``spec.ref`` of ``corpus/<key>``.

    Returns:
        Code → the fixture keys whose cases report it (ignored findings included), sorted.
    """
    found: Dict[str, set] = {}
    for report in reports:
        key = report["spec"]["ref"].removeprefix("corpus/")
        for entry in report["exchanges"]:
            for finding in entry.get("findings", []):
                found.setdefault(finding["code"], set()).add(key)
    return {code: sorted(keys) for code, keys in sorted(found.items())}


# --- Performance fixture -------------------------------------------------------------------------

#: The performance fixture's shape: SCT-2.7's "5,000 exchanges × 2,000 operations".
PERF_OPERATIONS = 2_000
PERF_EXCHANGES = 5_000


def perf_spec(operations: int = PERF_OPERATIONS) -> Dict[str, Any]:
    """A generated OpenAPI 3.0 spec with ``operations`` operations (a GET and a PUT per path).

    Each path ``/r{i}/{id}`` has an integer path parameter; the GET takes an optional query
    parameter and answers an ``Item`` object, the PUT requires an ``Item`` body and answers one.

    Args:
        operations: How many operations (rounded down to an even number).

    Returns:
        The spec.
    """
    item_ref = {"$ref": "#/components/schemas/Item"}
    json_item = {"application/json": {"schema": item_ref}}
    id_param = {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
    paths: Dict[str, Any] = {}
    for i in range(operations // 2):
        paths[f"/r{i}/{{id}}"] = {
            "parameters": [id_param],
            "get": {
                "operationId": f"get{i}",
                "parameters": [{"name": "q", "in": "query", "schema": {"type": "string", "maxLength": 8}}],
                "responses": {"200": {"description": "ok", "content": json_item}},
            },
            "put": {
                "operationId": f"put{i}",
                "requestBody": {"required": True, "content": json_item},
                "responses": {"200": {"description": "ok", "content": json_item}},
            },
        }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Performance fixture", "version": "1.0.0"},
        "servers": [{"url": "https://api.example.com"}],
        "paths": paths,
        "components": {
            "schemas": {
                "Item": {
                    "type": "object",
                    "required": ["id", "name"],
                    "properties": {
                        "id": {"type": "integer", "minimum": 1},
                        "name": {"type": "string", "minLength": 1},
                        "tags": {"type": "array", "items": {"type": "string"}},
                    },
                }
            }
        },
    }


def perf_exchanges(count: int = PERF_EXCHANGES, operations: int = PERF_OPERATIONS) -> List[Dict[str, Any]]:
    """``count`` exchanges spread over the operations of :func:`perf_spec`.

    Exchange ``n`` goes to path ``(n * 7) % (operations / 2)`` — a permutation of the paths for
    each run of ``operations / 2`` exchanges — with a PUT in even runs and a GET in odd ones, so
    every operation is reached once ``count`` is at least ``operations``. Every fifth exchange
    carries a defect (a string id in the answer): 80 % passed, 20 % failed.

    Args:
        count: How many exchanges.
        operations: The spec's operation count.

    Returns:
        Canonical exchanges (not yet read through the parser).
    """
    json_type = [{"name": "Content-Type", "value": "application/json"}]
    paths = max(operations // 2, 1)
    exchanges = []
    for n in range(count):
        i = (n * 7) % paths
        item: Dict[str, Any] = {"id": n + 1, "name": f"item {n}", "tags": ["a", "b"]}
        answer = dict(item, id=str(n + 1)) if n % 5 == 4 else item
        response = {"status": 200, "headers": json_type, "body": {"contentType": "application/json", "json": answer}}
        if (n // paths) % 2:
            request = {"method": "GET", "url": f"https://api.example.com/r{i}/{n + 1}?q=x{n % 10}"}
        else:
            request = {
                "method": "PUT",
                "url": f"https://api.example.com/r{i}/{n + 1}",
                "headers": json_type,
                "body": {"contentType": "application/json", "json": item},
            }
        exchanges.append({"request": request, "response": response})
    return exchanges


# --- Cross-check lane ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Disagreement:
    """One side of one case on which the engine and the independent validator disagree.

    Attributes:
        key: ``<dialect>/<feature>#<case name>/<side>`` — the allowlist key.
        ours: Whether the engine found that side invalid (an error-severity finding).
        theirs: Whether the independent validator did.
        detail: The independent validator's first error, or the engine's first error code.
    """

    key: str
    ours: bool
    theirs: bool
    detail: str


def crosscheck_validator() -> Optional[Any]:
    """The independent validator of the cross-check lane, when one is installed.

    Returns:
        The ``openapi_core`` module, or ``None`` when it cannot be imported (the lane is skipped).
    """
    try:
        import openapi_core  # noqa: PLC0415 - optional, imported only for the lane
    except ImportError:
        return None
    return openapi_core


def _header_map(headers: Sequence[Mapping[str, str]]) -> Dict[str, str]:
    """Ordered header pairs as a map; a repeated header joins its values with ``, ``."""
    out: Dict[str, str] = {}
    for header in headers or []:
        name = header["name"]
        out[name] = f"{out[name]}, {header['value']}" if name in out else header["value"]
    return out


def _body_bytes(body: Optional[Mapping[str, Any]]) -> Optional[bytes]:
    """The bytes of a canonical body (``json``, ``text`` or ``base64``), or ``None``."""
    if not body:
        return None
    return body_bytes(body)


def _mock_request(request: Mapping[str, Any], server: str) -> Any:
    """An ``openapi_core`` request built from a canonical one.

    Args:
        request: The canonical request.
        server: The server URL the spec declares (the request's host when it has a full URL).

    Returns:
        A ``MockRequest``.
    """
    from openapi_core.testing import MockRequest  # noqa: PLC0415
    from werkzeug.datastructures import ImmutableMultiDict  # noqa: PLC0415 - an openapi_core dependency

    target = request.get("url") or request.get("path") or "/"
    parts = urlsplit(target)
    query = parse_qsl(parts.query, keep_blank_values=True) + [(q["name"], q["value"]) for q in request.get("query", [])]
    headers = _header_map(request.get("headers", []))
    cookies: Dict[str, str] = {}
    for name, value in headers.items():
        if name.lower() == "cookie":
            for item in value.split(";"):
                key, _, text = item.strip().partition("=")
                if key:
                    cookies[key] = text
    body = request.get("body") or {}
    content_type = body.get("contentType") or next(
        (value for name, value in headers.items() if name.lower() == "content-type"), ""
    )
    server_parts = urlsplit(server)
    host = f"{parts.scheme}://{parts.netloc}" if parts.netloc else f"{server_parts.scheme}://{server_parts.netloc}"
    return MockRequest(
        host,
        request["method"].lower(),
        parts.path,
        args=ImmutableMultiDict(query),
        headers=headers,
        cookies=cookies,
        data=_body_bytes(body),
        content_type=content_type,
    )


def _mock_response(response: Mapping[str, Any]) -> Any:
    """An ``openapi_core`` response built from a canonical one."""
    from openapi_core.testing import MockResponse  # noqa: PLC0415

    headers = _header_map(response.get("headers", []))
    body = response.get("body") or {}
    content_type = body.get("contentType") or next(
        (value for name, value in headers.items() if name.lower() == "content-type"), ""
    )
    return MockResponse(
        _body_bytes(body) or b"", status_code=response["status"], headers=headers, content_type=content_type
    )


def _first_error(errors: Sequence[Any]) -> str:
    """A one-line description of an ``openapi_core`` error and its causes."""
    if not errors:
        return ""
    error = errors[0]
    text = f"{type(error).__name__}: {error}"
    cause = getattr(error, "__cause__", None)
    if cause is not None:
        text += f" ({type(cause).__name__}: {cause})"
    return " ".join(text.split())[:300]


def _independent_errors(api: Any, server: str, exchange: Mapping[str, Any]) -> Dict[str, List[Any]]:
    """The independent validator's errors for each side of one exchange.

    Args:
        api: The validator's ``OpenAPI`` object for the spec.
        server: The server URL a request without a host is sent to.
        exchange: The canonical exchange.

    Returns:
        ``{"request": [...], "response": [...]}`` — a side the exchange does not carry is absent.
    """
    request = _mock_request(exchange["request"], server)
    out: Dict[str, List[Any]] = {"request": list(api.iter_request_errors(request))}
    if exchange.get("response"):
        out["response"] = list(api.iter_response_errors(request, _mock_response(exchange["response"])))
    return out


def _engine_errors(entry: Mapping[str, Any], side: str) -> List[str]:
    """The engine's error-severity finding codes on one side of a report entry."""
    return [
        finding["code"]
        for finding in entry.get("findings", [])
        if finding["severity"] == "error" and finding["code"].startswith(f"{side}.")
    ]


def crosscheck_fixture(openapi_core: Any, fixture: Fixture, report: Mapping[str, Any]) -> List[Disagreement]:
    """Run a fixture's exchanges through the independent validator and compare each side.

    A side is compared only when the engine resolved the exchange and checked that side without
    leaving any part of it unchecked (an unchecked part is no verdict to agree with). Swagger 2.0
    specs are handed over as the engine's own OpenAPI 3.0 rewrite, since the validator reads only
    OpenAPI 3.x.

    Args:
        openapi_core: The validator module (from :func:`crosscheck_validator`).
        fixture: The fixture.
        report: Its report from :func:`check_fixture`.

    Returns:
        The disagreements, in case order.
    """
    spec = fixture.data["spec"]
    if is_swagger2(spec):
        spec = upgrade_for_check(spec)
    api = openapi_core.OpenAPI.from_dict(dict(spec))
    servers = spec.get("servers") or []
    server = servers[0]["url"] if servers and "://" in servers[0]["url"] else "https://api.example.com"
    out: List[Disagreement] = []
    for case, entry in zip(case_exchanges(fixture), report["exchanges"]):
        if entry["resolution"]["outcome"] != "matched" or not case.get("request"):
            continue
        try:
            theirs = _independent_errors(api, server, case)
        except Exception as exc:  # noqa: BLE001 - a validator crash is a disagreement to triage
            theirs = {"request": [exc], "response": [exc] if case.get("response") else []}
            if not case.get("response"):
                theirs.pop("response")
        skipped_sides = {item["exchangePointer"].split("/")[1] for item in entry.get("unchecked", [])}
        for side, errors in theirs.items():
            if side in skipped_sides:
                continue
            ours = _engine_errors(entry, side)
            if bool(ours) != bool(errors):
                detail = _first_error(errors) if errors else ", ".join(sorted(set(ours)))
                key = f"{fixture.key}#{entry.get('name')}/{side}"
                out.append(Disagreement(key=key, ours=bool(ours), theirs=bool(errors), detail=detail))
    return out


#: The reason ``--update-golden`` gives a disagreement nobody has triaged yet.
UNTRIAGED = "untriaged"

#: The allowlist's format marker.
ALLOWLIST_FORMAT = "apiome.contract-check.crosscheck-allowlist/v1"


def validator_label(openapi_core: Any) -> str:
    """The validator the allowlist was triaged against, with the schema validator underneath it.

    Verdicts move with ``openapi-schema-validator`` too, so both versions are recorded
    (``openapi-core 0.23.1 / openapi-schema-validator 0.8.1``).
    """
    from importlib.metadata import PackageNotFoundError, version  # noqa: PLC0415

    try:
        schema_validator = version("openapi-schema-validator")
    except PackageNotFoundError:  # pragma: no cover - a dependency of openapi-core
        schema_validator = "unknown"
    core = getattr(openapi_core, "__version__", "unknown")
    return f"openapi-core {core} / openapi-schema-validator {schema_validator}"


def load_allowlist() -> Dict[str, Dict[str, Any]]:
    """The triaged disagreements: allowlist key → ``{key, ours, theirs, reason}``."""
    if not ALLOWLIST.exists():
        return {}
    data = json.loads(ALLOWLIST.read_text(encoding="utf-8"))
    return {entry["key"]: entry for entry in data["disagreements"]}


def write_allowlist(
    disagreements: Sequence[Disagreement], previous: Mapping[str, Mapping[str, Any]], *, validator: str
) -> None:
    """Rewrite the allowlist from the lane's disagreements.

    A disagreement the previous allowlist explains (same key, same direction) keeps its reason; a
    new one gets :data:`UNTRIAGED`; an entry the lane no longer disagrees on is dropped.

    Args:
        disagreements: What the lane found.
        previous: The allowlist before the run.
        validator: The validator and version the lane ran (recorded in the file).
    """
    entries = []
    for item in sorted(disagreements, key=lambda d: d.key):
        old = previous.get(item.key)
        same = old is not None and (old["ours"], old["theirs"]) == (item.ours, item.theirs)
        reason = old["reason"] if same else UNTRIAGED
        entries.append({"key": item.key, "ours": item.ours, "theirs": item.theirs, "reason": reason})
    document = {
        "format": ALLOWLIST_FORMAT,
        "description": (
            "Disagreements between the contract check engine and an independent validator on the "
            "conformance corpus, each triaged with a reason. ours / theirs: whether that side of the "
            "exchange was found invalid. Regenerate with pytest tests/test_contract_check_corpus.py "
            "--update-golden (with openapi-core installed), then replace every 'untriaged' reason."
        ),
        "validator": validator,
        "disagreements": entries,
    }
    ALLOWLIST.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def allowlist_keys(fixtures: Sequence[Fixture]) -> List[str]:
    """Every key an allowlist entry may name: each case's request and response side.

    Args:
        fixtures: The corpus.

    Returns:
        ``<dialect>/<feature>#<case name>/<side>`` for every case and side.
    """
    keys = []
    for fixture in fixtures:
        for case in fixture.cases:
            for side in ("request", "response"):
                if side in case["exchange"]:
                    keys.append(f"{fixture.key}#{case['name']}/{side}")
    return keys


def triage(
    disagreements: Sequence[Disagreement], allowlist: Mapping[str, Mapping[str, Any]]
) -> Tuple[List[Disagreement], List[str]]:
    """Split the lane's disagreements against the allowlist.

    Args:
        disagreements: What the lane found.
        allowlist: The triaged entries.

    Returns:
        ``(untriaged, stale)``: disagreements the allowlist does not name (or names with the other
        direction), and allowlist keys the lane no longer disagrees on.
    """
    found = {item.key: item for item in disagreements}
    untriaged = [
        item
        for item in disagreements
        if item.key not in allowlist
        or (allowlist[item.key]["ours"], allowlist[item.key]["theirs"]) != (item.ours, item.theirs)
    ]
    stale = sorted(key for key in allowlist if key not in found)
    return untriaged, stale
