"""Redaction of stored contract exchanges — SCT-3.7 (#7391).

Recorded traffic carries tokens, cookies and personal data. A saved contract case must never become
a place where those are kept and shown to every member who can view the contract, so every exchange
goes through this module before :mod:`app.contract_store` writes it (the store *requires* a
redactor: :data:`app.contract_model.Redactor`).

What it does, in order:

1. **Credentials are replaced with a typed placeholder** that still satisfies the check engine's
   presence checks (SCT-2.2 only reads the scheme word of ``Authorization`` and the *names* of
   cookies, headers and query parameters):

   * ``Authorization`` / ``Proxy-Authorization`` keep their scheme word: ``Bearer redacted-token``,
     ``Basic cmVkYWN0ZWQ6cmVkYWN0ZWQ=`` (base64 of ``redacted:redacted``);
   * ``Cookie`` keeps every cookie name, each value becomes ``redacted``; ``Set-Cookie`` keeps the
     cookie name and its attributes;
   * every other credential header or query value (``X-API-Key``, ``access_token``, …, and the
     carriers of the spec's ``apiKey`` security schemes) becomes ``redacted-credential``.

   When the spec declares the parameter with a schema the placeholder does not satisfy (a pattern,
   an enum, a number), the schema's example is used instead.

2. **The mock's redaction rules are reused, not re-implemented.** Which header, query value or body
   field is sensitive is decided by :func:`app.mock_capture.redact_exchange` — the always-on
   credential rules, credential-shaped names and values, JSON Web Tokens and the version's own
   ``proxyCapture.redaction`` additions (headers, query parameters, body fields, value patterns).
   Contracts always add the mock's ``creditCard`` pattern, filtered by the Luhn checksum so a long
   numeric id is not taken for a card.

3. **The secret scanner** (:func:`app.intake_secret_scrub.scrub_document_text`) runs over query
   values and bodies: provider key shapes, secret-named assignments, URL credentials and, unless
   turned off, high-entropy tokens.

4. **A replaced body field or query value is restored** from the spec — the schema's ``example``,
   ``default``, ``enum`` or a value synthesized from its type, format and pattern (the same
   :func:`app.pact_generate_scenarios.example_value` the pact generator restores redacted fields
   with) — so the case still validates. When the spec says nothing about the location, a value of
   the original's JSON type is used (``"redacted"``, ``0``, ``false``, ``{}``, ``[]``).

5. **Every replaced location is recorded** as an RFC 6901 pointer into the stored exchange
   (``/request/headers/0/value``, ``/request/query/1/value``, ``/request/url``,
   ``/response/body/json/card/number``) — the case's redaction list.

6. **Fail closed.** The redacted exchange is scanned again; anything still flagged outside a
   location that was already replaced raises :class:`ContractRedactionError` and nothing is stored.

A text body is scrubbed in place by the secret scanner (each secret becomes ``«redacted»``); a
binary (``base64``) body is stored as sent, because no rule can read it.

A **schema case** (SCT-9.6) is a payload document, not an exchange: its ``body`` is redacted by the
rules a request body is, a replaced value is restored from the schema the case names, and the pointers
are into the document (``/body/json/card/number``).

Stateless checks (SCT-2.5) store nothing and redact nothing; they use the same credential names
(:mod:`app.contract_credentials`) to never echo a credential in a finding or a report.

Pure: no I/O.
"""

from __future__ import annotations

import base64
import copy
import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from .contract_check_resolve import OperationIndex, resolve_exchange
from .contract_check_styles import parse_cookie_header
from .contract_check_swagger import is_swagger2, upgrade_for_check
from .contract_credentials import (
    CREDENTIAL_PLACEHOLDER,
    query_pairs,
    rewrite_target,
)
from .contract_exchange import PROTOCOL_GRPC
from .contract_model import ContractInvalidError, Redactor
from .contract_payload import is_payload
from .intake_secret_scrub import scrub_document_text
from .mock_capture import (
    canonical_capture_policy,
    capture_policy_from_storage,
    redact_exchange,
)
from .mock_schema_validation import validate_value
from .openapi_spec_schema import COMPONENT_SCHEMAS_POINTER
from .pact_generate_scenarios import example_value
from .pact_generate_spec import SpecView

