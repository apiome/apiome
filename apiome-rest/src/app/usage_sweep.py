"""The usage index sweep — rollups, finalization and per-tier retention (RDG-1.1, #5759).

One tick, under a Postgres session advisory lock (so with several REST replicas only one does the
work and the rest skip), reads the database clock once and commits after every step (each statement
runs in autocommit; RDB-23, #7792):

1. **Rollups**, one UTC day per statement: ``usage_open_days`` lists the open days (from the day
   after the newest finalized one, reaching back to any hourly day not finalized), and
   ``rollup_usage_open_day`` recomputes each — only the ``usage_daily`` grains with an hourly row
   written since the day's previous rollup minus the grace period — and finalizes days that ended
   more than the grace period ago (a final day is never recomputed and takes no new counts);
2. **Purges**, one batch per statement, each repeated until a batch comes back short or the tick's
   time budget runs out (every purge still runs at least one batch):

   * ``purge_usage`` prunes the index per license tier: hourly rows past
     ``usage_hourly_retention_days`` — only on finalized days, so every pruned row is already in
     ``usage_daily`` — samples after 7 days, and daily, field, unmatched and ledger rows past
     ``usage_rollup_retention_days``;
   * ``purge_usage_unattributed`` prunes the unattributed client counts (V293, CDG-3.5) and
     ``purge_usage_sdk_beacons`` the SDK beacon counts (V380, RDG-1.7) on the same rollup retention;
4. :func:`app.runtime_graph.refresh_runtime_edges` re-derives the dependency graph's ``runtime_calls``
   edges from the freshly rolled-up ``usage_daily`` (CDG-3.5). A failure there is logged and never
   fails the tick;
5. :func:`app.sunset_readiness_sweep.check_sunset_still_used` warns the collaborators of every
   revision whose sunset is at most 30 days away while bound consumers still call it — at most once
   per revision per week, by stored state (RDG-5.3). A failure there is logged, too.

The SQL lives in migrations V290 and V503, so the rules are the same whoever runs them. The
scheduler runs a tick every ``APIOME_USAGE_SWEEP_INTERVAL_SECONDS`` (0 disables it); operators run
one from cron with::

    python -m app.usage_sweep [--grace-hours 6] [--batch-size 10000] [--time-budget-seconds 300]

(apiome-rest has no console script, so the module is the entry point:
``docker compose exec rest python -m app.usage_sweep``; from a checkout, run it from ``apiome-rest``
with ``PYTHONPATH=src``.)
"""

from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import asdict, dataclass
from datetime import timedelta
from functools import partial
from typing import Any, Callable, Dict, List, Optional, Tuple

__all__ = [
    "SWEEP_LOCK_KEY",
    "UsageSweepResult",
    "main",
    "run_usage_sweep",
    "run_usage_sweep_with_settings",
]

_logger = logging.getLogger(__name__)

#: The session advisory-lock key every replica shares (``hashtext`` of this name).
SWEEP_LOCK_KEY = "apiome.usage_sweep"

#: The per-table counts ``purge_usage`` reports, in its JSON's key order.
_PURGED_KEYS = ("hourly", "samples", "daily", "fields", "unmatched", "batches")

#: The purges that return one count, after ``purge_usage``: the result field and the function.
_SINGLE_PURGES: Tuple[Tuple[str, str], ...] = (
    ("unattributed_purged", "purge_usage_unattributed"),
    ("sdk_beacons_purged", "purge_usage_sdk_beacons"),
)


@dataclass(frozen=True)
class UsageSweepResult:
    """What one tick did.

    Attributes:
        days_rolled_up: UTC days recomputed into ``usage_daily``.
        hourly_purged: ``usage_hourly`` rows deleted.
        samples_purged: ``usage_sample`` rows deleted.
        daily_purged: ``usage_daily`` rows deleted.
        fields_purged: ``usage_field_daily`` rows deleted.
        unmatched_purged: ``usage_unmatched_daily`` rows deleted.
        batches_purged: ``usage_ingest_batch`` rows deleted.
        unattributed_purged: ``usage_unattributed_client_daily`` rows deleted (CDG-3.5).
        sdk_beacons_purged: ``usage_sdk_beacon_daily`` rows deleted (RDG-1.7).
        runtime_tenants: Tenants whose runtime graph edges were re-derived (CDG-3.5).
        sunset_alerts: Revisions a ``sunset_still_used`` alert was sent for (RDG-5.3).
        budget_exhausted: ``True`` when a purge stopped on the time budget with a full last batch,
            so rows past retention remain for the next tick (RDB-23).
    """

    days_rolled_up: int
    hourly_purged: int
    samples_purged: int
    daily_purged: int
    fields_purged: int
    unmatched_purged: int
    batches_purged: int
    unattributed_purged: int = 0
    sdk_beacons_purged: int = 0
    runtime_tenants: int = 0
    sunset_alerts: int = 0
    budget_exhausted: bool = False


