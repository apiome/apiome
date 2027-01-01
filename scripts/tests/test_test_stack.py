"""The seeded test stack: ``scripts/test-stack.sh`` and its database helper (REL-6, #8088).

What a unit test can check without starting anything: the script refuses what it must refuse
(production, neither Docker nor PostgreSQL, a bad option, a busy port) with one clear message and
before it creates any state, and the helper builds URLs and names safely. When
``APIOME_TEST_STACK_TEST_PG_URL`` names a PostgreSQL server, the helper's create / drop rules are
checked against it too: it reuses or drops only a database carrying its marker.

Run with: ``python3 -m unittest scripts/tests/test_test_stack.py``.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "test-stack.sh"
HELPER = ROOT / "scripts" / "test-stack" / "db.mjs"
NODE = shutil.which("node")

#: The tools the script's refusal paths use. Linked into a private PATH so a test controls
#: whether `docker` or `uv` exist, whatever the machine running it has.
TOOLS = ("bash", "dirname", "basename", "sed", "tr", "cat", "mkdir", "rm", "rmdir", "chmod", "sleep", "tail", "curl", "node")


class TestStackScriptTest(unittest.TestCase):
    """``scripts/test-stack.sh`` refuses early and clearly."""

    def setUp(self) -> None:
        self.bin = Path(tempfile.mkdtemp(prefix="test-stack-bin-"))
        self.addCleanup(shutil.rmtree, self.bin)
        for tool in TOOLS:
            found = shutil.which(tool)
            if found:
                (self.bin / tool).symlink_to(found)
        # A unique stack name, so no state of a real stack on this machine is read or written.
        self.name = f"unit-{uuid.uuid4().hex[:8]}"
        self.addCleanup(shutil.rmtree, ROOT / ".test-stack" / self.name, True)

    def stub(self, tool: str, exit_code: int = 0) -> None:
        """Put a `tool` on the private PATH that does nothing and exits with `exit_code`."""
        path = self.bin / tool
        path.write_text(f"#!/bin/sh\nexit {exit_code}\n")
        path.chmod(0o755)

    def run_script(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        """Run the script with only the private PATH and the given settings."""
        base = {"PATH": str(self.bin), "HOME": os.environ.get("HOME", "/tmp"), "APIOME_TEST_STACK_NAME": self.name}
        return subprocess.run(
            [str(SCRIPT), *args], cwd=ROOT, env={**base, **env}, capture_output=True, text=True, timeout=60
        )

    def assert_no_state(self) -> None:
        """A refused run leaves no state behind."""
        self.assertFalse((ROOT / ".test-stack" / self.name).exists())

    def test_script_is_valid_bash(self) -> None:
        result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_neither_docker_nor_postgres_stops_with_one_message(self) -> None:
        result = self.run_script("up")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Needs Docker or PostgreSQL, and found neither", result.stderr)
        self.assertIn("APIOME_TEST_STACK_PG_URL", result.stderr)
        self.assertEqual(result.stderr.count("\n"), 1, "one message, on one line")
        self.assert_no_state()

    def test_docker_installed_but_not_running(self) -> None:
        self.stub("docker", exit_code=1)
        result = self.run_script("up")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Docker is installed but not running", result.stderr)
        self.assert_no_state()

    def test_refuses_production(self) -> None:
        result = self.run_script("up", NODE_ENV="production", APIOME_TEST_STACK_PG_URL="postgresql://x@127.0.0.1:1/postgres")
        self.assertEqual(result.returncode, 1)
        self.assertIn("NODE_ENV=production", result.stderr)
        self.assertIn("development only", result.stderr)
        self.assert_no_state()

    def test_refuses_an_unknown_optional_service(self) -> None:
        result = self.run_script("up", "--with", "browse,redis")
        self.assertEqual(result.returncode, 1)
        self.assertIn('unknown service "redis"', result.stderr)

    def test_refuses_a_bad_stack_name(self) -> None:
        result = self.run_script("status", APIOME_TEST_STACK_NAME="Bad Name")
        self.assertEqual(result.returncode, 1)
        self.assertIn("APIOME_TEST_STACK_NAME", result.stderr)

    def test_refuses_a_bad_database_name(self) -> None:
        result = self.run_script("status", APIOME_TEST_STACK_DB_NAME="apiome; drop")
        self.assertEqual(result.returncode, 1)
        self.assertIn("APIOME_TEST_STACK_DB_NAME", result.stderr)

    def test_refuses_a_port_offset_that_is_not_a_number(self) -> None:
        result = self.run_script("status", APIOME_TEST_STACK_PORT_OFFSET="ten")
        self.assertEqual(result.returncode, 1)
        self.assertIn("APIOME_TEST_STACK_PORT_OFFSET must be a whole number", result.stderr)

    @unittest.skipUnless(NODE, "needs node")
    def test_refuses_a_busy_port_before_creating_anything(self) -> None:
        if any((ROOT / ".test-stack").glob("*/ui.pid")):
            self.skipTest("a test stack runs from this checkout; up refuses a second one before the port check")
        self.stub("uv")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            result = self.run_script(
                "up",
                APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres",
                APIOME_TEST_STACK_UI_PORT=str(port),
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"port {port} is in use", result.stderr)
        self.assertIn("APIOME_TEST_STACK_UI_PORT", result.stderr)
        self.assert_no_state()

    def test_metrics_without_its_binary_or_docker_stops_before_creating_anything(self) -> None:
        result = self.run_script(
            "up", "--with", "metrics", APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres"
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("--with metrics needs VictoriaMetrics", result.stderr)
        self.assertIn("VICTORIA_METRICS_BIN", result.stderr)
        self.assertEqual(result.stderr.count("\n"), 1, "one message, on one line")
        self.assert_no_state()

    def test_refuses_a_metrics_binary_that_cannot_be_run(self) -> None:
        result = self.run_script(
            "up",
            "--with=browse,metrics",
            APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres",
            VICTORIA_METRICS_BIN="/nonexistent/victoria-metrics-prod",
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("VICTORIA_METRICS_BIN", result.stderr)
        self.assertIn("not a program that can be run", result.stderr)
        self.assert_no_state()

    def test_refuses_metrics_days_out_of_range(self) -> None:
        for days in ("0", "61", "many"):
            result = self.run_script("status", APIOME_TEST_STACK_METRICS_DAYS=days)
            self.assertEqual(result.returncode, 1)
            self.assertIn("APIOME_TEST_STACK_METRICS_DAYS must be", result.stderr)

    @unittest.skipUnless(NODE, "needs node")
    def test_metrics_port_is_checked_before_creating_anything(self) -> None:
        if any((ROOT / ".test-stack").glob("*/ui.pid")):
            self.skipTest("a test stack runs from this checkout; up refuses a second one before the port check")
        self.stub("uv")
        self.stub("victoria-metrics-prod")
        # The metrics database's own, and the one PostgreSQL's numbers are read from.
        for setting in ("APIOME_TEST_STACK_METRICS_PORT", "APIOME_TEST_STACK_PG_METRICS_PORT"):
            with self.subTest(setting), socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                result = self.run_script(
                    "up",
                    "--with",
                    "metrics",
                    APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres",
                    **{setting: str(port)},
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"port {port} is in use", result.stderr)
                self.assertIn(setting, result.stderr)
                self.assert_no_state()

    @unittest.skipUnless(NODE, "needs node")
    def test_each_services_metrics_port_is_checked_when_the_service_runs(self) -> None:
        if any((ROOT / ".test-stack").glob("*/ui.pid")):
            self.skipTest("a test stack runs from this checkout; up refuses a second one before the port check")
        self.stub("uv")
        self.stub("victoria-metrics-prod")
        for service, options in (("UI", "metrics"), *((s, f"metrics,{s.lower()}") for s in ("BROWSE", "MCP", "MOCK"))):
            setting = f"APIOME_TEST_STACK_{service}_METRICS_PORT"
            with self.subTest(setting), socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                result = self.run_script(
                    "up",
                    "--with",
                    options,
                    APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres",
                    **{setting: str(port)},
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"port {port} is in use", result.stderr)
                self.assertIn(setting, result.stderr)
                self.assert_no_state()

    @unittest.skipUnless(NODE, "needs node")
    def test_the_worker_and_the_schedulers_ports_are_checked_before_creating_anything(self) -> None:
        if any((ROOT / ".test-stack").glob("*/ui.pid")):
            self.skipTest("a test stack runs from this checkout; up refuses a second one before the port check")
        self.stub("uv")
        for setting in ("APIOME_TEST_STACK_WORKER_PORT", "APIOME_TEST_STACK_SCHEDULER_PORT"):
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                result = self.run_script(
                    "up",
                    "--with",
                    "worker",
                    APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres",
                    **{setting: str(port)},
                )
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"port {port} is in use", result.stderr)
            self.assertIn(setting, result.stderr)
            self.assert_no_state()

    def test_a_services_metrics_port_is_given_only_with_metrics(self) -> None:
        source = SCRIPT.read_text()
        function = source[source.index("metrics_port() {") :].split("\n}\n")[0] + "\n}\n"
        for options, expected in (("browse,metrics", "<9466>"), ("browse,mcp", "<>"), ("", "<>")):
            result = subprocess.run(
                ["bash", "-c", f'{function}WITH="$1"; printf "<%s>" "$(metrics_port 9466)"', "test", options],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(result.stdout, expected, options)

    def test_status_names_the_worker_and_the_scheduler(self) -> None:
        state = ROOT / ".test-stack" / self.name
        state.mkdir(parents=True)
        (state / "stack.env").write_text("BACKEND=postgres\nDB_NAME=x\nWITH=worker\nWORKER_PORT=1\nSCHEDULER_PORT=1\n")
        result = self.run_script("status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("  worker: stopped", result.stdout)
        self.assertIn("  scheduler: stopped", result.stdout)

    def test_the_probe_needs_the_metrics_database(self) -> None:
        result = self.run_script("up", "--with", "probe", APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres")
        self.assertEqual(result.returncode, 1)
        self.assertIn("--with probe needs metrics too", result.stderr)
        self.assert_no_state()

    def test_the_probe_asks_only_the_services_that_run_each_through_a_port_of_the_proxy(self) -> None:
        source = SCRIPT.read_text()
        function = source[source.index("probe_addresses() {") :].split("\n}\n")[0] + "\n}\n"
        ports = "PROBE_PORT=3900 UI_PORT=3000 BROWSE_PORT=3001 REST_PORT=8000 MCP_PORT=8765 MOCK_PORT=8775"
        for options, expected in (
            ("metrics,probe", "app 3900 3000 /login\napi 3902 8000 /livez\n"),
            (
                "browse,mock,mcp,metrics,probe",
                "app 3900 3000 /login\nbrowse 3901 3001 /\napi 3902 8000 /livez\nmcp 3903 8765 /health\nmock 3904 8775 /health\n",
            ),
        ):
            result = subprocess.run(
                ["bash", "-c", f'{function}{ports}; WITH="$1"; probe_addresses', "test", options],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(result.stdout, expected, options)

    @unittest.skipUnless(NODE, "needs node")
    def test_each_port_of_the_stand_in_proxy_is_checked_before_creating_anything(self) -> None:
        if any((ROOT / ".test-stack").glob("*/ui.pid")):
            self.skipTest("a test stack runs from this checkout; up refuses a second one before the port check")
        self.stub("uv")
        self.stub("victoria-metrics-prod")
        # The first port is the app's, the third the API's: both are always asked.
        for offset in (0, 2):
            with self.subTest(offset), socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                result = self.run_script(
                    "up",
                    "--with",
                    "metrics,probe",
                    APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres",
                    APIOME_TEST_STACK_PROBE_PORT=str(port - offset),
                )
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"port {port} is in use", result.stderr)
                self.assertIn("APIOME_TEST_STACK_PROBE_PORT", result.stderr)
                self.assert_no_state()

    def test_status_names_the_proxy_and_the_probe(self) -> None:
        state = ROOT / ".test-stack" / self.name
        state.mkdir(parents=True)
        (state / "stack.env").write_text("BACKEND=postgres\nDB_NAME=x\nWITH=metrics,probe\nPROBE_PORT=1\nMETRICS_PORT=1\n")
        result = self.run_script("status")
        self.assertEqual(result.returncode, 1)
        self.assertIn("  proxy: stopped", result.stdout)
        self.assertIn("  probe: stopped", result.stdout)

    @unittest.skipUnless(NODE, "needs node")
    def test_names_uv_when_it_is_missing(self) -> None:
        result = self.run_script("up", APIOME_TEST_STACK_PG_URL="postgresql://postgres@127.0.0.1:1/postgres")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Needs uv", result.stderr)
        self.assert_no_state()

    def test_status_of_a_stack_that_is_not_up(self) -> None:
        result = self.run_script("status")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f'Stack "{self.name}" is not up.', result.stdout)

    def test_down_with_nothing_to_take_down(self) -> None:
        result = self.run_script("down")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Nothing to take down", result.stdout)

    def test_unknown_command_prints_usage(self) -> None:
        result = self.run_script("start")
        self.assertEqual(result.returncode, 2)
        self.assertIn('unknown command "start"', result.stderr)
        self.assertIn("scripts/test-stack.sh up", result.stderr)

    def test_help(self) -> None:
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("scripts/test-stack.sh down", result.stdout)


@unittest.skipUnless(NODE, "needs node")
class DatabaseHelperTest(unittest.TestCase):
    """``scripts/test-stack/db.mjs``: URLs and names (no server needed)."""

    def helper(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([NODE, str(HELPER), *args], capture_output=True, text=True, timeout=60)

    def test_url_names_the_scratch_database_on_the_same_server(self) -> None:
        result = self.helper("url", "postgresql://me@db.local:5433/postgres?sslmode=disable", "apiome_test_stack_a")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "postgresql://me@db.local:5433/apiome_test_stack_a?sslmode=disable")

    def test_url_refuses_a_name_that_is_not_a_plain_identifier(self) -> None:
        for bad in ("Apiome", "a-b", 'x"; DROP DATABASE postgres; --', "", "a" * 64):
            result = self.helper("url", "postgresql://postgres@localhost/postgres", bad)
            self.assertEqual(result.returncode, 1, bad)
            self.assertIn("not a usable database name", result.stderr)

    def test_url_refuses_a_url_that_is_not_postgres(self) -> None:
        result = self.helper("url", "mysql://root@localhost/db", "apiome_test_stack_a")
        self.assertEqual(result.returncode, 1)
        self.assertIn("must start with postgresql://", result.stderr)

    def test_bad_usage(self) -> None:
        result = self.helper("create", "postgresql://postgres@localhost/postgres")
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)


PG_URL = os.environ.get("APIOME_TEST_STACK_TEST_PG_URL", "")


@unittest.skipUnless(NODE and PG_URL, "set APIOME_TEST_STACK_TEST_PG_URL to a PostgreSQL server to run")
class DatabaseHelperServerTest(unittest.TestCase):
    """``db.mjs`` against a real server: it only reuses or drops a database it marked."""

    def helper(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([NODE, str(HELPER), *args], capture_output=True, text=True, timeout=60)

    def test_create_reuse_and_drop_only_its_own_database(self) -> None:
        name = f"apiome_test_stack_unit_{uuid.uuid4().hex[:8]}"
        marker = f"apiome-test-stack:unit-{name}"
        self.addCleanup(self.helper, "drop", PG_URL, name, marker)

        created = self.helper("create", PG_URL, name, marker)
        self.assertEqual(created.returncode, 0, created.stderr)
        self.assertIn(f"created database {name}", created.stdout)

        reused = self.helper("create", PG_URL, name, marker)
        self.assertIn("reusing database", reused.stdout)

        other = self.helper("create", PG_URL, name, "apiome-test-stack:someone-else")
        self.assertEqual(other.returncode, 1)
        self.assertIn("did not create it", other.stderr)
        refused = self.helper("drop", PG_URL, name, "apiome-test-stack:someone-else")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("left alone", refused.stderr)

        dropped = self.helper("drop", PG_URL, name, marker)
        self.assertEqual(dropped.returncode, 0, dropped.stderr)
        self.assertIn(f"dropped database {name}", dropped.stdout)
        self.assertIn("already gone", self.helper("drop", PG_URL, name, marker).stdout)

    def test_never_touches_a_database_it_did_not_create(self) -> None:
        # `postgres` exists on every server and carries no marker.
        self.assertEqual(self.helper("create", PG_URL, "postgres", "apiome-test-stack:x").returncode, 1)
        self.assertEqual(self.helper("drop", PG_URL, "postgres", "apiome-test-stack:x").returncode, 1)


if __name__ == "__main__":
    unittest.main()
