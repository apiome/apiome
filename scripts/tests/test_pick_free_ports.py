"""Tests for scripts/pick_free_ports.py (REL-13, #8103).

Run: python3 -m unittest scripts/tests/test_pick_free_ports.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import socket
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "pick_free_ports.py"
_spec = importlib.util.spec_from_file_location("pick_free_ports", _PATH)
assert _spec is not None and _spec.loader is not None
pfp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pfp)


class PickFreePortsTest(unittest.TestCase):
    def test_one_distinct_port_per_name_in_order(self) -> None:
        names = [
            "POSTGRES_PUBLISH_PORT",
            "APIOME_REST_HTTP_PORT",
            "MINIO_API_PUBLISH_PORT",
            "MINIO_CONSOLE_PUBLISH_PORT",
        ]
        ports = pfp.pick_free_ports(names)
        self.assertEqual(list(ports), names)
        self.assertEqual(len(set(ports.values())), len(names))
        for port in ports.values():
            self.assertTrue(1024 <= port <= 65535)

    def test_ports_are_free_once_returned(self) -> None:
        port = pfp.pick_free_ports(["A_PORT"])["A_PORT"]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("", port))  # raises if the picker still held it

    def test_rejects_bad_names(self) -> None:
        for names in ([], ["lower_case"], ["1PORT"], ["A=B"], ["SAME", "SAME"]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                pfp.pick_free_ports(names)

    def test_main_prints_env_lines(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pfp.main(["X_PORT", "Y_PORT"]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual([line.split("=")[0] for line in lines], ["X_PORT", "Y_PORT"])
        self.assertTrue(all(line.split("=")[1].isdigit() for line in lines))

    def test_main_usage_error_exits_2(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(pfp.main([]), 2)
        self.assertIn("pick_free_ports:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