def run_usage_sweep(
    db: Any,
    *,
    finalize_grace: timedelta = timedelta(hours=6),
    batch_size: int = 10000,
    time_budget: timedelta = timedelta(minutes=5),
    clock: Callable[[], float] = time.monotonic,
) -> Optional[UsageSweepResult]:
    """Run one sweep tick.

    Args:
        db: A dedicated :class:`~app.database.Database` handle — the advisory lock lives on its
            connection, so it must not be the handle request handlers share.
        finalize_grace: How long after a UTC day ends before it is final. Must exceed the longest
            delay between a call and its ingest, or late counts are refused for a final day; the
            incremental rollup relies on the same bound.
        batch_size: Most rows one prune batch deletes per table (floored at 1).
        time_budget: How long the tick keeps repeating full prune batches. Every prune runs at
            least one batch; rows left over go on the next tick.
        clock: Monotonic seconds, for the time budget (tests pass a fake).

    Returns:
        What the tick did, or ``None`` when another replica holds the sweep lock.

    Raises:
        ValueError: ``finalize_grace`` is negative.
        Exception: Database errors propagate after the lock is released; steps committed before the
            error stay committed (each is safe on its own) and the next tick retries.
    """
    if finalize_grace < timedelta(0):
        raise ValueError("finalize_grace must not be negative")
    batch = max(1, int(batch_size))
    deadline = clock() + max(0.0, time_budget.total_seconds())
    locked = db.execute_query("SELECT pg_try_advisory_lock(hashtext(%s)) AS locked", (SWEEP_LOCK_KEY,))
    if not (locked and locked[0].get("locked")):
        return None
    try:
        # One instant for the whole tick: every step commits on its own, so CURRENT_TIMESTAMP inside
        # each statement would move between them.
        at = db.execute_query("SELECT CURRENT_TIMESTAMP AS at")[0]["at"]
        days = db.execute_query("SELECT d AS day FROM apiome.usage_open_days(%s) d", (at,))
        for row in days:
            db.execute_query(
                "SELECT apiome.rollup_usage_open_day(%s, %s, %s) AS groups",
                (row["day"], at, finalize_grace),
            )
        purged, exhausted = _repeat_batches(partial(_purge_usage_batch, db, at, batch), batch, clock, deadline)
        counts = {f"{key}_purged": purged[key] for key in _PURGED_KEYS}
        for field, function in _SINGLE_PURGES:
            totals, stopped = _repeat_batches(
                partial(_purge_single_batch, db, function, at, batch), batch, clock, deadline
            )
            counts[field] = totals["purged"]
            exhausted = exhausted or stopped
        runtime = _refresh_runtime_edges(db)
        sunset_alerts = _check_sunset_readiness(db)
    finally:
        db.execute_query("SELECT pg_advisory_unlock(hashtext(%s)) AS unlocked", (SWEEP_LOCK_KEY,))
    result = UsageSweepResult(
        days_rolled_up=len(days),
        **counts,
        runtime_tenants=runtime,
        sunset_alerts=sunset_alerts,
        budget_exhausted=exhausted,
    )
    _logger.info("usage sweep finished %s", asdict(result))
    return result


def _purge_usage_batch(db: Any, at: Any, batch: int) -> Dict[str, int]:
    """One ``purge_usage`` call (its own transaction).

    Args:
        db: The sweep's database handle.
        at: The tick's instant.
        batch: Most rows to delete per table.

    Returns:
        The rows deleted per table, keyed as :data:`_PURGED_KEYS` (a missing key counts 0).
    """
    rows = db.execute_query("SELECT apiome.purge_usage(%s, %s) AS purged", (at, batch))
    purged = _as_dict(rows[0].get("purged") if rows else None)
    return {key: int(purged.get(key) or 0) for key in _PURGED_KEYS}


def _purge_single_batch(db: Any, function: str, at: Any, batch: int) -> Dict[str, int]:
    """One call of a purge that returns a single count (its own transaction).

    Args:
        db: The sweep's database handle.
        function: A function name from :data:`_SINGLE_PURGES` (never user input).
        at: The tick's instant.
        batch: Most rows to delete.

    Returns:
        ``{"purged": <rows deleted>}``.
    """
    rows = db.execute_query(f"SELECT apiome.{function}(%s, %s) AS purged", (at, batch))
    return {"purged": int((rows[0].get("purged") if rows else 0) or 0)}


