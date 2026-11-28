"""What changed since the consumer's previous pact — the generator's diff, PFX-9.2 (#7320).

A generated pact replaces whatever the consumer published last. Before it is published, the
reviewer reads what that changes for the provider: interactions that are new, interactions the
consumer **no longer needs**, and, for an interaction in both, the response fields now expected
and those no longer expected.

Dropping an interaction or a field makes the pact **looser**: a provider verified against the old
pact stays verified for what is unchanged, but nothing protects what was dropped any more.
``looser`` says so in one flag (the "pact got looser" policy of PFX-9.6 reads it).

Interactions are paired by method, spec path, status and provider states — not by description, so
a hand-written previous pact pairs with a generated one. A previous path is placed on the spec's
path template when one fits; otherwise it is compared as written.

Pure: no I/O.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .pact_generate_spec import SpecView
from .pact_interaction_reader import read_body

__all__ = ["diff_pacts", "response_fields"]

#: Most field paths listed per changed interaction and side.
_MAX_FIELDS = 50

Key = Tuple[str, str, int, Tuple[str, ...]]


def _states(interaction: Mapping[str, Any]) -> Tuple[str, ...]:
    """Provider state names of an interaction (Pact 2 ``providerState`` or 3/4 ``providerStates``)."""
    names: List[str] = []
    states = interaction.get("providerStates")
    if isinstance(states, list):
        names.extend(str(state.get("name")) for state in states if isinstance(state, Mapping) and state.get("name"))
    single = interaction.get("providerState")
    if isinstance(single, str) and single:
        names.append(single)
    return tuple(sorted(names))


def _key(interaction: Mapping[str, Any], spec: SpecView) -> Optional[Key]:
    """How an interaction is paired, or ``None`` for one that is not HTTP."""
    request = interaction.get("request")
    response = interaction.get("response")
    if not isinstance(request, Mapping) or not isinstance(response, Mapping):
        return None
    method = str(request.get("method") or "").upper()
    path = str(request.get("path") or "/").split("?", 1)[0]
    status = response.get("status")
    template = spec.match_template(path) or path
    return (
        method,
        template,
        int(status) if isinstance(status, int) and not isinstance(status, bool) else 200,
        _states(interaction),
    )


def response_fields(value: Any, prefix: str = "$") -> Set[str]:
    """The field paths of a response example, array items as ``[*]``.

    Args:
        value: The example body.
        prefix: The path so far.

    Returns:
        Every object key's path (``$.customer``, ``$.customer.phone``), items merged.
    """
    found: Set[str] = set()
    if isinstance(value, Mapping):
        for key, child in value.items():
            path = f"{prefix}.{key}"
            found.add(path)
            found |= response_fields(child, path)
    elif isinstance(value, list):
        for item in value:
            found |= response_fields(item, f"{prefix}[*]")
    return found


def _fields(interaction: Mapping[str, Any], pointer: str, v4: bool) -> Set[str]:
    body = read_body(interaction.get("response") or {}, f"{pointer}/response", v4)
    return response_fields(body.value) if body.present and not body.problem else set()


def _label(key: Key) -> str:
    method, template, status, states = key
    text = f"{method} {template} returns {status}"
    return f"{text} given {', '.join(states)}" if states else text


def _index(document: Mapping[str, Any], spec: SpecView) -> Dict[Key, Tuple[int, Mapping[str, Any]]]:
    found: Dict[Key, Tuple[int, Mapping[str, Any]]] = {}
    interactions = document.get("interactions")
    for position, interaction in enumerate(interactions if isinstance(interactions, list) else []):
        if isinstance(interaction, Mapping):
            key = _key(interaction, spec)
            if key is not None:
                found.setdefault(key, (position, interaction))
    return found


def _v4(document: Mapping[str, Any]) -> bool:
    metadata = document.get("metadata") if isinstance(document.get("metadata"), Mapping) else {}
    for name in ("pactSpecification", "pact-specification"):
        section = metadata.get(name)
        if isinstance(section, Mapping) and str(section.get("version", "")).startswith("4"):
            return True
    return False


def _capped(paths: Sequence[str]) -> List[str]:
    ordered = sorted(paths)
    return ordered[:_MAX_FIELDS] + ([f"…and {len(ordered) - _MAX_FIELDS} more"] if len(ordered) > _MAX_FIELDS else [])


def diff_pacts(generated: Mapping[str, Any], previous: Mapping[str, Any], spec: SpecView) -> Dict[str, Any]:
    """Compare a generated pact with the consumer's previous one.

    Args:
        generated: The new Pact document.
        previous: The previous Pact document (any specification version).
        spec: The mocked spec revision (to place previous paths on templates).

    Returns:
        ``added`` and ``removed`` (interaction labels), ``changed`` (per interaction, the
        ``fields_added`` and ``fields_removed``), ``unchanged`` (a count), and ``looser`` — true when
        an interaction or a field the previous pact expected is no longer expected.
    """
    new_index = _index(generated, spec)
    old_index = _index(previous, spec)
    new_v4, old_v4 = _v4(generated), _v4(previous)
    added = [_label(key) for key in sorted(new_index) if key not in old_index]
    removed = [_label(key) for key in sorted(old_index) if key not in new_index]
    changed: List[Dict[str, Any]] = []
    unchanged = 0
    for key in sorted(set(new_index) & set(old_index)):
        new_position, new_interaction = new_index[key]
        old_position, old_interaction = old_index[key]
        now = _fields(new_interaction, f"/interactions/{new_position}", new_v4)
        before = _fields(old_interaction, f"/interactions/{old_position}", old_v4)
        if now == before:
            unchanged += 1
            continue
        changed.append(
            {
                "interaction": _label(key),
                "fields_added": _capped(list(now - before)),
                "fields_removed": _capped(list(before - now)),
            }
        )
    looser = bool(removed) or any(item["fields_removed"] for item in changed)
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
        "looser": looser,
    }
