"""Bodies beyond JSON and forms: XML, text, binary and line-based streams — SCT-2.6 (#7383). Pure.

SCT-2.2 / 2.3 validate JSON, ``application/x-www-form-urlencoded`` and ``multipart/form-data``
bodies. This module reads every other body a contract check meets into something it can judge,
and names a reason for anything it cannot:

* **XML** (``application/xml``, ``text/xml``, ``*+xml``) — read through the OpenAPI ``xml`` object
  (``name``, ``namespace``, ``attribute``, ``wrapped``) into the JSON value the schema describes,
  then validated like a JSON body. When the revision holds an XML Schema (a WSDL or XSD source),
  the body is validated against it by ``xmllint`` instead (:attr:`BodyPlan.xsd_text`); the caller
  runs that through :func:`app.xml_instance_validation.validate_xml_instance`, so a missing tool is
  *unchecked* with the reason, never a pass. Every document goes through
  :func:`app.secure_xml.parse_xml` first (no DTD, entities, external references or XInclude).
* **Text** (``text/*``) — the body is the string the schema describes (``pattern``,
  ``minLength``, ``maxLength``, ``enum``…); a numeric or boolean schema reads the text as one.
* **Binary** (``application/octet-stream``, ``image/*``, ``audio/*``, ``video/*``, ``font/*``, …
  and any media type whose schema is a binary string) — checked against ``format: binary`` /
  ``byte``, ``contentMediaType`` / ``contentEncoding`` and the length limits, counted in bytes (or
  in base64 characters for an encoded string).
* **Line-based streams** — ``application/x-ndjson`` (and ``application/jsonl``,
  ``application/x-jsonlines``, ``application/json-seq``): each line is a JSON value;
  ``text/event-stream``: each event is ``{event, data, id, retry}``. Each item is validated
  against the media type's ``itemSchema`` (OpenAPI 3.2), else the ``items`` of an array schema,
  else the schema itself. At most :data:`MAX_ITEMS` items are checked.

The reader never adds a finding itself: it returns a :class:`BodyPlan` that
:meth:`app.contract_check_common.CheckRun.apply_body_plan` turns into findings and unchecked parts
for the request or the response side.
"""

from __future__ import annotations

import binascii
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple
from xml.etree import ElementTree as ET

from .contract_exchange import body_bytes, is_json_media_type
from .openapi_request_rules import range_matches, text_readings
from .pact_matching_rules import schema_types
from .pact_oas_schema import ProviderSchemas
from .secure_xml import SecureXmlError, parse_xml

__all__ = [
    "BINARY_MEDIA_PREFIXES",
    "KIND_BINARY",
    "KIND_EVENTS",
    "KIND_LINES",
    "KIND_TEXT",
    "KIND_XML",
    "LINE_MEDIA_TYPES",
    "MAX_ITEMS",
    "BodyItem",
    "BodyPlan",
    "BodyProblem",
    "body_kind",
    "is_xml_media_type",
    "plan_body",
]

KIND_XML = "xml"
KIND_TEXT = "text"
KIND_BINARY = "binary"
KIND_LINES = "lines"
KIND_EVENTS = "events"

#: Media types read one JSON value per line (``application/json-seq`` separates with RS).
LINE_MEDIA_TYPES = frozenset(
    {
        "application/x-ndjson",
        "application/ndjson",
        "application/jsonl",
        "application/x-jsonlines",
        "application/json-seq",
    }
)
_EVENT_STREAM = "text/event-stream"
#: Media type prefixes that are binary whatever their schema says.
BINARY_MEDIA_PREFIXES = ("image/", "audio/", "video/", "font/")
_BINARY_MEDIA_TYPES = frozenset(
    {
        "application/octet-stream",
        "application/pdf",
        "application/zip",
        "application/gzip",
        "application/x-tar",
        "application/vnd.ms-excel",
        "application/msword",
    }
)
#: The most items (lines, events) of one streamed body that are checked.
MAX_ITEMS = 1000
_BASE64 = re.compile(r"^[A-Za-z0-9+/\s]*={0,2}\s*$")
_BASE64URL = re.compile(r"^[A-Za-z0-9_\-\s]*={0,2}\s*$")