__all__ = [
    "BASIC_PLACEHOLDER",
    "CODE_REDACTION_INCOMPLETE",
    "COOKIE_PLACEHOLDER",
    "CREDENTIAL_PLACEHOLDER",
    "ContractRedactionError",
    "Redaction",
    "RedactionResult",
    "TEXT_PLACEHOLDER",
    "TOKEN_PLACEHOLDER",
    "build_redactor",
    "redact_case_exchange",
]

#: What follows the scheme word of a redacted ``Authorization`` header (``Bearer redacted-token``).
TOKEN_PLACEHOLDER = "redacted-token"

#: The credentials of a redacted ``Basic`` authorization: base64 of ``redacted:redacted``.
BASIC_PLACEHOLDER = base64.b64encode(b"redacted:redacted").decode("ascii")

#: The value of every redacted cookie.
COOKIE_PLACEHOLDER = "redacted"

#: A redacted string the spec gives no example for.
TEXT_PLACEHOLDER = "redacted"

#: ``contracts-redaction-incomplete``: something credential-shaped survived redaction.
CODE_REDACTION_INCOMPLETE = "contracts-redaction-incomplete"

#: The pattern contracts always add to the version's own redaction rules.
_CARD_PATTERN = "creditCard"

#: Header names whose values are written as ``<scheme> <credentials>``.
_AUTHORIZATION_HEADERS = frozenset({"authorization", "proxy-authorization"})

#: Rules whose hit is a credential (a typed placeholder) rather than personal data (an example).
_CREDENTIAL_RULES = frozenset(
    {
        "always-header",
        "always-query",
        "credential-header",
        "credential-query",
        "credential-field",
        "jwt-value",
        "security-scheme",
        "url-userinfo",
    }
)

Json = Dict[str, Any]


def _luhn(text: str) -> bool:
    """Whether the digits of ``text`` pass the Luhn checksum card numbers carry."""
    digits = [int(ch) for ch in text if ch.isdigit()]
    if len(digits) < 13:
        return False
    total = 0
    for position, digit in enumerate(reversed(digits)):
        if position % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _escape(token: Any) -> str:
    """Escape one RFC 6901 pointer token."""
    return str(token).replace("~", "~0").replace("/", "~1")


def _unescape(token: str) -> str:
    """Unescape one RFC 6901 pointer token."""
    return token.replace("~1", "/").replace("~0", "~")


def _covers(outer: str, inner: str) -> bool:
    """Whether pointer ``outer`` is ``inner`` or one of its ancestors."""
    return inner == outer or inner.startswith(outer + "/")


def _text(value: Any) -> str:
    """A JSON value written as a header or query value (``true``, ``0``, ``{"a":1}``)."""
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _typed_fallback(original: Any) -> Any:
    """A value of the original's JSON type, for a location the spec says nothing about."""
    if isinstance(original, bool):
        return False
    if isinstance(original, (int, float)):
        return 0
    if isinstance(original, Mapping):
        return {}
    if isinstance(original, list):
        return []
    if original is None:
        return None
    return TEXT_PLACEHOLDER


@dataclass(frozen=True)
class Redaction:
    """One location of a stored exchange whose value redaction replaced.

    Attributes:
        pointer: RFC 6901 pointer into the stored exchange (``/request/headers/0/value``).
        rule: What fired: a mock rule (``always-header``, ``credential-field``, ``jwt-value``,
            ``policy-field``, ``pattern:creditCard``, …), ``security-scheme``, ``url-userinfo`` or
            ``secret-scanner:<secret type>``.
        reason: One sentence a reviewer can read without knowing the rule names.
    """

    pointer: str
    rule: str
    reason: str

    def as_dict(self) -> Dict[str, str]:
        """The JSON form: ``{"pointer", "rule", "reason"}``."""
        return {"pointer": self.pointer, "rule": self.rule, "reason": self.reason}


@dataclass(frozen=True)
class RedactionResult:
    """An exchange as it may be stored, and what was replaced in it.

    Attributes:
        exchange: The redacted exchange (a new object; the input is never changed).
        redactions: Every replaced location, in exchange order, one entry per pointer.
    """

    exchange: Json
    redactions: Tuple[Redaction, ...]

    @property
    def pointers(self) -> List[str]:
        """The case's redaction list: the replaced locations' pointers."""
        return [redaction.pointer for redaction in self.redactions]


