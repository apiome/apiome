"""What people do with Apiome, counted once an hour (OPS-1.16, #8189).

The scheduled job ``product_use`` (:mod:`app.scheduled_jobs`) counts, on the worker and off every
request path, and writes what it counted to the metrics database, where the Operations dashboard's
*Product use* panels (:mod:`app.monitor_panels`) read it:

* projects by format, and the versions on record;
* workspaces by plan, and those that did something in the last hour, day and 7 days;
* the median and the lowest-tenth quality score across all projects;
* first and second versions imported in the last 7 days;
* the sign-up steps of the accounts made in the last 30 days;
* free workspaces by projects used, where the installation limits them;
* the Adoption counts: who comes back, how deeply they use Apiome, and who signs up (:mod:`app.adoption`).

What each one counts exactly is in ``apiome-docs/docs/admin/operating-apiome.mdx`` (*Product use*).

**Counts only.** No statement here returns a name, an address or a title. Workspace ids are read to
tell how many workspaces a number covers, and never leave :func:`count`.

**Nothing small enough to point at one workspace.** A number that covers fewer than
``APIOME_PRODUCT_USE_MIN_GROUP`` workspaces (people, for the sign-up steps) is not written: a marker,
:data:`TOO_FEW`, says that there were too few to say. Nor can it be worked out from its neighbours
(:func:`withhold`, :func:`fold_formats`). Zero is written: it covers nobody.

**The owner's own workspaces are left out** of every count, and how many were is reported.

**Read-only.** Every statement runs in one read-only transaction, as the role ``apiome_product_use``
(V525), which may read the columns named here and nothing else, with a time limit of its own.

**A failed run never shows zero.** Nothing is written but :data:`FAILED`. The last good count stays
what it was, and the panels mark it as old. The job ends as ``failed``.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from . import adoption
from .config import settings
from .logging_config import get_logger
from .monitor_metrics import MetricsStore, MetricsUnavailableError, metrics_store

__all__ = [
    "ACTIVE_WITHIN",
    "COUNTED",
    "FAILED",
    "FORMAT_NONE",
    "FORMAT_OTHER",
    "IMPORT_ORDER",
    "INTERVAL_SECONDS",
    "PREFIX",
    "ROLE",
    "SIGN_UP_STEPS",
    "TOO_FEW",
    "Counts",
    "count",
    "fold_formats",
    "format_family",
    "process_product_use",
    "withhold",
]

_log = get_logger("app.product_use")

#: How often the job runs.
INTERVAL_SECONDS = 3600

#: The role the counts are read as (V525).
ROLE = "apiome_product_use"

#: The longest one statement may run. They take well under a second each on the scale-test database.
STATEMENT_TIMEOUT = "10s"

#: Every metric's name starts with this.
PREFIX = "apiome_product_use_"
#: Written by every run that counted, after its numbers: when it did is its time.
COUNTED = "counted"
#: Written by a run that could not count.
FAILED = "failed"
#: Says that a number (``count``, ``of``) covers too few workspaces to be told.
TOO_FEW = "too_few"

#: The windows of "did something": the label, the panel's name for it, and its length.
ACTIVE_WITHIN: Tuple[Tuple[str, str, timedelta], ...] = (
    ("hour", "In the last hour", timedelta(hours=1)),
    ("day", "In the last day", timedelta(days=1)),
    ("week", "In the last 7 days", timedelta(days=7)),
)

#: The sign-up steps, in order: id and the name the design gives each.
SIGN_UP_STEPS: Tuple[Tuple[str, str], ...] = (
    ("signed_up", "Signed up"),
    ("first_import", "Imported a first spec"),
    ("quality_score", "Saw its quality score"),
    ("second_version", "Imported a second version"),
    ("agent", "Connected an agent over MCP"),
)

#: Which version of its project an import brought: the label, and the series' name.
IMPORT_ORDER: Tuple[Tuple[str, str], ...] = (("first", "First version"), ("second", "Second version"))

#: A project without a source format: made in Apiome, or from before imports were marked.
FORMAT_NONE = "none"
#: The formats that too few workspaces use, together.
FORMAT_OTHER = "other"

#: What a stored format key may look like to be a label. Apiome writes them itself; anything else is `other`.
_FORMAT_KEY = re.compile(r"^[a-z0-9][a-z0-9_.+-]{0,63}$")
_FORMAT_VERSION = re.compile(r"[-_.]\d+(?:[.-]\d+)*$")
#: Keys of one family under another name.
_FORMAT_ALIASES: Mapping[str, str] = {"swagger": "openapi", "grpc": "protobuf"}

# --------------------------------------------------------------------------------------------
# The statements. Each takes `now` and `excluded` (slugs), and runs as ROLE.
# --------------------------------------------------------------------------------------------

#: The workspaces that count: live, and not the owner's own.
_LIVE = "t.deleted_at IS NULL AND t.enabled AND t.slug <> ALL(%(excluded)s)"

#: The projects that count, of both kinds (projects and API Library items). The Pet Store sample does not.
_PROJECTS = f"""projects AS MATERIALIZED (
    SELECT p.id, p.tenant_id
    FROM apiome.projects p
    JOIN apiome.tenants t ON t.id = p.tenant_id
    WHERE p.deleted_at IS NULL AND NOT p.is_sample AND {_LIVE}
)"""

#: Whether version ``v`` was imported. An OpenAPI import leaves a snapshot, the other formats a source format;
#: both leave a quality snapshot that says so, when the import could be scored.
_IMPORTED = """(
    v.source_format IS NOT NULL
    OR EXISTS (SELECT 1 FROM apiome.version_import_snapshots i WHERE i.version_id = v.id)
    OR EXISTS (SELECT 1 FROM apiome.quality_snapshot q WHERE q.version_id = v.id AND q.source = 'import')
)"""

Q_LEFT_OUT = """
SELECT count(*) AS n FROM apiome.tenants t
WHERE t.deleted_at IS NULL AND t.enabled AND t.slug = ANY(%(excluded)s)
"""

#: Workspaces by plan and by projects used: live ones that are not the sample; library items have a limit of
#: their own and are not projects here.
Q_WORKSPACES = f"""
SELECT COALESCE(l.license_type, 'free') AS plan, COALESCE(u.used, 0) AS used, count(*) AS n
FROM apiome.tenants t
LEFT JOIN apiome.tenant_licenses tl ON tl.tenant_id = t.id
LEFT JOIN apiome.licenses l ON l.id = tl.license_id
LEFT JOIN (
    SELECT p.tenant_id, count(*) AS used
    FROM apiome.projects p
    WHERE p.deleted_at IS NULL AND p.publishable AND NOT p.is_sample
    GROUP BY p.tenant_id
) u ON u.tenant_id = t.id
WHERE {_LIVE}
GROUP BY 1, 2
"""

#: The Free plan's project limit, read as ``apiome.plan_item_room`` (V518) reads it; negative is no limit.
Q_FREE_LIMIT = r"""
SELECT COALESCE(substring(l.seats ->> 'max_projects' FROM '^\s*([+-]?[0-9]+)')::numeric, 5) AS allowed
FROM apiome.licenses l
WHERE l.license_type = 'free' AND l.name = 'Free' AND l.enabled
LIMIT 1
"""

#: When each workspace last did something, and how many did in each window. A sign-in is not something done;
#: work no person or key started is not either. The mock counts requests by UTC day, and so does
#: ``workspace_activity_day`` (V526: a quality report opened, the library listed, a question over MCP): a day is
#: taken as its first moment, so a workspace is never counted in a window what it did may have missed.
Q_ACTIVE = f"""
WITH last AS (
    SELECT GREATEST(
        made.at,
        (SELECT max(a.created_at) FROM apiome.workflow_audit a
         WHERE a.tenant_id = t.id AND a.created_at > %(week)s AND a.created_at <= %(now)s AND a.actor_id IS NOT NULL),
        (SELECT max(q.taken_at) FROM apiome.quality_snapshot q
         WHERE q.tenant_id = t.id AND q.taken_at > %(week)s AND q.taken_at <= %(now)s AND q.actor_id IS NOT NULL),
        (SELECT max(e.finished_at) FROM apiome.export_run_ledger e
         WHERE e.tenant_id = t.id AND e.finished_at > %(week)s AND e.finished_at <= %(now)s AND e.actor_id IS NOT NULL),
        (SELECT max(c.started_at) FROM apiome.contract_run c
         WHERE c.tenant_id = t.id AND c.started_at > %(week)s AND c.started_at <= %(now)s AND c.actor_id IS NOT NULL),
        (SELECT max(m.usage_date)::timestamp AT TIME ZONE 'UTC' FROM apiome.mock_usage m
         WHERE m.tenant_id = t.id AND m.request_count > 0
           AND m.usage_date >= (%(week)s AT TIME ZONE 'UTC')::date
           AND m.usage_date <= (%(now)s AT TIME ZONE 'UTC')::date),
        (SELECT max(a.day)::timestamp AT TIME ZONE 'UTC' FROM apiome.workspace_activity_day a
         WHERE a.tenant_id = t.id
           AND a.day >= (%(week)s AT TIME ZONE 'UTC')::date
           AND a.day <= (%(now)s AT TIME ZONE 'UTC')::date),
        (SELECT max(k.last_used_at) FROM apiome.mcp_api_keys k WHERE k.tenant_id = t.id),
        (SELECT max(k.last_used_at) FROM apiome.api_keys k WHERE k.tenant_id = t.id)
    ) AS at
    FROM apiome.tenants t
    LEFT JOIN (
        SELECT p.tenant_id, max(v.created_at) AS at
        FROM apiome.versions v
        JOIN apiome.projects p ON p.id = v.project_id
        WHERE v.created_at > %(week)s AND v.created_at <= %(now)s AND NOT p.is_sample
        GROUP BY p.tenant_id
    ) made ON made.tenant_id = t.id
    WHERE {_LIVE}
)
SELECT count(*) FILTER (WHERE at > %(hour)s) AS hour,
       count(*) FILTER (WHERE at > %(day)s) AS day,
       count(*) FILTER (WHERE at > %(week)s) AS week
