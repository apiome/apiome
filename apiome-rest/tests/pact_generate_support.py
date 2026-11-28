"""Shared fixtures for the pact generator tests (PFX-9.2, #7320).

* :func:`call` builds one stored capture call in the shape ``mock_consumer_capture_call`` rows are
  read back as (:func:`app.pact_capture_store.list_calls`).
* :func:`random_session` makes a seeded, random capture session against an OpenAPI document: every
  response body is an instance of the spec's schema, as the mock answers — the input of the
  property test that a generated pact is always compatible with the mocked spec.
* :func:`mismatches` judges one captured response against one generated interaction with the
  verifier's own engine (:mod:`app.pact_value_match`).
"""

from __future__ import annotations

import json
import random
import re
import string
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from app.contract_suite_pact import compile_pact_suite
from app.pact_generate_spec import SpecView
from app.pact_value_match import match_response

GOLDEN_DIR = Path(__file__).parent / "golden" / "pact_generate"


def call(
    call_id: int,
    path: str,
    status: int,
    body: Any = None,
    *,
    method: str = "GET",
    template: Optional[str] = "<auto>",
    origin: str = "spec",
    scenario: Optional[str] = None,
    request_body: Any = None,
    query: Sequence[Sequence[str]] = (),
    request_headers: Optional[Mapping[str, str]] = None,
    media_type: Optional[str] = "application/json",
    redacted: Sequence[str] = (),
    origin_detail: Optional[str] = None,
    mock_session: Optional[str] = None,
) -> Dict[str, Any]:
    """One stored call.

    Args:
        call_id: The row id.
        path: The request path.
        status: The response status.
        body: The response body as stored (``None``: none).
        method: The request method.
        template: The spec path; ``"<auto>"`` takes ``path`` itself, ``None`` means off-spec.
        origin: The stored origin.
        scenario: The scenario in effect.
        request_body: The request body as stored.
        query: ``(name, value)`` pairs.
        request_headers: Request headers (a ``user-agent`` is always added).
        media_type: The response media type.
        redacted: Pointers redaction removed (``/response/body/email``).
        origin_detail: The mock's account of the answer.
        mock_session: The ``X-Mock-Session`` digest.

    Returns:
        The call dictionary.
    """
    headers = {"user-agent": "orders-ui/3.4.0", **dict(request_headers or {})}
    request: Dict[str, Any] = {
        "method": method,
        "path": path,
        "query": [{"name": name, "value": value} for name, value in query],
        "headers": headers,
        "body": request_body,
    }
    if request_body is not None:
        request["mediaType"] = "application/json"
    response: Dict[str, Any] = {"status": status, "headers": {}, "body": body}
    if media_type:
        response["mediaType"] = media_type
        response["headers"]["content-type"] = media_type
    return {
        "id": call_id,
        "method": method,
        "path": path,
        "path_template": path if template == "<auto>" else template,
        "operation_key": None,
        "status": status,
        "origin": origin,
        "origin_detail": origin_detail,
        "scenario": scenario,
        "mock_session": mock_session,
        "request": request,
        "response": response,
        "redactions": [
            {"pointer": pointer, "rule": "pattern:email", "reason": "an email address"} for pointer in redacted
        ],
        "redaction_count": len(redacted),
    }


def load_json(path: Path) -> Any:
    """Read a JSON fixture."""
    return json.loads(path.read_text(encoding="utf-8"))


# -------------------------------------------------------------------------------------------------
# Random sessions
# -------------------------------------------------------------------------------------------------


