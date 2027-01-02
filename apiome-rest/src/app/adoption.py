"""Who comes back, and how deeply they use Apiome: the Adoption counts (OPS-1.24, #8199).

Counted by the hourly job ``product_use`` (:mod:`app.product_use`), in its transaction, as its role and
under its rules: counts only, the owner's own workspaces left out, and nothing told about too few. The
Adoption dashboard's panels (:mod:`app.monitor_panels`) read them from the metrics database.

**A week is seven full UTC days.** Week 0 is the seven days that ended at the last midnight, week 1 the
seven before them, and so on: a count never holds a day that is still going on, and it moves on once a
day. :data:`WEEKS` of them are read.

**Active** (owner, 2026-12-24): a workspace is active in a week when it did something on at least
:data:`MIN_DAYS` different days of it. *Something* is one of :data:`ACTIONS`, by a person in the app, over
MCP or with an API key. A sign-in is not one, and nor is anything Apiome did by itself on a schedule,
except an import: that makes a version.

Where each action is read from:

* ``import``: the versions that were imported, by the day they were made;
* ``export``, ``contract_test``: the export ledger and the contract runs somebody or some key started;
* ``mock``: the mock's requests, which it counts by UTC day;
* ``quality_score``, ``library``, ``mcp_question``: ``apiome.workspace_activity_day`` (V526), which REST
  (:mod:`app.workspace_activity`) and the MCP server add to. These three are on record from the day
  V526 was applied, and not before.

**Every share has its counts.** A share is written as two numbers, how many and out of how many, never as
a percentage. When the group it is a share of has fewer than ``APIOME_PRODUCT_USE_MIN_GROUP`` workspaces,
neither is written: :data:`app.product_use.TOO_FEW` says so. A plain count of workspaces follows the rule
of the other product-use counts.

What each one counts exactly is in ``apiome-docs/docs/admin/operating-apiome.mdx`` (*Adoption*).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

if TYPE_CHECKING:
    from .product_use import Counts


def withhold(parts: Mapping[str, int], least: int) -> Set[str]:
    """:func:`app.product_use.withhold`, which imports this module."""
    from .product_use import withhold as rule

    return rule(parts, least)

__all__ = [
    "ACTIONS",
    "CHANGES",
    "COHORTS",
    "FIRST_VALUE",
    "IMPORT_ORDER",
    "LAST_ACTIVE",
    "MIN_DAYS",
    "PER_PROJECT",
    "QUESTIONS",
    "RETAINED_AFTER",
    "WEEKS",
    "count_adoption",
    "percentile",
    "tally",
    "week_of",
]

#: How many weeks back activity is read. "Never active before" means: not in the weeks read.
WEEKS = 13
#: How many weeks of first imports are followed: weeks 0 to 8, so that 8 weeks later can be told.
COHORTS = 9
#: On how many different days of a week a workspace must do something to be active in it.
MIN_DAYS = 2
#: The share still active this many weeks after a first import is a series of its own.
RETAINED_AFTER: Tuple[int, ...] = (1, 4, 8)

#: What counts as something done, in the design's order: id and name.
ACTIONS: Tuple[Tuple[str, str], ...] = (
    ("import", "Imported a version"),
    ("quality_score", "Looked at a quality score"),
    ("library", "Browsed the library"),
    ("mcp_question", "Asked a question over MCP"),
    ("export", "Exported"),
    ("mock", "Ran a mock"),
    ("contract_test", "Ran a contract test"),
)
#: Every live workspace is in exactly one of these, by when it was last active.
LAST_ACTIVE: Tuple[Tuple[str, str], ...] = (
    ("week", "This week"),
    ("four_weeks", "In the last 4 weeks"),
    ("longer", "Quiet for longer"),
)
#: What changed between last week and this one.
CHANGES: Tuple[Tuple[str, str], ...] = (("new", "New"), ("came_back", "Came back"), ("went_quiet", "Went quiet"))
#: Which version of its project an import of this week brought.
IMPORT_ORDER: Tuple[Tuple[str, str], ...] = (
    ("later", "A later version of a project"),
    ("first", "The first version of a project"),
)
#: Versions per project.
PER_PROJECT: Tuple[Tuple[str, str], ...] = (("median", "Median"), ("top_tenth", "Top tenth"))
#: Questions over MCP in a week, per workspace that asks.
QUESTIONS: Tuple[Tuple[str, str], ...] = PER_PROJECT
#: From sign-up to first value: the median time to each.
FIRST_VALUE: Tuple[Tuple[str, str], ...] = (
    ("first_import", "To a first import"),
    ("quality_score", "To a first quality score"),
)

# --------------------------------------------------------------------------------------------
# The statements. Each takes `today`, `since` and `excluded`, and runs as the job's role.
# The fragments are passed in by app.product_use, which owns them.
# --------------------------------------------------------------------------------------------


def statements(live: str, imported: str, people: str) -> Dict[str, str]:
    """The statements, built from the job's own rules.

    Args:
        live: The condition that tenant ``t`` counts.
        imported: The condition that version ``v`` was imported.
        people: The condition that account ``u`` is a sign-up that counts.
    """
    # Projects of the workspaces that count, deleted ones too: what was imported into one still was.
    projects = f"""projects AS MATERIALIZED (
        SELECT p.id, p.tenant_id, p.deleted_at
        FROM apiome.projects p
        JOIN apiome.tenants t ON t.id = p.tenant_id
        WHERE NOT p.is_sample AND {live}
    )"""
    return {
        # What each workspace did in each week it did something: on how many different days, which
        # actions, and how many questions over MCP.
        "weeks": f"""
