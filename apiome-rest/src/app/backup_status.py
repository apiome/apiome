"""Backup status surfacing for the ops dashboard (RC1-3.2 over RC1-1.3, #3617/#3613).

The apiome-db backup tooling writes, for every backup artifact, a plaintext ``*.manifest.json``
sidecar (see ``apiome-db/src/backup/manifest.ts``). The manifest is *always* unencrypted and
contains only metadata — scope, creation time, size, checksum — so an operator (or this service) can
report backup health without holding the encryption key.

This module scans the configured backup directory for those manifests and summarizes them into the
shape the ops dashboard needs: the latest backup overall and per scope, its age, and whether it is
stale relative to the configured RPO guard. It is deliberately read-only and tolerant: a missing or
unreadable directory yields a clear "unconfigured"/"unavailable" status rather than an exception, so
surfacing backup health can never take the API down.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Manifests are written with this suffix by the backup engine.
_MANIFEST_SUFFIX = ".manifest.json"


@dataclass
class BackupManifestSummary:
    """The fields of a backup manifest the ops dashboard cares about."""

    id: str
    kind: str  # "full" | "tenant" | "project"
    tenant: Optional[str]
    project: Optional[str]
    created_at: str
    size_bytes: int
    encrypted: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "tenant": self.tenant,
            "project": self.project,
            "created_at": self.created_at,
            "size_bytes": self.size_bytes,
            "encrypted": self.encrypted,
        }


def _parse_created_at(value: str) -> Optional[datetime]:
    """Parse a manifest ``createdAt`` ISO-8601 timestamp into an aware UTC datetime, or None."""
    if not value:
        return None
    try:
        # Manifests use ISO-8601 UTC; accept a trailing "Z" which fromisoformat rejects pre-3.11.
        normalized = value.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _load_manifest(path: Path) -> Optional[BackupManifestSummary]:
    """Load and minimally validate one manifest file; return None if it is unusable."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    created_at = raw.get("createdAt")
    backup_id = raw.get("id")
    kind = raw.get("kind")
    if not isinstance(backup_id, str) or not isinstance(created_at, str) or kind not in (
        "full",
        "tenant",
        "project",
    ):
        return None
    size = raw.get("sizeBytes")
    return BackupManifestSummary(
        id=backup_id,
        kind=kind,
        tenant=raw.get("tenant") if isinstance(raw.get("tenant"), str) else None,
        project=raw.get("project") if isinstance(raw.get("project"), str) else None,
        created_at=created_at,
        size_bytes=size if isinstance(size, int) else 0,
        encrypted=bool(raw.get("encrypted")),
    )