def _instance(view: SpecView, schema: Any, rng: random.Random, depth: int = 0) -> Any:
    """A random instance of a schema (the subset the fixture specs use)."""
    schema = view.resolve(schema)
    if not isinstance(schema, Mapping):
        return rng.choice(["x", 1, True])
    if "allOf" in schema:
        merged: Dict[str, Any] = {}
        for member in schema["allOf"]:
            value = _instance(view, member, rng, depth + 1)
            if isinstance(value, dict):
                merged.update(value)
        return merged
    if "oneOf" in schema or "anyOf" in schema:
        return _instance(view, rng.choice(schema.get("oneOf") or schema.get("anyOf")), rng, depth + 1)
    if "enum" in schema:
        return rng.choice(schema["enum"])
    kinds = schema.get("type", "object")
    kind = rng.choice(kinds) if isinstance(kinds, list) else kinds
    if kind == "null":
        return None
    if kind == "object":
        out: Dict[str, Any] = {}
        required = set(schema.get("required") or [])
        for name, child in (schema.get("properties") or {}).items():
            if name in required or rng.random() < 0.7:
                out[name] = _instance(view, child, rng, depth + 1)
        return out
    if kind == "array":
        count = 0 if depth > 4 else rng.randint(0, 3)
        return [_instance(view, schema.get("items") or {}, rng, depth + 1) for _ in range(count)]
    if kind == "integer":
        return rng.randint(int(schema.get("minimum", 0)), int(schema.get("maximum", 10_000)))
    if kind == "number":
        return round(rng.uniform(0, 1000), 2)
    if kind == "boolean":
        return rng.random() < 0.5
    fmt = schema.get("format")
    if fmt == "uuid":
        return "%08x-%04x-4%03x-8%03x-%012x" % tuple(rng.getrandbits(bits) for bits in (32, 16, 12, 12, 48))
    if fmt == "date-time":
        return f"2024-0{rng.randint(1, 9)}-1{rng.randint(0, 9)}T0{rng.randint(0, 9)}:00:00Z"
    if fmt == "date":
        return f"2024-0{rng.randint(1, 9)}-1{rng.randint(0, 9)}"
    if schema.get("pattern") == "^SKU-\\d+$":
        return f"SKU-{rng.randint(1, 999)}"
    return "".join(rng.choice(string.ascii_lowercase) for _ in range(rng.randint(1, 8)))


def _concrete_path(view: SpecView, method: str, template: str, rng: random.Random) -> str:
    schemas = view.parameter_schemas(method, template, "path")

    def value(found: "re.Match[str]") -> str:
        return str(_instance(view, schemas.get(found.group(1)) or {"type": "string"}, rng))

    return re.sub(r"\{([^{}/]+)\}", value, template)


def random_session(document: Mapping[str, Any], rng: random.Random, calls: int = 30) -> List[Dict[str, Any]]:
    """A random capture session against a spec: answers that are instances of its schemas.

    Most calls are ordinary spec answers; some are scenario or stateful-session answers (same
    shapes, a provider state), some are chaos-injected or off-spec (which must be left out),
    and some had a response field removed by redaction.

    Args:
        document: The OpenAPI document.
        rng: The seeded generator.
        calls: How many calls.

    Returns:
        The stored calls.
    """
    view = SpecView(document)
    operations = [
        (method.upper(), template, status, response)
        for template, item in document["paths"].items()
        for method, operation in item.items()
        if method in ("get", "post", "put", "patch", "delete")
        for status, response in operation.get("responses", {}).items()
    ]
    out: List[Dict[str, Any]] = []
    for call_id in range(1, calls + 1):
        method, template, status, response = rng.choice(operations)
        path = _concrete_path(view, method, template, rng)
        content = (view.resolve(response) or {}).get("content") or {}
        schema = (content.get("application/json") or {}).get("schema")
        body = _instance(view, schema, rng) if schema is not None else None
        origin = rng.choice(["spec"] * 6 + ["scenario", "session", "chaos", "off-spec"])
        redacted: List[str] = []
        if isinstance(body, dict) and body and rng.random() < 0.2:
            key = rng.choice(sorted(body))
            del body[key]
            redacted.append(f"/response/body/{key}")
        out.append(
            call(
                call_id,
                path if origin != "off-spec" else "/not-in-the-spec",
                int(status) if origin != "chaos" else 503,
                body,
                method=method,
                template=template if origin != "off-spec" else None,
                origin=origin,
                scenario=rng.choice(["empty", "busy"]) if origin == "scenario" else None,
                request_body={"amount": 1} if method == "POST" else None,
                media_type="application/json" if schema is not None else None,
                redacted=redacted,
            )
        )
    return out


# -------------------------------------------------------------------------------------------------
# Judging a response against a generated interaction
# -------------------------------------------------------------------------------------------------


def mismatches(pact: Mapping[str, Any], index: int, stored: Mapping[str, Any]) -> List[str]:
    """Judge one captured response against one interaction of a generated pact.

    Args:
        pact: The generated pact.
        index: The interaction's position.
        stored: The captured call.

    Returns:
        The verifier's mismatch messages; empty when the response satisfies the interaction.
    """
    document = {**pact, "interactions": [pact["interactions"][index]]}
    manifest = compile_pact_suite(document, consumer="c", provider="p")
    case = manifest.cases[0]
    assert case.pact is not None
    response = stored["response"]
    body = response.get("body")
    content = b"" if body is None else (body.encode() if isinstance(body, str) else json.dumps(body).encode())
    headers = {"Content-Type": response.get("mediaType") or "application/json"}
    return [found.message for found in match_response(case.pact.response, headers=headers, content=content)]