@dataclass(frozen=True)
class BodyItem:
    """One value to validate against a schema.

    Attributes:
        value: The JSON value the body (or one item of it) stands for.
        site: JSON Pointer of the schema to validate against.
        label: Which item (``line 3``, ``event 2``), or ``""`` for the whole body.
    """

    value: Any
    site: str
    label: str = ""


@dataclass(frozen=True)
class BodyProblem:
    """A way the body breaks its schema that is found without a validator.

    Attributes:
        message: One sentence, without the leading ``the request body``.
        spec_pointer: Where the broken rule is written.
        keyword: The keyword (``xml``, ``maxLength``, ``contentMediaType``, ``contentEncoding``).
        expected: What the spec asks for.
        actual: What the body holds.
    """

    message: str
    spec_pointer: str
    keyword: str
    expected: Any = None
    actual: Any = None


@dataclass
class BodyPlan:
    """What to do with one body.

    Attributes:
        where: JSON Pointer of the body in the exchange (``/request/body/text``).
        items: Values to validate.
        problems: Problems already found.
        skips: ``(exchange pointer, reason, spec pointer)`` of what could not be checked.
        xsd_text: The XML text to validate against the revision's XML Schema, when there is one.
        xsd_site: The spec pointer XML Schema findings point at.
    """

    where: str
    items: List[BodyItem] = field(default_factory=list)
    problems: List[BodyProblem] = field(default_factory=list)
    skips: List[Tuple[str, str, Optional[str]]] = field(default_factory=list)
    xsd_text: Optional[str] = None
    xsd_site: Optional[str] = None


# =============================================================================================
# Kinds
# =============================================================================================


def is_xml_media_type(value: Optional[str]) -> bool:
    """Whether a media type is XML (``application/xml``, ``text/xml`` or any ``+xml``).

    Args:
        value: A media type, without parameters.

    Returns:
        True for XML.
    """
    lowered = (value or "").lower()
    return lowered in ("application/xml", "text/xml") or lowered.endswith("+xml")


def _is_binary_media(value: str) -> bool:
    """Whether a media type is binary whatever its schema says."""
    return value in _BINARY_MEDIA_TYPES or value.startswith(BINARY_MEDIA_PREFIXES)


def _binary_schema(node: Any) -> bool:
    """Whether a schema describes binary content.

    Args:
        node: The (followed) schema node.

    Returns:
        True for an empty schema (OpenAPI 3.1's binary), or a string with ``format: binary`` /
        ``byte`` or a ``contentMediaType`` / ``contentEncoding``.
    """
    if node == {} or node is True:
        return True
    if not isinstance(node, Mapping):
        return False
    if node.get("format") in ("binary", "byte") or "contentMediaType" in node or "contentEncoding" in node:
        return True
    return False


def body_kind(media: str, schema_node: Any) -> Optional[str]:
    """Which reader a body takes.

    Args:
        media: The body's media type, without parameters (JSON, forms and multipart are read
            elsewhere and are never passed here).
        schema_node: The followed schema of the media type entry, or ``None``.

    Returns:
        :data:`KIND_XML`, :data:`KIND_LINES`, :data:`KIND_EVENTS`, :data:`KIND_TEXT`,
        :data:`KIND_BINARY`, or ``None`` when the body is not read.
    """
    lowered = media.lower()
    if is_xml_media_type(lowered):
        return KIND_XML
    if lowered in LINE_MEDIA_TYPES:
        return KIND_LINES
    if lowered == _EVENT_STREAM:
        return KIND_EVENTS
    if _is_binary_media(lowered) or _binary_schema(schema_node):
        return KIND_BINARY
    if lowered.startswith("text/"):
        return KIND_TEXT
    return None


# =============================================================================================
# Planning
# =============================================================================================


def _escape(token: str) -> str:
    """Escape one JSON Pointer token."""
    return token.replace("~", "~0").replace("/", "~1")