FROM last
"""

#: Projects by format and workspace: the format of each project's newest version that says one. A version made
#: in Apiome after an import has none, and does not change what the project is.
Q_FORMATS = f"""
WITH {_PROJECTS}, marked AS (
    SELECT v.project_id, v.created_at, v.id, lower(v.source_format) AS format
    FROM apiome.versions v
    WHERE v.deleted_at IS NULL AND v.source_format IS NOT NULL
    UNION ALL
    SELECT v.project_id, v.created_at, v.id, 'openapi'
    FROM apiome.version_import_snapshots i
    JOIN apiome.versions v ON v.id = i.version_id
    WHERE v.deleted_at IS NULL AND v.source_format IS NULL
), newest AS (
    SELECT DISTINCT ON (project_id) project_id, format
    FROM marked
    ORDER BY project_id, created_at DESC NULLS LAST, id DESC
)
SELECT COALESCE(n.format, '{FORMAT_NONE}') AS format, p.tenant_id::text AS workspace, count(*) AS n
FROM projects p
LEFT JOIN newest n ON n.project_id = p.id
GROUP BY 1, 2
"""

Q_VERSIONS = f"""
WITH {_PROJECTS}
SELECT count(*) AS n, count(DISTINCT p.tenant_id) AS workspaces
FROM apiome.versions v
JOIN projects p ON p.id = v.project_id
WHERE v.deleted_at IS NULL
"""

#: The quality score of each project is the one of its newest version that has one.
Q_QUALITY = f"""
WITH {_PROJECTS}, scored AS (
    SELECT DISTINCT ON (v.project_id) v.project_id, v.quality_score
    FROM apiome.versions v
    WHERE v.deleted_at IS NULL AND v.quality_score IS NOT NULL
    ORDER BY v.project_id, v.created_at DESC NULLS LAST, v.id DESC
)
SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY s.quality_score) AS median,
       percentile_cont(0.1) WITHIN GROUP (ORDER BY s.quality_score) AS lowest_tenth,
       count(DISTINCT p.tenant_id) AS workspaces
