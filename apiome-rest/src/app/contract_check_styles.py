"""Parameter deserialization by ``style`` / ``explode`` for contract checks — SCT-2.2 (#7379). Pure.

A parameter travels as text and its schema describes a JSON value. Between the two sits the
serialization the OpenAPI ``style`` and ``explode`` fields describe (RFC 6570 underneath). This
module undoes it, so request validation (:mod:`app.contract_check_request`) can hand a value to
the schema validator. Every function returns **text** — a string, a list of strings or a map of
strings; turning text into numbers and booleans is the schema's call, made by the caller.

=========  ===========================  ==================  ==========================
Location   Styles                       Default style       Default ``explode``
=========  ===========================  ==================  ==========================
path       simple, label, matrix        simple              false
query      form, spaceDelimited,        form                true (form), else false
           pipeDelimited, deepObject
header     simple                       simple              false
cookie     form                         form                true
=========  ===========================  ==================  ==========================

The shape — ``primitive``, ``array`` or ``object`` — comes from the parameter's schema. A value
that does not have the shape its style promises (a ``label`` value without its leading ``.``,
an odd number of items in a key/value list) comes back with a ``problem``: the caller reports
the parameter as not checkable rather than guessing.

Path values arrive as sent (still percent-encoded, SCT-2.1): they are split on the style's
delimiters first and each piece is decoded after, so an encoded ``,`` stays inside its item.
Query values from a URL are handled the same way; query pairs given separately in the exchange
are already decoded and are only split.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

__all__ = [
    "DEFAULT_STYLES",
    "RESERVED_CHARACTERS",
    "SHAPE_ARRAY",
    "SHAPE_OBJECT",
    "SHAPE_PRIMITIVE",
    "Parsed",
    "QueryPair",
    "default_explode",
    "deserialize_cookie",
    "deserialize_header",
    "deserialize_path",
    "deserialize_query",
    "parse_cookie_header",
    "split_query_string",
    "unencoded_reserved",
]

SHAPE_PRIMITIVE = "primitive"
SHAPE_ARRAY = "array"
SHAPE_OBJECT = "object"

#: The style a parameter has when it does not say, by location.
DEFAULT_STYLES = {"path": "simple", "query": "form", "header": "simple", "cookie": "form"}

#: RFC 3986 reserved characters a query value must percent-encode unless ``allowReserved`` is
#: true. ``&``, ``=`` and ``#`` cannot appear in a value at all (they end it), and ``+`` is left
#: out because form encoding uses it for a space.
RESERVED_CHARACTERS = frozenset(":/?[]@!$'()*,;")

#: Delimiters each query style splits an array on; they are never "reserved" for that style.
_STYLE_DELIMITERS = {"form": ",", "spaceDelimited": " ", "pipeDelimited": "|"}

_SPACE_SPLIT = re.compile(r"%20|\+| ")
_PIPE_SPLIT = re.compile(r"\||%7[Cc]")
_DEEP_OBJECT = re.compile(r"^([^\[\]]+)\[([^\[\]]*)\](.*)$")


@dataclass
class Parsed:
    """A deserialized parameter value.

    Attributes:
        value: A ``str``, a ``list`` of ``str`` or a ``dict`` of ``str`` → ``str``.
        problem: Why the text does not have the shape its style promises, when it does not.
    """

    value: Any = None
    problem: Optional[str] = None


@dataclass
class QueryPair:
    """One ``name=value`` pair of the query.

    Attributes:
        name: The name, decoded.
        raw: The value as sent (percent-encoded when :attr:`encoded`).
        encoded: Whether :attr:`raw` is still percent-encoded (it came from the URL).
        position: The pair's index in the exchange's ``query`` list, when it came from one.
    """

    name: str
    raw: str
    encoded: bool = True
    position: Optional[int] = None

    @property
    def value(self) -> str:
        """The value, decoded.

        Returns:
            :attr:`raw` percent-decoded when it is still encoded, else as is.
        """
        return unquote(self.raw) if self.encoded else self.raw


@dataclass
class _QueryResult:
    """What one declared query parameter read from the query (see :func:`deserialize_query`).

    Attributes:
        parsed: The value(s) read, or ``None`` when the parameter is absent.
        consumed: The query names this parameter accounts for.
        raws: The raw texts read, for the reserved-character check.
    """

    parsed: List[Parsed] = field(default_factory=list)
    consumed: Set[str] = field(default_factory=set)
    raws: List[str] = field(default_factory=list)


def default_explode(location: str, style: str) -> bool:
    """The ``explode`` a parameter has when it does not say.

    Args:
        location: ``path``, ``query``, ``header`` or ``cookie``.
        style: The parameter's style.

    Returns:
        True for ``form`` (query and cookie), False otherwise.
    """
    return style == "form"


def split_query_string(query: str) -> List[QueryPair]:
    """Split a raw query string (without the ``?``) into pairs, in order.

    Args:
        query: ``a=1&b=2&b=3``.

    Returns:
        One pair per ``&``-separated item; a name without ``=`` has the empty value.
    """
    pairs: List[QueryPair] = []
    for item in query.split("&"):
        if not item:
            continue
        name, _, raw = item.partition("=")
        pairs.append(QueryPair(name=unquote(name), raw=raw, encoded=True))
    return pairs


def parse_cookie_header(value: str) -> List[Tuple[str, str]]:
    """Split a ``Cookie`` header into ``(name, value)`` pairs, in order.

    Args:
        value: ``a=1; b=2``.

    Returns:
        The pairs; an item without ``=`` is skipped.
    """
    pairs: List[Tuple[str, str]] = []
    for item in value.split(";"):
        name, sep, text = item.strip().partition("=")
        if sep and name:
            pairs.append((name.strip(), text.strip()))
    return pairs


def _decode(text: str, encoded: bool) -> str:
    """Percent-decode a piece when it is still encoded.

    Args:
        text: The piece.
        encoded: Whether it is encoded.

    Returns:
        The decoded piece.
    """
    return unquote(text) if encoded else text


def _key_values(items: Sequence[str], *, encoded: bool) -> Parsed:
    """Read ``k,v,k,v`` items into a map.

    Args:
        items: The items after splitting.
        encoded: Whether they are percent-encoded.

    Returns:
        The map, or a problem for an odd count.
    """
    if len(items) % 2:
        return Parsed(problem="an object value needs name,value pairs, but the item count is odd")
    return Parsed(value={_decode(items[i], encoded): _decode(items[i + 1], encoded) for i in range(0, len(items), 2)})


def _assignments(items: Sequence[str], *, encoded: bool) -> Parsed:
    """Read ``k=v`` items into a map.

    Args:
        items: The items after splitting.
        encoded: Whether they are percent-encoded.

    Returns:
        The map, or a problem when an item has no ``=``.
    """
    out: Dict[str, str] = {}
    for item in items:
        name, sep, text = item.partition("=")
        if not sep:
            return Parsed(problem=f"'{_decode(item, encoded)}' is not a name=value item")
        out[_decode(name, encoded)] = _decode(text, encoded)
    return Parsed(value=out)


def _shaped(items: List[str], shape: str, explode: bool, *, encoded: bool) -> Parsed:
    """Turn the items of a simple-like serialization into a value of a shape.

    Args:
        items: The items after splitting on the style's delimiter.
        shape: ``primitive``, ``array`` or ``object``.
        explode: Whether an object is written ``k=v`` (true) or ``k,v`` (false).
        encoded: Whether the items are percent-encoded.

    Returns:
        The value.
    """
    if shape == SHAPE_ARRAY:
        return Parsed(value=[_decode(item, encoded) for item in items])
    if shape == SHAPE_OBJECT:
        return _assignments(items, encoded=encoded) if explode else _key_values(items, encoded=encoded)
    return Parsed(value=_decode(",".join(items), encoded))


def deserialize_path(raw: str, name: str, style: str, explode: bool, shape: str) -> Parsed:
    """Deserialize a path parameter.

    Args:
        raw: The value as sent (percent-encoded, ``;name=`` / ``.`` prefixes kept).
        name: The parameter's name (``matrix`` repeats it).
        style: ``simple``, ``label`` or ``matrix``.
        explode: The parameter's ``explode``.
        shape: ``primitive``, ``array`` or ``object``.

    Returns:
        The value, or a problem.
    """
    if style == "label":
        if not raw.startswith("."):
            return Parsed(problem="a label value starts with '.'")
        body = raw[1:]
        if shape == SHAPE_PRIMITIVE:
            return Parsed(value=unquote(body))
        return _shaped(body.split("." if explode else ","), shape, explode, encoded=True)
    if style == "matrix":
        if not raw.startswith(";"):
            return Parsed(problem="a matrix value starts with ';'")
        segments = raw[1:].split(";")
        if not explode or shape == SHAPE_PRIMITIVE:
            head, sep, rest = segments[0].partition("=")
            if unquote(head) != name or len(segments) > 1 and not explode:
                return Parsed(problem=f"a matrix value is written ';{name}=…'")
            if shape == SHAPE_PRIMITIVE:
                return Parsed(value=unquote(rest) if sep else "")
            return _shaped(rest.split(","), shape, False, encoded=True)
        if shape == SHAPE_ARRAY:
            values = []
            for segment in segments:
                head, _, rest = segment.partition("=")
                if unquote(head) != name:
                    return Parsed(problem=f"an exploded matrix array repeats ';{name}=…'")
                values.append(unquote(rest))
            return Parsed(value=values)
        return _assignments(segments, encoded=True)
    if style != "simple":
        return Parsed(problem=f"style '{style}' is not a path style")
    return _shaped(raw.split(",") if shape != SHAPE_PRIMITIVE else [raw], shape, explode, encoded=True)


def deserialize_header(value: str, explode: bool, shape: str) -> Parsed:
    """Deserialize a header (style ``simple``).

    Args:
        value: The header's value (repeated headers joined with ``,``).
        explode: The parameter's ``explode``.
        shape: ``primitive``, ``array`` or ``object``.

    Returns:
        The value, or a problem.
    """
    if shape == SHAPE_PRIMITIVE:
        return Parsed(value=value)
    return _shaped([item.strip() for item in value.split(",")], shape, explode, encoded=False)


def deserialize_cookie(values: Sequence[str], explode: bool, shape: str) -> Parsed:
    """Deserialize a cookie (style ``form``).

    Args:
        values: The values of every cookie with the parameter's name, in order.
        explode: The parameter's ``explode``.
        shape: ``primitive`` or ``array`` (an object cookie is read like ``explode: false``).

    Returns:
        The value, or a problem.
    """
    if shape == SHAPE_ARRAY and explode:
        return Parsed(value=list(values))
    first = values[0] if values else ""
    if shape == SHAPE_PRIMITIVE:
        return Parsed(value=first)
    return _shaped(first.split(","), shape, False, encoded=False)


def _split_delimited(raw: str, style: str, encoded: bool) -> List[str]:
    """Split one query value on its style's array delimiter.

    Args:
        raw: The value.
        style: ``form``, ``spaceDelimited`` or ``pipeDelimited``.
        encoded: Whether the value is percent-encoded (a space may then be ``%20`` or ``+``).

    Returns:
        The pieces, still encoded when the value was.
    """
    if style == "spaceDelimited":
        return _SPACE_SPLIT.split(raw) if encoded else raw.split(" ")
    if style == "pipeDelimited":
        return _PIPE_SPLIT.split(raw) if encoded else raw.split("|")
    return raw.split(",")


def deserialize_query(
    pairs: Sequence[QueryPair],
    name: str,
    style: str,
    explode: bool,
    shape: str,
    properties: Optional[Set[str]],
) -> _QueryResult:
    """Read one declared query parameter out of the query.

    Args:
        pairs: Every pair of the query.
        name: The parameter's name.
        style: ``form``, ``spaceDelimited``, ``pipeDelimited`` or ``deepObject``.
        explode: The parameter's ``explode``.
        shape: ``primitive``, ``array`` or ``object``.
        properties: For an exploded ``form`` object: the property names its schema declares, or
            ``None`` when the object is open (it then takes no names — the caller decides).

    Returns:
        What was read: no ``parsed`` entry when the parameter is absent; one entry per repeated
        occurrence of a primitive (each is validated); otherwise one entry.
    """
    result = _QueryResult()
    if style == "deepObject":
        found: Dict[str, str] = {}
        for pair in pairs:
            match = _DEEP_OBJECT.match(pair.name)
            if not match or match.group(1) != name:
                continue
            result.consumed.add(pair.name)
            result.raws.append(pair.raw)
            if match.group(3):
                result.parsed = [Parsed(problem="a deepObject value nested more than one level is not read")]
                return result
            found[match.group(2)] = pair.value
        if result.consumed:
            result.parsed = [Parsed(value=found)]
        return result

    if shape == SHAPE_OBJECT and explode and style == "form":
        wanted = properties or set()
        found = {}
        for pair in pairs:
            if pair.name in wanted and pair.name not in found:
                found[pair.name] = pair.value
                result.consumed.add(pair.name)
                result.raws.append(pair.raw)
        if found:
            result.parsed = [Parsed(value=found)]
        return result

    own = [pair for pair in pairs if pair.name == name]
    if not own:
        return result
    result.consumed.add(name)
    result.raws.extend(pair.raw for pair in own)
    if shape == SHAPE_PRIMITIVE:
        result.parsed = [Parsed(value=pair.value) for pair in own]
    elif shape == SHAPE_ARRAY and explode:
        result.parsed = [Parsed(value=[pair.value for pair in own])]
    else:
        first = own[0]
        items = _split_delimited(first.raw, style, first.encoded)
        result.parsed = [_shaped(items, shape, False, encoded=first.encoded)]
    return result


def unencoded_reserved(raw: str, style: str, explode: bool) -> List[str]:
    """The reserved characters a raw query value carries unencoded.

    Args:
        raw: The value as sent in the URL.
        style: The parameter's style (its array delimiter is allowed).
        explode: The parameter's ``explode`` (an exploded value has no delimiter).

    Returns:
        The characters, sorted and without repeats.
    """
    allowed = set() if explode else set(_STYLE_DELIMITERS.get(style, ""))
    return sorted({char for char in raw if char in RESERVED_CHARACTERS and char not in allowed})