def _where(side: str, body: Mapping[str, Any]) -> str:
    """The exchange pointer of a body's stored form."""
    form = "json" if "json" in body else "base64" if "base64" in body else "text"
    return f"/{side}/body/{form}"


def _text(body: Mapping[str, Any]) -> Optional[str]:
    """The body as UTF-8 text, or ``None`` when it is not text."""
    if "text" in body and isinstance(body["text"], str):
        return body["text"]
    if "json" in body:
        return json.dumps(body["json"])
    try:
        return body_bytes(body).decode("utf-8")
    except (UnicodeDecodeError, ValueError, binascii.Error):
        return None


def plan_body(
    schemas: ProviderSchemas,
    *,
    side: str,
    body: Mapping[str, Any],
    media: str,
    media_anchor: str,
    xml_schema: Optional[str] = None,
) -> BodyPlan:
    """Read a body that is not JSON, a form or multipart.

    Args:
        schemas: The spec's schemas.
        side: ``request`` or ``response`` (for exchange pointers).
        body: The exchange body.
        media: The body's media type, without parameters.
        media_anchor: JSON Pointer of the media type object in the checked document.
        xml_schema: The revision's XML Schema (XSD or WSDL text), when it holds one.

    Returns:
        The plan. Anything not read is in :attr:`BodyPlan.skips` with a reason that names it.
    """
    where = _where(side, body)
    plan = BodyPlan(where=where)
    media_node = schemas.node(media_anchor)
    media_node = media_node if isinstance(media_node, Mapping) else {}
    site = f"{media_anchor}/schema" if isinstance(media_node.get("schema"), (dict, bool)) else None
    item_site = f"{media_anchor}/itemSchema" if isinstance(media_node.get("itemSchema"), (dict, bool)) else None
    node = schemas.node(schemas.follow(site)) if site else None
    kind = body_kind(media, node)
    if kind is None:
        plan.skips.append((where, f"'{media}' bodies are not read, so this one was not checked", site or media_anchor))
        return plan
    if kind in (KIND_LINES, KIND_EVENTS):
        _plan_stream(schemas, plan, body, kind, media.lower(), site, item_site, media_anchor)
        return plan
    if site is None:
        plan.skips.append((where, f"the operation declares no schema for '{media}'", media_anchor))
        return plan
    if kind == KIND_BINARY:
        _plan_binary(plan, body, media, node, schemas.follow(site))
        return plan
    text = _text(body)
    if text is None:
        plan.skips.append((where, f"the '{media}' body is not UTF-8 text, so it was not checked", site))
        return plan
    if kind == KIND_TEXT:
        types = schema_types(schemas.node(schemas.follow(site), normalized=True))
        plan.items.append(BodyItem(text_readings(text, types)[0] if types and "string" not in types else text, site))
        return plan
    _plan_xml(schemas, plan, text, site, xml_schema)
    return plan


# ----------------------------------------------------------------------------------- binary