FROM scored s
JOIN projects p ON p.id = s.project_id
"""

#: Versions imported in the last 7 days that were their project's first or second import. One deleted since
#: still counts: it was imported, and it still came before the next.
Q_IMPORTS = f"""
WITH {_PROJECTS}, recent AS (
    SELECT v.project_id, p.tenant_id, (
        SELECT count(*) FROM (
            SELECT 1 FROM apiome.versions v
            WHERE v.project_id = r.project_id AND (v.created_at, v.id) < (r.created_at, r.id) AND {_IMPORTED}
            LIMIT 2
        ) two
    ) AS before
    FROM apiome.versions v
    JOIN projects p ON p.id = v.project_id
    CROSS JOIN LATERAL (SELECT v.project_id, v.created_at, v.id) r
    WHERE v.created_at > %(week)s AND v.created_at <= %(now)s AND {_IMPORTED}
)
SELECT before, count(*) AS n, count(DISTINCT tenant_id) AS workspaces
FROM recent
WHERE before < 2
GROUP BY before
"""

#: Whether account ``u`` is a sign-up that counts. Left out: an account that belongs to excluded workspaces
#: only, and one made together with one (the accounts the first migration creates).
_SIGN_UP = """(
    u.deleted_at IS NULL
    AND NOT EXISTS (
        SELECT 1 FROM apiome.tenants t WHERE t.slug = ANY(%(excluded)s) AND t.created_at = u.created_at
    )
    AND (
        NOT EXISTS (SELECT 1 FROM apiome.tenant_users tu WHERE tu.user_id = u.id)
        OR EXISTS (
            SELECT 1 FROM apiome.tenant_users tu
            JOIN apiome.tenants t ON t.id = tu.tenant_id
            WHERE tu.user_id = u.id AND t.slug <> ALL(%(excluded)s)
        )
    )
)"""

#: The accounts made in the last 30 days, and how many took each step and every one before it.
Q_SIGN_UPS = f"""
WITH people AS MATERIALIZED (
    SELECT u.id
    FROM apiome.users u
    WHERE u.created_at > %(month)s AND u.created_at <= %(now)s AND {_SIGN_UP}
), imports AS (
    SELECT v.creator_id, v.project_id, count(*) AS versions, bool_or(v.quality_score IS NOT NULL) AS scored
    FROM people
    JOIN apiome.versions v ON v.creator_id = people.id
    JOIN apiome.projects p ON p.id = v.project_id
    JOIN apiome.tenants t ON t.id = p.tenant_id
    WHERE NOT p.is_sample AND t.slug <> ALL(%(excluded)s) AND {_IMPORTED}
    GROUP BY v.creator_id, v.project_id
), steps AS (
    SELECT people.id,
           count(i.project_id) > 0 AS first_import,
           COALESCE(bool_or(i.scored), false) AS quality_score,
           COALESCE(max(i.versions), 0) > 1 AS second_version,
           EXISTS (
               SELECT 1 FROM apiome.mcp_api_keys k WHERE k.created_by = people.id AND k.last_used_at IS NOT NULL
           ) OR EXISTS (
               SELECT 1 FROM apiome.api_keys k
               WHERE k.created_by_user_id = people.id AND k.kind = 'agent' AND k.last_used_at IS NOT NULL
           ) AS agent
    FROM people
    LEFT JOIN imports i ON i.creator_id = people.id
    GROUP BY people.id
)
SELECT count(*) AS signed_up,
       count(*) FILTER (WHERE first_import) AS first_import,
       count(*) FILTER (WHERE first_import AND quality_score) AS quality_score,
       count(*) FILTER (WHERE first_import AND quality_score AND second_version) AS second_version,
       count(*) FILTER (WHERE first_import AND quality_score AND second_version AND agent) AS agent
