"""A container that restarts, and one the kernel kills for memory, are each counted once (OPS-1.13, #8186).

Two kinds of test, both with the queries the monitor API holds (``apiome-rest/src/app/monitor_panels.py``) and the
real VictoriaMetrics. The first writes what cAdvisor says over some days: a restart, a deploy, an upgrade, a kill.
The second runs the real cAdvisor, as docker-compose.prod.yml has it, beside a container that takes more memory
than its limit, and reads through the real scrape file what the dashboard would say. Standard library only.

    VICTORIA_METRICS_BIN=/path/to/victoria-metrics-prod python3 -m unittest deploy/tests/test_container_kills.py

Without a ``victoria-metrics-prod`` both are skipped, and without Docker the second is. CI sets
``VICTORIA_METRICS_REQUIRED=1`` and ``DOCKER_REQUIRED=1``, which make that an error.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRAPE = ROOT / "deploy" / "metrics" / "scrape.yml"
PANELS = ROOT / "apiome-rest" / "src" / "app" / "monitor_panels.py"
VM = os.environ.get("VICTORIA_METRICS_BIN") or shutil.which("victoria-metrics-prod")
VM_REQUIRED = os.environ.get("VICTORIA_METRICS_REQUIRED") == "1"
DOCKER_REQUIRED = os.environ.get("DOCKER_REQUIRED") == "1"


def docker_answers() -> bool:
    """Whether a Docker daemon can be used."""
    return bool(shutil.which("docker")) and subprocess.run(["docker", "info"], capture_output=True).returncode == 0


def held_queries() -> dict[str, str]:
    """The queries of the monitor API, by the name of their constant."""
    return {
        node.targets[0].id: node.value.value
        for node in ast.parse(PANELS.read_text()).body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id.startswith("Q_")
        and isinstance(node.value, ast.Constant)
    }


class Database:
    """A VictoriaMetrics of the test's own.

    Args:
        case: The test, which stops it at its end.
        scrape: Its scrape file; none collects nothing.
    """

    def __init__(self, case: unittest.TestCase, scrape: str = "") -> None:
        home = tempfile.TemporaryDirectory()
        case.addCleanup(home.cleanup)
        config = Path(home.name) / "scrape.yml"
        config.write_text(scrape or "scrape_configs: []\n")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.url = f"http://127.0.0.1:{probe.getsockname()[1]}"
        process = subprocess.Popen(
            [VM, f"-storageDataPath={home.name}/data", f"-promscrape.config={config}", "-retentionPeriod=60d",
             f"-httpListenAddr={self.url[7:]}", "-storage.minFreeDiskSpaceBytes=1MB", "-loggerLevel=ERROR",
             "-search.latencyOffset=1s"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        case.addCleanup(process.wait, 30)
        case.addCleanup(process.terminate)
        deadline = time.monotonic() + 30
        while True:
            try:
                urllib.request.urlopen(f"{self.url}/health", timeout=2).close()
                return
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    def write(self, metric: str, points: list[tuple[int, float]], /, **labels: str) -> None:
        """Import one series: ``(epoch second, value)`` each."""
        line = {"metric": {"__name__": metric, "job": "cadvisor", **labels},
                "values": [value for _, value in points], "timestamps": [at * 1000 for at, _ in points]}
        urllib.request.urlopen(f"{self.url}/api/v1/import", data=json.dumps(line).encode(), timeout=10).close()

    def ask(self, query: str, at: int) -> dict[str, float]:
        """An instant query's answers by service."""
        asked = urllib.parse.urlencode({"query": query, "time": at, "nocache": 1})
        body = json.load(urllib.request.urlopen(f"{self.url}/api/v1/query?{asked}", timeout=10))
        return {one["metric"].get("service", ""): float(one["value"][1]) for one in body["data"]["result"]}


@unittest.skipIf(not VM and not VM_REQUIRED, "no victoria-metrics-prod")
class Counted(unittest.TestCase):
    """What the two queries make of a week of readings."""

    def test_restarts_and_kills_are_told_from_deploys(self) -> None:
        self.assertTrue(VM, "VICTORIA_METRICS_REQUIRED=1 but no victoria-metrics-prod found")
        database, queries = Database(self), held_queries()
        end = int(time.time()) // 60 * 60
        times = range(end - 9 * 86400, end + 1, 600)
        day = [end - 86400 * n for n in range(10)]

        def write(service: str, made: list[int], started_again: list[int], killed: list[int] = [], upgraded: int = 0) -> None:
            """A container's readings: when it was made, started again, killed, and got another version."""
            labels = {"project": "apiome", "service": service, "name": f"apiome-{service}-1"}

            def newest(moments: list[int], at: int) -> int:
                return max([moment for moment in moments if moment <= at], default=end - 40 * 86400)

            for old in (True, False) if upgraded else (False,):
                version = {"version": "1" if old else "2"}
                seen = [t for t in times if not upgraded or (t < upgraded) == old]
                database.write("container_creation_time_seconds", [(t, newest(made, t)) for t in seen], **labels, **version)
                both = made + started_again
                database.write("container_start_time_seconds", [(t, newest(both, t)) for t in seen], **labels, **version)
            # The count is of one container: a new one begins at 0.
            kills = [(t, sum(1 for at in killed if newest(made, t) <= at <= t)) for t in times]
            database.write("container_oom_events_total", kills, **labels)

        write("quiet", [], [])
        write("deployed", [day[5], day[2], day[1]], [])
        write("upgraded", [day[3]], [], upgraded=day[3])
        write("restarted", [day[3]], [day[5], day[2] + 600])
        write("killed", [], [day[2]], [day[2]])
        write("killed-then-deployed", [day[1]], [day[2]], [day[2]])
        write("long-ago", [], [day[8]], [day[8]])
        urllib.request.urlopen(f"{database.url}/internal/force_flush", data=b"", timeout=10).close()

        self.assertEqual(
            database.ask(queries["Q_CONTAINER_RESTARTS"], end),
            {"quiet": 0, "deployed": 0, "upgraded": 0, "restarted": 2, "killed": 1, "killed-then-deployed": 1, "long-ago": 0},
        )
        self.assertEqual(
            database.ask(queries["Q_CONTAINER_OOM_KILLS"], end),
            {"quiet": 0, "deployed": 0, "upgraded": 0, "restarted": 0, "killed": 1, "killed-then-deployed": 1, "long-ago": 0},
        )