def _plan_binary(plan: BodyPlan, body: Mapping[str, Any], media: str, node: Any, site: str) -> None:
    """Check a binary body against a binary schema.

    Args:
        plan: The plan to fill.
        body: The exchange body.
        media: Its media type.
        node: The followed schema.
        site: The followed schema's pointer.
    """
    if node is True or node == {}:
        return  # Any content at all.
    if not isinstance(node, Mapping):
        plan.skips.append((plan.where, f"the schema of the '{media}' body could not be read", site))
        return
    declared = schema_types(node)
    if declared is not None and "string" not in declared:
        names = ", ".join(sorted(declared))
        plan.skips.append(
            (plan.where, f"the '{media}' body is binary, but its schema describes {names}, so it was not checked", site)
        )
        return
    try:
        raw = body_bytes(body)
    except (ValueError, binascii.Error):
        plan.skips.append((plan.where, "the body could not be decoded, so it was not checked", site))
        return
    encoding = node.get("contentEncoding") or ("base64" if node.get("format") == "byte" else None)
    measured: Any = raw
    unit = "bytes"
    if encoding in ("base64", "base64url"):
        text = raw.decode("ascii", "replace")
        pattern = _BASE64URL if encoding == "base64url" else _BASE64
        if not pattern.match(text):
            keyword = "contentEncoding" if node.get("contentEncoding") else "format"
            plan.problems.append(
                BodyProblem(
                    f"is not {encoding} text, which the schema says it is", f"{site}/{keyword}", keyword, encoding
                )
            )
            return
        measured, unit = text.strip(), "characters"
    stated_type = node.get("contentMediaType")
    if isinstance(stated_type, str) and not range_matches(stated_type.lower(), media.lower()):
        plan.problems.append(
            BodyProblem(
                f"is '{media}', but its schema says it holds '{stated_type}'",
                f"{site}/contentMediaType",
                "contentMediaType",
                stated_type,
                media,
            )
        )
    size = len(measured)
    for keyword, broken in (("maxLength", lambda limit: size > limit), ("minLength", lambda limit: size < limit)):
        limit = node.get(keyword)
        if isinstance(limit, int) and not isinstance(limit, bool) and broken(limit):
            bound = "at most" if keyword == "maxLength" else "at least"
            plan.problems.append(
                BodyProblem(
                    f"is {size:,} {unit}; the schema allows {bound} {limit:,}",
                    f"{site}/{keyword}",
                    keyword,
                    limit,
                    size,
                )
            )


# ----------------------------------------------------------------------------------- streams


def _stream_site(schemas: ProviderSchemas, site: Optional[str], item_site: Optional[str]) -> Optional[str]:
    """The schema each item of a stream is validated against.

    Args:
        schemas: The spec's schemas.
        site: The media type's ``schema`` pointer, or ``None``.
        item_site: Its ``itemSchema`` pointer (OpenAPI 3.2), or ``None``.

    Returns:
        ``itemSchema``, else the ``items`` of an array ``schema``, else ``schema``; ``None`` when
        neither is declared.
    """
    if item_site is not None:
        return item_site
    if site is None:
        return None
    followed = schemas.follow(site)
    types = schema_types(schemas.node(followed, normalized=True))
    node = schemas.node(followed)
    if types == {"array"} and isinstance(node, Mapping) and isinstance(node.get("items"), (dict, bool)):
        return f"{followed}/items"
    return site


def _lines(text: str, media: str) -> List[Tuple[int, str]]:
    """The non-empty lines (or RS-separated records) of a line-based body, 1-based."""
    if media == "application/json-seq":
        records = text.split("\x1e")
        return [(position, record.strip()) for position, record in enumerate(records[1:], 1) if record.strip()]
    return [(position, line.strip()) for position, line in enumerate(text.splitlines(), 1) if line.strip()]


def _events(text: str) -> List[Dict[str, Any]]:
    """Parse a ``text/event-stream`` body into events (the WHATWG event-stream rules).

    Args:
        text: The body.

    Returns:
        One ``{event?, data?, id?, retry?}`` object per event that has a field; ``data`` lines are
        joined with ``\\n``; comments (``:``) are dropped; ``retry`` is an integer when it is one.
    """
    events: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {}
    data: List[str] = []

    def flush() -> None:
        if data:
            current["data"] = "\n".join(data)
        if current:
            events.append(dict(current))
        current.clear()
        data.clear()

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line == "":
            flush()
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "data":
            data.append(value)
        elif name in ("event", "id"):
            current[name] = value
        elif name == "retry":
            current["retry"] = int(value) if value.isdigit() else value
    flush()
    return events