FROM steps
"""

#: The Adoption counts' statements (:mod:`app.adoption`), under the same rules.
Q_ADOPTION: Mapping[str, str] = adoption.statements(_LIVE, _IMPORTED, _SIGN_UP)


# --------------------------------------------------------------------------------------------
# What may be told
# --------------------------------------------------------------------------------------------


def format_family(key: Optional[str]) -> str:
    """The family of a stored format key, without its version: ``openapi-3.1`` and ``swagger-2.0`` are ``openapi``.

    A key that could not be a label is :data:`FORMAT_OTHER`; none at all is :data:`FORMAT_NONE`.
    """
    text = (key or "").strip().lower()
    if not text:
        return FORMAT_NONE
    if not _FORMAT_KEY.match(text):
        return FORMAT_OTHER
    base = _FORMAT_VERSION.sub("", text)
    return _FORMAT_ALIASES.get(base, base)


def withhold(parts: Mapping[str, int], least: int) -> Set[str]:
    """Which parts of a whole that is told must not be told themselves.

    Args:
        parts: How many workspaces each part covers.
        least: The fewest a told number may cover.

    Returns:
        The parts that cover someone, but fewer than ``least``. The whole less the others gives away what
        these cover together, so the smallest of the others go with them until that is ``least`` too.
    """
    held = {key for key, size in parts.items() if 0 < size < least}
    others = sorted((key for key, size in parts.items() if size >= least), key=lambda key: (parts[key], key))
    while held and others and sum(parts[key] for key in held) < least:
        held.add(others.pop(0))
    return held


def fold_formats(rows: Sequence[Mapping[str, Any]], least: int) -> Tuple[Dict[str, int], bool]:
    """Projects by format, the formats too few workspaces use counted together as :data:`FORMAT_OTHER`.

    Args:
        rows: ``format``, ``workspace`` and ``n`` projects.
        least: The fewest workspaces a told number may cover.

    Returns:
        The projects by family, and whether the rest were too few to be told even together. Then no
        format is left to tell: ``other`` takes in the smallest told format until it covers enough.
    """
    projects: Dict[str, int] = defaultdict(int)
    workspaces: Dict[str, Set[str]] = defaultdict(set)
    for row in rows:
        family = format_family(row["format"])
        projects[family] += int(row["n"])
        workspaces[family].add(str(row["workspace"]))
    small = {family for family, users in workspaces.items() if len(users) < least or family == FORMAT_OTHER}
    told = sorted(set(projects) - small, key=lambda family: (projects[family], family))
    while small and told and len(set().union(*(workspaces[family] for family in small))) < least:
        small.add(told.pop(0))
    out = {family: projects[family] for family in told}
    if not small:
        return out, False
    if len(set().union(*(workspaces[family] for family in small))) < least:
        return out, True
    out[FORMAT_OTHER] = sum(projects[family] for family in small)
    return out, False


@dataclass
class Counts:
    """One run's counts: what may be told, and what covers too few.

    Attributes:
        least: The fewest workspaces a told number may cover.
        told: ``(metric, label, label value, number)``.
        too_few: ``(metric, label value)``.
        cells: Numbers with more than one label, or kept by the size of their group (:meth:`add_share`):
            ``(metric, labels, number)``.
    """

    least: int
    told: List[Tuple[str, str, str, float]] = field(default_factory=list)
    too_few: List[Tuple[str, str]] = field(default_factory=list)
    cells: List[Tuple[str, Dict[str, str], float]] = field(default_factory=list)

    def add(self, metric: str, number: float, covers: Optional[int] = None, label: str = "", of: str = "") -> None:
        """Keep a number, or only that it covers too few.

        Args:
            metric: The metric's name after :data:`PREFIX`.
            number: The count, or a score.
            covers: How many workspaces it is about; the number itself when left out.
            label: The metric's label, if it has one.
            of: That label's value.
        """
        size = int(number) if covers is None else covers
        if 0 < size < self.least:
            self.hold(metric, of)
        else:
            self.told.append((metric, label, of, float(number)))

    def add_parts(self, metric: str, label: str, parts: Mapping[str, int]) -> None:
        """Keep the parts of a whole that is told (:func:`withhold`)."""
        held = withhold(parts, self.least)
        for of, number in parts.items():
            if of in held:
                self.hold(metric, of)
            else:
                self.told.append((metric, label, of, float(number)))

    def add_share(self, metric: str, number: int, group: int, labels: Mapping[str, str]) -> None:
        """Keep how many of a group, or only that the group is too small for a share of it to be told.

        The group's own size is kept with :meth:`add_group`, under the same rule, so a share always has
        both its numbers or neither.

        Args:
            metric: The metric's name after :data:`PREFIX`.
            number: How many of the group.
            group: How many workspaces the group has.
            labels: The metric's labels. Their values, joined by ``:``, are what :data:`TOO_FEW` names.
        """
        if 0 < group < self.least:
            self.hold(metric, ":".join(labels.values()))
        else:
            self.cells.append((metric, dict(labels), float(number)))

    def add_group(self, metric: str, size: int, labels: Mapping[str, str]) -> None:
        """Keep the size of a group that shares are of (:meth:`add_share`)."""
        self.add_share(metric, size, size, labels)

    def hold(self, metric: str, of: str = "") -> None:
        """Keep only that the number covers too few."""
        self.too_few.append((metric, of))

    def lines(self, at: int) -> List[str]:
        """The counts as readings of the metrics database, all of them at ``at`` (epoch seconds)."""
        stamp = at * 1000
        out = [_line(metric, {label: of} if label else {}, number, stamp) for metric, label, of, number in self.told]
        out += [_line(metric, labels, number, stamp) for metric, labels, number in self.cells]
        out += [_line(TOO_FEW, {"count": metric, "of": of}, 1, stamp) for metric, of in self.too_few]
        return out


def _line(name: str, labels: Mapping[str, str], number: float, stamp: int) -> str:
    """One reading in the Prometheus text format. Label values are this module's own, or :data:`_FORMAT_KEY`."""
    inside = ",".join(f'{key}="{text}"' for key, text in labels.items() if text)
    value = str(int(number)) if float(number).is_integer() else f"{number:.3f}"
    return f"{PREFIX}{name}{'{' + inside + '}' if inside else ''} {value} {stamp}"