WITH {projects}, live AS MATERIALIZED (
    SELECT t.id FROM apiome.tenants t WHERE {live}
), days AS (
    SELECT p.tenant_id, (v.created_at AT TIME ZONE 'UTC')::date AS day, 'import' AS action, count(*) AS times
    FROM apiome.versions v
    JOIN projects p ON p.id = v.project_id
    WHERE v.created_at >= %(since)s AND v.created_at < %(today)s AND {imported}
    GROUP BY 1, 2
    UNION ALL
    SELECT e.tenant_id, (e.finished_at AT TIME ZONE 'UTC')::date, 'export', count(*)
    FROM apiome.export_run_ledger e
    WHERE e.finished_at >= %(since)s AND e.finished_at < %(today)s AND e.actor_id IS NOT NULL
    GROUP BY 1, 2
    UNION ALL
    -- By workspace: the runs are indexed by workspace and start.
    SELECT live.id, (c.started_at AT TIME ZONE 'UTC')::date, 'contract_test', count(*)
    FROM live
    JOIN apiome.contract_run c ON c.tenant_id = live.id
    WHERE c.started_at >= %(since)s AND c.started_at < %(today)s AND c.actor_id IS NOT NULL
    GROUP BY 1, 2
    UNION ALL
    SELECT m.tenant_id, m.usage_date, 'mock', sum(m.request_count)
    FROM apiome.mock_usage m
    WHERE m.request_count > 0 AND m.usage_date >= %(since_day)s AND m.usage_date < %(today_day)s
    GROUP BY 1, 2
    UNION ALL
    SELECT a.tenant_id, a.day, a.action, a.times
    FROM apiome.workspace_activity_day a
    WHERE a.day >= %(since_day)s AND a.day < %(today_day)s
)
SELECT d.tenant_id::text AS workspace,
       (%(today_day)s::date - 1 - d.day) / 7 AS week,
       count(DISTINCT d.day) AS days,
       array_agg(DISTINCT d.action) AS actions,
       COALESCE(sum(d.times) FILTER (WHERE d.action = 'mcp_question'), 0) AS questions
FROM days d
JOIN live ON live.id = d.tenant_id
GROUP BY 1, 2
""",
        # Every workspace that counts, and the day of its first import ever, if it has one.
        "workspaces": f"""
WITH {projects}
SELECT t.id::text AS workspace, (f.at AT TIME ZONE 'UTC')::date AS first_import
FROM apiome.tenants t
LEFT JOIN (
    SELECT p.tenant_id, min(v.created_at) AS at
    FROM apiome.versions v
    JOIN projects p ON p.id = v.project_id
    WHERE v.created_at < %(today)s AND {imported}
    GROUP BY p.tenant_id
) f ON f.tenant_id = t.id
WHERE {live}
""",
        # Versions imported in week 0, by whether one was imported into the project before.
        "imports": f"""
WITH {projects}, recent AS (
    SELECT p.tenant_id, NOT EXISTS (
        SELECT 1 FROM apiome.versions v
        WHERE v.project_id = r.project_id AND (v.created_at, v.id) < (r.created_at, r.id) AND {imported}
    ) AS first
    FROM apiome.versions v
    JOIN projects p ON p.id = v.project_id
    CROSS JOIN LATERAL (SELECT v.project_id, v.created_at, v.id) r
    WHERE v.created_at >= %(week)s AND v.created_at < %(today)s AND {imported}
)
SELECT first, count(*) AS n, count(DISTINCT tenant_id) AS workspaces
FROM recent
GROUP BY first
""",
        # Versions per project: projects and versions that are not deleted; a project without one is left out.
        "per_project": f"""
