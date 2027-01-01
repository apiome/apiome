"""The test stack's backup history: ``scripts/test-stack/seed_backups.py`` (OPS-1.10, #8181).

What it writes must read as the backup tooling's own files do, or the Operations page shows nothing:
it is read back here with the reader REST uses (``app.backup_status.collect_backup_history``).

Run with: ``python3 -m unittest scripts/tests/test_seed_backups.py``.
"""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # A dataclass looks its module up by name while it is being defined.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


seed_backups = _load("seed_backups", ROOT / "scripts" / "test-stack" / "seed_backups.py")
backup_status = _load("backup_status", ROOT / "apiome-rest" / "src" / "app" / "backup_status.py")

#: Noon UTC on 24 December 2026: the night's backup has been taken.
NOON = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)


class SeedBackupsTest(unittest.TestCase):
    def _history(self, end: datetime) -> dict:
        with tempfile.TemporaryDirectory() as directory:
            seed_backups.write(Path(directory) / "backups", end)
            return backup_status.collect_backup_history(str(Path(directory) / "backups"), now=end)

    def test_thirty_nights_with_one_missed(self) -> None:
        history = self._history(NOON)
        self.assertEqual(history["status"], "ok")
        self.assertEqual(len(history["backups"]), 29)
        self.assertEqual(history["missed_nights"], ["2026-12-12"])
        newest = history["backups"][0]
        self.assertEqual(newest["created_at"], "2026-12-24T02:10:00+00:00")
        self.assertEqual(newest["kind"], "full")
        self.assertGreater(newest["size_bytes"], 20 * 1024**3)
        self.assertGreater(newest["duration_seconds"], 600)

    def test_the_last_practised_restore_is_nineteen_days_old(self) -> None:
        drill = self._history(NOON)["last_restore_drill"]
        self.assertEqual(drill["practised_at"], "2026-12-05T10:00:00+00:00")
        self.assertEqual(drill["result"], "pass")
        self.assertEqual(drill["backup_id"], "full-20261205T021000Z")

    def test_tonights_backup_is_not_written_before_its_time(self) -> None:
        early = NOON.replace(hour=1)
        history = self._history(early)
        self.assertEqual(history["backups"][0]["created_at"], "2026-12-23T02:10:00+00:00")
        # Today is not over: only the skipped night is missed.
        self.assertEqual(history["missed_nights"], ["2026-12-12"])

    def test_it_says_what_it_wrote(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "backups"
            self.assertEqual(seed_backups.main(["--dir", str(target), "--end", str(int(NOON.timestamp()))]), 0)
            self.assertEqual(len(list(target.glob("*.manifest.json"))), 29)
            self.assertEqual(len(list(target.glob("*.drill.json"))), 1)


if __name__ == "__main__":
    unittest.main()