# --------------------------------------------------------------------------------------------
# The job
# --------------------------------------------------------------------------------------------


def _excluded() -> List[str]:
    """The slugs of the workspaces to leave out, from ``APIOME_PRODUCT_USE_EXCLUDED_WORKSPACES``."""
    return [slug.strip().lower() for slug in settings.product_use_excluded_workspaces.split(",") if slug.strip()]


def count(db: Any, now: datetime) -> Counts:
    """Count everything once, in one read-only transaction as :data:`ROLE`.

    Args:
        db: The database handle.
        now: The moment the windows end at.

    Raises:
        Exception: PostgreSQL did not answer, or one statement failed or ran too long. Nothing is half
            counted: the caller writes no count of this run.
    """
    asked = {
        "now": now,
        "hour": now - timedelta(hours=1),
        "day": now - timedelta(days=1),
        "week": now - timedelta(days=7),
        "month": now - timedelta(days=30),
        "excluded": _excluded(),
    }
    with db.read_tx():
        # The role last: it may change none of the others once it is taken on. All end with the transaction.
        db.execute_query(
            "SELECT set_config('statement_timeout', %s, true), set_config('lock_timeout', '1s', true), "
            "set_config('jit', 'off', true), set_config('role', %s, true)",
            (STATEMENT_TIMEOUT, ROLE),
        )
        left_out = db.execute_query(Q_LEFT_OUT, asked)
        workspaces = db.execute_query(Q_WORKSPACES, asked)
        limit = db.execute_query(Q_FREE_LIMIT, asked)
        active = db.execute_query(Q_ACTIVE, asked)[0]
        formats = db.execute_query(Q_FORMATS, asked)
        versions = db.execute_query(Q_VERSIONS, asked)[0]
        quality = db.execute_query(Q_QUALITY, asked)[0]
        imports = db.execute_query(Q_IMPORTS, asked)
        people = db.execute_query(Q_SIGN_UPS, asked)[0]
        counts = Counts(max(1, int(settings.product_use_min_group)))
        adoption.count_adoption(db, counts, now, Q_ADOPTION, asked["excluded"])

    # The owner's own: how many, whatever the number.
    counts.told.append(("workspaces_left_out", "", "", float(left_out[0]["n"])))
    _count_workspaces(counts, workspaces, int(limit[0]["allowed"]) if limit else 5)
    for within, _, _ in ACTIVE_WITHIN:
        counts.add("workspaces_active", int(active[within]), label="within", of=within)

    told, rest_too_few = fold_formats(formats, counts.least)
    for family, number in sorted(told.items()):
        counts.told.append(("projects", "format", family, float(number)))
    if rest_too_few:
        counts.hold("projects", FORMAT_OTHER)
    owners = len({row["workspace"] for row in formats})
    counts.add("all_projects", sum(int(row["n"]) for row in formats), covers=owners)
    counts.add("all_versions", int(versions["n"]), covers=int(versions["workspaces"]))

    if quality["median"] is not None:
        for part in ("median", "lowest_tenth"):
            counts.add("quality_score", float(quality[part]), int(quality["workspaces"]), label="part", of=part)

    by_order = {int(row["before"]): row for row in imports}
    for before, (order, _) in enumerate(IMPORT_ORDER):
        row = by_order.get(before, {"n": 0, "workspaces": 0})
        counts.add("versions_imported", int(row["n"]), covers=int(row["workspaces"]), label="order", of=order)
    _count_sign_ups(counts, people)
    return counts