def collect_backup_status(
    backup_dir: Optional[str],
    *,
    stale_after_hours: int,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Summarize backup health from manifests under ``backup_dir``.

    Args:
        backup_dir: Directory the backup tooling writes manifests to. ``None`` when unset.
        stale_after_hours: Age threshold above which the latest backup is flagged ``stale``.
        now: Reference "current" time (injectable for tests); defaults to ``datetime.now(UTC)``.

    Returns:
        A JSON-serializable dict with a top-level ``status`` of:
          * ``"unconfigured"`` — no backup directory configured;
          * ``"unavailable"`` — directory configured but missing/unreadable;
          * ``"empty"`` — directory present but no valid manifests found;
          * ``"ok"`` / ``"stale"`` — at least one backup, fresh or older than the RPO guard.
        Plus ``backup_count``, ``latest`` (newest manifest), ``latest_by_kind``, and
        ``latest_age_seconds``.
    """
    reference = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)

    if not backup_dir:
        return {
            "status": "unconfigured",
            "message": "No backup directory configured (set APIOME_BACKUP_DIR).",
            "backup_count": 0,
            "latest": None,
            "latest_by_kind": {},
            "latest_age_seconds": None,
            "stale_after_hours": stale_after_hours,
        }

    directory = Path(backup_dir)
    if not directory.is_dir():
        return {
            "status": "unavailable",
            "message": f"Backup directory does not exist or is not readable: {backup_dir}",
            "backup_count": 0,
            "latest": None,
            "latest_by_kind": {},
            "latest_age_seconds": None,
            "stale_after_hours": stale_after_hours,
        }

    summaries: List[BackupManifestSummary] = []
    try:
        manifest_paths = sorted(directory.glob(f"*{_MANIFEST_SUFFIX}"))
    except OSError:
        manifest_paths = []
    for path in manifest_paths:
        summary = _load_manifest(path)
        if summary is not None:
            summaries.append(summary)

    if not summaries:
        return {
            "status": "empty",
            "message": "Backup directory contains no readable manifests.",
            "backup_count": 0,
            "latest": None,
            "latest_by_kind": {},
            "latest_age_seconds": None,
            "stale_after_hours": stale_after_hours,
        }

    # Sort by parsed creation time (newest first); manifests with unparseable timestamps sort last.
    def _sort_key(s: BackupManifestSummary) -> datetime:
        parsed = _parse_created_at(s.created_at)
        return parsed or datetime.min.replace(tzinfo=timezone.utc)

    summaries.sort(key=_sort_key, reverse=True)
    latest = summaries[0]

    latest_by_kind: Dict[str, Dict[str, Any]] = {}
    for summary in summaries:
        if summary.kind not in latest_by_kind:
            latest_by_kind[summary.kind] = summary.to_dict()

    latest_dt = _parse_created_at(latest.created_at)
    if latest_dt is None:
        age_seconds: Optional[float] = None
        status = "ok"
    else:
        age_seconds = max(0.0, (reference - latest_dt).total_seconds())
        status = "stale" if age_seconds > stale_after_hours * 3600 else "ok"

    return {
        "status": status,
        "message": "Latest backup is within the freshness window."
        if status == "ok"
        else f"Latest backup is older than the {stale_after_hours}h freshness window.",
        "backup_count": len(summaries),
        "latest": latest.to_dict(),
        "latest_by_kind": latest_by_kind,
        "latest_age_seconds": round(age_seconds, 1) if age_seconds is not None else None,
        "stale_after_hours": stale_after_hours,
    }


# ---------------------------------------------------------------------------
# Backup history (OPS-1.5, #8176)
# ---------------------------------------------------------------------------

_DRILL_SUFFIX = ".drill.json"

#: How many days back the history looks by default, and at most.
DEFAULT_HISTORY_DAYS = 30
MAX_HISTORY_DAYS = 366


def _read_json_object(path: Path) -> Optional[Dict[str, Any]]:
    """Read a JSON object from ``path``; None when it cannot be read or is not an object."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def collect_backup_history(
    backup_dir: Optional[str],
    *,
    days: int = DEFAULT_HISTORY_DAYS,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """The backups of the last ``days`` days from their manifests, the nights missed and the last practised restore.

    A **night** is a UTC calendar day. It is *missed* when it is over (today never is), it falls
    after the first backup the directory holds (history starts when backups do), and no ``full``
    backup was taken on it.

    Args:
        backup_dir: The directory the backup tooling writes to; ``None`` when unset.
        days: How many days back to look (1 to :data:`MAX_HISTORY_DAYS`).
        now: The reference time (tests).

    Returns:
        ``{"status", "days", "backups", "missed_nights", "last_restore_drill"}``. ``status`` is
        ``unconfigured``, ``unavailable`` or ``ok``. Each backup has ``id``, ``kind``,
        ``created_at``, ``size_bytes`` and ``duration_seconds`` (None for a backup older than the
        field). ``last_restore_drill`` is ``{"backup_id", "practised_at", "result"}`` or None.
        Reads only; an unreadable file is skipped.
    """
    reference = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    window = max(1, min(int(days), MAX_HISTORY_DAYS))
    empty: Dict[str, Any] = {
        "days": window,
        "backups": [],
        "missed_nights": [],
        "last_restore_drill": None,
    }
    if not backup_dir:
        return {"status": "unconfigured", **empty}
    directory = Path(backup_dir)
    if not directory.is_dir():
        return {"status": "unavailable", **empty}

    try:
        manifest_paths = sorted(directory.glob(f"*{_MANIFEST_SUFFIX}"))
        drill_paths = sorted(directory.glob(f"*{_DRILL_SUFFIX}"))
    except OSError:
        return {"status": "unavailable", **empty}

    taken: List[Dict[str, Any]] = []
    for path in manifest_paths:
        summary = _load_manifest(path)
        created = _parse_created_at(summary.created_at) if summary else None
        if summary is None or created is None:
            continue
        raw = _read_json_object(path) or {}
        duration = raw.get("durationSeconds")
        taken.append(
            {
                "id": summary.id,
                "kind": summary.kind,
                "created_at": created.isoformat(),
                "size_bytes": summary.size_bytes,
                "duration_seconds": duration if isinstance(duration, (int, float)) else None,
                "_created": created,
            }
        )
    taken.sort(key=lambda b: b["_created"], reverse=True)

    first_night = min((b["_created"].date() for b in taken), default=None)
    full_nights = {b["_created"].date() for b in taken if b["kind"] == "full"}
    today = reference.date()
    missed: List[str] = []
    if first_night is not None:
        for offset in range(window, 0, -1):
            night = today - timedelta(days=offset)
            if night > first_night and night not in full_nights:
                missed.append(night.isoformat())

    since = reference - timedelta(days=window)
    backups = [
        {k: v for k, v in b.items() if k != "_created"} for b in taken if b["_created"] >= since
    ]

    last_drill: Optional[Dict[str, Any]] = None
    for path in drill_paths:
        raw = _read_json_object(path)
        practised = _parse_created_at(raw.get("practisedAt", "")) if raw else None
        if raw is None or practised is None:
            continue
        if last_drill is None or practised > last_drill["_at"]:
            last_drill = {
                "backup_id": raw.get("backupId") if isinstance(raw.get("backupId"), str) else None,
                "practised_at": practised.isoformat(),
                "result": raw.get("result") if isinstance(raw.get("result"), str) else None,
                "_at": practised,
            }
    if last_drill is not None:
        last_drill.pop("_at")

    return {
        "status": "ok",
        "days": window,
        "backups": backups,
        "missed_nights": missed,
        "last_restore_drill": last_drill,
    }