def _plan_stream(
    schemas: ProviderSchemas,
    plan: BodyPlan,
    body: Mapping[str, Any],
    kind: str,
    media: str,
    site: Optional[str],
    item_site: Optional[str],
    media_anchor: str,
) -> None:
    """Read a line-based body item by item.

    Args:
        schemas: The spec's schemas.
        plan: The plan to fill.
        body: The exchange body.
        kind: :data:`KIND_LINES` or :data:`KIND_EVENTS`.
        media: The body's media type, lower case.
        site: The media type's ``schema`` pointer.
        item_site: Its ``itemSchema`` pointer.
        media_anchor: The media type object's pointer.
    """
    each = _stream_site(schemas, site, item_site)
    if each is None:
        plan.skips.append((plan.where, "the operation declares no schema or itemSchema for this stream", media_anchor))
        return
    text = _text(body)
    if text is None:
        plan.skips.append((plan.where, "the stream is not UTF-8 text, so it was not checked", each))
        return
    if kind == KIND_LINES:
        entries = _lines(text, media)
        for count, (position, line) in enumerate(entries):
            if count == MAX_ITEMS:
                plan.skips.append((plan.where, f"only the first {MAX_ITEMS:,} lines were checked", each))
                break
            try:
                plan.items.append(BodyItem(json.loads(line), each, f"line {position}"))
            except ValueError:
                plan.skips.append((plan.where, f"line {position} is not valid JSON, so it was not checked", each))
        return
    data_site, data_schema = _event_data_schema(schemas, each, item_site is not None)
    for position, event in enumerate(_events(text), 1):
        if position > MAX_ITEMS:
            plan.skips.append((plan.where, f"only the first {MAX_ITEMS:,} events were checked", each))
            break
        label = f"event {position}"
        if item_site is not None:
            plan.items.append(BodyItem(event, each, label))
            if data_schema is not None and "data" in event:
                try:
                    plan.items.append(BodyItem(json.loads(event["data"]), data_schema, f"{label} data"))
                except ValueError:
                    plan.skips.append((plan.where, f"the data of {label} is not valid JSON", data_site))
            continue
        if "data" not in event:
            continue
        try:
            value: Any = json.loads(event["data"])
        except ValueError:
            value = event["data"]
        plan.items.append(BodyItem(value, each, label))


def _event_data_schema(schemas: ProviderSchemas, each: str, item_schema: bool) -> Tuple[Optional[str], Optional[str]]:
    """The ``contentSchema`` an ``itemSchema``'s ``data`` declares for JSON data, if any.

    Args:
        schemas: The spec's schemas.
        each: The item schema's pointer.
        item_schema: Whether ``each`` is an ``itemSchema``.

    Returns:
        ``(data property pointer, contentSchema pointer)``, or ``(None, None)``.
    """
    if not item_schema:
        return None, None
    data_site, _ = schemas.descend(each, ["data"])
    node = schemas.node(data_site) if data_site else None
    if (
        isinstance(node, Mapping)
        and is_json_media_type(str(node.get("contentMediaType") or ""))
        and isinstance(node.get("contentSchema"), (dict, bool))
    ):
        return data_site, f"{data_site}/contentSchema"
    return data_site, None


# ----------------------------------------------------------------------------------- XML


def _local(tag: str) -> Tuple[Optional[str], str]:
    """``(namespace, local name)`` of an ElementTree tag or attribute name."""
    if tag.startswith("{"):
        namespace, _, local = tag[1:].partition("}")
        return namespace, local
    return None, tag


def _plan_xml(schemas: ProviderSchemas, plan: BodyPlan, text: str, site: str, xml_schema: Optional[str]) -> None:
    """Read an XML body: through the revision's XML Schema when there is one, else the ``xml`` object.

    Args:
        schemas: The spec's schemas.
        plan: The plan to fill.
        text: The body text.
        site: The body schema's pointer.
        xml_schema: The revision's XML Schema text, or ``None``.
    """
    try:
        root = parse_xml(text, source_label="body")
    except SecureXmlError as exc:
        plan.skips.append((plan.where, f"the XML body could not be read safely ({exc}), so it was not checked", site))
        return
    if xml_schema:
        plan.xsd_text = text
        plan.xsd_site = site
        return
    reader = _XmlReader(schemas, plan)
    reader.check_root(root, site)
    plan.items.append(BodyItem(reader.read(root, site), site))


