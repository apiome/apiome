"""Response validation for contract checks — SCT-2.3 (#7380). Pure.

A consumer's stored response is the other half of its contract: if the spec no longer declares
that status, that header or that body shape, the consumer breaks. Once an exchange has landed on
an operation (:mod:`app.contract_check_resolve`, SCT-2.1), its response is checked part by part:

* **Status** — the response object is picked with OpenAPI's precedence: the exact code
  (``"404"``), then its range (``"4XX"``, any case), then ``default``. ``default`` is used only
  when no code and no range matches. A status none of them covers is a finding, and nothing else
  of the response is checked against a response object that does not exist.
* **Headers** — each header the response object declares (``Content-Type`` excepted, as OpenAPI
  says): required-ness, and its value against its ``schema`` (``simple`` style) or its
  ``content``. Headers the response sends without declaring them are not findings.
* **Body** — whether one is declared at all (a body where none is declared, and the reverse),
  the media type (exact, then the most specific covering range, as for a request), and the body
  itself validated against the schema, with ``writeOnly`` properties refused in a response
  (a required ``writeOnly`` property is not required in one).

No false findings from bodies that cannot exist: a ``1xx``, ``204`` or ``304`` response and the
response to ``HEAD`` have no body to check (one that carries a body anyway is a finding), and a
``Content-Length: 0`` response or an empty recorded body is *no body* — never parsed, never a
schema failure.

Two readings, chosen per check (:data:`MODES`):

* **provider** (the default) — the response must satisfy the schema as written: ``required``
  properties and headers must be there, ``additionalProperties`` means what the spec says, and a
  declared body must be present.
* **consumer** — the stored response lists what the consumer *relies on*. Every field present
  must exist in the schema with a compatible type (objects are closed where the spec leaves them
  open), but fields, headers and the body may be left out: a partial recorded response is a
  usable contract. This is the response view of :class:`app.pact_oas_schema.ProviderSchemas`.

A ``oneOf`` (or ``anyOf``) the body fails is reported by the branch that came closest instead of
every branch's errors: the branch a ``discriminator`` names, else the branch with the fewest
findings (the first one on a tie), and that branch's findings are reported — recursively for a
nested combination. Findings come out in a deterministic order, so the same body checked twice
gives byte-identical findings.

What the engine cannot read is **unchecked**, with its reason — a JSON body that does not parse,
a body in a media type no reader reads (:mod:`app.contract_check_bodies` reads XML, text, binary and
streams, SCT-2.6) — never failed and never passed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .change_taxonomy_enum import json_pointer_escape
from .contract_check_access import WRITE_ONLY, AccessMarks
from .contract_check_bodies import plan_body
from .contract_check_common import XmlSchemaValidator, shape_of
from .contract_check_findings import Finding, Unchecked, verdict_of
from .contract_check_resolve import Resolution
from .contract_check_schema_report import SchemaReportRun
from .contract_check_styles import SHAPE_PRIMITIVE, deserialize_header
from .contract_check_swagger import SwaggerPointers, is_swagger2, upgrade_for_check
from .contract_credentials import is_credential_header
from .contract_exchange import body_bytes, is_json_media_type, media_type
from .openapi_request_rules import pick_media, text_readings
from .pact_oas_schema import REQUEST, RESPONSE, ProviderSchemas, pointer_tokens

__all__ = [
    "CONSUMER",
    "MODES",
    "PROVIDER",
    "ResponseCheck",
    "ResponseChecker",
    "check_response",
    "select_response",
]

#: The response must satisfy the schema as written (the default reading).
PROVIDER = "provider"

#: The stored response lists what the consumer relies on; missing fields are fine.
CONSUMER = "consumer"

#: Every reading a response check can use.
MODES = (PROVIDER, CONSUMER)

#: Statuses that never carry a body (RFC 9110 §6.4.1).
_NO_BODY_STATUSES = frozenset({204, 304})




# =============================================================================================
# Result
# =============================================================================================


@dataclass
class ResponseCheck:
    """The outcome of checking one response.

    Attributes:
        mode: The reading used (:data:`PROVIDER` or :data:`CONSUMER`).
        findings: What does not fit, in deterministic order.
        unchecked: The parts that could not be checked, each with its reason.
        checked: The parts that were checked (``status``, ``header``, ``body``), in check order.
        response_key: The key of the response object the status selected (``200``, ``2XX``,
            ``default``), or ``None``.
    """

    mode: str = PROVIDER
    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)
    response_key: Optional[str] = None

    @property
    def verdict(self) -> str:
        """``failed`` with any error, else ``passed`` when anything was checked, else ``unchecked``.

        Returns:
            The verdict of the response side.
        """
        return verdict_of(self.findings, checked=bool(self.checked))

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            ``verdict``, ``mode``, ``checked``, ``findings``, ``unchecked`` and, when a response
            object was selected, ``responseKey``.
        """
        data: Dict[str, Any] = {
            "verdict": self.verdict,
            "mode": self.mode,
            "checked": list(self.checked),
            "findings": [finding.to_dict() for finding in self.findings],
            "unchecked": [entry.to_dict() for entry in self.unchecked],
        }
        if self.response_key is not None:
            data["responseKey"] = self.response_key
        return data


