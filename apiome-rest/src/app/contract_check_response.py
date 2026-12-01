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
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .change_taxonomy_enum import json_pointer_escape
from .contract_check_access import WRITE_ONLY, AccessMarks
from .contract_check_bodies import plan_body
from .contract_check_common import CheckRun, XmlSchemaValidator, shape_of
from .contract_check_findings import Finding, Unchecked, verdict_of
from .contract_check_resolve import Resolution
from .contract_check_styles import SHAPE_PRIMITIVE, deserialize_header
from .contract_check_swagger import SwaggerPointers, is_swagger2, upgrade_for_check
from .contract_credentials import is_credential_header
from .contract_exchange import body_bytes, is_json_media_type, media_type
from .openapi_request_rules import pick_media, text_readings, value_at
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

#: How deep the closest-branch search goes into nested ``oneOf`` / ``anyOf``.
_MAX_BRANCH_DEPTH = 6

#: Validator keywords that report a failed combination.
_COMBINATIONS = ("oneOf", "anyOf")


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


class _Run(CheckRun):
    """The check of one response: status, headers, body."""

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
        super().__init__(checker.schemas, checker.spec_pointer)
        self.checker = checker
        self.response = response
        self.ref = resolution.operation
        self.operation = _mapping(self.index.node_at(self.ref.pointer))
        self.mode = mode
        self.side = REQUEST if mode == PROVIDER else RESPONSE
        self.head = method == "HEAD" or self.ref.method == "head"
        self.headers = _read_headers(response)
        self.key: Optional[str] = None
        self.body_noun = "the response body"

    @property
    def provider(self) -> bool:
        """Whether this is the provider reading."""
        return self.mode == PROVIDER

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

    def _report(
        self,
        findings: Sequence[Any],
        doc_site: str,
        root: Any,
        prefix: str,
        where: str,
        pointer_inside: bool,
        *,
        depth: int,
        branch: Optional[str],
    ) -> None:
        """Record validator findings of a body (or of one branch of it).

        Args:
            findings: The validator findings.
            doc_site: The schema the validation started at, in the document's pointers (the
                validator's paths say ``anyOf`` where the consumer view renamed a ``oneOf``;
                :meth:`ProviderSchemas.locate` maps them back).
            root: The whole body.
            prefix: The instance pointer of the validated value inside the body.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer.
            depth: How many branches deep this is.
            branch: The branch these findings come from (``branch 'Cat' of the oneOf``), or ``None``.
        """
        failed_combinations = {
            prefix + finding.pointer for finding in findings if finding.keyword in _COMBINATIONS
        }
        for finding in findings:
            instance = prefix + finding.pointer
            if finding.keyword in _COMBINATIONS and depth < _MAX_BRANCH_DEPTH:
                self._closest(finding, doc_site, root, instance, where, pointer_inside, depth=depth)
                continue
            if finding.keyword == "unevaluatedProperties" and instance in failed_combinations:
                continue  # Noise: a failed combination evaluates nothing; its branch is reported.
            spec = self.schemas.locate(doc_site, pointer_tokens(finding.schema_pointer))
            if (
                finding.keyword == "unevaluatedProperties"
                and not self.provider
                and depth < _MAX_BRANCH_DEPTH
                and self._rediscriminate(spec, root, instance, where, pointer_inside, depth=depth)
            ):
                continue
            at = f" at {instance}" if instance else ""
            within = f" (in {branch})" if branch else ""
            exchange_pointer = f"{where}{instance}" if pointer_inside else where
            if finding.keyword == "required":
                container = value_at(root, pointer_tokens(instance))
                required = self.schemas.node(spec)
                owner = spec.rsplit("/", 1)[0]
                missing = [
                    str(name)
                    for name in (required if isinstance(required, list) else [])
                    if (not isinstance(container, dict) or name not in container)
                    # OpenAPI: a required writeOnly property is required in requests only.
                    and not self.checker.access.declares(owner, str(name), WRITE_ONLY)
                ]
                if not missing:
                    continue
                names = ", ".join(f"'{name}'" for name in missing)
                self.add(
                    "response.body.schema",
                    f"{self.body_noun}{at} leaves out {names}, which the schema requires{within}",
                    exchange_pointer,
                    spec,
                    expected=missing,
                    keyword="required",
                )
                continue
            self.add(
                "response.body.schema",
                f"{self.body_noun}{at} does not satisfy its schema ({finding.keyword}){within}: {finding.message}",
                exchange_pointer,
                spec,
                expected=finding.expected,
                actual=finding.actual,
                keyword=finding.keyword,
            )

    def _closest(
        self,
        finding: Any,
        doc_site: str,
        root: Any,
        instance: str,
        where: str,
        pointer_inside: bool,
        *,
        depth: int,
    ) -> None:
        """Report a failed ``oneOf`` / ``anyOf`` by the branch that came closest.

        The branch is the one the ``discriminator`` names when the body carries its property;
        otherwise each branch is validated on its own and the one with the fewest findings wins
        (the first one on a tie). Its findings are reported in place of the combination's. A
        value that fits the branch its discriminator names is valid, as OpenAPI says; one that
        fits several branches with no discriminator to choose breaks ``oneOf``.

        Args:
            finding: The combination's validator finding.
            doc_site: The schema the validation started at, in the document's pointers.
            root: The whole body.
            instance: The instance pointer of the value the combination applies to.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer.
            depth: How many branches deep this is.
        """
        spec = self.schemas.locate(doc_site, pointer_tokens(finding.schema_pointer))
        written = pointer_tokens(spec)[-1] if spec else ""
        owner = spec.rsplit("/", 1)[0]
        branches = self.schemas.node(spec)
        view_key = finding.keyword  # The view may read a written oneOf as anyOf.
        exchange_pointer = f"{where}{instance}" if pointer_inside else where
        at = f" at {instance}" if instance else ""
        if written not in _COMBINATIONS or not isinstance(branches, list) or not branches:
            self.add(
                "response.body.schema",
                f"{self.body_noun}{at} does not satisfy its schema ({finding.keyword}): {finding.message}",
                exchange_pointer,
                spec,
                keyword=finding.keyword,
            )
            return
        owner_node = _mapping(self.schemas.node(owner))
        self._branch(owner, owner_node, written, view_key, root, instance, where, pointer_inside, depth=depth)

    def _rediscriminate(
        self, spec: str, root: Any, instance: str, where: str, pointer_inside: bool, *, depth: int
    ) -> bool:
        """Consumer reading: check a discriminated ``oneOf`` by the branch its discriminator names.

        The consumer view reads ``oneOf`` as ``anyOf`` with ``required`` lifted, so a body the
        discriminator sends to ``Dog`` can pass through ``Cat`` and leave only an
        ``unevaluatedProperties`` finding behind. When the schema that reported it holds a
        discriminated combination and the body carries the discriminator, the named branch is
        checked instead (closed), and its findings replace that one.

        Args:
            spec: The schema the ``unevaluatedProperties`` finding was located at.
            root: The whole body.
            instance: The instance pointer of the value.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer.
            depth: How many branches deep this is.

        Returns:
            True when the finding was replaced; False to report it as it is.
        """
        owner_node = _mapping(self.schemas.node(spec))
        written = next((key for key in ("oneOf", "anyOf") if isinstance(owner_node.get(key), list)), None)
        name = _mapping(owner_node.get("discriminator")).get("propertyName")
        value = value_at(root, pointer_tokens(instance))
        if written is None or not isinstance(name, str) or not isinstance(value, dict) or name not in value:
            return False
        # The consumer view renames a written oneOf to anyOf unless the schema has both.
        view_key = "anyOf" if written == "oneOf" and "anyOf" not in owner_node else written
        return self._branch(
            spec, owner_node, written, view_key, root, instance, where, pointer_inside, depth=depth, discriminated=True
        )

    def _branch(
        self,
        owner: str,
        owner_node: Mapping[str, Any],
        written: str,
        view_key: str,
        root: Any,
        instance: str,
        where: str,
        pointer_inside: bool,
        *,
        depth: int,
        discriminated: bool = False,
    ) -> bool:
        """Pick the branch of a combination a value is judged by, and report its findings.

        Args:
            owner: The pointer of the schema holding the combination.
            owner_node: That schema.
            written: The keyword as the spec writes it (``oneOf`` / ``anyOf``).
            view_key: The keyword in the reading's view (``anyOf`` for a consumer's ``oneOf``).
            root: The whole body.
            instance: The instance pointer of the value.
            where: JSON Pointer of the body in the exchange.
            pointer_inside: Whether ``where`` can be extended with the instance pointer.
            depth: How many branches deep this is.
            discriminated: Only act when a discriminator names the branch.

        Returns:
            True when the combination was reported (or found valid); False when
            ``discriminated`` was asked for and no discriminator applies.
        """
        spec = f"{owner}/{written}"
        listed = owner_node.get(written)
        branches: List[Any] = listed if isinstance(listed, list) else []
        value = value_at(root, pointer_tokens(instance))
        exchange_pointer = f"{where}{instance}" if pointer_inside else where
        at = f" at {instance}" if instance else ""
        chosen = self._discriminated(owner, owner_node, branches, value, exchange_pointer, at)
        if chosen == -1:
            return True  # The discriminator itself was the finding.
        if discriminated and chosen is None:
            return False
        # A branch checked alone is closed in the consumer reading, as the view closes whole
        # values — unless the owner declares properties of its own, which the branch cannot see.
        closed = not self.provider and not any(
            key in owner_node for key in ("properties", "patternProperties", "additionalProperties")
        )
        candidates = [chosen] if chosen is not None else list(range(len(branches)))
        results: Dict[int, List[Any]] = {}
        for position in candidates:
            outcome = self.schemas.validate(self.side, f"{owner}/{view_key}/{position}", value, closed=closed)
            if outcome is not None:
                results[position] = outcome[0]
        if not results:
            self.skip("body", exchange_pointer, f"no branch of the {written} at {spec} could be evaluated", spec)
            return True
        best = min(results, key=lambda position: (len(results[position]), position))
        label = f"branch '{self._branch_name(branches[best], best)}' of the {written}"
        if not results[best]:
            if chosen is not None:
                return True  # The discriminator picks the branch, and the value fits it.
            self.add(
                "response.body.schema",
                f"{self.body_noun}{at} matches more than one branch of the {written}; exactly one must match",
                exchange_pointer,
                spec,
                keyword=written,
            )
            return True
        self._report(
            results[best],
            f"{owner}/{written}/{best}",
            root,
            instance,
            where,
            pointer_inside,
            depth=depth + 1,
            branch=label,
        )
        return True

    def _discriminated(
        self,
        owner: str,
        owner_node: Mapping[str, Any],
        branches: Sequence[Any],
        value: Any,
        exchange_pointer: str,
        at: str,
    ) -> Optional[int]:
        """The branch a ``discriminator`` names for a value.

        Args:
            owner: The pointer of the schema holding the combination.
            owner_node: That schema.
            branches: The combination's branches.
            value: The value it applies to.
            exchange_pointer: Where the value is in the exchange.
            at: `` at /pointer`` for messages.

        Returns:
            The branch's position; ``None`` when there is no discriminator or the value does not
            carry its property; ``-1`` when the value names a branch that does not exist (that is
            recorded as a finding).
        """
        discriminator = _mapping(owner_node.get("discriminator"))
        name = discriminator.get("propertyName")
        if not isinstance(name, str) or not isinstance(value, dict) or name not in value:
            return None
        tag = str(value[name])
        mapping = _mapping(discriminator.get("mapping"))
        target = mapping.get(tag)
        refs = [str(_mapping(branch).get("$ref", "")) for branch in branches]
        for position, ref in enumerate(refs):
            if (isinstance(target, str) and ref == target) or (target is None and ref.rsplit("/", 1)[-1] == tag):
                return position
        known = sorted(set(str(key) for key in mapping) | {ref.rsplit("/", 1)[-1] for ref in refs if ref})
        self.add(
            "response.body.schema",
            f"{self.body_noun}{at} names '{tag}' in '{name}', which no branch of the discriminator maps",
            exchange_pointer,
            f"{owner}/discriminator",
            expected=known,
            actual=tag,
            keyword="discriminator",
        )
        return -1

    @staticmethod
    def _branch_name(branch: Any, position: int) -> str:
        """How to name one branch in a message.

        Args:
            branch: The branch schema.
            position: Its position.

        Returns:
            The last token of its ``$ref`` (``Cat``), its ``title``, or ``#<position>``.
        """
        node = _mapping(branch)
        if isinstance(node.get("$ref"), str):
            return str(node["$ref"]).rsplit("/", 1)[-1]
        if isinstance(node.get("title"), str):
            return str(node["title"])
        return f"#{position}"
