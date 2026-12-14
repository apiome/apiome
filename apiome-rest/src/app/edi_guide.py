"""Lay out canonical types as an EDI implementation guide — MFX-24.1 (#4145).

An implementation guide describes one transaction (an X12 transaction set, later a UN/EDIFACT message,
MFX-24.2) as a sequence of **segments** — flat lists of data **elements** — grouped into **loops** that
repeat. This module is the standard-neutral core: it decides the structure and each element's kind, and
the X12 emitter (:mod:`app.x12_guide_emitter`) spells them in X12's terms (``AN``/``ID``/``N``/``R``/
``DT``/``TM``, refs ``BEG01``).

**From types to segments.** Each record no other record contains is a top-level part of the transaction
(:func:`record_types`). A record is a segment of its scalar fields, in field
order; its record fields follow it — a single record as a child segment used once, a list of records as
a child loop that repeats up to ``maxItems`` (unbounded otherwise) — and a record with children is a loop
headed by its own segment. A list of scalars is a child segment with one element, repeated. A record
that contains itself is cut (recorded); unions and maps are dropped (recorded) — a segment holds flat
values only.

**Elements.** text → ``text`` (``maxLength``, else the default length — recorded), a UUID 36; an enum →
``code`` with its values as the code list, a boolean → ``code`` ``Y``/``N``; integers → ``integer`` sized
by their width; a decimal → ``decimal`` with its scale from ``multipleOf`` (unknown scale: explicit
decimal point); a float → ``decimal`` with no scale; ``date`` → ``date``; ``time`` → ``time``; a
timestamp → two elements, its date and its time. A field the source marks required is mandatory
(``M``), any other optional (``O``).

**Guide notes and codes** (MFX-24.3). A rule an element type cannot enforce — a ``pattern``, a ``format``,
numeric bounds, a ``multipleOf`` that is not the scale, a set of allowed values — is kept as a note on the
element. An enum value that is not a valid code (upper-case letters and digits, at most
``max_code_length`` long) gets a synthesized code, and the element maps it back to the value
(``code_values``). Every such change is recorded.

**An imported X12 transaction** keeps its own segment IDs and element references: a record whose fields
are named like element references (``BEG01``, ``N103``) is split into one segment per prefix, its
segments ordered as the interchange had them (``x12_transactions``), and a reference the sample left
empty is a *not used* (``X``) position.

**UN/EDIFACT** (MFX-24.2, :mod:`app.edifact_guide_emitter`) uses the same plan with two options. A
``segment_id_rule`` every segment ID must match (EDIFACT: three letters, never a ``U…`` service tag), so an
allocated ID is a valid tag and an imported one that is not gets a new ID. With ``edifact_refs``, an
imported EDIFACT message keeps its tags and element positions: ``NAD01`` is a simple element and
``NAD02-1`` / ``NAD02-3`` the components of the composite ``NAD02`` (component 2, which the sample left
empty, is *not used*), in the order the message had its segments (``edifact_messages``). Both default off,
so an X12 guide is planned exactly as before.

**HL7 v2** (MFX-26.3, :mod:`app.hl7v2_guide_emitter`) uses it with two more options, also off by default:
``hl7v2_refs`` reads an imported HL7 v2 message's field references (``PID-05``) and segment order
(``hl7v2_segments``), and ``allocated_id_prefix`` (``Z``) prefixes every segment ID the plan makes up, as HL7 requires
of site-defined segments, while an imported segment keeps its standard ID (``PID``).
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple, Union

from .canonical_model import CanonicalApi, CanonicalField, Constraints, Type, TypeKind, TypeRef
from .emitter import LossKind, LossTracker

__all__ = [
    "EDIFACT_REF_RE",
    "HL7V2_REF_RE",
    "ELEMENT_REF_RE",
    "GuideElement",
    "GuideLoop",
    "GuideOptions",
    "GuidePlan",
    "GuideSegment",
    "SegmentUse",
    "plan_guide",
]


def record_types(api: CanonicalApi) -> List[Type]:
    """The top-level records of ``api``: those no other record or union contains.

    A model whose records all contain one another (a cycle) yields its first record.

    Args:
        api: The canonical model to lay out.

    Returns:
        The records no field of another type references, in model order.
    """
    records = [t for t in api.types if t.kind is TypeKind.RECORD]
    by_key = {t.key: t for t in api.types}
    by_name = {t.name: t for t in api.types if t.name and [x.name for x in api.types].count(t.name) == 1}
    contained: Set[str] = set()

    def note(ref: Optional[TypeRef], seen: Set[str]) -> None:
        while ref is not None and ref.is_list():
            ref = ref.item
        if ref is None:
            return
        target = by_key.get(ref.name or "") or by_name.get(ref.name or "")
        if target is None or target.key in seen:
            return
        if target.kind is TypeKind.ALIAS:
            note(target.aliased, seen | {target.key})
        elif target.kind is TypeKind.UNION:
            for member in target.union_members:
                note(TypeRef(name=member), seen | {target.key})
        else:
            contained.add(target.key)

    for type_ in api.types:
        for f in type_.fields:
            note(f.type, {type_.key})
    roots = [t for t in records if t.key not in contained]
    return roots or records[:1]

#: An element reference: a segment ID (a letter, then 1-2 letters or digits) and a 2-digit position.
ELEMENT_REF_RE = re.compile(r"^([A-Z][A-Z0-9]{1,2})(\d{2})$")
#: An imported EDIFACT element reference: a 3-letter tag, a 2-digit position and, for a component of a composite,
#: ``-<component>`` (``NAD02-3``).
EDIFACT_REF_RE = re.compile(r"^([A-Z]{3})(\d{2})(?:-(\d{1,2}))?$")
#: An imported HL7 v2 field reference: a segment ID and its field sequence number (``PID-05``).
HL7V2_REF_RE = re.compile(r"^([A-Z][A-Z0-9]{2})-(\d{2,3})$")

#: Canonical integer scalar names → maximum digits.
_INTEGER_DIGITS: Dict[str, int] = {
    **{n: 3 for n in ("int8", "i8", "sbyte", "uint8", "u8", "byte")},
    **{n: 5 for n in ("int16", "i16", "short", "uint16", "u16")},
    **{n: 10 for n in ("int32", "i32", "int", "sint32", "sfixed32", "uint32", "u32", "fixed32")},
    **{n: 18 for n in ("int64", "i64", "long", "sint64", "sfixed64", "integer", "bigint", "uint64", "u64",
                       "fixed64")},
}
_DECIMALS = frozenset({"decimal", "numeric", "money"})
_FLOATS = frozenset({"float", "double", "f32", "f64", "float32", "float64", "number"})
_BOOLEANS = frozenset({"bool", "boolean"})
_DATES = frozenset({"date"})
_TIMES = frozenset({"time"})
_TIMESTAMPS = frozenset({"datetime", "date-time", "timestamp", "instant"})
_UUIDS = frozenset({"uuid", "guid"})
_TEXT = frozenset({"string", "str", "text", "char", "id", "uri", "url", "email", "hostname", "ipv4", "ipv6",
                   "duration", "bytes", "binary", "blob"})
_NONE = frozenset({"null", "void", "none"})
#: Digits of a decimal (and of a float) element.
_DECIMAL_DIGITS = 15

ElementKind = str  # "text" | "code" | "integer" | "decimal" | "date" | "time" | "composite"


@dataclass
class GuideElement:
    """One data element of a segment.

    Attributes:
        ref: Its reference (``ORD01``): the segment ID and its 2-digit position.
        name: A readable name (the source field's).
        kind: ``text``, ``code``, ``integer``, ``decimal``, ``date``, ``time``, or ``composite`` (an imported
            EDIFACT composite: its values are its ``components``).
        min_length: Minimum characters (digits for numbers).
        max_length: Maximum characters (digits for numbers).
        usage: ``M`` (mandatory), ``O`` (optional) or ``X`` (not used).
        codes: The code list of a ``code`` element.
        scale: Implied decimal places of a ``decimal`` (``None``: an explicit decimal point).
        source: The canonical key it comes from (``""`` for a not-used position).
        notes: Rules the element type cannot enforce, as guide notes (``pattern: ^[A-Z]+$``).
        code_values: Synthesized code → the source value it stands for (renamed codes only).
        components: The components of a ``composite``, refs ``<ref>-1`` upward.
    """

    ref: str
    name: str
    kind: ElementKind
    min_length: int
    max_length: int
    usage: str
    codes: List[str] = field(default_factory=list)
    scale: Optional[int] = None
    source: str = ""
    notes: List[str] = field(default_factory=list)
    code_values: Dict[str, str] = field(default_factory=dict)
    components: List["GuideElement"] = field(default_factory=list)


@dataclass
class GuideSegment:
    """A segment definition (the dictionary entry; the structure places it).

    Attributes:
        id: The segment ID.
        name: A readable name (the source record's, or field's).
        elements: Its elements, refs ``<id>01`` upward with no gap.
        source: The canonical key it comes from.
    """

    id: str
    name: str
    elements: List[GuideElement]
    source: str = ""


@dataclass
class GuideLoop:
    """A loop: a group of segments (and loops) that repeats, headed by its first segment.

    Attributes:
        id: The loop ID — its first segment's ID.
        name: A readable name.
        usage: ``M`` or ``O``.
        max_use: How many times it may repeat (``None``: no limit).
        children: Its segments (as :class:`SegmentUse`) and loops, the heading segment first.
        source: The canonical key it comes from.
    """

    id: str
    name: str
    usage: str
    max_use: Optional[int]
    children: List[Union["SegmentUse", "GuideLoop"]]
    source: str = ""


@dataclass
class SegmentUse:
    """A place in the structure where a segment is used.

    Attributes:
        segment: The segment ID.
        usage: ``M`` or ``O``.
        max_use: How many times it may repeat here (``None``: no limit).
        source: The canonical key of the field that put it here (``""`` for the record's own).
    """

    segment: str
    usage: str
    max_use: Optional[int]
    source: str = ""


@dataclass
class GuidePlan:
    """A whole guide: the segment dictionary and the transaction's structure (without its envelope).

    Attributes:
        segments: Segment ID → definition, in the order first used.
        structure: The top-level segments and loops, in order.
    """

    segments: Dict[str, GuideSegment]
    structure: List[Union[SegmentUse, GuideLoop]]


@dataclass(frozen=True)
class GuideOptions:
    """What the plan synthesizes where the model says nothing.

    Attributes:
        default_length: Maximum length of text with no ``maxLength``.
        reserved_ids: Segment IDs the standard reserves (its envelope: ``ST``, ``SE`` …).
        max_code_length: The longest code an enum value may be used as directly.
        segment_id_rule: A pattern every segment ID must match (``None``: any 2-3 letters or digits starting
            with a letter). An imported ID that does not match gets a new one.
        edifact_refs: Read an imported EDIFACT message's element references (``NAD02-3``) and segment order.
        hl7v2_refs: Read an imported HL7 v2 message's field references (``PID-05``) and segment order.
        allocated_id_prefix: Prefix every segment ID the plan makes up (``Z``: an HL7 site-defined segment). An
            imported ID is claimed as it is, by ``segment_id_rule``.
    """

    default_length: int = 80
    reserved_ids: frozenset = frozenset()
    max_code_length: int = 3
    segment_id_rule: Optional[str] = None
    edifact_refs: bool = False
    hl7v2_refs: bool = False
    allocated_id_prefix: str = ""


class _SegmentIds:
    """Unique, deterministic segment IDs spelled from names (``Order`` → ``ORD``, ``OrderLine`` → ``ORL``)."""

    def __init__(self, reserved: frozenset, rule: Optional[str] = None, prefix: str = "") -> None:
        self._used: Set[str] = set(reserved)
        self._rule = re.compile(rule) if rule else None
        #: Prefix of every allocated ID (``Z`` for HL7 site-defined segments); imported IDs are claimed as they are.
        self._prefix = prefix
        self._fallback_cache: Dict[Tuple[str, ...], _Fallback] = {}

    def claim(self, segment_id: str) -> bool:
        """Take ``segment_id`` as is (an imported one); ``False`` when it is taken or breaks the ID rule."""
        if segment_id in self._used or (self._rule is not None and not self._rule.match(segment_id)):
            return False
        self._used.add(segment_id)
        return True

    def allocate(self, name: str) -> str:
        """A new ID for ``name``: its initials and consonants first, then its letters, then a digit.

        The candidates are tried in a fixed order and the first free one is taken. The order has two
        parts: a short one spelled from ``name`` (:meth:`_name_candidates`), then — under an ID rule
        or a prefix — long fallbacks that do not depend on the name beyond its first letter
        (:meth:`_fallbacks`). The fallbacks are scanned from a cursor: an ID is only ever taken,
        never freed, so one found taken stays taken and is not checked again. That keeps a guide of
        thousands of records linear instead of re-walking ~18 000 fallbacks per segment, and picks
        exactly the ID a full scan would.

        Args:
            name: The record or field name the ID is spelled from.

        Returns:
            The claimed segment ID.

        Raises:
            ValueError: When every candidate is taken (an HL7 ``Z`` prefix leaves 1 296 IDs).
        """
        letters = re.sub(r"[^A-Za-z0-9]", "", name).upper() or "SEG"
        if not letters[0].isalpha():
            letters = f"S{letters}"
        for candidate in self._name_candidates(name, letters):
            if len(candidate) >= 2 and self.claim(candidate):
                return candidate
        for fallback in self._fallbacks(letters[0]):
            found = fallback.take(self.claim)
            if found is not None:
                return found
        raise ValueError(f"No free segment ID left for {name!r}")

    def _name_candidates(self, name: str, letters: str) -> List[str]:
        """The candidates spelled from ``name``, prefixed when the allocator has a prefix."""
        words = [w for w in re.split(r"(?<=[a-z0-9])(?=[A-Z])|[^A-Za-z0-9]+", name) if w]
        initials = "".join(w[0] for w in words).upper()
        consonants = letters[0] + re.sub(r"[AEIOU]", "", letters[1:])
        candidates = [letters[:3], (initials + letters[1:])[:3], consonants[:3]]
        candidates += [letters[0] + a + b for a in letters[1:] for b in letters[2:]]
        candidates += [letters[:2] + str(d) for d in range(1, 10)]
        candidates += [letters[0] + str(d) + str(e) for d in range(10) for e in range(10)]
        if not self._prefix:
            return candidates
        # Keep the name's letters after the prefix (OrderLine → ZOR).
        width = 3 - len(self._prefix)
        stems = [letters[:width], initials[:width], consonants[:width], *(c[:width] for c in candidates)]
        return [self._prefix + stem for stem in stems if len(stem) == width]

    def _fallbacks(self, first: str) -> List["_Fallback"]:
        """The name-independent candidates after :meth:`_name_candidates`, in order, built once each."""
        fallbacks: List[_Fallback] = []
        if self._rule is not None:
            # An ID rule may forbid digits (EDIFACT tags are letters): fall back to every letter pair.
            fallbacks.append(self._fallback(("first", first), (first + a + b for a in _ALPHABET for b in _ALPHABET)))
            every = (a + b + c for a in _ALPHABET for b in _ALPHABET for c in _ALPHABET)
            fallbacks.append(self._fallback(("any",), every))
        if self._prefix:
            # Then every letter or digit pair after the prefix.
            width = 3 - len(self._prefix)
            fallbacks.append(self._fallback(("pairs",), ("".join(p) for p in itertools.product(_ALNUM, repeat=width))))
        return fallbacks

    def _fallback(self, key: Tuple[str, ...], ids: Iterator[str]) -> "_Fallback":
        """The cached :class:`_Fallback` for ``key``; ``ids`` are bare IDs, cut and prefixed here."""
        cached = self._fallback_cache.get(key)
        if cached is None:
            if self._prefix and key != ("pairs",):
                width = 3 - len(self._prefix)
                ids = (self._prefix + c[:width] for c in ids if len(c[:width]) == width)
            elif self._prefix:
                ids = (self._prefix + c for c in ids)
            cached = self._fallback_cache[key] = _Fallback(ids)
        return cached


#: The letters fallback IDs are spelled from, and the letters and digits after a prefix.
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_ALNUM = _ALPHABET + "0123456789"


class _Fallback:
    """A fixed run of candidate IDs, scanned from where the last scan stopped.

    Sound because a :class:`_SegmentIds` only adds IDs: one that was taken, or broke the ID rule,
    when the cursor passed it still is. Duplicates are dropped up front — a repeat can never be the
    first free candidate when its earlier copy was not.
    """

    def __init__(self, ids: Iterator[str]) -> None:
        self._ids = [i for i in dict.fromkeys(ids) if len(i) >= 2]
        self._next = 0

    def take(self, claim: Callable[[str], bool]) -> Optional[str]:
        """Claim the next free ID with ``claim``, or ``None`` when none is left."""
        while self._next < len(self._ids):
            candidate = self._ids[self._next]
            self._next += 1
            if claim(candidate):
                return candidate
        return None


class _Planner:
    """Builds one guide plan (single use)."""

    def __init__(self, api: CanonicalApi, options: GuideOptions, losses: LossTracker) -> None:
        self._api = api
        self._options = options
        self._losses = losses
        self._ids = _SegmentIds(options.reserved_ids, options.segment_id_rule, options.allocated_id_prefix)
        self._by_key = {t.key: t for t in api.types if t.key}
        names = Counter(t.name for t in api.types)
        self._by_name = {t.name: t for t in api.types if t.name and names[t.name] == 1}
        self.segments: Dict[str, GuideSegment] = {}
        self._segment_of: Dict[str, List[str]] = {}
        self._noted: Set[Tuple[str, str]] = set()
        self._order = self._source_segment_order()
        #: A new ID → the imported ID it stands in for (one the ID rule does not allow), so it keeps its order.
        self._stands_for: Dict[str, str] = {}

    # --- structure -------------------------------------------------------------

    def plan(self) -> GuidePlan:
        structure: List[Union[SegmentUse, GuideLoop]] = []
        for record in record_types(self._api):
            # The transaction set itself is the container: a top-level record's segments and children sit in it
            # directly, rather than in a loop used once.
            structure += self._record(record, usage="M", max_use=1, source="", path={record.key}, top=True)
        return GuidePlan(segments=self.segments, structure=structure)

    def _record(
        self, record: Type, *, usage: str, max_use: Optional[int], source: str, path: Set[str], top: bool = False
    ) -> List[Union[SegmentUse, GuideLoop]]:
        """A record as its segment(s) and then its record fields; a loop when it has children or repeats.

        A top-level record (``top``) is not wrapped in a loop. An imported X12 transaction's segments and
        loops follow the interchange's order instead of "own segments first".
        """
        own = [SegmentUse(seg_id, "M" if i == 0 else self._segment_usage(seg_id), 1)
               for i, seg_id in enumerate(self._segments_of(record))]
        children: List[Union[SegmentUse, GuideLoop]] = []
        for f in self._ordered_children(record):
            children += self._child(f, path=path)
        members: List[Union[SegmentUse, GuideLoop]] = [*own, *children]
        if self._order:
            rank = {seg: i for i, seg in enumerate(self._order)}
            head, rest = members[0], members[1:]

            def place(node: Union[SegmentUse, GuideLoop]) -> int:
                seg_id = node.segment if isinstance(node, SegmentUse) else node.id
                return rank.get(self._stands_for.get(seg_id, seg_id), len(rank))

            rest.sort(key=place)
            members = [head, *rest]
        if top:
            return members
        if not children and max_use == 1:
            return [SegmentUse(own[0].segment, usage, 1, source), *own[1:]]
        return [GuideLoop(own[0].segment, record.name or record.key, usage, max_use, members, source or record.key)]

    def _child(self, f: CanonicalField, *, path: Set[str]) -> List[Union[SegmentUse, GuideLoop]]:
        """A record field's place in the structure (scalars are elements of the record's segment)."""
        usage = "M" if f.type.nullable is False else "O"
        ref = f.type
        max_use: Optional[int] = 1
        if ref.is_list():
            max_use = (f.constraints.max_items if f.constraints else None) or None
            ref = ref.item or TypeRef(name="string")
            if ref.is_list():
                self._loss(LossKind.INFERRED, "list-flattened", f.key, f"{f.key!r} is a list of lists; an EDI loop "
                           "cannot nest a list in a list, so its inner lists are written as one list.")
                while ref.is_list():
                    ref = ref.item or TypeRef(name="string")
        target = self._resolve(ref)
        if target is not None and target.kind is TypeKind.ALIAS and target.aliased is not None:
            target = self._resolve(target.aliased) or target
        if target is not None and target.kind is TypeKind.RECORD:
            if target.key in path:
                self._loss(LossKind.NA, "recursion-cut", f.key, f"{f.key!r} refers back to {target.key!r}, which "
                           "contains it; the reference is left out.")
                return []
            return self._record(target, usage=usage, max_use=max_use, source=f.key, path=path | {target.key})
        # A list of scalars: a one-element segment, repeated.
        element = self._element(f, ref, position=1, segment_id="")
        if not element:
            return []
        seg_id = self._new_segment(f.name or f.key, f.key, [f], list_item=ref)
        return [SegmentUse(seg_id, usage, max_use, f.key)]

    def _ordered_children(self, record: Type) -> List[CanonicalField]:
        """The record's fields that are not elements of its own segment(s), in order."""
        children = [f for f in self._fields(record) if self._is_child(f)]
        if self._order:
            # An imported X12 transaction: its repeating segments in interchange order.
            rank = {seg: i for i, seg in enumerate(self._order)}
            children.sort(key=lambda f: rank.get((f.name or ""), len(rank)))
        return children

    # --- segments ----------------------------------------------------------------

    def _segments_of(self, record: Type) -> List[str]:
        """The segment IDs of a record's own scalar fields (several when they are X12 element refs)."""
        if record.key in self._segment_of:
            return self._segment_of[record.key]
        scalars = [f for f in self._fields(record) if not self._is_child(f)]
        # An EDIFACT guide reads EDIFACT refs first, and an imported X12 transaction's refs too, so its segments
        # stay split as the X12 guide splits them (a segment whose X12 ID is not a valid tag gets a new one).
        groups = ((self._edifact_groups(scalars) if self._options.edifact_refs else [])
                  or (self._ref_groups(scalars, HL7V2_REF_RE) if self._options.hl7v2_refs else [])
                  or self._x12_groups(scalars))
        if groups:
            ids = [self._imported_segment(seg_id, members, record) for seg_id, members in groups]
        else:
            ids = [self._new_segment(record.name or record.key, record.key, scalars)]
        self._segment_of[record.key] = ids
        return ids

    def _x12_groups(self, scalars: List[CanonicalField]) -> List[Tuple[str, List[CanonicalField]]]:
        """Scalar fields named like X12 element refs, grouped by segment ID; ``[]`` when they are not."""
        if not scalars or not all(ELEMENT_REF_RE.match(f.name or "") for f in scalars):
            return []
        groups: Dict[str, List[CanonicalField]] = {}
        for f in scalars:
            groups.setdefault(ELEMENT_REF_RE.match(f.name).group(1), []).append(f)
        order = {seg: i for i, seg in enumerate(self._order)}
        return sorted(groups.items(), key=lambda item: order.get(item[0], len(order)))

    def _ref_groups(self, scalars: List[CanonicalField], pattern: "re.Pattern[str]") -> List[Tuple[str,
                                                                                                    List[CanonicalField]]]:
        """Scalar fields named by ``pattern`` (segment ID, position), grouped by ID; ``[]`` when they are not."""
        if not scalars or not all(pattern.match(f.name or "") for f in scalars):
            return []
        groups: Dict[str, List[CanonicalField]] = {}
        for f in scalars:
            groups.setdefault(pattern.match(f.name).group(1), []).append(f)
        order = {seg: i for i, seg in enumerate(self._order)}
        return sorted(groups.items(), key=lambda item: order.get(item[0], len(order)))

    def _edifact_groups(self, scalars: List[CanonicalField]) -> List[Tuple[str, List[CanonicalField]]]:
        """Scalar fields named like EDIFACT element refs (``NAD02-3``), grouped by tag; ``[]`` when they are not."""
        if not scalars or not all(EDIFACT_REF_RE.match(f.name or "") for f in scalars):
            return []
        groups: Dict[str, List[CanonicalField]] = {}
        for f in scalars:
            groups.setdefault(EDIFACT_REF_RE.match(f.name).group(1), []).append(f)
        order = {seg: i for i, seg in enumerate(self._order)}
        return sorted(groups.items(), key=lambda item: order.get(item[0], len(order)))

    def _imported_segment(self, seg_id: str, members: List[CanonicalField], record: Type) -> str:
        """A segment keeping its imported ID and refs; positions the sample left empty are *not used*."""
        if seg_id in self.segments:
            return seg_id
        if not self._ids.claim(seg_id):
            new_id = self._new_segment(seg_id, record.key, members)
            self._stands_for[new_id] = seg_id
            return new_id
        if self._options.edifact_refs and all(EDIFACT_REF_RE.match(f.name or "") for f in members):
            return self._imported_edifact_segment(seg_id, members, record)
        hl7 = self._options.hl7v2_refs and all(HL7V2_REF_RE.match(f.name or "") for f in members)
        pattern = HL7V2_REF_RE if hl7 else ELEMENT_REF_RE
        by_position = {int(pattern.match(f.name).group(2)): f for f in members}
        elements: List[GuideElement] = []
        for position in range(1, max(by_position) + 1):
            f = by_position.get(position)
            if f is None:
                elements.append(GuideElement(f"{seg_id}{position:02d}", "Not used", "text", 1, 1, "X"))
                continue
            built = self._element(f, f.type, position=position, segment_id=seg_id)
            elements += built or [GuideElement(f"{seg_id}{position:02d}", f.name, "text", 1, 1, "X", source=f.key)]
        self.segments[seg_id] = GuideSegment(seg_id, seg_id, elements, record.key)
        return seg_id

    def _imported_edifact_segment(self, tag: str, members: List[CanonicalField], record: Type) -> str:
        """An imported EDIFACT segment: its positions, each a simple element or a composite of its components.

        A position or component the sample left empty is *not used* (``X``).
        """
        by_position: Dict[int, Dict[Optional[int], CanonicalField]] = {}
        for f in members:
            match = EDIFACT_REF_RE.match(f.name)
            component = int(match.group(3)) if match.group(3) else None
            by_position.setdefault(int(match.group(2)), {})[component] = f
        elements: List[GuideElement] = []
        for position in range(1, max(by_position) + 1):
            ref = f"{tag}{position:02d}"
            fields = by_position.get(position)
            if not fields:
                elements.append(GuideElement(ref, "Not used", "text", 1, 1, "X"))
                continue
            if None in fields and len(fields) == 1:
                built = self._element(fields[None], fields[None].type, position=position, segment_id=tag)
                elements.append(built[0] if built else GuideElement(ref, fields[None].name, "text", 1, 1, "X",
                                                                    source=fields[None].key))
                continue
            components: List[GuideElement] = []
            for k in range(1, max(c for c in fields if c is not None) + 1):
                f = fields.get(k)
                if f is None:
                    components.append(GuideElement(f"{ref}-{k}", "Not used", "text", 1, 1, "X"))
                    continue
                built = self._element(f, f.type, position=position, segment_id=tag)
                component = built[0] if built else GuideElement(ref, f.name, "text", 1, 1, "X", source=f.key)
                component.ref = f"{ref}-{k}"
                components.append(component)
            usage = "M" if any(c.usage == "M" for c in components) else "O"
            elements.append(GuideElement(ref, ref, "composite", 1, 1, usage, components=components))
        self.segments[tag] = GuideSegment(tag, tag, elements, record.key)
        return tag

    def _new_segment(
        self, name: str, source: str, fields: List[CanonicalField], *, list_item: Optional[TypeRef] = None
    ) -> str:
        """A segment of new elements under a new ID (a record with no scalar gets a synthesized one)."""
        seg_id = self._ids.allocate(name)
        elements: List[GuideElement] = []
        for f in fields:
            ref = list_item if list_item is not None else f.type
            elements += self._element(f, ref, position=len(elements) + 1, segment_id=seg_id)
        if not elements:
            self._loss(LossKind.INFERRED, "element-synthesized", source, f"{source!r} has no value of its own; its "
                       f"segment {seg_id} gets one code element ({seg_id}01 = {seg_id!r}) so it can head its loop.")
            elements = [GuideElement(f"{seg_id}01", "Segment marker", "code", len(seg_id), len(seg_id), "M",
                                     [seg_id], source=source)]
        if len(elements) > 99:
            self._loss(LossKind.NA, "elements-truncated", source, f"{source!r} has {len(elements)} values; a segment "
                       "holds at most 99 elements, so the rest are left out.")
            elements = elements[:99]
        self.segments[seg_id] = GuideSegment(seg_id, name, elements, source)
        self._loss(LossKind.INFERRED, "segment-id-synthesized", source, f"{source!r} is written as segment "
                   f"{seg_id} (an ID made from its name).")
        return seg_id

    def _segment_usage(self, seg_id: str) -> str:
        segment = self.segments[seg_id]
        return "M" if any(e.usage == "M" for e in segment.elements) else "O"

    # --- elements ----------------------------------------------------------------

    def _element(self, f: CanonicalField, ref: TypeRef, *, position: int, segment_id: str) -> List[GuideElement]:
        """The element(s) of one scalar field, with the rules their type cannot enforce as notes."""
        elements = self._element_of(f, ref, position=position, segment_id=segment_id)
        if elements and f.constraints is not None:
            notes = _constraint_notes(f.constraints, elements[0])
            if notes:
                elements[0].notes = notes
                self._loss(LossKind.INFERRED, "constraint-as-note", f.key, f"{f.key!r} has rules its element type "
                           f"cannot enforce; they are written as guide notes: {'; '.join(notes)}.")
        return elements

    def _element_of(
        self, f: CanonicalField, ref: TypeRef, *, position: int, segment_id: str
    ) -> List[GuideElement]:
        """The element(s) of one scalar field (a timestamp is two); ``[]`` when it is dropped."""
        usage = "M" if f.type.nullable is False else "O"
        c = f.constraints or Constraints()
        target = self._resolve(ref)
        seen: Set[str] = set()
        # An alias is written as what it stands for (its constraints apply when the field has none).
        while target is not None and target.kind is TypeKind.ALIAS and target.aliased is not None:
            if target.key in seen:
                break
            seen.add(target.key)
            if not f.constraints and target.constraints:
                c = target.constraints
            ref = target.aliased
            target = self._resolve(ref)
        name = f.name or f.key

        def make(kind: str, low: int, high: int, *, codes=None, scale=None, suffix: str = "", at: int = position):
            return GuideElement(f"{segment_id}{at:02d}", name + suffix, kind, low, high, usage, list(codes or []),
                                scale, f.key)

        if target is not None and target.kind is TypeKind.ENUM:
            values = [str(m.value if m.value is not None else m.name) for m in target.enum_values] or ["X"]
            codes, renamed = _codes_for(values, self._options.max_code_length)
            element = make("code", min(len(code) for code in codes), max(len(code) for code in codes), codes=codes)
            element.code_values = renamed
            if renamed:
                pairs = ", ".join(f"{value!r} → {code}" for code, value in renamed.items())
                self._loss(LossKind.INFERRED, "code-renamed", f.key, f"Values of {f.key!r} that are not valid codes "
                           f"(upper-case letters and digits, at most {self._options.max_code_length} long) get "
                           f"synthesized codes: {pairs}.")
            return [element]
        if target is not None and target.kind in (TypeKind.UNION, TypeKind.MAP):
            what = "union" if target.kind is TypeKind.UNION else "map"
            self._loss(LossKind.NA, f"{what}-dropped", f.key, f"{f.key!r} is a {what}; a segment holds flat values "
                       "only, so it is left out.")
            return []
        scalar = (target.name if target is not None else ref.name) or "string"
        key = scalar.lower()
        fmt = (c.format or "").lower()
        if key in _NONE:
            self._loss(LossKind.NA, "field-dropped", f.key, f"{f.key!r} holds no value; it is left out.")
            return []
        if key in _BOOLEANS:
            return [make("code", 1, 1, codes=["Y", "N"])]
        if key in _INTEGER_DIGITS:
            return [make("integer", 1, _INTEGER_DIGITS[key])]
        if key in _DECIMALS or key in _FLOATS:
            scale = _scale_of(c.multiple_of) if key in _DECIMALS else None
            if key in _FLOATS:
                self._loss(LossKind.INFERRED, "float-as-real", f.key, f"{f.key!r} is a floating-point number; it is "
                           "written as a real (explicit decimal point) of at most 15 digits.")
            elif scale is None:
                self._loss(LossKind.INFERRED, "decimal-as-real", f.key, f"{f.key!r} is a decimal of unknown scale; "
                           "it is written as a real (explicit decimal point), so its precision is not fixed.")
            else:
                self._loss(LossKind.INFERRED, "decimal-implied", f.key, f"{f.key!r} is written with {scale} implied "
                           "decimal places: the value is sent without its decimal point.")
            return [make("decimal", 1, _DECIMAL_DIGITS, scale=scale)]
        if key in _DATES or fmt == "date":
            return [make("date", 8, 8)]
        if key in _TIMES or fmt == "time":
            return [make("time", 4, 8)]
        if key in _TIMESTAMPS or fmt == "date-time":
            self._loss(LossKind.INFERRED, "timestamp-split", f.key, f"{f.key!r} is a timestamp; it is written as "
                       "two elements, its date (CCYYMMDD) and its time (HHMM[SS…]).")
            return [make("date", 8, 8, suffix=" (date)"), make("time", 4, 8, suffix=" (time)", at=position + 1)]
        if key in _UUIDS or fmt == "uuid":
            return [make("text", 36, 36)]
        if key not in _TEXT:
            self._loss(LossKind.INFERRED, "unmapped-scalar", f.key, f"{scalar!r} has no EDI element type; values of "
                       "it are written as text.")
        if c.max_length is None:
            self._loss(LossKind.INFERRED, "length-synthesized", f.key, f"{f.key!r} has no maxLength; its element is "
                       f"written with a maximum of {self._options.default_length} characters (the default).")
        high = c.max_length or self._options.default_length
        low = min(max(c.min_length or 1, 1), high)
        return [make("text", low, max(high, 1))]

    # --- helpers -------------------------------------------------------------------

    def _fields(self, record: Type) -> List[CanonicalField]:
        return sorted(record.fields, key=lambda f: f.field_number or 0)

    def _is_child(self, f: CanonicalField) -> bool:
        """Whether a field is a child of the record (a record or a list) rather than one of its elements."""
        if f.type.is_list():
            return True
        target = self._resolve(f.type.name or "")
        while target is not None and target.kind is TypeKind.ALIAS and target.aliased is not None:
            if target.aliased.is_list():
                return True
            target = self._resolve(target.aliased.name or "")
        return target is not None and target.kind is TypeKind.RECORD

    def _resolve(self, ref: Union[TypeRef, str]) -> Optional[Type]:
        name = ref if isinstance(ref, str) else (ref.name or "")
        return self._by_key.get(name) or self._by_name.get(name)

    def _source_segment_order(self) -> List[str]:
        """An imported X12 transaction's segment IDs in interchange order (``[]`` for any other source).

        With ``edifact_refs``, an imported EDIFACT message's tags in message order, when the item is one (an X12
        item keeps its interchange order either way).
        """
        hl7_segments = self._api.extras.get("hl7v2_segments") if self._options.hl7v2_refs else None
        if isinstance(hl7_segments, list) and hl7_segments:
            ids: List[str] = []
            for segment in hl7_segments:
                seg_id = segment.get("id") if isinstance(segment, dict) else None
                if isinstance(seg_id, str) and seg_id not in ids:
                    ids.append(seg_id)
            return ids
        messages = self._api.extras.get("edifact_messages") if self._options.edifact_refs else None
        if isinstance(messages, list) and messages and isinstance(messages[0], dict):
            tags: List[str] = []
            for segment in messages[0].get("segments") or []:
                tag = segment.get("tag") if isinstance(segment, dict) else None
                if isinstance(tag, str) and tag not in tags:
                    tags.append(tag)
            return tags
        transactions = self._api.extras.get("x12_transactions")
        if not isinstance(transactions, list) or not transactions or not isinstance(transactions[0], dict):
            return []
        order: List[str] = []
        for segment in transactions[0].get("segments") or []:
            seg_id = segment.get("id") if isinstance(segment, dict) else None
            if isinstance(seg_id, str) and seg_id not in order:
                order.append(seg_id)
        return order

    def _loss(self, kind: LossKind, subject: str, pointer: str, detail: str) -> None:
        if (subject, detail) in self._noted:
            return
        self._noted.add((subject, detail))
        self._losses.record(kind, subject, detail, pointer=pointer or None)


_CODE_RE = re.compile(r"^[A-Z0-9]+$")


def _codes_for(values: List[str], max_length: int) -> Tuple[List[str], Dict[str, str]]:
    """Codes for enum values: each value itself when it is a valid code, else a synthesized one.

    Returns:
        ``(codes in value order, {synthesized code: value})`` — the map holds renamed values only.
    """
    codes: List[str] = []
    renamed: Dict[str, str] = {}
    keep = {v for v in values if _CODE_RE.match(v) and len(v) <= max_length}
    used = set(keep)
    for value in values:
        if value in keep:
            codes.append(value)
            continue
        base = re.sub(r"[^A-Z0-9]", "", value.upper())[:max_length] or "C"
        candidate, n = base, 1
        while candidate in used:
            digits = str(n)
            candidate = base[: max(max_length - len(digits), 0)] + digits
            n += 1
        used.add(candidate)
        codes.append(candidate)
        renamed[candidate] = value
    return codes, renamed


def _constraint_notes(c: Constraints, element: GuideElement) -> List[str]:
    """The rules ``element``'s type cannot enforce, as guide-note lines."""
    notes: List[str] = []
    if c.pattern:
        notes.append(f"pattern: {c.pattern}")
    if c.format and c.format.lower() not in ("date", "time", "date-time", "uuid"):
        notes.append(f"format: {c.format}")
    for label, value in (("minimum", c.minimum), ("maximum", c.maximum), ("exclusive minimum", c.exclusive_minimum),
                         ("exclusive maximum", c.exclusive_maximum)):
        if value is not None:
            notes.append(f"{label}: {_number(value)}")
    if c.multiple_of is not None and not (element.kind == "decimal" and element.scale is not None):
        notes.append(f"multiple of: {_number(c.multiple_of)}")
    if c.enum and element.kind != "code":
        notes.append("values: " + ", ".join(str(v) for v in c.enum))
    return notes


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _scale_of(multiple_of: Optional[float]) -> Optional[int]:
    """The decimal places a ``multipleOf`` of ``10^-k`` implies (``0.01`` → 2), else ``None``."""
    if multiple_of is None or multiple_of <= 0:
        return None
    exponent = Decimal(repr(float(multiple_of))).normalize().as_tuple()
    if exponent.digits == (1,) and isinstance(exponent.exponent, int) and exponent.exponent <= 0:
        return min(-exponent.exponent, 9)
    return None


def plan_guide(api: CanonicalApi, options: GuideOptions, losses: LossTracker) -> GuidePlan:
    """Lay ``api``'s records out as an implementation guide's segments and loops.

    Args:
        api: The canonical model.
        options: The default text length and the IDs the standard reserves.
        losses: Where every synthesized length, ID and dropped value is recorded.

    Returns:
        The :class:`GuidePlan` (empty structure when the model has no record).
    """
    return _Planner(api, options, losses).plan()