def _repeat_batches(
    step: Callable[[], Dict[str, int]],
    batch: int,
    clock: Callable[[], float],
    deadline: float,
) -> Tuple[Dict[str, int], bool]:
    """Run a purge step until every count it reports is short of a batch, or the budget runs out.

    Args:
        step: One batch; returns the rows it deleted per table (each table is bounded by ``batch``).
        batch: Rows per batch.
        clock: Monotonic seconds.
        deadline: The ``clock()`` value after which no further batch starts.

    Returns:
        The summed counts per table, and ``True`` when the budget stopped a step whose last batch
        was still full (rows past retention remain).
    """
    totals: Dict[str, int] = {}
    while True:
        counts = step()
        for key, value in counts.items():
            totals[key] = totals.get(key, 0) + value
        if all(value < batch for value in counts.values()):
            return totals, False
        if clock() >= deadline:
            return totals, True


def _refresh_runtime_edges(db: Any) -> int:
    """Re-derive the runtime graph edges; a failure is logged, never raised (CDG-3.5).

    Returns:
        How many tenants were refreshed.
    """
    from .runtime_graph import refresh_runtime_edges

    try:
        return int(refresh_runtime_edges(db).get("tenants") or 0)
    except Exception:
        _logger.warning("usage sweep: runtime graph edges were not refreshed", exc_info=True)
        return 0


def _check_sunset_readiness(db: Any) -> int:
    """Send the "still used before its sunset" alerts; a failure is logged, never raised (RDG-5.3).

    Returns:
        How many revisions were alerted about.
    """
    from .sunset_readiness_sweep import check_sunset_still_used

    try:
        return int(check_sunset_still_used(db) or 0)
    except Exception:
        _logger.warning("usage sweep: the sunset still-used check did not run", exc_info=True)
        return 0


def _as_dict(value: Any) -> dict:
    """``purge_usage``'s JSONB result as a dict (psycopg2 decodes it; a string is parsed)."""
    if isinstance(value, str):
        value = json.loads(value)
    return value if isinstance(value, dict) else {}


def run_usage_sweep_with_settings(db: Any, settings: Any) -> Optional[UsageSweepResult]:
    """Run one tick configured from the application settings.

    Args:
        db: A dedicated database handle (see :func:`run_usage_sweep`).
        settings: The settings (``usage_finalize_grace_hours``, ``usage_sweep_batch_size``,
            ``usage_sweep_time_budget_seconds``).

    Returns:
        :func:`run_usage_sweep`'s result.
    """
    return run_usage_sweep(
        db,
        finalize_grace=timedelta(hours=float(settings.usage_finalize_grace_hours)),
        batch_size=int(settings.usage_sweep_batch_size),
        time_budget=timedelta(seconds=float(settings.usage_sweep_time_budget_seconds)),
    )


def main(argv: Optional[List[str]] = None, *, database: Any = None) -> int:
    """Run one sweep tick and print what it did as JSON.

    Args:
        argv: Command-line arguments; defaults to ``sys.argv[1:]``.
        database: The handle to sweep with; defaults to a new :class:`~app.database.Database`
            (imported lazily so ``--help`` needs no database). Closed afterwards only when this
            function opened it.

    Returns:
        ``0`` when the tick ran or another replica already holds the lock (``"skipped": true``).
    """
    from .config import settings

    parser = argparse.ArgumentParser(
        prog="python -m app.usage_sweep",
        description="Roll up, finalize and prune the usage index once (RDG-1.1).",
    )
    parser.add_argument(
        "--grace-hours",
        type=float,
        default=float(settings.usage_finalize_grace_hours),
        help="Hours after a UTC day ends before it is final (default: %(default)s)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=int(settings.usage_sweep_batch_size),
        help="Most rows one prune batch deletes per table (default: %(default)s)",
    )
    parser.add_argument(
        "--time-budget-seconds",
        type=float,
        default=float(settings.usage_sweep_time_budget_seconds),
        help="How long to keep repeating full prune batches (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    if args.grace_hours < 0:
        parser.error("--grace-hours must not be negative")
    if args.time_budget_seconds < 0:
        parser.error("--time-budget-seconds must not be negative")

    owned = database is None
    if owned:
        from .database import Database

        database = Database()
    try:
        result = run_usage_sweep(
            database,
            finalize_grace=timedelta(hours=args.grace_hours),
            batch_size=args.batch_size,
            time_budget=timedelta(seconds=args.time_budget_seconds),
        )
    finally:
        if owned:
            database.close()
    summary = {"skipped": True} if result is None else {"skipped": False, **asdict(result)}
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
