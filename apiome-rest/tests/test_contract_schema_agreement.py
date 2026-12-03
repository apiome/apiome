"""One body, two ways in: its operation and its schema — SCT-9.1 (#7476).

A JSON request body can be checked through its operation (``POST …/contracts/check``) or straight
against its schema (``POST …/schemas/{ref}/validate``). Both must say the same thing about the
schema. For every request body of the SCT-2.7 corpus (``tests/fixtures/contract_check/``) this
test compares:

* **through the operation** — whether the contract check reports ``request.body.schema``;
* **through the schema** — whether :mod:`app.openapi_spec_schema` (what the validate route
  reads for an OpenAPI revision) finds the body invalid against the schema the operation chose.

A case the two disagree on, or that cannot be compared, must be listed with its reason in
``tests/fixtures/contract_check/schema-agreement.json``. Nothing else may be listed.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional

import contract_check_corpus as corpus

from app.change_taxonomy_enum import json_pointer_escape
from app.contract_check_policy import judge_schema
from app.contract_check_schema import SchemaChecker
from app.contract_exchange import header_value, media_type
from app.openapi_request_rules import pick_media
from app.openapi_spec_schema import SpecSchemas
from app.pact_oas_schema import REQUEST
from app.schema_instance_validation import validate_json_instance

#: The listed differences: ``<dialect>/<feature>#<case name>`` → ``{outcome, reason}``.
LISTED = corpus.CORPUS / "schema-agreement.json"

#: The outcomes a listed case may have.
DIFFERS = "differs"
NOT_COMPARED = "not-compared"

#: The finding a contract check gives a body that does not satisfy its schema.
_SCHEMA_CODE = "request.body.schema"


def _body_schema_pointer(schemas: SpecSchemas, operation: str, request: Mapping[str, Any]) -> Optional[str]:
    """The pointer of the schema an operation gives a request's body.

    Args:
        schemas: The spec.
        operation: The operation's pointer.
        request: The canonical request.

    Returns:
        The schema's pointer in the document as it is read, chosen as the request check chooses
        it (:func:`app.openapi_request_rules.pick_media`), or ``None`` when the operation
        declares no schema for the body.
    """
    anchor = schemas.schemas.follow(f"{operation}/requestBody")
    declared = schemas.schemas.node(anchor)
    content = declared.get("content") if isinstance(declared, Mapping) else None
    if not isinstance(content, Mapping) or not content:
        return None
    body = request["body"]
    stated = media_type(header_value(request.get("headers", []), "content-type") or body.get("contentType"))
    key = pick_media(content, stated)
    if key is None:
        return None
    pointer = f"{anchor}/content/{json_pointer_escape(key)}/schema"
    return pointer if isinstance(schemas.schemas.node(pointer), Mapping) else None


def _compare(fixture: corpus.Fixture) -> Dict[str, Dict[str, Any]]:
    """Compare both verdicts for every JSON request body of a fixture.

    Args:
        fixture: The fixture.

    Returns:
        Case key → ``{"outcome": "agrees" | "differs" | "not-compared", "operation": bool,
        "schema": bool}`` (the booleans say whether that way found the body invalid; absent when
        not compared).
    """
    report = corpus.check_fixture(fixture)
    schemas = SpecSchemas(fixture.data["spec"])
    out: Dict[str, Dict[str, Any]] = {}
    for exchange, entry in zip(corpus.case_exchanges(fixture), report["exchanges"]):
        request = exchange.get("request") or {}
        body = request.get("body")
        if not isinstance(body, Mapping) or "json" not in body:
            continue
        key = f"{fixture.key}#{exchange['name']}"
        operation = ((entry.get("resolution") or {}).get("operation") or {}).get("pointer")
        pointer = _body_schema_pointer(schemas, operation, request) if operation else None
        found = schemas.at(pointer) if pointer else None
        if found is None:
            out[key] = {"outcome": NOT_COMPARED}
            continue
        result = validate_json_instance(found.document, body["json"], dialect=found.dialect, retrieve=found.retrieve)
        assert result.validated, f"{key}: the schema at {pointer} could not be used"
        through_operation = any(finding["code"] == _SCHEMA_CODE for finding in entry["findings"])
        through_schema = result.valid is False
        out[key] = {
            "outcome": "agrees" if through_operation == through_schema else DIFFERS,
            "operation": through_operation,
            "schema": through_schema,
        }
    return out


def _all() -> Dict[str, Dict[str, Any]]:
    """Every compared case of the corpus."""
    found: Dict[str, Dict[str, Any]] = {}
    for fixture in corpus.load_fixtures():
        found.update(_compare(fixture))
    return found


def _listed() -> List[Dict[str, Any]]:
    """The listed cases, as written in the file."""
    return list(json.loads(LISTED.read_text(encoding="utf-8"))["cases"])


def test_every_request_body_gets_the_same_verdict_both_ways_or_is_listed() -> None:
    """A body is judged alike through its operation and through its schema, or the list says why not."""
    compared = _all()
    assert len(compared) >= 80, "the corpus lost its JSON request bodies"
    for dialect in corpus.DIALECTS:
        assert any(key.startswith(f"{dialect}/") for key in compared), f"no {dialect} body was compared"
    listed = {entry["key"]: entry for entry in _listed()}
    unlisted = {
        key: result
        for key, result in compared.items()
        if result["outcome"] != "agrees" and listed.get(key, {}).get("outcome") != result["outcome"]
    }
    assert not unlisted, (
        "these bodies are not judged alike through their operation and their schema; fix the check or "
        f"list each in {LISTED.name} with its reason:\n{json.dumps(unlisted, indent=1)}"
    )
    stale = sorted(key for key in listed if compared.get(key, {}).get("outcome") != listed[key]["outcome"])
    assert not stale, f"{LISTED.name} lists cases that are no longer {DIFFERS} / {NOT_COMPARED}: {stale}"


def test_listed_cases_are_sorted_and_give_a_reason() -> None:
    """The list is sorted, unique, and every entry says which outcome it explains and why."""
    entries = _listed()
    keys = [entry["key"] for entry in entries]
    assert keys == sorted(keys) and len(keys) == len(set(keys))
    for entry in entries:
        assert entry["outcome"] in (DIFFERS, NOT_COMPARED), entry["key"]
        assert len(str(entry.get("reason", "")).strip()) > 20, f"{entry['key']}: give the reason"


def test_a_difference_is_seen() -> None:
    """The comparison is not vacuous: the listed ``readOnly`` case really differs."""
    compared = _all()
    case = compared["oas30/bodies#a body without its readOnly id"]
    assert case == {"outcome": DIFFERS, "operation": False, "schema": True}


def test_the_schema_check_says_what_validation_says() -> None:
    """SCT-9.2: for every request body of the corpus, the schema check (provider reading, ``balanced``)
    fails exactly when the validator behind ``POST …/validate`` finds the body invalid."""
    compared = 0
    for fixture in corpus.load_fixtures():
        schemas = SpecSchemas(fixture.data["spec"])
        checker = SchemaChecker(fixture.data["spec"])
        requests = [exchange.get("request") or {} for exchange in corpus.case_exchanges(fixture)]
        bodies = [request["body"]["json"] for request in requests if "json" in (request.get("body") or {})]
        for name in schemas.names():
            target = schemas.named(name)
            assert target is not None
            for body in bodies:
                outcome = schemas.schemas.validate(REQUEST, target.pointer, body)
                verdict = judge_schema(checker.check(name, body)).verdict
                expected = "unchecked" if outcome is None else "failed" if outcome[0] else "passed"
                assert verdict == expected, (fixture.key, name, body)
                compared += 1
    assert compared > 20
