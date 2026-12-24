"""Quality history on the server: one snapshot each time an API is scored (QOT-1.1, #7923).

A version keeps one captured score (``versions.quality_*``) that a re-score overwrites. Every
capture now also appends a row to ``apiome.quality_snapshot`` (apiome-db V506), so the trend a
project's chart draws is the same for everyone in the workspace and the server knows when a
score went down.

This module owns what every capture seam shares:

* the **sources** a snapshot can be taken from (:data:`SNAPSHOT_SOURCES`);
* the **coverage** of a scored OpenAPI run (:func:`openapi_lint_coverage`): the rules that
  applied, ran, were skipped or errored, and the share of operations, schemas and parameters
  the rules examined. It is stored inside the persisted ``quality_report`` (key
  :data:`COVERAGE_KEY`), so the snapshot written beside it and any later reader see the same
  numbers. A rule that errored found nothing; it lowers coverage and marks the snapshot
  *incomplete*, it never raises the score;
* :func:`snapshot_fields_from_report` — the snapshot columns derived from a persisted report;
* :func:`snapshot_out` — the JSON shape the read API returns for a snapshot row.

The rows are written by :meth:`app.database.Database.set_version_quality_score` (best-effort,
never failing the score write) and read by :mod:`app.quality_history_routes`.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional

__all__ = [
    "COVERAGE_KEY",
    "SNAPSHOT_SOURCES",
    "SOURCE_BACKFILL",
    "SOURCE_CI",
    "SOURCE_EDIT",
    "SOURCE_IMPORT",
    "SOURCE_PUBLISH",
    "SOURCE_REPOSITORY",
    "SOURCE_SCHEDULED",
    "normalize_source",
    "openapi_lint_coverage",
    "snapshot_fields_from_report",
    "snapshot_out",
]

#: A version was imported (wizard, REST import job, URL import, API Library conversion).
SOURCE_IMPORT = "import"
#: A version's content changed or its report was re-scored on open (push, fork, lint fix, edit).
SOURCE_EDIT = "edit"
#: A version was scored by the publish pre-check.
SOURCE_PUBLISH = "publish"
#: A scheduled re-score (QOT-1.5).
SOURCE_SCHEDULED = "scheduled"
#: A CI run scored the version (QOT-1.5).
SOURCE_CI = "ci"
#: A version was imported from a registered repository file.
SOURCE_REPOSITORY = "repository"
#: Created by the V506 backfill from the score stored on the version.
SOURCE_BACKFILL = "backfill"

#: Every source a snapshot row may carry (the V506 check constraint's list).
SNAPSHOT_SOURCES = frozenset(
    {
        SOURCE_IMPORT,
        SOURCE_EDIT,
        SOURCE_PUBLISH,
        SOURCE_SCHEDULED,
        SOURCE_CI,
        SOURCE_REPOSITORY,
        SOURCE_BACKFILL,
    }
)

#: Key under which a persisted ``quality_report`` carries the run's coverage.
COVERAGE_KEY = "coverage"

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)

_HTTP_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})

#: Built-in OpenAPI rules that examine component schemas (and their properties).
_SCHEMA_RULES = frozenset(
    {
        "naming.schema-pascal-case",
        "naming.property-name",
        "documentation.schema-missing-description",
        "documentation.property-missing-description",
        "documentation.property-missing-example",
        "structure.unbounded-array",
        "examples.non-conforming-example",
    }
)
#: Built-in OpenAPI rules that examine operations.
_OPERATION_RULES = frozenset({"documentation.operation-missing-summary"})
#: Built-in OpenAPI rules that examine parameters (none today: custom rules may).
_PARAMETER_RULES: frozenset = frozenset()


def normalize_source(source: Optional[str]) -> str:
    """Return ``source`` when it is a known snapshot source, else :data:`SOURCE_EDIT`.

    Args:
        source: The capture seam's source, as passed by the caller.

    Returns:
        One of :data:`SNAPSHOT_SOURCES`.
    """
    value = str(source or "").strip().lower()
    return value if value in SNAPSHOT_SOURCES else SOURCE_EDIT


def _openapi_rule_ids() -> List[str]:
    """The built-in rules an OpenAPI lint run evaluates on a single document.

    The ``compatibility.*`` rules only fire when a base revision is compared, so they are not
    counted as applicable to a document scored on its own.

    Returns:
        Sorted rule ids.
    """
    from .example_conformance_lint import EXAMPLE_CONFORMANCE_RULE_ID
    from .schema_lint import OPENAPI_RULES

    ids = {rule for rule in OPENAPI_RULES if not rule.startswith("compatibility.")}
    ids.add(EXAMPLE_CONFORMANCE_RULE_ID)
    return sorted(ids)


def _document_counts(spec: Mapping[str, Any]) -> Dict[str, int]:
    """Count the operations, schemas and parameters of an OpenAPI (or Swagger 2) document.

    Args:
        spec: The document.

    Returns:
        ``{"operations": n, "schemas": n, "parameters": n}``.
    """
    operations = 0
    parameters = 0
    paths = spec.get("paths") if isinstance(spec, Mapping) else None
    if isinstance(paths, Mapping):
        for item in paths.values():
            if not isinstance(item, Mapping):
                continue
            shared = item.get("parameters")
            if isinstance(shared, list):
                parameters += len(shared)
            for method, operation in item.items():
                if str(method).lower() not in _HTTP_METHODS or not isinstance(operation, Mapping):
                    continue
                operations += 1
                own = operation.get("parameters")
                if isinstance(own, list):
                    parameters += len(own)
    components = spec.get("components") if isinstance(spec, Mapping) else None
    schemas: Any = components.get("schemas") if isinstance(components, Mapping) else None
    if not isinstance(schemas, Mapping):
        schemas = spec.get("definitions") if isinstance(spec, Mapping) else None
    shared_parameters = components.get("parameters") if isinstance(components, Mapping) else None
    if isinstance(shared_parameters, Mapping):
        parameters += len(shared_parameters)
    return {
        "operations": operations,
        "schemas": len(schemas) if isinstance(schemas, Mapping) else 0,
        "parameters": parameters,
    }


def _custom_rule_targets(rules: Iterable[Any]) -> Dict[str, bool]:
    """Which object kinds a set of custom rules reads, judged from their ``given`` paths.

    Args:
        rules: Evaluable document-scoped custom rules.

    Returns:
        ``{"operations": bool, "schemas": bool, "parameters": bool}``.
    """
    targets = {"operations": False, "schemas": False, "parameters": False}
    for rule in rules:
        for given in getattr(rule, "given", ()) or ():
            text = str(given)
            if "parameters" in text:
                targets["parameters"] = True
            if "schemas" in text or "definitions" in text:
                targets["schemas"] = True
            if "paths" in text:
                targets["operations"] = True
    return targets


def _examined(total: int, examined: bool) -> Dict[str, Any]:
    """One object kind's coverage entry.

    Args:
        total: How many the document has.
        examined: Whether any rule that ran reads this kind.

    Returns:
        ``{"total", "examined", "share"}``; ``share`` is ``None`` when the document has none.
    """
    count = total if examined else 0
    return {
        "total": total,
        "examined": count,
        "share": (round(count / total, 4) if total else None),
    }


def openapi_lint_coverage(result: Any, spec: Optional[Mapping[str, Any]], guide: Any) -> Dict[str, Any]:
    """How much an OpenAPI lint run under ``guide`` actually checked.

    Rules:

    * *applicable* — the built-in OpenAPI rules the guide enables plus its evaluable
      document-scoped custom rules;
    * *skipped* — built-in OpenAPI rules the guide disables, and custom rules that cannot be
      evaluated against a document;
    * *errored* — rules whose evaluation was aborted (``result.rule_errors``) and stored custom
      definitions the guide could not compile (``guide.custom_rule_errors``);
    * *ran* — applicable rules that did not error.

    Objects: the operations, schemas and parameters of ``spec``, each counted as examined when a
    rule that ran reads that kind of object.

    Args:
        result: The scored :class:`~app.schema_lint.LintResult`.
        spec: The document it was scored from (``None``: object shares are not computed).
        guide: The :class:`~app.style_guide_engine.CompiledStyleGuide` it was scored under, or
            ``None`` (every built-in rule then counts as applicable).

    Returns:
        ``{"rules": {...}, "objects": {...}, "errored_rules": [...], "complete": bool}``.
    """
    builtin = _openapi_rule_ids()
    severities = getattr(guide, "rule_severities", None)
    enabled = [rule for rule in builtin if severities is None or rule in severities]
    disabled = [rule for rule in builtin if rule not in set(enabled)]

    custom = list(getattr(getattr(guide, "custom_rules", None), "rules", ()) or ())
    document_custom = [
        rule
        for rule in custom
        if getattr(rule, "scope", "document") == "document"
        and (not callable(getattr(rule, "is_evaluable", None)) or rule.is_evaluable())
    ]
    other_custom = len(custom) - len(document_custom)

    errored = set(str(rule) for rule in (getattr(result, "rule_errors", None) or {}))
    errored.update(str(rule) for rule in (getattr(guide, "custom_rule_errors", None) or {}))

    applicable = len(enabled) + len(document_custom)
    ran_rules = [rule for rule in enabled if rule not in errored] + [
        rule for rule in document_custom if getattr(rule, "rule_id", None) not in errored
    ]
    ran_ids = {rule if isinstance(rule, str) else getattr(rule, "rule_id", "") for rule in ran_rules}

    targets = _custom_rule_targets(rule for rule in ran_rules if not isinstance(rule, str))
    counts = _document_counts(spec) if spec is not None else None
    objects: Optional[Dict[str, Any]] = None
    if counts is not None:
        objects = {
            "operations": _examined(
                counts["operations"], bool(ran_ids & _OPERATION_RULES) or targets["operations"]
            ),
            "schemas": _examined(counts["schemas"], bool(ran_ids & _SCHEMA_RULES) or targets["schemas"]),
            "parameters": _examined(
                counts["parameters"], bool(ran_ids & _PARAMETER_RULES) or targets["parameters"]
            ),
        }

    return {
        "rules": {
            "applicable": applicable,
            "ran": len(ran_rules),
            "skipped": len(disabled) + other_custom,
            "errored": len(errored),
        },
        "objects": objects,
        "errored_rules": sorted(errored),
        "complete": not errored,
    }


def _int_map(value: Any) -> Dict[str, int]:
    """A ``{str: int}`` copy of a JSON object, dropping entries that are not whole numbers."""
    if not isinstance(value, Mapping):
        return {}
    out: Dict[str, int] = {}
    for key, raw in value.items():
        if isinstance(raw, bool):
            continue
        if isinstance(raw, (int, float)):
            out[str(key)] = int(raw)
    return out


def snapshot_fields_from_report(quality_report: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """The ``quality_snapshot`` columns a persisted ``quality_report`` determines.

    Args:
        quality_report: The report stored on the version (``persistable_lint_report`` output or a
            canonical import's ``to_persisted_dict()``); may be empty.

    Returns:
        ``axis_scores``, ``severity_counts``, ``rule_counts``, ``source_fingerprint``,
        ``style_guide_id``, ``coverage`` (``None`` when the report carries none) and
        ``incomplete``.
    """
    report = quality_report or {}
    axis_scores: Dict[str, Any] = {}
    categories = report.get("categories")
    if isinstance(categories, list):
        for category in categories:
            if not isinstance(category, Mapping):
                continue
            name = category.get("name")
            score = category.get("score")
            if isinstance(name, str) and isinstance(score, (int, float)) and not isinstance(score, bool):
                axis_scores[name] = score
    coverage = report.get(COVERAGE_KEY)
    if not isinstance(coverage, Mapping):
        coverage = None
    rule_errors = report.get("rule_errors")
    incomplete = bool(rule_errors) or bool(coverage and coverage.get("complete") is False)
    guide_id = report.get("guide_id")
    return {
        "axis_scores": axis_scores,
        "severity_counts": _int_map(report.get("severity_counts")),
        "rule_counts": _int_map(report.get("rule_hits")),
        "source_fingerprint": str(report.get("source_fingerprint") or "") or None,
        "style_guide_id": str(guide_id) if guide_id and _UUID_RE.match(str(guide_id)) else None,
        "coverage": dict(coverage) if coverage is not None else None,
        "incomplete": incomplete,
    }


def _iso(value: Any) -> Optional[str]:
    """An ISO-8601 string for a timestamp column (``None`` stays ``None``)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def snapshot_out(row: Mapping[str, Any]) -> Dict[str, Any]:
    """The API shape of one ``quality_snapshot`` row (joined with its version label).

    Args:
        row: A row read by the history queries in :mod:`app.database`.

    Returns:
        A JSON-ready dict.
    """

    def _id(key: str) -> Optional[str]:
        value = row.get(key)
        return str(value) if value is not None else None

    return {
        "id": _id("id"),
        "project_id": _id("project_id"),
        "version_id": _id("version_id"),
        "version_label": row.get("version_label"),
        "taken_at": _iso(row.get("taken_at")),
        "source": row.get("source"),
        "actor_id": _id("actor_id"),
        "score": int(row.get("score") or 0),
        "grade": row.get("grade"),
        "axis_scores": dict(row.get("axis_scores") or {}),
        "severity_counts": dict(row.get("severity_counts") or {}),
        "rule_counts": dict(row.get("rule_counts") or {}),
        "report_fingerprint": row.get("report_fingerprint"),
        "style_guide_id": _id("style_guide_id"),
        "style_guide_revision_id": _id("style_guide_revision_id"),
        "policy_version_id": _id("policy_version_id"),
        "rules_versions_known": bool(row.get("rules_versions_known", True)),
        "coverage": row.get("coverage"),
        "incomplete": bool(row.get("incomplete", False)),
    }