@unittest.skipIf(not (VM and docker_answers()) and not DOCKER_REQUIRED, "no Docker or no victoria-metrics-prod")
class KilledForMemory(unittest.TestCase):
    """The real kernel, Docker, cAdvisor, scrape file, metrics database and queries."""

    PROJECT = "apiome-kills-test"
    #: Waits until told, then takes memory until the kernel stops it: once. Started again, it only waits.
    VICTIM = (
        "import os, time\n"
        "while not os.path.exists('/tmp/go'): time.sleep(0.2)\n"
        "if not os.path.exists('/tmp/done'):\n"
        "    open('/tmp/done', 'w').close()\n"
        "    held = []\n"
        "    while True: held.append(bytearray(b'x' * 4_000_000))\n"
        "time.sleep(3600)\n"
    )

    def docker(self, *arguments: str) -> str:
        """Run Docker; a failure shows what it said."""
        done = subprocess.run(["docker", *arguments], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(done.returncode, 0, f"docker {' '.join(arguments)}: {done.stderr[-2000:]}")
        return done.stdout.strip()

    def start_cadvisor(self) -> str:
        """Start the collector as production's Compose file has it, and return its address."""
        env = Path(self.home) / "env"
        example = (ROOT / "docker-compose.prod.env.example").read_text()
        env.write_text(re.sub(r"(?m)^([A-Z_]+)=$", r"\1=test", example))
        compose = ("compose", "-p", self.PROJECT, "--env-file", str(env),
                   "-f", "docker-compose.yml", "-f", "docker-compose.prod.yml")
        self.addCleanup(subprocess.run, ["docker", *compose, "down"], cwd=ROOT, capture_output=True)
        self.docker(*compose, "up", "-d", "--no-deps", "cadvisor")
        container = self.docker(*compose, "ps", "-q", "cadvisor")
        address = "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}"
        return f"{self.docker('inspect', '-f', address, container)}:8080"

    def wait_for(self, what: str, found: object, seconds: int = 90) -> None:
        """Wait until ``found()`` is true."""
        deadline = time.monotonic() + seconds
        while not found():
            self.assertLess(time.monotonic(), deadline, f"waited {seconds} s for {what}")
            time.sleep(1)

    def test_one_kill_is_one_kill_and_one_restart(self) -> None:
        self.assertTrue(VM and docker_answers(), "DOCKER_REQUIRED=1 but no Docker, or no victoria-metrics-prod")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        address = self.start_cadvisor()
        job = next(part for part in re.split(r"(?m)^(?=  - job_name: )", SCRAPE.read_text()) if "job_name: cadvisor\n" in part)
        job = job.replace("cadvisor:8080", address)
        database = Database(self, f"global:\n  scrape_interval: 5s\n  scrape_timeout: 4s\nscrape_configs:\n{job}")
        name = f"{self.PROJECT}-victim-1"
        self.addCleanup(subprocess.run, ["docker", "rm", "-f", name], capture_output=True)
        self.docker(
            "run", "-d", "--name", name, "--memory", "64m", "--memory-swap", "64m", "--restart", "unless-stopped",
            "--label", f"com.docker.compose.project={self.PROJECT}", "--label", "com.docker.compose.service=victim",
            "python:3.12-alpine", "python3", "-c", self.VICTIM,
        )
        queries = held_queries()

        def said(query: str) -> float | None:
            return database.ask(queries[query], int(time.time())).get("victim")

        self.wait_for("a first reading", lambda: said("Q_CONTAINER_OOM_KILLS") == 0 and said("Q_CONTAINER_RESTARTS") == 0)
        time.sleep(11)  # two more readings of the calm container
        self.docker("exec", name, "touch", "/tmp/go")
        self.wait_for("Docker to start it again", lambda: self.docker("inspect", "-f", "{{.RestartCount}}", name) == "1")
        self.wait_for("the restart", lambda: said("Q_CONTAINER_RESTARTS") == 1)
        self.wait_for("the kill", lambda: said("Q_CONTAINER_OOM_KILLS") == 1)
        time.sleep(16)  # and it stays one of each
        self.assertEqual((said("Q_CONTAINER_OOM_KILLS"), said("Q_CONTAINER_RESTARTS")), (1, 1))
        self.assertEqual(self.docker("inspect", "-f", "{{.RestartCount}}", name), "1")


if __name__ == "__main__":
    unittest.main()