class _XmlReader:
    """Reads an XML element into the JSON value an OpenAPI schema describes."""

    def __init__(self, schemas: ProviderSchemas, plan: BodyPlan) -> None:
        """Bind the reader to a spec and the plan problems go to.

        Args:
            schemas: The spec's schemas.
            plan: The plan (namespace problems are added to it).
        """
        self.schemas = schemas
        self.plan = plan

    def _xml(self, site: str) -> Tuple[Mapping[str, Any], Optional[str]]:
        """The ``xml`` object that applies at a schema, and where it is written.

        The schema's own ``xml`` wins over the one of the schema its ``$ref`` names.

        Args:
            site: A schema pointer.

        Returns:
            ``(xml object, its pointer)``; ``({}, None)`` when there is none.
        """
        for pointer in (site, self.schemas.follow(site)):
            node = self.schemas.node(pointer)
            if isinstance(node, Mapping) and isinstance(node.get("xml"), Mapping):
                return node["xml"], f"{pointer}/xml"
        return {}, None

    def _types(self, site: str) -> Optional[Set[str]]:
        """The JSON types a schema admits (``None`` when it does not say)."""
        return schema_types(self.schemas.node(self.schemas.follow(site), normalized=True))

    def _properties(self, site: str, seen: Optional[Set[str]] = None) -> Dict[str, str]:
        """Every property an object schema declares, ``allOf`` members included.

        Args:
            site: The object schema's pointer.
            seen: Pointers already walked (``$ref`` loops).

        Returns:
            Property name → the property schema's pointer, in declaration order.
        """
        followed = self.schemas.follow(site)
        seen = seen if seen is not None else set()
        if followed in seen:
            return {}
        seen.add(followed)
        node = self.schemas.node(followed)
        found: Dict[str, str] = {}
        if not isinstance(node, Mapping):
            return found
        for name in node.get("properties") or {}:
            found.setdefault(str(name), f"{followed}/properties/{_escape(str(name))}")
        for position, _member in enumerate(node.get("allOf") or []):
            for name, pointer in self._properties(f"{followed}/allOf/{position}", seen).items():
                found.setdefault(name, pointer)
        return found

    def _name(self, site: str, fallback: Optional[str]) -> Optional[str]:
        """The element name a schema's value is written under: ``xml.name``, else the fallback."""
        xml, _ = self._xml(site)
        name = xml.get("name")
        return str(name) if isinstance(name, str) and name else fallback

    def check_root(self, root: ET.Element, site: str) -> None:
        """Compare the root element with the name and namespace the schema gives it.

        The root's expected name is ``xml.name``, else the name of the component the body schema
        refers to (``#/components/schemas/Pet`` → ``Pet``).

        Args:
            root: The parsed root element.
            site: The body schema's pointer.
        """
        node = self.schemas.node(site)
        ref = node.get("$ref") if isinstance(node, Mapping) else None
        component = ref.rsplit("/", 1)[-1] if isinstance(ref, str) and "/schemas/" in ref else None
        xml, xml_pointer = self._xml(site)
        expected = self._name(site, component)
        namespace, local = _local(root.tag)
        if expected and local != expected:
            self.plan.problems.append(
                BodyProblem(
                    f"has the root element <{local}>, but the schema names it <{expected}>",
                    f"{xml_pointer}/name" if xml.get("name") else site,
                    "xml",
                    expected,
                    local,
                )
            )
        self._check_namespace(xml, xml_pointer, namespace, local)

    def _check_namespace(
        self, xml: Mapping[str, Any], xml_pointer: Optional[str], namespace: Optional[str], local: str
    ) -> None:
        """Record an element in another namespace than its ``xml.namespace``."""
        declared = xml.get("namespace")
        if isinstance(declared, str) and declared and namespace != declared:
            self.plan.problems.append(
                BodyProblem(
                    f"has <{local}> in namespace '{namespace or '(none)'}', but the schema puts it in '{declared}'",
                    f"{xml_pointer}/namespace",
                    "xml",
                    declared,
                    namespace,
                )
            )

    def read(self, element: ET.Element, site: str) -> Any:
        """The JSON value an element stands for under a schema.

        Args:
            element: The element.
            site: Its schema's pointer.

        Returns:
            An object (properties from attributes and child elements), an array (the children of
            a wrapper) or a scalar read from the element's text.
        """
        types = self._types(site)
        properties = self._properties(site)
        if properties or (types is not None and "object" in types):
            return self._read_object(element, properties)
        if types is not None and "array" in types:
            items_site = f"{self.schemas.follow(site)}/items"
            return [self.read(child, items_site) for child in element]
        if len(element):
            return _generic(element)
        return _scalar(element.text or "", types)

    def _read_object(self, element: ET.Element, properties: Mapping[str, str]) -> Dict[str, Any]:
        """Read an element as an object: declared properties first, undeclared children after.

        Args:
            element: The element.
            properties: Property name → schema pointer.

        Returns:
            The object. Undeclared child elements are kept under their local name, so a closed
            schema (``additionalProperties: false``) still refuses them; undeclared attributes are
            not read.
        """
        value: Dict[str, Any] = {}
        used: Set[int] = set()
        children = list(element)
        attributes = {_local(name)[1]: (name, text) for name, text in element.attrib.items()}
        for name, prop_site in properties.items():
            xml, xml_pointer = self._xml(prop_site)
            written = self._name(prop_site, name) or name
            if xml.get("attribute") is True:
                if written in attributes:
                    value[name] = _scalar(attributes[written][1], self._types(prop_site))
                continue
            types = self._types(prop_site)
            if types is not None and "array" in types and "object" not in types:
                found = self._read_array(children, used, prop_site, name, xml)
                if found is not None:
                    value[name] = found
                continue
            for position, child in enumerate(children):
                if position in used:
                    continue
                namespace, local = _local(child.tag)
                if local == written:
                    used.add(position)
                    self._check_namespace(xml, xml_pointer, namespace, local)
                    value[name] = self.read(child, prop_site)
                    break
        for position, child in enumerate(children):
            if position in used:
                continue
            local = _local(child.tag)[1]
            if local in value:
                continue
            value[local] = _generic(child)
        return value

    def _read_array(
        self, children: List[ET.Element], used: Set[int], prop_site: str, name: str, xml: Mapping[str, Any]
    ) -> Optional[List[Any]]:
        """Read an array property, wrapped or not.

        Unwrapped, each item is a sibling element named by the items' ``xml.name``, else the
        property's name. Wrapped (``xml.wrapped: true``), the items sit inside one element named by
        the array's ``xml.name``, else the property's name.

        Args:
            children: The object element's children.
            used: Indices of children already read (updated).
            prop_site: The array property's schema pointer.
            name: The property name.
            xml: The array's ``xml`` object.

        Returns:
            The items, or ``None`` when the array is absent.
        """
        items_site = f"{self.schemas.follow(prop_site)}/items"
        wrapper_name = self._name(prop_site, name) or name
        item_name = self._name(items_site, None)
        if xml.get("wrapped") is True:
            for position, child in enumerate(children):
                if position not in used and _local(child.tag)[1] == wrapper_name:
                    used.add(position)
                    inner = [item for item in child if item_name is None or _local(item.tag)[1] == item_name]
                    return [self.read(item, items_site) for item in inner]
            return None
        wanted = item_name or wrapper_name
        found: List[Any] = []
        for position, child in enumerate(children):
            if position not in used and _local(child.tag)[1] == wanted:
                used.add(position)
                found.append(self.read(child, items_site))
        return found or None


def _scalar(text: str, types: Optional[Set[str]]) -> Any:
    """The scalar an element's (or attribute's) text stands for under a schema's types."""
    if types is not None and "string" in types:
        return text
    return text_readings(text.strip(), types)[0]


def _generic(element: ET.Element) -> Any:
    """An element no schema describes: its text, or its children by local name (repeats as a list)."""
    if not len(element):
        return element.text or ""
    value: Dict[str, Any] = {}
    for child in element:
        local = _local(child.tag)[1]
        read = _generic(child)
        if local in value:
            existing = value[local]
            value[local] = (existing if isinstance(existing, list) else [existing]) + [read]
        else:
            value[local] = read
    return value