class ContractRedactionError(ContractInvalidError):
    """``contracts-redaction-incomplete``: something credential-shaped survived redaction.

    Raised instead of storing the case; the message names the location, never the value.
    """

    code = CODE_REDACTION_INCOMPLETE


@dataclass(frozen=True)
class _Hit:
    """One sensitive value found by a scan (before anything is replaced)."""

    pointer: str
    rule: str
    reason: str
    query_index: Optional[int] = None  # a pair of the query string inside ``url`` / ``path``

    @property
    def credential(self) -> bool:
        return self.rule in _CREDENTIAL_RULES


class _ContractRedactor:
    """The redaction rules for one spec and one version's mock settings.

    Build it once (:func:`build_redactor`) and call it for every case of a save.
    """

    def __init__(self, document: Optional[Mapping[str, Any]], policy: Mapping[str, Any], entropy: bool) -> None:
        doc: Mapping[str, Any] = document if isinstance(document, Mapping) else {}
        if doc and is_swagger2(doc):
            doc = upgrade_for_check(doc)
        self.document: Mapping[str, Any] = doc
        self.spec = SpecView(doc)
        self.index = OperationIndex.from_document(doc) if doc.get("paths") else None
        self.entropy = entropy
        canonical = canonical_capture_policy(policy)
        own = canonical.get("redaction") if isinstance(canonical.get("redaction"), Mapping) else {}
        self.chosen_patterns = frozenset(own.get("patterns", ()))
        # Cookie carriers need nothing extra: every cookie value is replaced.
        headers, queries, _ = self._scheme_carriers()
        self.scheme_headers = frozenset(name.lower() for name in headers)
        self.scheme_queries = frozenset(queries)
        # The version's rules, plus the spec's apiKey carriers and the card pattern.
        redaction = dict(own)
        redaction["headers"] = sorted(set(own.get("headers", ())) | set(headers))
        redaction["queryParams"] = sorted(set(own.get("queryParams", ())) | set(queries))
        redaction["patterns"] = sorted(set(own.get("patterns", ())) | {_CARD_PATTERN})
        self.policy: Json = {**canonical, "redaction": redaction}

    # -- spec ---------------------------------------------------------------------------------

    def _scheme_carriers(self) -> Tuple[List[str], List[str], List[str]]:
        """The header, query and cookie names the spec's ``apiKey`` security schemes use."""
        components = self.document.get("components")
        schemes = components.get("securitySchemes") if isinstance(components, Mapping) else None
        headers: List[str] = []
        queries: List[str] = []
        cookies: List[str] = []
        for raw in (schemes or {}).values() if isinstance(schemes, Mapping) else ():
            scheme = self.spec.resolve(raw)
            if not isinstance(scheme, Mapping) or scheme.get("type") != "apiKey":
                continue
            name = scheme.get("name")
            if not isinstance(name, str) or not name:
                continue
            {"header": headers, "query": queries, "cookie": cookies}.get(str(scheme.get("in")), []).append(name)
        return headers, queries, cookies

    def _operation(self, exchange: Mapping[str, Any]) -> Optional[Tuple[str, str]]:
        """``(method, path template)`` of the operation the exchange resolves to, if any."""
        if self.index is None or exchange.get("protocol") == PROTOCOL_GRPC:
            return None  # A gRPC call (SCT-8.3) is on no HTTP operation: replaced values are placeholders.
        resolution = resolve_exchange(self.index, exchange)
        if not resolution.resolved or resolution.operation is None:
            return None
        return resolution.operation.method, resolution.operation.path

    def _parameter_schema(self, operation: Optional[Tuple[str, str]], where: str, name: str) -> Optional[Json]:
        """The schema of a declared parameter (``{}`` when declared without one), or ``None``."""
        if operation is None:
            return None
        schemas = self.spec.parameter_schemas(operation[0], operation[1], where)
        return schemas.get(name.lower() if where == "header" else name)

    def _body_schema(self, operation: Optional[Tuple[str, str]], side: str, exchange: Mapping[str, Any]) -> Any:
        """The schema of the request or response body of the resolved operation, or ``None``."""
        if operation is None:
            return None
        part = exchange.get(side) if isinstance(exchange.get(side), Mapping) else {}
        body = part.get("body") if isinstance(part.get("body"), Mapping) else {}
        media = body.get("contentType")
        if side == "response":
            status = part.get("status")
            return self.spec.response_schema(operation[0], operation[1], int(status), media) if status else None
        found = self.spec.operation(operation[0], operation[1]) or {}
        request_body = self.spec.resolve(found.get("requestBody"))
        content = request_body.get("content") if isinstance(request_body, Mapping) else None
        if not isinstance(content, Mapping) or not content:
            return None
        wanted = str(media or "").split(";", 1)[0].strip().lower()
        chosen = content.get(wanted) if wanted else None
        if chosen is None:
            chosen = next((value for key, value in content.items() if "json" in str(key).lower()), None)
        return chosen.get("schema") if isinstance(chosen, Mapping) else None

    def _example(self, schema: Any, *, skip: str = "writeOnly", needs_paths: bool = True) -> Tuple[bool, Any]:
        """The spec's example for a schema (``(False, None)`` when it gives nothing).

        Args:
            schema: The schema.
            skip: ``writeOnly`` or ``readOnly``: properties flagged so are left out.
            needs_paths: Whether a document without paths gives nothing. ``False`` for a schema case's
                schema, which a version without operations can still hold (SCT-9.6).
        """
        if schema is None or (needs_paths and not self.spec.available):
            return False, None
        return example_value(self.spec, schema, skip=skip)

    def _fit(self, placeholder: str, schema: Optional[Json], *, credential: bool) -> str:
        """A parameter value: the placeholder for a credential the schema accepts, else its example.

        Args:
            placeholder: The typed placeholder.
            schema: The declared parameter's schema, or ``None`` when it is not declared.
            credential: Whether a credential was replaced (personal data prefers the example).

        Returns:
            The value to store.
        """
        if not schema:
            return placeholder
        types = schema.get("type")
        texty = types is None or types == "string" or (isinstance(types, list) and "string" in types)
        if credential and texty and validate_value(placeholder, schema, dict(self.document)) is None:
            return placeholder
        found, value = self._example(schema)
        return _text(value) if found and value is not None else placeholder

    # -- scanning -----------------------------------------------------------------------------

    def _mock_hits(self, **kwargs: Any) -> List[Any]:
        """The mock's redaction decisions for one header, query pair or body."""
        result = redact_exchange(policy=self.policy, method="GET", path="/", status=200, **kwargs)
        return list(result.decisions)

    def _card_kept(self, rule: str, value: Any) -> bool:
        """Whether a ``pattern:creditCard`` hit stands (the contract default needs a Luhn match)."""
        if rule != f"pattern:{_CARD_PATTERN}" or _CARD_PATTERN in self.chosen_patterns:
            return True
        return isinstance(value, str) and _luhn(value)

    def _scanner_hit(self, value: str) -> Optional[str]:
        """The secret type the scanner finds in a value, if any."""
        if not value:
            return None
        outcome = scrub_document_text(value, entropy_detection=self.entropy)
        return outcome.findings[0].secret_type if outcome.findings else None

    def _header_hits(self, headers: Sequence[Mapping[str, Any]], side: str) -> List[_Hit]:
        hits: List[_Hit] = []
        for position, header in enumerate(headers):
            name, value = str(header.get("name", "")), str(header.get("value", ""))
            pointer = f"/{side}/headers/{position}/value"
            if name.lower() in self.scheme_headers:
                hits.append(_Hit(pointer, "security-scheme", f"Header '{name}' carries a security scheme's key."))
                continue
            kwargs = {"request_headers": {name: value}} if side == "request" else {"response_headers": {name: value}}
            for decision in self._mock_hits(**kwargs):
                if self._card_kept(decision.rule, value):
                    hits.append(_Hit(pointer, decision.rule, decision.reason))
                    break
        return hits

    def _query_hit(self, name: str, value: str, pointer: str, index: Optional[int]) -> Optional[_Hit]:
        if name in self.scheme_queries:
            return _Hit(pointer, "security-scheme", f"Query parameter '{name}' carries a security scheme's key.", index)
        for decision in self._mock_hits(query_params=[(name, value)]):
            if self._card_kept(decision.rule, value):
                return _Hit(pointer, decision.rule, decision.reason, index)
        secret = self._scanner_hit(value)
        if secret:
            return _Hit(pointer, f"secret-scanner:{secret}", f"Query parameter '{name}' held a {secret}.", index)
        return None

    def _query_hits(self, request: Mapping[str, Any]) -> List[_Hit]:
        hits: List[_Hit] = []
        for position, pair in enumerate(request.get("query") or []):
            hit = self._query_hit(
                str(pair.get("name", "")), str(pair.get("value", "")), f"/request/query/{position}/value", None
            )
            if hit:
                hits.append(hit)
        for key in ("url", "path"):
            target = request.get(key)
            if not isinstance(target, str):
                continue
            pointer = f"/request/{key}"
            if key == "url" and (urlsplit(target).password or ""):
                hits.append(_Hit(pointer, "url-userinfo", "The URL carried a password."))
            for index, (name, value) in enumerate(query_pairs(target)):
                hit = self._query_hit(name, value, pointer, index)
                if hit:
                    hits.append(hit)
        return hits

    def _body_hits(self, body: Mapping[str, Any], side: str) -> List[_Hit]:
        base = f"/{side}/body"
        if "text" in body:
            secret = self._scanner_hit(str(body["text"]))
            if secret:
                return [_Hit(f"{base}/text", f"secret-scanner:{secret}", f"The body held a {secret}.")]
            return []
        if "json" not in body:
            return []  # base64: a binary body no rule can read.
        data = body["json"]
        kwargs = {"request_body": data} if side == "request" else {"response_body": data}
        hits: List[_Hit] = []
        for decision in self._mock_hits(**kwargs):
            suffix = decision.pointer[len(base) :] if decision.pointer.startswith(base) else ""
            if self._card_kept(decision.rule, _at(data, suffix)):
                hits.append(_Hit(f"{base}/json{suffix}", decision.rule, decision.reason))
        # The scanner over the whole body first: a clean body (the usual case) costs one pass.
        if self._scanner_hit(json.dumps(data, ensure_ascii=False)):
            for suffix, leaf in _string_leaves(data, ""):
                pointer = f"{base}/json{suffix}"
                if any(_covers(hit.pointer, pointer) for hit in hits):
                    continue
                secret = self._scanner_hit(leaf)
                if secret:
                    hits.append(_Hit(pointer, f"secret-scanner:{secret}", f"The value held a {secret}."))
        return hits

    def scan(self, exchange: Mapping[str, Any]) -> List[_Hit]:
        """Every sensitive value of an exchange, without replacing anything."""
        hits: List[_Hit] = []
        for side in ("request", "response"):
            part = exchange.get(side)
            if not isinstance(part, Mapping):
                continue
            hits.extend(self._header_hits(part.get("headers") or [], side))
            if side == "request":
                hits.extend(self._query_hits(part))
            if isinstance(part.get("body"), Mapping):
                hits.extend(self._body_hits(part["body"], side))
        return hits

    # -- replacing ----------------------------------------------------------------------------

    def _header_value(self, name: str, value: str, hit: _Hit, operation: Optional[Tuple[str, str]]) -> str:
        lowered = name.lower()
        if lowered in _AUTHORIZATION_HEADERS:
            scheme, sep, _ = value.strip().partition(" ")
            if not sep:
                return TOKEN_PLACEHOLDER
            return f"{scheme} {BASIC_PLACEHOLDER if scheme.lower() == 'basic' else TOKEN_PLACEHOLDER}"
        if lowered == "cookie":
            cookies = []
            for cookie, _ in parse_cookie_header(value):
                schema = self._parameter_schema(operation, "cookie", cookie)
                cookies.append(f"{cookie}={self._fit(COOKIE_PLACEHOLDER, schema, credential=True)}")
            return "; ".join(cookies) if cookies else COOKIE_PLACEHOLDER
        if lowered == "set-cookie":
            first, sep, attributes = value.partition(";")
            cookie, has_value, _ = first.partition("=")
            if not has_value:
                return COOKIE_PLACEHOLDER
            return f"{cookie.strip()}={COOKIE_PLACEHOLDER}{sep}{attributes}"
        placeholder = CREDENTIAL_PLACEHOLDER if hit.credential else TEXT_PLACEHOLDER
        if hit.pointer.startswith("/response/"):
            return placeholder
        return self._fit(placeholder, self._parameter_schema(operation, "header", name), credential=hit.credential)

    def _query_value(self, name: str, hit: _Hit, operation: Optional[Tuple[str, str]]) -> str:
        placeholder = CREDENTIAL_PLACEHOLDER if hit.credential else TEXT_PLACEHOLDER
        return self._fit(placeholder, self._parameter_schema(operation, "query", name), credential=hit.credential)

    def _body_value(self, schema: Any, tokens: List[Any], original: Any, skip: str, needs_paths: bool = True) -> Any:
        node = self.spec.schema_at(schema, tokens) if schema is not None else None
        found, value = self._example(node, skip=skip, needs_paths=needs_paths) if node is not None else (False, None)
        return value if found else _typed_fallback(original)

    def apply(self, exchange: Json, hits: Sequence[_Hit], *, body_schema: Any = None) -> List[Redaction]:
        """Replace every hit's value in ``exchange`` (in place) and return the redaction list.

        Args:
            exchange: The exchange to change.
            hits: What :meth:`scan` found in it.
            body_schema: The schema replaced body values are restored from, when the exchange resolves
                to no operation that gives one (a schema case's payload).
        """
        operation = self._operation(exchange)
        by_pointer: Dict[str, List[_Hit]] = {}
        for hit in hits:
            by_pointer.setdefault(hit.pointer, []).append(hit)
        redactions: List[Redaction] = []
        for pointer, group in by_pointer.items():
            hit = group[0]
            tokens = [_unescape(token) for token in pointer.split("/")[1:]]
            side = tokens[0]
            part = exchange[side]
            if tokens[1] == "headers":
                header = part["headers"][int(tokens[2])]
                header["value"] = self._header_value(str(header["name"]), str(header["value"]), hit, operation)
            elif tokens[1] == "query":
                pair = part["query"][int(tokens[2])]
                pair["value"] = self._query_value(str(pair["name"]), hit, operation)
            elif tokens[1] in ("url", "path"):
                wanted = {item.query_index: item for item in group if item.query_index is not None}

                def replace(index: int, name: str, value: str) -> Optional[str]:
                    found = wanted.get(index)
                    return self._query_value(name, found, operation) if found else None

                part[tokens[1]], _ = rewrite_target(
                    part[tokens[1]], replace, userinfo=any(item.rule == "url-userinfo" for item in group)
                )
            elif tokens[1:3] == ["body", "text"]:
                part["body"]["text"] = scrub_document_text(
                    str(part["body"]["text"]), entropy_detection=self.entropy
                ).text
            else:  # /<side>/body/json/...
                schema = body_schema if body_schema is not None else self._body_schema(operation, side, exchange)
                skip = "readOnly" if side == "request" else "writeOnly"
                _replace_json(
                    part["body"],
                    tokens[3:],
                    lambda original, path: self._body_value(schema, path, original, skip, body_schema is None),
                )
            redactions.append(Redaction(pointer, hit.rule, hit.reason))
        return redactions

    def _redact_message(self, exchange: Mapping[str, Any]) -> RedactionResult:
        """Redact an event message (``protocol: message``, SCT-8.1): its headers and its payload.

        A message's headers and payload are scanned by the rules a request's headers and body
        are: they are redacted as a request holding them, then put back, with each redaction's
        pointer rewritten into the message (``/message/headers/0/value``,
        ``/message/payload/json/…``). A replaced value is a placeholder, or a value of the same
        JSON type: a message resolves to no HTTP operation, so the spec gives no example.

        Args:
            exchange: A canonical message exchange.

        Returns:
            The redacted copy and its redaction list.

        Raises:
            ContractRedactionError: Something credential-shaped survived (nothing may be stored).
        """
        message = dict(exchange.get("message") or {})
        stand_in: Json = {"request": {"headers": copy.deepcopy(message.get("headers") or [])}}
        if isinstance(message.get("payload"), Mapping):
            stand_in["request"]["body"] = copy.deepcopy(dict(message["payload"]))
        result = self(stand_in)
        redacted = copy.deepcopy(dict(exchange))
        redacted["message"]["headers"] = result.exchange["request"]["headers"]
        if "body" in result.exchange["request"]:
            redacted["message"]["payload"] = result.exchange["request"]["body"]
        redactions = tuple(
            Redaction(_message_pointer(item.pointer), item.rule, item.reason) for item in result.redactions
        )
        return RedactionResult(exchange=redacted, redactions=redactions)

    def _redact_payload(self, document: Mapping[str, Any]) -> RedactionResult:
        """Redact a schema case's payload document (``apiome.contract.payload/v1``, SCT-9.6): its body.

        The body is scanned by the rules a request body is. A replaced value is restored from the
        schema the document names — its example, or a value built from its type — so the case still
        validates; when the version does not have the schema, a value of the original's JSON type is
        used. Pointers are into the document (``/body/json/card/number``, ``/body/text``).

        Args:
            document: A canonical payload document (:func:`app.contract_payload.parse_payload`).

        Returns:
            The redacted copy and its redaction list.

        Raises:
            ContractRedactionError: Something credential-shaped survived (nothing may be stored).
        """
        named = str(document.get("schema") or "")
        pointer = named if named.startswith("/") else f"{COMPONENT_SCHEMAS_POINTER}/{_escape(named)}"
        stand_in: Json = {"request": {"headers": [], "body": copy.deepcopy(dict(document.get("body") or {}))}}
        result = self._redact(stand_in, body_schema={"$ref": f"#{pointer}"})
        redacted = copy.deepcopy(dict(document))
        redacted["body"] = result.exchange["request"]["body"]
        redactions = tuple(
            Redaction(item.pointer[len("/request") :], item.rule, item.reason) for item in result.redactions
        )
        return RedactionResult(exchange=redacted, redactions=redactions)

    def __call__(self, exchange: Json) -> RedactionResult:
        """Redact one canonical exchange, or one schema case's payload document.

        Args:
            exchange: A canonical SCT-1.3 exchange (:func:`app.contract_exchange.normalize_exchange`),
                or a canonical payload document (:func:`app.contract_payload.parse_payload`).

        Returns:
            The redacted copy and its redaction list.

        Raises:
            ContractRedactionError: Something credential-shaped survived (nothing may be stored).
        """
        if is_payload(exchange):
            return self._redact_payload(exchange)
        if exchange.get("protocol") == "message":
            return self._redact_message(exchange)
        return self._redact(exchange)

    def _redact(self, exchange: Json, *, body_schema: Any = None) -> RedactionResult:
        """Redact one canonical HTTP exchange (see :meth:`__call__`).

        Args:
            exchange: The exchange.
            body_schema: The schema replaced body values are restored from when no operation gives one.
        """
        redacted = copy.deepcopy(dict(exchange))
        redactions = self.apply(redacted, self.scan(redacted), body_schema=body_schema)
        replaced = [redaction.pointer for redaction in redactions]
        for hit in self.scan(redacted):
            if not any(_covers(pointer, hit.pointer) for pointer in replaced):
                raise ContractRedactionError(
                    f"redaction left a sensitive value at {hit.pointer} ({hit.rule}); the case was not stored",
                    location=hit.pointer,
                )
        order = {pointer: position for position, pointer in enumerate(_pointer_order(redacted))}
        redactions.sort(key=lambda item: (order.get(item.pointer, len(order)), item.pointer))
        return RedactionResult(exchange=redacted, redactions=tuple(redactions))


