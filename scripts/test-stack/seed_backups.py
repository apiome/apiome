#!/usr/bin/env python3
"""Write the test stack's backup history: 30 nights of manifests and one practised restore (OPS-1.10, #8181).

The Operations page reads the backup directory (``APIOME_BACKUP_DIR``), not a database: the nights it
draws, the ones it marks as missed and the last practised restore all come from the ``*.manifest.json``
and ``*.drill.json`` files the backup tooling leaves there (``apiome-db/src/backup``). A stack that never
took a backup has none, so this writes the same files with nothing behind them: no dump, only the
metadata the page reads.

What it writes, counted back from ``--end`` (default now):

* a full backup at 02:10 UTC on each of the last 30 days that has reached that time, growing from
  about 20 GB to about 26 GB;
* no backup 12 nights ago: the page marks that night as missed;
* a restore practised 19 days ago, which passed.

Standard library only. Run it with any Python 3.9 or later::

    python3 scripts/test-stack/seed_backups.py --dir .test-stack/default/backups
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import List, Optional, Sequence

#: How many nights of history, today included.
NIGHTS = 30
#: How many nights ago the skipped backup is.
MISSED_NIGHTS_AGO = 12
#: How many days ago the restore was practised.
RESTORE_DAYS_AGO = 19
#: When the nightly backup runs, UTC.
BACKUP_TIME = time(2, 10, tzinfo=timezone.utc)
GIB = 1024**3


def backup_id(day: datetime) -> str:
    """The id of the full backup taken on ``day``, as the backup tooling names one."""
    return f"full-{day:%Y%m%dT%H%M%SZ}"


def manifests(end: datetime) -> List[dict]:
    """The manifests of the nights before ``end``, oldest first; the skipped night has none."""
    out = []
    for ago in range(NIGHTS - 1, -1, -1):
        taken = datetime.combine(end.date() - timedelta(days=ago), BACKUP_TIME)
        if ago == MISSED_NIGHTS_AGO or taken > end:
            continue
        night = NIGHTS - 1 - ago
        gigabytes = 20 + night * 0.21 + (night * 7 % 5) * 0.11
        out.append(
            {
                "id": backup_id(taken),
                "kind": "full",
                "createdAt": taken.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                "sizeBytes": round(gigabytes * GIB),
                "durationSeconds": round((6 + gigabytes / 4) * 60),
                "encrypted": True,
            }
        )
    return out


def restore_drill(end: datetime) -> dict:
    """The record of the last practised restore: of the backup taken that morning, and it passed."""
    day = end.date() - timedelta(days=RESTORE_DAYS_AGO)
    return {
        "backupId": backup_id(datetime.combine(day, BACKUP_TIME)),
        "kind": "full",
        "practisedAt": datetime.combine(day, time(10, 0, tzinfo=timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "result": "pass",
    }


def write(directory: Path, end: datetime) -> int:
    """Write the history into ``directory`` (created when missing). Returns how many backups it holds."""
    directory.mkdir(parents=True, exist_ok=True)
    written = manifests(end)
    for manifest in written:
        path = directory / f"{manifest['id']}.manifest.json"
        path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    drill = restore_drill(end)
    (directory / f"{drill['backupId']}.drill.json").write_text(json.dumps(drill, indent=2) + "\n", encoding="utf-8")
    return len(written)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--dir", required=True, type=Path, help="the backup directory to write into")
    parser.add_argument(
        "--end", type=int, default=None, help="the time to count back from, in epoch seconds (default now)"
    )
    args = parser.parse_args(argv)
    end: Optional[datetime] = None if args.end is None else datetime.fromtimestamp(args.end, tz=timezone.utc)
    count = write(args.dir, end or datetime.now(timezone.utc))
    print(f"{count} backups, one night missed, one practised restore in {args.dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