# =============================================================================================
# Status lookup
# =============================================================================================


def select_response(responses: Mapping[str, Any], status: int) -> Optional[str]:
    """Pick the response object for a status, with OpenAPI's precedence.

    Args:
        responses: An operation's ``responses`` map.
        status: The HTTP status code.

    Returns:
        The exact code's key (``"200"``) when declared; else the range's key (``"2XX"``, matched
        in any case); else ``"default"`` when declared; else ``None``.
    """
    keys = [str(key) for key in responses]
    exact = str(status)
    if exact in keys:
        return exact
    wanted = f"{status // 100}XX"
    for key in sorted(keys):
        if key.upper() == wanted:
            return key
    return "default" if "default" in keys else None


# =============================================================================================
# Small readers
# =============================================================================================


def _mapping(value: Any) -> Dict[str, Any]:
    """A dict, or an empty one.

    Args:
        value: Anything.

    Returns:
        ``value`` when it is a dict, else ``{}``.
    """
    return value if isinstance(value, dict) else {}


def _escape(token: Any) -> str:
    """Escape one JSON Pointer token.

    Args:
        token: The token.

    Returns:
        The escaped token.
    """
    return json_pointer_escape(str(token))


def _read_headers(response: Mapping[str, Any]) -> Dict[str, List[Tuple[int, str, str]]]:
    """Index a response's headers.

    Args:
        response: The exchange's ``response``.

    Returns:
        Lower-cased name → ``[(position, name as sent, value)]``.
    """
    headers: Dict[str, List[Tuple[int, str, str]]] = {}
    for position, header in enumerate(response.get("headers") or []):
        name = str(header.get("name", ""))
        headers.setdefault(name.lower(), []).append((position, name, str(header.get("value", ""))))
    return headers


def _body_present(body: Mapping[str, Any], headers: Mapping[str, Any]) -> bool:
    """Whether a recorded response has a body at all.

    Args:
        body: The exchange body (``{}`` when none was recorded).
        headers: The indexed response headers.

    Returns:
        False for no recorded body, an empty ``text`` / ``base64`` body, or ``Content-Length: 0``.
    """
    length = headers.get("content-length")
    if length and length[0][2].strip() == "0":
        return False
    if "json" in body:
        return True
    return bool(body.get("text")) or bool(body.get("base64"))


# =============================================================================================
# The checker
# =============================================================================================