WITH {projects}, per AS (
    SELECT p.id, p.tenant_id, count(*) AS n
    FROM projects p
    JOIN apiome.versions v ON v.project_id = p.id
    WHERE p.deleted_at IS NULL AND v.deleted_at IS NULL
    GROUP BY p.id, p.tenant_id
)
SELECT avg(n) AS mean,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY n) AS median,
       percentile_cont(0.9) WITHIN GROUP (ORDER BY n) AS top_tenth,
       count(DISTINCT tenant_id) AS workspaces
FROM per
""",
        # Accounts made in week 0.
        "sign_ups": f"""
SELECT count(*) AS n
FROM apiome.users u
WHERE u.created_at >= %(week)s AND u.created_at < %(today)s AND {people}
""",
        # Of the accounts made in the 30 days before today: how long after it each first imported, and first
        # had an import with a score. The score's time is that of its first stored snapshot; without one,
        # the version's own, as the score is worked out when it is imported.
        "first_value": f"""
WITH people AS MATERIALIZED (
    SELECT u.id, u.created_at
    FROM apiome.users u
    WHERE u.created_at >= %(month)s AND u.created_at < %(today)s AND {people}
), firsts AS (
    SELECT people.id,
           min(v.created_at) - people.created_at AS to_import,
           min(COALESCE(s.taken_at, v.created_at)) FILTER (WHERE v.quality_score IS NOT NULL)
               - people.created_at AS to_score
    FROM people
    JOIN apiome.versions v ON v.creator_id = people.id AND v.created_at >= people.created_at
    JOIN apiome.projects p ON p.id = v.project_id
    JOIN apiome.tenants t ON t.id = p.tenant_id
    LEFT JOIN LATERAL (
        SELECT min(q.taken_at) AS taken_at FROM apiome.quality_snapshot q WHERE q.version_id = v.id
    ) s ON true
    WHERE v.created_at < %(today)s AND NOT p.is_sample AND t.slug <> ALL(%(excluded)s) AND {imported}
    GROUP BY people.id, people.created_at
)
SELECT count(*) AS imported,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM to_import)) AS to_import,
       count(to_score) AS scored,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM to_score)) AS to_score