def _count_sign_ups(counts: Counts, people: Mapping[str, Any]) -> None:
    """The sign-up steps. Each holds those of the next, so two told steps also tell how many stopped between them.

    Args:
        people: How many took each step and every one before it. A step that fewer than the minimum stopped
            short of, since the last step told, is withheld.
    """
    before: Optional[int] = None  # the last step told
    for step, _ in SIGN_UP_STEPS:
        reached = int(people[step])
        if 0 < reached < counts.least or (before is not None and 0 < before - reached < counts.least):
            counts.hold("sign_ups", step)
        else:
            counts.told.append(("sign_ups", "step", step, float(reached)))
            before = reached


def _count_workspaces(counts: Counts, rows: Sequence[Mapping[str, Any]], allowed: int) -> None:
    """Workspaces by plan, and the free ones by projects used.

    Args:
        rows: ``plan``, ``used`` projects and ``n`` workspaces.
        allowed: The Free plan's project limit; negative is none, and then only that is written. A workspace
            over the limit counts as at it.
    """
    plans: Dict[str, int] = {"free": 0, "paid": 0, "sponsor": 0}
    used: Dict[str, int] = defaultdict(int)
    for row in rows:
        plans[row["plan"]] = plans.get(row["plan"], 0) + int(row["n"])
        if row["plan"] == "free" and allowed >= 0:
            used[str(min(int(row["used"]), allowed))] += int(row["n"])
    counts.add("workspaces", sum(plans.values()), label="plan", of="all")
    counts.add_parts("workspaces", "plan", plans)
    counts.told.append(("free_project_limit", "", "", float(max(0, allowed))))
    if "free" in withhold(plans, counts.least):
        # These add up to the Free plan's count, which is withheld.
        for of in used:
            counts.hold("free_workspaces", of)
    else:
        counts.add_parts("free_workspaces", "projects", used)


