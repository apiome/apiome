"""How a value that does not fit its schema is reported — shared by contract checks. Pure.

Moved out of the response check (SCT-2.3, #7380) so a schema check (SCT-9.2, #7477) reports the same
way. A ``oneOf`` (or ``anyOf``) a value fails is reported by the branch that came closest instead of
every branch's errors: the branch a ``discriminator`` names, else the branch with the fewest findings
(the first one on a tie) — recursively for a nested combination.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from .contract_check_common import CheckRun
from .openapi_request_rules import value_at
from .pact_oas_schema import REQUEST, ProviderSchemas, pointer_tokens
from .schema_instance_validation import InstanceFinding

__all__ = ["SchemaReportRun"]

#: Combinations reported by their closest branch.
_COMBINATIONS = ("oneOf", "anyOf")
#: How deep the closest-branch search goes into nested ``oneOf`` / ``anyOf``.
_MAX_BRANCH_DEPTH = 6


def _mapping(value: Any) -> Mapping[str, Any]:
    """The value when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


class SchemaReportRun(CheckRun):
    """A check that validates values against schemas and reports each failure where it is.

    Attributes:
        schema_code: The rule code of a value that does not fit its schema.
        side: The schema view values are validated in.
        consumer: Whether the value is read as what a consumer relies on (objects closed).
        discriminator_decides: Whether a value that fits the branch its discriminator names is valid
            even when the ``oneOf`` as written is not satisfied.
    """

    schema_code = ""
    discriminator_decides = True

    def __init__(
        self,
        schemas: ProviderSchemas,
        spec_pointer: Callable[[str], str],
        *,
        side: str = REQUEST,
        consumer: bool = False,
    ) -> None:
        """Start a check.

        Args:
            schemas: The spec's schemas.
            spec_pointer: Maps a pointer of the checked document into the one the user wrote.
            side: The schema view values are validated in.
            consumer: Whether this is the consumer reading.
        """
        super().__init__(schemas, spec_pointer)
        self.side = side
        self.consumer = consumer

    # -----------------------------------------------------------------------------------------
    # What a check may change
    # -----------------------------------------------------------------------------------------

    def _exempt(self, owner: str, name: str) -> bool:
        """Whether a property listed in ``required`` is not required here.

        Args:
            owner: The pointer of the schema holding ``required``.
            name: The property.

        Returns:
            False; a response check exempts ``writeOnly`` properties.
        """
        del owner, name
        return False

    def _report_missing(self, names: List[str], spec: str, container: Any, at: str, where: str, within: str) -> None:
        """Report properties the schema requires and the value leaves out.

        Args:
            names: The properties.
            spec: The pointer of the ``required`` keyword.
            container: The object that leaves them out.
            at: `` at /pointer`` of the object, for messages.
            where: The object's exchange pointer.
            within: The branch, for messages (or empty).
        """
        del container
        listed = ", ".join(f"'{name}'" for name in names)
        self.add(
            self.schema_code,
            f"{self.body_noun}{at} leaves out {listed}, which the schema requires{within}",
            where,
            spec,
            expected=names,
            keyword="required",
        )

    def _report_extras(
        self, finding: InstanceFinding, spec: str, doc_site: str, root: Any, prefix: str, where: str, within: str
    ) -> bool:
        """Report a refused extra property in the check's own way.

        Args:
            finding: The ``additionalProperties`` / ``unevaluatedProperties`` finding.
            spec: Where the rule (or the schema it was added to) is in the document.
            doc_site: The schema the validation started at.
            root: The whole value.
            prefix: The instance pointer of the value validated at ``doc_site``.
            where: The exchange pointer of the object with the extra property.
            within: The branch, for messages (or empty).

        Returns:
            True when the finding was handled; False (the default) to report it as it is.
        """
        del finding, spec, doc_site, root, prefix, where, within
        return False

    # -----------------------------------------------------------------------------------------
    # Reporting
    # -----------------------------------------------------------------------------------------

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
        failed_combinations = {prefix + finding.pointer for finding in findings if finding.keyword in _COMBINATIONS}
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
                and self.consumer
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
                    if (not isinstance(container, dict) or name not in container) and not self._exempt(owner, str(name))
                ]
                if not missing:
                    continue
                self._report_missing(missing, spec, container, at, exchange_pointer, within)
                continue
            if finding.keyword in ("additionalProperties", "unevaluatedProperties") and self._report_extras(
                finding, spec, doc_site, root, prefix, exchange_pointer, within
            ):
                continue
            self.add(
                self.schema_code,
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
                self.schema_code,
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
        closed = self.consumer and not any(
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
            if chosen is not None and self.discriminator_decides:
                return True  # The discriminator picks the branch, and the value fits it.
            self.add(
                self.schema_code,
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
            self.schema_code,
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
