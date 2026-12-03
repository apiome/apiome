"""The stored response beside the live one — SCT-8.4 (#7421).

A saved case stores the response its consumer got when the case was written. A live run
(:mod:`app.contract_run_live`) sends the case's request to a verification target and gets today's
answer. This module compares the two in the **consumer reading**: what the stored response carries
is what the consumer relies on, so it must still be there — the same status, every field of the
stored JSON body, each with the same JSON type. *Values* are not compared (an id, a date or a
balance differs from one day to the next), and what the live answer adds is not reported (a
consumer ignores a field it does not read; whether the spec declares it is the spec check's job).

Rules (registered in :data:`app.contract_check_findings.RULES`):

* ``live.status.changed`` — the target answers with another status.
* ``live.field.missing`` — a field of the stored body is not in the answer.
* ``live.field.type`` — a value has another JSON type (``null`` in the stored body says nothing
  about the type, so anything may stand there; an integer and a decimal are both ``number``).

A ``live.*`` finding carries no ``expected`` / ``actual`` values: reports label those "what the spec
expects", and here nothing is the spec's — the sentence names both sides.

Lists: the item at each position of the stored list is compared with the live item at the same
position; stored items beyond the live list's length are not compared (how many items a
collection holds is data).

A GraphQL response is compared under ``data`` only — ``errors`` are today's, and the GraphQL check
reads them.

Pure: no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional

from .contract_check_findings import Finding, Unchecked
from .contract_exchange import PROTOCOL_GRAPHQL

__all__ = ["MAX_FINDINGS", "LiveComparison", "compare_responses", "json_type"]

#: Findings kept per case: a response that lost a hundred fields is one difference to read.
MAX_FINDINGS = 50

#: Where a ``live.*`` finding points in the spec: nowhere — it compares two responses.
_NO_SPEC = ""


@dataclass
class LiveComparison:
    """The outcome of comparing a stored response with a live one.

    It has the shape :func:`app.contract_check_policy.judge_exchange` reads from every check, so
    its findings get the run's profile and ignore rules like the engine's own.

    Attributes:
        findings: The differences, in document order.
        unchecked: What could not be compared, and why.
        checked: Whether anything was compared.
        truncated: Whether more than :data:`MAX_FINDINGS` differences were found.
    """

    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: bool = False
    truncated: bool = False


def json_type(value: Any) -> str:
    """The JSON type of a value: ``null``, ``boolean``, ``number``, ``string``, ``array`` or ``object``.

    Args:
        value: A decoded JSON value.

    Returns:
        The type's name; an integer and a decimal are both ``number``.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _escape(token: Any) -> str:
    """One RFC 6901 reference token."""
    return str(token).replace("~", "~0").replace("/", "~1")


class _Walk:
    """Compares one stored JSON value with a live one, keeping at most :data:`MAX_FINDINGS`."""

    def __init__(self, out: LiveComparison) -> None:
        self.out = out

    def _add(self, code: str, message: str, pointer: str) -> None:
        """Keep a finding, or note that the list is full."""
        if len(self.out.findings) >= MAX_FINDINGS:
            self.out.truncated = True
            return
        self.out.findings.append(Finding.of(code, message, exchange_pointer=pointer, spec_pointer=_NO_SPEC))

    def value(self, stored: Any, live: Any, pointer: str, name: str) -> None:
        """Compare a stored value with the live value at the same place.

        Args:
            stored: The stored value.
            live: The live value.
            pointer: JSON Pointer of the live value in the exchange.
            name: How a message names the place (``the body``, ``field `total```).
        """
        if stored is None:
            return  # A stored null says nothing about the type the consumer reads.
        wanted, got = json_type(stored), json_type(live)
        if wanted != got:
            self._add(
                "live.field.type",
                f"The stored response has {_a(wanted)} at {name}; the target answers with {_a(got)}.",
                pointer,
            )
            return
        if isinstance(stored, dict):
            for key, item in stored.items():
                child = f"{pointer}/{_escape(key)}"
                if key not in live:
                    self._add(
                        "live.field.missing",
                        f"The stored response has field `{key}`; the target's answer does not.",
                        child,
                    )
                    continue
                self.value(item, live[key], child, f"field `{key}`")
        elif isinstance(stored, list):
            for index, item in enumerate(stored[: len(live)]):
                self.value(item, live[index], f"{pointer}/{index}", f"item {index} of {name}")


def _a(type_name: str) -> str:
    """A JSON type with its article (``an object``, ``a string``, ``null``)."""
    if type_name == "null":
        return "null"
    return f"an {type_name}" if type_name[0] in "ao" else f"a {type_name}"


def _body_kind(body: Optional[Mapping[str, Any]]) -> str:
    """How a body is stored: ``json``, ``text``, ``base64`` or ``none``."""
    if not body:
        return "none"
    for form in ("json", "text", "base64"):
        if form in body:
            return form
    return "none"


def compare_responses(
    stored: Optional[Mapping[str, Any]],
    live: Mapping[str, Any],
    *,
    protocol: str = "http",
) -> LiveComparison:
    """Compare the response a case stores with the answer a target gave, in the consumer reading.

    Args:
        stored: The case's stored ``response`` (``{status, headers, body}``), or ``None`` when the
            case stores none — then nothing is compared.
        live: The live ``response``, in the same shape.
        protocol: The exchange's protocol; ``graphql`` compares the bodies under ``data`` only.

    Returns:
        The comparison. Findings point into the *live* exchange (``/response/status``,
        ``/response/body/json/items/0/id``). A stored body that is not JSON is listed as unchecked.
    """
    out = LiveComparison()
    if not stored:
        return out
    walk = _Walk(out)
    if stored.get("status") is not None:
        out.checked = True
        if str(stored.get("status")) != str(live.get("status")):
            walk._add(
                "live.status.changed",
                f"The stored response has status {stored.get('status')}; the target answers {live.get('status')}.",
                "/response/status",
            )
    stored_body = stored.get("body")
    kind = _body_kind(stored_body)
    if kind == "none":
        return out
    if kind != "json":
        out.unchecked.append(
            Unchecked("body", "/response/body", "The stored response body is not JSON, so it was not compared.")
        )
        return out
    out.checked = True
    live_body = live.get("body")
    if _body_kind(live_body) != "json":
        walk._add(
            "live.field.type",
            "The stored response has a JSON body; the target's answer has "
            + ("no body." if _body_kind(live_body) == "none" else "a body that is not JSON."),
            "/response/body",
        )
        return out
    before, after, pointer = stored_body["json"], live_body["json"], "/response/body/json"  # type: ignore[index]
    if protocol == PROTOCOL_GRAPHQL:
        if not isinstance(before, dict) or before.get("data") is None:
            return out
        if not isinstance(after, dict):
            walk.value(before, after, pointer, "the body")
            return out
        if "data" not in after:
            walk._add(
                "live.field.missing",
                "The stored response has `data`; the target's answer does not.",
                f"{pointer}/data",
            )
            return out
        before, after, pointer = before["data"], after["data"], f"{pointer}/data"
    walk.value(before, after, pointer, "the body")
    return out