FROM firsts
""",
    }


# --------------------------------------------------------------------------------------------
# Counting
# --------------------------------------------------------------------------------------------


def week_of(day: date, today: date) -> int:
    """Which week ``day`` is in: 0 for the seven days before ``today``, 1 for the seven before those."""
    return (today - timedelta(days=1) - day).days // 7


def percentile(values: Sequence[float], q: float) -> Optional[float]:
    """The ``q`` quantile of ``values`` as PostgreSQL's ``percentile_cont`` gives it; ``None`` of none."""
    if not values:
        return None
    ordered = sorted(values)
    at = q * (len(ordered) - 1)
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def tally(
    counts: "Counts",
    workspaces: Sequence[Mapping[str, Any]],
    weeks: Sequence[Mapping[str, Any]],
    today: date,
) -> None:
    """Retention, who was gained and went quiet, and what the active did, from what each workspace did.

    Args:
        counts: Where the numbers go.
        workspaces: Every workspace that counts: ``workspace`` and ``first_import`` (a day, or ``None``).
        weeks: ``workspace``, ``week``, ``days`` it did something on, ``actions`` and ``questions``, for
            each week a workspace did something in.
        today: The day week 0 ends before.
    """
    everyone = {str(row["workspace"]) for row in workspaces}
    active: Dict[str, Set[int]] = defaultdict(set)
    did_now: Dict[str, Set[str]] = {}
    asked: List[float] = []
    for row in weeks:
        workspace, week = str(row["workspace"]), int(row["week"])
        if workspace not in everyone or not 0 <= week < WEEKS:
            continue
        if int(row["days"]) >= MIN_DAYS:
            active[workspace].add(week)
        if week == 0:
            did_now[workspace] = set(row["actions"] or ())
            if int(row["questions"] or 0) > 0:
                asked.append(float(row["questions"]))

    now = {workspace for workspace, found in active.items() if 0 in found}
    last_week = {workspace for workspace, found in active.items() if 1 in found}
    lately = {workspace for workspace, found in active.items() if found & {1, 2, 3}} - now
    last_active = {"week": len(now), "four_weeks": len(lately), "longer": len(everyone) - len(now) - len(lately)}
    counts.add_parts("adoption_workspaces_last_active", "when", last_active)
    new = {workspace for workspace in now if active[workspace] == {0}}
    changes = {
        "new": len(new),
        "came_back": len(now - new - last_week),
        "went_quiet": len(last_week - now),
    }
    for how, _ in CHANGES:
        counts.add("adoption_workspaces_changed", changes[how], label="how", of=how)

    # Of the workspaces that first imported in week i: how many were active in week i, i - 1, … 0.
    cohorts: Dict[int, List[str]] = defaultdict(list)
    for row in workspaces:
        if row["first_import"] is not None:
            cohorts[week_of(row["first_import"], today)].append(str(row["workspace"]))
    for cohort in range(COHORTS):
        members = cohorts.get(cohort, [])
        for after in range(cohort + 1):
            still = sum(1 for workspace in members if cohort - after in active.get(workspace, ()))
            counts.add_share(
                "adoption_cohort_active", still, len(members), {"cohort": str(cohort), "week": str(after)}
            )
        counts.add_group("adoption_cohort", len(members), {"cohort": str(cohort)})

    # What the workspaces active this week did in it. One counts once for each thing it did.
    # The group is "active this week" above: when that is not told, no share of it is.
    group_told = "week" not in withhold(last_active, counts.least)
    for action, _ in ACTIONS:
        done = sum(1 for workspace in now if action in did_now.get(workspace, ()))
        if group_told:
            counts.add_share("adoption_did", done, len(now), {"action": action})
        else:
            counts.hold("adoption_did", action)

    # Questions over MCP this week, per workspace that asked any: active or not.
    counts.add("adoption_mcp_askers", len(asked))
    for part, q in (("median", 0.5), ("top_tenth", 0.9)):
        number = percentile(asked, q)
        if number is not None:
            counts.add("adoption_mcp_questions", number, covers=len(asked), label="part", of=part)


def count_adoption(db: Any, counts: "Counts", now: datetime, sql: Mapping[str, str], excluded: List[str]) -> None:
    """Count everything of this module. Call it inside the job's read-only transaction.

    Args:
        db: The database handle, as the job's role.
        counts: Where the numbers go.
        now: The moment of the run. Its UTC day is the day week 0 ends before.
        sql: :func:`statements`.
        excluded: The slugs of the workspaces left out.
    """
    today_day = now.astimezone(timezone.utc).date()
    today = datetime.combine(today_day, time.min, tzinfo=timezone.utc)
    asked = {
        "today": today,
        "today_day": today_day,
        "since": today - timedelta(weeks=WEEKS),
        "since_day": today_day - timedelta(weeks=WEEKS),
        "week": today - timedelta(weeks=1),
        "month": today - timedelta(days=30),
        "excluded": excluded,
    }
    workspaces = db.execute_query(sql["workspaces"], asked)
    weeks = db.execute_query(sql["weeks"], asked)
    imports = db.execute_query(sql["imports"], asked)
    per_project = db.execute_query(sql["per_project"], asked)[0]
    sign_ups = db.execute_query(sql["sign_ups"], asked)[0]
    first_value = db.execute_query(sql["first_value"], asked)[0]

    tally(counts, workspaces, weeks, today_day)

    by_order = {bool(row["first"]): row for row in imports}
    for first, order in ((False, "later"), (True, "first")):
        row = by_order.get(first, {"n": 0, "workspaces": 0})
        counts.add(
            "adoption_versions_imported", int(row["n"]), covers=int(row["workspaces"]), label="order", of=order
        )
    if per_project.get("median") is not None:
        for part in ("mean", "median", "top_tenth"):
            counts.add(
                "adoption_versions_per_project",
                float(per_project[part]),
                covers=int(per_project["workspaces"]),
                label="part",
                of=part,
            )
    counts.add("adoption_sign_ups", int(sign_ups["n"]))
    for step, people, seconds in (
        ("first_import", first_value.get("imported"), first_value.get("to_import")),
        ("quality_score", first_value.get("scored"), first_value.get("to_score")),
    ):
        if seconds is not None:
            counts.add("adoption_seconds_to", max(0.0, float(seconds)), covers=int(people), label="step", of=step)