class ResponseChecker:
    """Checks responses against the operations of one spec.

    Build it once per spec and check any number of exchanges; the spec is never mutated.
    """

    def __init__(
        self,
        document: Mapping[str, Any],
        *,
        xml_schema: Optional[str] = None,
        xml_validator: Optional[XmlSchemaValidator] = None,
    ) -> None:
        """Prepare a spec.

        Args:
            document: The parsed OpenAPI 3.x or Swagger 2.0 document.
            xml_schema: The revision's XML Schema (XSD, or a WSDL carrying one), when it holds
                one; XML bodies are then validated against it with ``xmllint`` (SCT-2.6).
            xml_validator: Runs that validation (tests inject a fake; default ``xmllint``).
        """
        self._pointers: Optional[SwaggerPointers] = None
        if is_swagger2(document):
            self._pointers = SwaggerPointers(document)
            document = upgrade_for_check(document)
        self.document: Dict[str, Any] = dict(document)
        self.schemas = ProviderSchemas(self.document)
        self.index = self.schemas.index
        self.access = AccessMarks(self.schemas)
        self.xml_schema = xml_schema
        self.xml_validator = xml_validator

    def spec_pointer(self, pointer: str) -> str:
        """A pointer of the checked document, in the document the user wrote.

        Args:
            pointer: A JSON Pointer into :attr:`document`.

        Returns:
            The same pointer, mapped back into the Swagger 2.0 document when the spec was one.
        """
        return self._pointers.translate(pointer) if self._pointers else pointer

    def check(self, exchange: Mapping[str, Any], resolution: Resolution, *, mode: str = PROVIDER) -> ResponseCheck:
        """Check one exchange's response against the operation it resolved to.

        Args:
            exchange: A normalized ``apiome.contract.exchange/v1`` exchange.
            resolution: Its resolution (SCT-2.1).
            mode: :data:`PROVIDER` (the default) or :data:`CONSUMER`.

        Returns:
            The response check. An unresolved exchange, or one without a response, is unchecked.

        Raises:
            ValueError: When ``mode`` is not one of :data:`MODES`.
        """
        if mode not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}, not {mode!r}")
        if not resolution.resolved or resolution.operation is None:
            return ResponseCheck(mode=mode, unchecked=[Unchecked("response", "", resolution.reason)])
        response = exchange.get("response")
        if not isinstance(response, Mapping):
            return ResponseCheck(mode=mode, unchecked=[Unchecked("response", "", "the exchange has no response")])
        request = exchange.get("request")
        method = str(request.get("method") or "") if isinstance(request, Mapping) else ""
        return _Run(self, response, resolution, mode, method.upper()).run()


def check_response(
    document: Mapping[str, Any], exchange: Mapping[str, Any], resolution: Resolution, *, mode: str = PROVIDER
) -> ResponseCheck:
    """Check one response against a spec — a convenience for a single exchange.

    Args:
        document: The parsed OpenAPI 3.x or Swagger 2.0 document.
        exchange: A normalized exchange.
        resolution: Its resolution.
        mode: :data:`PROVIDER` (the default) or :data:`CONSUMER`.

    Returns:
        The response check.
    """
    return ResponseChecker(document).check(exchange, resolution, mode=mode)