def process_product_use(
    db: Any, store: Optional[MetricsStore] = None, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """Count, and write the counts to the metrics database: the scheduled job's one pass.

    Args:
        db: The database handle.
        store: The metrics database's client; the process's own when omitted.
        now: The current time (tests).

    Returns:
        ``{"counts": n, "too_few": m, "seconds": s}``, or ``{"skipped": why}`` when no metrics database is set.

    Raises:
        Exception: The counts could not be read or written. :data:`FAILED` is written when the metrics
            database takes it, and nothing else is: the last good count stays, marked as old.
    """
    store = store or metrics_store()
    if not store.configured:
        return {"skipped": "APIOME_METRICS_URL is not set"}
    now = now or datetime.now(timezone.utc)
    at = int(now.timestamp())
    began = time.monotonic()
    try:
        counts = count(db, now)
        # The numbers first, made findable, then that they were counted: a reader that finds the run finds all of it.
        store.write(counts.lines(at), backfill=True)
        store.write([_line(COUNTED, {}, 1, at * 1000)])
    except Exception:
        try:
            store.write([_line(FAILED, {}, 1, at * 1000)])
        except MetricsUnavailableError as exc:
            _log.warning("product_use.failure_not_marked", error=str(exc))
        raise
    return {
        "counts": len(counts.told) + len(counts.cells),
        "too_few": len(counts.too_few),
        "seconds": round(time.monotonic() - began, 3),
    }