def _at(data: Any, suffix: str) -> Any:
    """The value at a pointer suffix of ``data`` (``None`` when it is not there)."""
    current = data
    for token in [_unescape(token) for token in suffix.split("/")[1:]] if suffix else []:
        if isinstance(current, list) and token.isdigit() and int(token) < len(current):
            current = current[int(token)]
        elif isinstance(current, Mapping) and token in current:
            current = current[token]
        else:
            return None
    return current


def _string_leaves(data: Any, pointer: str) -> List[Tuple[str, str]]:
    """Every string in a JSON value, with its pointer."""
    if isinstance(data, str):
        return [(pointer, data)]
    found: List[Tuple[str, str]] = []
    if isinstance(data, Mapping):
        for key, child in data.items():
            found.extend(_string_leaves(child, f"{pointer}/{_escape(key)}"))
    elif isinstance(data, list):
        for index, child in enumerate(data):
            found.extend(_string_leaves(child, f"{pointer}/{index}"))
    return found


def _replace_json(body: Json, tokens: List[str], make: Callable[[Any, List[Any]], Any]) -> None:
    """Replace the value at ``tokens`` under ``body["json"]`` with ``make(original, schema path)``.

    Args:
        body: A JSON body (``{"json": …}``), changed in place.
        tokens: Unescaped pointer tokens below ``json`` (``[]`` is the whole body).
        make: Builds the new value from the original and the path
            :meth:`app.pact_generate_spec.SpecView.schema_at` reads (array positions as integers).
    """
    if not tokens:
        body["json"] = make(body["json"], [])
        return
    parent: Any = body["json"]
    path: List[Any] = []
    for token in tokens[:-1]:
        key: Any = int(token) if isinstance(parent, list) else token
        parent = parent[key]
        path.append(key)
    last: Any = int(tokens[-1]) if isinstance(parent, list) else tokens[-1]
    parent[last] = make(parent[last], [*path, last])