class _Run(SchemaReportRun):
    """The check of one response: status, headers, body."""

    schema_code = "response.body.schema"

    def __init__(
        self,
        checker: ResponseChecker,
        response: Mapping[str, Any],
        resolution: Resolution,
        mode: str,
        method: str,
    ) -> None:
        """Bind a response to its operation.

        Args:
            checker: The spec's checker.
            response: The exchange's ``response``.
            resolution: Its (resolved) resolution.
            mode: The reading.
            method: The request's method, upper-cased (empty when no request was recorded).
        """
        assert resolution.operation is not None
        super().__init__(
            checker.schemas,
            checker.spec_pointer,
            side=REQUEST if mode == PROVIDER else RESPONSE,
            consumer=mode != PROVIDER,
        )
        self.checker = checker
        self.response = response
        self.ref = resolution.operation
        self.operation = _mapping(self.index.node_at(self.ref.pointer))
        self.mode = mode
        self.head = method == "HEAD" or self.ref.method == "head"
        self.headers = _read_headers(response)
        self.key: Optional[str] = None
        self.body_noun = "the response body"

    @property
    def provider(self) -> bool:
        """Whether this is the provider reading."""
        return self.mode == PROVIDER

    def _exempt(self, owner: str, name: str) -> bool:
        """A required ``writeOnly`` property is required in requests only, as OpenAPI says."""
        return self.checker.access.declares(owner, name, WRITE_ONLY)

    def run(self) -> ResponseCheck:
        """Run every response check.

        Returns:
            The response check.
        """
        declared = self._check_status()
        if declared is not None:
            node, anchor = declared
            self._check_headers(node, anchor)
            self._check_body(node, anchor)
        return ResponseCheck(
            mode=self.mode,
            findings=self.sorted_findings(),
            unchecked=self.sorted_unchecked(),
            checked=self.checked,
            response_key=self.key,
        )

    # -----------------------------------------------------------------------------------------
    # Status
    # -----------------------------------------------------------------------------------------

    def _check_status(self) -> Optional[Tuple[Dict[str, Any], str]]:
        """Pick the response object for the status, or report the status undeclared.

        Returns:
            ``(response object, its pointer)``, or ``None`` when the status is not declared.
        """
        self.mark("status")
        status = int(self.response.get("status", 0))
        responses = _mapping(self.operation.get("responses"))
        key = select_response(responses, status)
        if key is None:
            where = f"{self.ref.pointer}/responses" if "responses" in self.operation else self.ref.pointer
            self.add(
                "response.status.undeclared",
                f"the response's status {status} is not declared by the operation (no {status}, no "
                f"{status // 100}XX and no default)",
                "/response/status",
                where,
                expected=sorted(str(name) for name in responses),
                actual=status,
            )
            return None
        self.key = key
        node, target = self.index.resolve_reference(responses[key])
        return _mapping(node), target or f"{self.ref.pointer}/responses/{_escape(key)}"

    # -----------------------------------------------------------------------------------------
    # Headers
    # -----------------------------------------------------------------------------------------

    def _check_headers(self, declared: Mapping[str, Any], anchor: str) -> None:
        """Check the headers the response object declares.

        Args:
            declared: The response object.
            anchor: Its pointer.
        """
        headers = _mapping(declared.get("headers"))
        names = sorted(name for name in headers if str(name).lower() != "content-type")
        if not names:
            return
        self.mark("header")
        for name in names:
            node, target = self.index.resolve_reference(headers[name])
            node = _mapping(node)
            pointer = target or f"{anchor}/headers/{_escape(name)}"
            label = f"response header '{name}'"
            found = self.headers.get(str(name).lower())
            if not found:
                if self.provider and node.get("required") is True:
                    self.add(
                        "response.header.required",
                        f"the response leaves out {label}, which it declares as required",
                        "/response/headers",
                        f"{pointer}/required",
                        expected=name,
                    )
                continue
            value = ", ".join(text for _, _, text in found)
            self._check_header_value(
                node, pointer, label, value, f"/response/headers/{found[0][0]}", secret=is_credential_header(str(name))
            )

    def _check_header_value(
        self, node: Mapping[str, Any], pointer: str, label: str, value: str, where: str, *, secret: bool = False
    ) -> None:
        """Validate one response header's value against its schema or content.

        Args:
            node: The header object.
            pointer: Its pointer.
            label: How to name it.
            value: The value as sent (repeated headers joined by ``,``).
            where: JSON Pointer of the header in the exchange.
            secret: Whether the header carries a credential (its value is never echoed).
        """
        content = node.get("content")
        if isinstance(content, dict) and content:
            media = sorted(str(key) for key in content)[0]
            site = f"{pointer}/content/{_escape(media)}/schema"
            if not is_json_media_type(media):
                self.skip("header", where, f"{label} is '{media}', which is not read", pointer)
                return
            try:
                readings: List[Any] = [json.loads(value)]
            except ValueError:
                self.skip("header", where, f"{label} is not valid JSON, so it was not checked", pointer)
                return
        else:
            site = f"{pointer}/schema"
            if not isinstance(node.get("schema"), dict):
                return  # A header with no schema accepts any value.
            types = self.types(site)
            shape = shape_of(types)
            explode = node.get("explode") is True
            parsed = deserialize_header(value, explode, shape)
            if parsed.problem is not None:
                self.skip("header", where, f"{label} was not checked: {parsed.problem}", pointer)
                return
            readings = (
                text_readings(str(parsed.value), types)
                if shape == SHAPE_PRIMITIVE
                else [self.coerce(parsed.value, site, shape)]
            )
        found = self.validate_readings(self.side, site, readings)
        if found is None:
            self.skip("header", where, f"the schema of {label} could not be evaluated", site)
            return
        # A credential header (Set-Cookie, …) is checked, but its value is never echoed (SCT-3.7).
        for finding in found:
            detail = "" if secret else f": {finding.message}"
            self.add(
                "response.header.schema",
                f"{label} does not satisfy its schema ({finding.keyword}){detail}",
                where,
                self.schemas.locate(site, pointer_tokens(finding.schema_pointer)),
                expected=finding.expected,
                actual=None if secret else finding.actual,
                keyword=finding.keyword,
            )

    # -----------------------------------------------------------------------------------------
    # Body
    # -----------------------------------------------------------------------------------------

    def _no_body_reason(self, status: int) -> Optional[str]:
        """Why this response can never carry a body, if it cannot.

        Args:
            status: The status code.

        Returns:
            ``a 204 response`` / ``the response to HEAD`` and the like, or ``None``.
        """
        if self.head:
            return "the response to HEAD"
        if status < 200 or status in _NO_BODY_STATUSES:
            return f"a {status} response"
        return None

    def _check_body(self, declared: Mapping[str, Any], anchor: str) -> None:
        """Check the body: whether one belongs here, its media type, then the body itself.

        Args:
            declared: The response object.
            anchor: Its pointer.
        """
        body = _mapping(self.response.get("body"))
        present = _body_present(body, self.headers)
        content = _mapping(declared.get("content"))
        status = int(self.response.get("status", 0))
        never = self._no_body_reason(status)
        if never is not None:
            self.mark("body")
            if present:
                self.add(
                    "response.body.undeclared",
                    f"{never} carries no body, but this one has one",
                    "/response/body",
                    anchor,
                )
            return
        if not present:
            if not content:
                self.mark("body")
                return
            self.mark("body")
            if self.provider:
                self.add(
                    "response.body.missing",
                    "the response has no body, but its status declares one",
                    "/response",
                    f"{anchor}/content",
                    expected=sorted(content),
                )
            return
        self.mark("body")
        if not content:
            self.add(
                "response.body.undeclared",
                f"the response carries a body, but '{self.key}' declares no content",
                "/response/body",
                anchor,
            )
            return
        header = self.headers.get("content-type")
        full_type = header[0][2] if header else body.get("contentType")
        stated = media_type(full_type if isinstance(full_type, str) else None)
        if stated is None:
            self.add(
                "response.content-type.missing",
                "the response carries a body without a Content-Type",
                "/response/headers",
                f"{anchor}/content",
                expected=sorted(content),
            )
            if "json" not in body and len(content) != 1:
                self.skip("body", "/response/body", "without a Content-Type, the body's media type is unknown")
                return
        key = pick_media(content, stated)
        if key is None:
            self.add(
                "response.content-type.undeclared",
                f"the response's Content-Type '{stated}' is not one '{self.key}' declares",
                f"/response/headers/{header[0][0]}" if header else "/response/body/contentType",
                f"{anchor}/content",
                expected=sorted(content),
                actual=stated,
            )
            return
        media_anchor = f"{anchor}/content/{_escape(key)}"
        site = f"{media_anchor}/schema"
        entry = _mapping(content.get(key))
        effective = stated or media_type(key) or ""
        json_body = is_json_media_type(effective) or (stated is None and "json" in body)
        if not isinstance(entry.get("schema"), dict) and (json_body or not isinstance(entry.get("itemSchema"), dict)):
            self.skip("body", "/response/body", f"'{self.key}' declares no schema for '{key}'", media_anchor)
            return
        if not json_body:
            plan = plan_body(
                self.schemas,
                side="response",
                body=body,
                media=effective,
                media_anchor=media_anchor,
                xml_schema=self.checker.xml_schema,
            )
            self.apply_body_plan(
                plan,
                "response.body.schema",
                lambda value, schema, where: self._validate_body(value, schema, where, pointer_inside=False),
                xml_schema=self.checker.xml_schema,
                xml_validator=self.checker.xml_validator,
            )
            return
        if "json" in body:
            value, where = body["json"], "/response/body/json"
        else:
            form = "text" if "text" in body else "base64"
            where = f"/response/body/{form}"
            try:
                value = json.loads(body_bytes(body).decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                self.skip("body", where, "the body is not valid JSON, so it was not checked", site)
                return
        self._validate_body(value, site, where, pointer_inside=where == "/response/body/json")

    def _validate_body(self, value: Any, site: str, where: str, *, pointer_inside: bool) -> None:
        """Validate a JSON body in the mode's reading and refuse ``writeOnly`` properties.

        Args:
            value: The body.
            site: The body schema's pointer.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer.
        """
        outcome = self.schemas.validate(self.side, site, value)
        if outcome is None:
            self.skip("body", where, "the body's schema could not be evaluated", site)
        else:
            self._report(outcome[0], site, value, "", where, pointer_inside, depth=0, branch=None)
        for pointer, spec in self.checker.access.sent(site, value, WRITE_ONLY):
            self.add(
                "response.body.write-only",
                f"{self.body_noun} carries '{pointer_tokens(pointer)[-1]}' at {pointer}, which the schema "
                "marks writeOnly",
                f"{where}{pointer}" if pointer_inside else where,
                f"{spec}/writeOnly",
                expected="not returned in a response",
            )