def _message_pointer(pointer: str) -> str:
    """A pointer into the request-shaped stand-in of a message, as a pointer into the message."""
    if pointer.startswith("/request/body"):
        return "/message/payload" + pointer[len("/request/body") :]
    return "/message" + pointer[len("/request") :]


def _pointer_order(exchange: Mapping[str, Any]) -> List[str]:
    """Pointers of an exchange's replaceable locations, in reading order (for a stable list)."""
    order: List[str] = []
    for side in ("request", "response"):
        part = exchange.get(side)
        if not isinstance(part, Mapping):
            continue
        for key in ("url", "path"):
            if key in part:
                order.append(f"/{side}/{key}")
        order.extend(f"/{side}/query/{index}/value" for index, _ in enumerate(part.get("query") or []))
        order.extend(f"/{side}/headers/{index}/value" for index, _ in enumerate(part.get("headers") or []))
        body = part.get("body")
        if isinstance(body, Mapping) and "json" in body:
            order.append(f"/{side}/body/json")
            order.extend(f"/{side}/body/json{suffix}" for suffix in _all_pointers(body["json"], ""))
        elif isinstance(body, Mapping) and "text" in body:
            order.append(f"/{side}/body/text")
    return order


def _all_pointers(data: Any, pointer: str) -> List[str]:
    """Every location in a JSON value, depth first."""
    found: List[str] = []
    if isinstance(data, Mapping):
        for key, child in data.items():
            child_pointer = f"{pointer}/{_escape(key)}"
            found.append(child_pointer)
            found.extend(_all_pointers(child, child_pointer))
    elif isinstance(data, list):
        for index, child in enumerate(data):
            child_pointer = f"{pointer}/{index}"
            found.append(child_pointer)
            found.extend(_all_pointers(child, child_pointer))
    return found


def _policy_from(mock_settings: Any) -> Json:
    """The version's capture policy from raw ``versions.mock_settings`` (``{}`` when none)."""
    return capture_policy_from_storage(mock_settings)


def redact_case_exchange(
    exchange: Mapping[str, Any],
    *,
    document: Optional[Mapping[str, Any]] = None,
    mock_settings: Any = None,
    entropy_detection: bool = True,
) -> RedactionResult:
    """Redact one exchange for storage, with its reasons.

    Args:
        exchange: A canonical SCT-1.3 exchange.
        document: The bound version's OpenAPI (or Swagger 2.0) document: its security schemes,
            parameters and schemas. ``None`` redacts with the mock's rules alone and restores by type.
        mock_settings: The bound version's raw ``versions.mock_settings`` (its ``proxyCapture``
            redaction rules); ``None`` applies the always-on rules alone.
        entropy_detection: Whether the secret scanner's high-entropy heuristic runs (the workspace's
            intake scrub policy can turn it off).

    Returns:
        The :class:`RedactionResult`.

    Raises:
        ContractRedactionError: Something credential-shaped survived redaction.
    """
    return _ContractRedactor(document, _policy_from(mock_settings), entropy_detection)(dict(exchange))


def build_redactor(
    *,
    document: Optional[Mapping[str, Any]] = None,
    mock_settings: Any = None,
    entropy_detection: bool = True,
) -> Redactor:
    """The :data:`app.contract_model.Redactor` the contract store requires on every case write.

    Build it once per save, from the contract's bound version, and pass it to
    :func:`app.contract_store.create_contract` / :func:`app.contract_store.save_cases`.

    Args:
        document: The bound version's OpenAPI document (see :func:`redact_case_exchange`).
        mock_settings: The bound version's raw ``versions.mock_settings``.
        entropy_detection: Whether the scanner's high-entropy heuristic runs.

    Returns:
        ``(exchange) -> (redacted exchange, redacted pointers)``.
    """
    redactor = _ContractRedactor(document, _policy_from(mock_settings), entropy_detection)

    def redact(exchange: Json) -> Tuple[Json, List[str]]:
        result = redactor(exchange)
        return result.exchange, result.pointers

    return redact
