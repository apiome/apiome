#!/usr/bin/env python3
"""Write a history of metrics into the test stack's metrics database (OPS-1.6, #8177).

The monitor API answers the dashboard's panels from a VictoriaMetrics. A stack started a minute ago
has a minute of history, so a 30-day view would be empty and its speed could not be measured. This
writes ``--days`` of history (35 by default), one reading every ``--interval`` seconds (15, as
production collects), under the names and labels the services really publish
(``apiome-docs/docs/admin/operating-apiome.mdx`` › Metrics history):

* requests of REST by route, method and status class as a histogram, and of the UI, Browse, MCP
  and the mock; requests by client; requests in flight; SQL statements per request; open streams;
  sign-ins; questions over MCP; event loop delay; REST's request threads;
* the job queue by kind, worker slots, jobs finished, schedule lag, leases that ran out, imports by
  outcome, import and export failures, webhook deliveries;
* PostgreSQL's statistics, the containers' processor, memory and network, the disks, the proxy's answers
  and the certificates it holds, as the collectors of OPS-1.4 (#8175) publish them;
* why one of them is slow (OPS-1.13, #8186): PostgreSQL's transactions, checkpoints, temporary files and rows
  read; each container's restarts, out-of-memory kills and time held back; the time work stood waiting; the
  disks' response time; and the version each service runs;
* what the outside probe reported (OPS-1.14, #8187): each public address answered in time, slowly or not at
  all, once a minute, and where the time to a first byte went;
* what visitors' browsers measured (OPS-1.15, #8188): page load and the delay after a click, of the web app and
  of Browse, as REST counts them;
* ``up`` for each of the seven services and the five collectors.

It is the same history every time for a given end time (no randomness but a fixed seed), and it
has things to look at:

* the design's incident 2 h 40 min before the end: REST slow and failing, jobs queueing, and the export pool
  raised from 2 slots to 4 afterwards (the timeline and the incident's lines are in
  apiome-db/seed/dev/012_ops_events.sql);
* an older incident 23 days before the end;
* the mock stopped for 3 hours, 14 hours before the end (``up`` 0, its other series absent);
* seen from outside: the app and the API slow and then failed in both incidents, the mock failed while it
  was stopped, and Browse failed for four minutes 6 days before the end;
* in the browser: the web app's pages load slowly in both incidents, and Browse's hardly change;
* the metrics database itself stopped for 8 hours, 11 days before the end: **a gap in everything**,
  long enough to show in the 30-day view, whose step is 3 hours;
* the worker killed for memory once, in the last incident, and restarted once more 3 days before the end;
  MCP restarted 4 days before the end;
* REST restarted 5 days before the end: its counters start again from zero.

``--slow-route`` and ``--oom-kill`` write no history, but one thing that happens now, to see it arrive.

Standard library only. ``scripts/test-stack.sh up --with metrics`` runs it; by hand:

    python3 scripts/test-stack/seed_metrics.py --url http://127.0.0.1:8428
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import random
import sys
import time
import urllib.parse
from itertools import accumulate
from typing import Callable, Dict, Iterable, Iterator, List, Sequence, Tuple

MINUTE = 60
HOUR = 3600
DAY = 86400

#: Request time buckets, in seconds: REST's own (``app/prometheus_metrics.py``).
DURATION_BUCKETS = tuple(round(0.005 * 2**i, 3) for i in range(12))
#: SQL statements per request: REST's own buckets.
SQL_BUCKETS = (0, 1, 2, 5, 10, 25, 50, 100, 250, 500, 1000)

#: Job in deploy/metrics/scrape.yml -> the instance label a scrape gives it.
SERVICES = {
    "rest": "rest:8000",
    "apiome-worker": "apiome-worker:8001",
    "apiome-scheduler": "apiome-scheduler:8001",
    "mcp": "mcp:9464",
    "mock": "mock:9464",
    "studio": "studio:9464",
    "browse": "browse:9464",
    "postgres": "postgres-exporter:9187",
    "cadvisor": "cadvisor:8080",
    "node": "node-exporter:9100",
    "caddy": "caddy:9180",
    "certificates": "certificate-exporter:9466",
}

#: How late an event loop runs a timer, in seconds: the web servers', MCP's and the mock's own buckets.
LOOP_BUCKETS = tuple(round(0.001 * 2**i, 3) for i in range(13))

# (route, method, share of the service's requests, median seconds, 4xx share, 5xx weight in an incident)
REST_ROUTES = (
    ("/v1/projects/{tenant_slug}", "GET", 0.17, 0.021, 0.02, 0.6),
    ("/v1/projects/{tenant_slug}/{project_slug}", "GET", 0.14, 0.026, 0.03, 0.6),
    ("/v1/versions/{tenant_slug}/{project_slug}", "GET", 0.12, 0.034, 0.02, 0.8),
    ("/v1/versions/{tenant_slug}/{project_slug}/{version}/document", "GET", 0.11, 0.062, 0.02, 1.4),
    ("/v1/search/{tenant_slug}", "GET", 0.08, 0.071, 0.01, 1.0),
    ("/v1/classes/{tenant_slug}/{project_slug}/{version}", "GET", 0.07, 0.044, 0.02, 0.7),
    ("/v1/quality/{tenant_slug}/{project_slug}/{version}", "GET", 0.05, 0.058, 0.02, 0.5),
    ("/v1/import/{tenant_slug}", "POST", 0.03, 0.240, 0.08, 2.4),
    ("/v1/export/{tenant_slug}/{project_slug}/{version}", "POST", 0.03, 0.410, 0.05, 3.0),
    ("/v1/diff/{tenant_slug}/{project_slug}", "GET", 0.03, 0.150, 0.03, 1.2),
    ("/v1/access/{tenant_slug}", "GET", 0.09, 0.012, 0.01, 0.2),
    ("/v1/tenants/{tenant_slug}/members", "GET", 0.03, 0.019, 0.04, 0.2),
    ("/healthz", "GET", 0.03, 0.002, 0.0, 0.0),
    ("unmatched", "GET", 0.02, 0.003, 1.0, 0.0),
)
# job -> requests a second at its busiest, and its routes (as above)
OTHER_SERVICES = {
    "studio": (
        46.0,
        (
            ("page", "GET", 0.25, 0.180, 0.01, 0.4),
            ("/api", "GET", 0.35, 0.090, 0.03, 0.8),
            ("/_next", "GET", 0.40, 0.006, 0.0, 0.0),
        ),
    ),
    "browse": (
        31.0,
        (
            ("page", "GET", 0.45, 0.120, 0.02, 0.1),
            ("/_next", "GET", 0.50, 0.005, 0.0, 0.0),
            ("/api/try-it", "POST", 0.05, 0.300, 0.06, 0.2),
        ),
    ),
    "mcp": (24.0, (("/mcp", "POST", 0.85, 0.140, 0.02, 0.6), ("/health", "GET", 0.15, 0.002, 0.0, 0.0))),
    "mock": (18.0, (("/{tenant}/{project}/{version}/{path:path}", "GET", 1.0, 0.011, 0.07, 0.0),)),
}
REST_PEAK_RPS = 210.0

#: Client of REST -> share of its requests. The rest are `other`: health checks, Browse, the services.
REST_CLIENTS = (("web", 0.58), ("api_key", 0.20), ("ci", 0.11), ("cli", 0.10), ("other", 0.01))
#: MCP tool -> questions a minute at its busiest.
MCP_QUESTIONS = (
    ("spec.search", 9.0),
    ("spec.describe_operation", 8.0),
    ("spec.describe", 6.0),
    ("spec.describe_component", 6.0),
    ("spec.list", 4.0),
    ("contract_check", 2.0),
    ("spec.list_tags", 0.5),
)
#: Job -> its event loop's delay in seconds: the median when calm, and in an incident.
LOOP_DELAYS = {"studio": (0.0016, 0.012), "browse": (0.0011, 0.0013), "mcp": (0.0008, 0.0028), "mock": (0.0006, 0.0006)}
#: Outcome -> imports an hour at its busiest, and more in an incident.
IMPORTS = (("imported", 31.0, 0.0), ("imported_with_warnings", 6.0, 0.0), ("failed", 1.4, 5.0), ("other", 0.0, 0.0))
#: Outcome -> webhook attempts a minute at its busiest, and more in an incident.
WEBHOOKS = (("delivered", 12.0, 0.0), ("retried", 0.6, 1.5), ("gave_up", 0.05, 0.3), ("other", 0.0, 0.0))

# kind -> jobs waiting when calm, share of the incident's queue
JOB_KINDS = (
    ("import.spec", 2.0, 0.25),
    ("export.run", 3.1, 1.0),
    ("convert.preview", 4.4, 0.55),
    ("lint.revision", 1.1, 0.12),
    ("mcp.discovery", 6.6, 0.2),
    ("sweep.repository_refresh", 5.3, 0.3),
)
JOB_POOLS = (("export", 4, 34.0, 78.0), ("import", 4, 24.0, 24.0), ("scheduled", 2, 18.0, 6.0))
#: Pool -> its slots until it was raised, and how long before the end that was: the change that ended the last
#: incident, marked on the timeline at the same time.
POOL_RAISED = {"export": (2, 102 * MINUTE)}
RUNNER_OUTCOMES = (
    ("succeeded", 0.366, -0.16),
    ("failed", 0.006, 0.04),
    ("cancelled", 0.001, 0.0),
    ("timed_out", 0.0005, 0.01),
    ("memory_killed", 0.0, 0.001),
    ("released", 0.002, 0.03),
)
SCHEDULES = ("repository_poll", "mcp_discovery_sweep", "auto_export", "quality_snapshot")
FAILURES = (
    ("import", "PARSE_ERROR", "upload", 0.004),
    ("import", "FETCH_FAILED", "url", 0.002),
    ("export", "TARGET_REJECTED", "github", 0.001),
    ("export", "TIMEOUT", "s3", 0.0005),
)
#: (kind, format, stage that failed, failures a second when calm; 30 times as many in an incident)
STAGE_FAILURES = (
    ("import", "openapi", "parse", 0.0021),
    ("import", "openapi", "intake", 0.0011),
    ("import", "openapi", "lint", 0.0004),
    ("export", "openapi-3.1", "emitting", 0.0003),
    ("export", "openapi-3.1", "packaging", 0.0008),
    ("import", "asyncapi", "parse", 0.0006),
    ("import", "asyncapi", "normalize", 0.0002),
    ("import", "graphql", "remote-refs", 0.0005),
    ("export", "graphql", "validating", 0.0002),
    ("import", "protobuf", "remote-refs", 0.0004),
    ("import", "raml", "parse", 0.0009),
    ("import", "raml", "normalize", 0.0002),
    ("import", "wsdl", "parse", 0.0002),
    ("import", "wsdl", "persist", 0.0001),
)

GIB = 1024**3
#: Connection name -> connections when calm, and how many more in an incident.
PG_CONNECTIONS = {
    "apiome-rest": (15, 30),
    "apiome-worker": (6, 12),
    "apiome-scheduler": (2, 0),
    "apiome-mcp-catalog": (3, 2),
    "apiome-mcp-agent": (2, 3),
    "apiome-mock": (3, 2),
    "apiome-ui": (3, 4),
    "apiome-browse": (2, 1),
    "other": (1, 0),
}
#: (query id, name, milliseconds of database time a second when calm, more in an incident, calls a second)
PG_STATEMENTS = (
    ("-7036512490216634781", "SELECT versions", 92.0, 260.0, 41.0),
    ("2268713904417715532", "SELECT class_properties", 71.0, 640.0, 18.0),
    ("5590022138467200913", "SELECT projects", 48.0, 60.0, 66.0),
    ("-1184203377526189004", "UPDATE job", 33.0, 410.0, 9.0),
    ("810446302975521876", "INSERT agent_invocations", 21.0, 15.0, 12.0),
    ("3920817765402219958", "WITH job", 14.0, 120.0, 4.0),
)
#: (table, gigabytes now, gigabytes a day, rows in use, hours between two vacuums, most dead rows in percent)
PG_TABLES = (
    ("document_blobs", 24.0, 0.15, 410_000, 40.0, 4.0),
    ("agent_invocations", 11.0, 0.07, 9_200_000, 9.0, 19.0),
    ("version_quality_scores", 4.0, 0.025, 1_300_000, 30.0, 6.0),
    ("class_properties", 3.1, 0.02, 2_700_000, 26.0, 8.0),
    ("versions", 1.2, 0.01, 61_000, 19.0, 9.0),
    ("job", 0.4, 0.0, 48_000, 3.1, 17.0),
    ("other", 2.3, 0.01, 900_000, 24.0, 5.0),
)
#: (Compose service, cores when busy, more in an incident, MiB in use, more in an incident, limits: cores and
#: MiB, or ``None``). The product's services have no limit, as in docker-compose.prod.yml.
CONTAINERS = (
    ("postgres", 1.1, 2.3, 2900, 900, None),
    ("rest", 0.9, 1.6, 780, 420, None),
    ("apiome-worker", 0.5, 1.9, 610, 900, None),
    ("apiome-scheduler", 0.03, 0.0, 190, 0, None),
    ("mcp", 0.3, 0.2, 260, 40, None),
    ("mock", 0.15, 0.0, 210, 0, None),
    ("studio", 0.5, 0.3, 540, 60, None),
    ("browse", 0.3, 0.1, 380, 20, None),
    ("caddy", 0.1, 0.1, 60, 20, None),
    ("victoriametrics", 0.04, 0.03, 190, 40, (0.5, 512)),
    ("postgres-exporter", 0.005, 0.0, 22, 0, (0.25, 64)),
    ("cadvisor", 0.03, 0.01, 88, 10, (0.25, 256)),
)
MACHINE_CORES, MACHINE_MIB = 8, 16384
#: The version in each image's tag, as docker-compose.prod.yml pins it. Apiome's own images have none.
IMAGE_VERSIONS = {
    "postgres": "0.8.3-pg16-bookworm",
    "caddy": "2.8-alpine",
    "victoriametrics": "1.159.0",
    "postgres-exporter": "0.21.1",
    "cadvisor": "0.61.1",
}
#: The release each service of Apiome says it runs.
SERVICE_VERSIONS = {
    "rest": "1.1001.0",
    "apiome-worker": "1.1001.0",
    "apiome-scheduler": "1.1001.0",
    "mcp": "0.29.0",
    "mock": "0.31.0",
    "studio": "0.810.0",
    "browse": "0.78.0",
}
#: Seconds before the end at which Apiome's own containers were made anew by a deploy; the others are older
#: than the history.
DEPLOYS = (26 * HOUR, 167 * MINUTE)
OLDEST_CONTAINER = 41 * DAY
#: Compose service -> seconds before the end at which its container started again by itself.
RESTARTS = {"apiome-worker": (3 * DAY, 120 * MINUTE), "mcp": (4 * DAY,)}
#: The restarts that followed an out-of-memory kill.
OOM_KILLS = {"apiome-worker": (120 * MINUTE,)}
#: Container with a limit -> percent of its time held back at it when calm, and more in an incident.
HELD_BACK = {"victoriametrics": (1.5, 14.0), "postgres-exporter": (0.0, 0.0), "cadvisor": (0.6, 2.0)}
#: What work waited for, as the kernel names it -> percent of the time when calm, and more in an incident.
PRESSURE = {"cpu": (1.2, 9.0), "memory": (0.1, 0.8), "io": (0.8, 14.0)}
#: (reads or writes, the metric's word for one's time, a second when calm, milliseconds each, more in an incident)
DISK_REQUESTS = (("reads", "read", 120.0, 1.1, 4.0), ("writes", "write", 90.0, 2.3, 11.0))
#: (mount point, device, GiB, percent used now, percent a day)
DISKS = (("/", "/dev/sda2", 200, 71.0, 0.42), ("/mnt/backups", "/dev/sdb1", 500, 38.0, 0.2))
#: (status, requests a second when calm, more in an incident, the same for the ones the proxy refused itself)
PROXY_ANSWERS = (
    ("200", 310.0, -40.0, 0.0, 0.0),
    ("404", 2.13, 0.5, 0.03, 0.5),
    ("413", 0.006, 0.0, 0.006, 0.0),
    ("429", 0.07, 0.1, 0.0, 0.0),
)
#: Hostname -> days its certificate has left at the end of the history.
CERTIFICATES = {
    "api.example.com": 61,
    "mcp.example.com": 61,
    "mock.example.com": 60,
    "studio.example.com": 61,
    "browse.example.com": 44,
    "docs.customer.example": 18,
}


def log_normal_cdf(x: float, median: float, sigma: float) -> float:
    """The share of a log-normal distribution at or under ``x``."""
    if x <= 0:
        return 0.0
    return 0.5 * (1.0 + math.erf(math.log(x / median) / (sigma * math.sqrt(2.0))))


class History:
    """The readings' times and the shapes every series is made from."""

    def __init__(self, end: int, days: float, interval: int) -> None:
        self.interval = interval
        self.end = end - end % interval
        self.count = int(days * DAY // interval)
        self.start = self.end - (self.count - 1) * interval
        times = range(self.start, self.end + 1, interval)
        rng = random.Random(8177)

        def wave(period: float) -> Tuple[float, float]:
            return 2 * math.pi / period, rng.uniform(0, 2 * math.pi)

        # Eight smooth noises between -1 and 1: a slow, a middle and a fast wave each.
        self.noise: List[List[float]] = []
        for _ in range(8):
            (a, pa), (b, pb), (c, pc) = (
                wave(5 * HOUR * rng.uniform(0.8, 1.3)),
                wave(40 * MINUTE * rng.uniform(0.8, 1.3)),
                wave(4 * MINUTE * rng.uniform(0.8, 1.3)),
            )
            self.noise.append(
                [0.5 * math.sin(a * t + pa) + 0.3 * math.sin(b * t + pb) + 0.2 * math.sin(c * t + pc) for t in times]
            )
        # Time of day: busiest in the afternoon (UTC), as the design's sample data.
        self.day = [0.62 + 0.38 * math.sin((t % DAY / HOUR - 8.5) / 24 * 2 * math.pi) for t in times]
        # Incidents: 0 when calm, up to 1 at their worst.
        self.incident = [0.0] * self.count
        for began_before_end, minutes in ((160 * MINUTE, 44), (23 * DAY + 5 * HOUR, 18)):
            self._bump(self.end - began_before_end, minutes * MINUTE)
        # What is missing: nothing was read at all, or one service did not answer.
        self.dark = self._span(11 * DAY, 8 * HOUR)
        self.mock_down = self._span(14 * HOUR, 3 * HOUR)
        self.rest_restart = self._span(5 * DAY + 2 * HOUR, 0)[0]
        # Requests of the whole installation, as running totals: when calm and during an incident.
        calm = [self.day[i] * (1 + 0.18 * self.noise[0][i]) * interval for i in range(self.count)]
        self.calm_total = list(accumulate(calm))
        self.incident_total = list(accumulate(c * x for c, x in zip(calm, self.incident)))
        self._times_json: Dict[Tuple[int, int], str] = {}

    def _bump(self, began: int, length: int) -> None:
        """An incident: 9 minutes up, held, then fading over a quarter of an hour."""
        for i in range(self.count):
            since = self.start + i * self.interval - began
            if since < 0 or since > length + 2 * HOUR:
                continue
            level = (
                since / (9 * MINUTE)
                if since < 9 * MINUTE
                else 1.0
                if since < length
                else math.exp(-(since - length) / (16 * MINUTE))
            )
            self.incident[i] = max(self.incident[i], level)

    def _span(self, before_end: int, length: int) -> Tuple[int, int]:
        """Indexes ``[first, last)`` of a time ``before_end`` seconds before the end, ``length`` long."""
        first = (self.end - before_end - self.start) // self.interval
        last = first + length // self.interval
        return max(0, min(self.count, first)), max(0, min(self.count, last))

    def holes(self, job: str) -> List[Tuple[int, int]]:
        """The index ranges a service's series have no reading in."""
        spans = [self.dark]
        if job == "mock":
            spans.append(self.mock_down)
        return sorted(span for span in spans if span[1] > span[0])

    def line(self, labels: Dict[str, str], values: Sequence[float], holes: Sequence[Tuple[int, int]]) -> bytes:
        """One series as a line of the database's JSON import format, without its holes."""
        parts_v: List[str] = []
        parts_t: List[str] = []
        at = 0
        for first, last in list(holes) + [(self.count, self.count)]:
            if first > at:
                parts_v.append(",".join(map(str, values[at:first])))
                parts_t.append(self._times(at, first))
            at = max(at, last)
        metric = json.dumps(labels, separators=(",", ":"))
        return f'{{"metric":{metric},"values":[{",".join(parts_v)}],"timestamps":[{",".join(parts_t)}]}}\n'.encode()

    def _times(self, first: int, last: int) -> str:
        key = (first, last)
        if key not in self._times_json:
            self._times_json[key] = ",".join(str((self.start + i * self.interval) * 1000) for i in range(first, last))
        return self._times_json[key]


def series(history: History) -> Iterator[bytes]:
    """Every series of the history, one import line each."""
    h = history
    n = h.count
    calm, hot, noise, day, incident = h.calm_total, h.incident_total, h.noise, h.day, h.incident
    restart = h.rest_restart

    def labels(name: str, job: str, **more: str) -> Dict[str, str]:
        return {"__name__": name, "job": job, "instance": SERVICES[job], **more}

    def counter(job: str, k_calm: float, k_hot: float) -> List[int]:
        """A running total; REST's starts again from zero at its restart."""
        if job == "rest" and restart:
            base = calm[restart] * k_calm + hot[restart] * k_hot
            return [int(calm[i] * k_calm + hot[i] * k_hot - (base if i >= restart else 0.0)) for i in range(n)]
        return [int(a * k_calm + b * k_hot) for a, b in zip(calm, hot)]

    # up: 1 when the service answered a scrape. The mock is 0 while it was stopped.
    for job in SERVICES:
        values = [1] * n
        if job == "mock":
            first, last = h.mock_down
            values[first:last] = [0] * (last - first)
        yield h.line(labels("up", job), values, [h.dark] if h.dark[1] > h.dark[0] else [])

    # Requests: a histogram for each route, method and status class of each service.
    request_services = {"rest": (REST_PEAK_RPS, REST_ROUTES), **OTHER_SERVICES}
    for job, (peak, routes) in request_services.items():
        holes = h.holes(job)
        for route, method, share, median, refused, failing in routes:
            # (status class, requests a second when calm, extra during an incident, how much slower)
            classes = [("2xx", peak * share * (1 - refused), -peak * share * failing * 0.03, 1.0 + failing * 2.2)]
            if refused:
                classes.append(("4xx", peak * share * refused, 0.0, 1.0))
            if failing:
                classes.append(("5xx", peak * share * 0.0006, peak * share * failing * 0.03, 6.0))
            for status_class, k_calm, k_hot, slower in classes:
                common = {"route": route, "method": method, "status_class": status_class}
                hot_requests = max(0.0, k_calm + k_hot)  # requests a second at the incident's worst
                name = "apiome_http_request_duration_seconds"
                for upper in DURATION_BUCKETS + (math.inf,):
                    at_calm = log_normal_cdf(upper, median, 0.6) if upper != math.inf else 1.0
                    at_hot = log_normal_cdf(upper, median * slower, 0.9) if upper != math.inf else 1.0
                    le = "+Inf" if upper == math.inf else f"{upper:g}"
                    # During an incident the calm share shrinks and the slow share takes its place.
                    yield h.line(
                        labels(f"{name}_bucket", job, le=le, **common),
                        counter(job, k_calm * at_calm, hot_requests * at_hot - k_calm * at_calm),
                        holes,
                    )
                yield h.line(labels(f"{name}_count", job, **common), counter(job, k_calm, hot_requests - k_calm), holes)
                mean, hot_mean = median * 1.5, median * slower * 1.8
                yield h.line(
                    labels(f"{name}_sum", job, **common),
                    counter(job, k_calm * mean, hot_requests * hot_mean - k_calm * mean),
                    holes,
                )
        in_flight = {
            "rest": (14.0, 46.0),
            "studio": (9.0, 8.0),
            "browse": (5.0, 1.0),
            "mcp": (6.0, 5.0),
            "mock": (4.0, 0.0),
        }[job]
        yield h.line(
            labels("apiome_http_requests_in_flight", job),
            [
                round(max(0.0, in_flight[0] * day[i] * (1 + 0.3 * noise[1][i]) + in_flight[1] * incident[i]), 2)
                for i in range(n)
            ],
            holes,
        )

    rest = h.holes("rest")
    yield from browser_timings(h, labels, counter)
    # SQL statements per request (REST): about 19 at the 95th percentile, more in an incident.
    for upper in SQL_BUCKETS + (math.inf,):
        at_calm = log_normal_cdf(upper + 0.5, 7.0, 0.6) if upper != math.inf else 1.0
        at_hot = log_normal_cdf(upper + 0.5, 11.0, 0.7) if upper != math.inf else 1.0
        le = "+Inf" if upper == math.inf else f"{upper:g}"
        yield h.line(
            labels("apiome_http_request_sql_statements_bucket", "rest", le=le),
            counter("rest", REST_PEAK_RPS * at_calm, REST_PEAK_RPS * (at_hot - at_calm)),
            rest,
        )

    # SQL statements by route (REST): about 8 a request, and half as many again in an incident.
    for number, (route, method, share, _median, _refused, failing) in enumerate(REST_ROUTES):
        per_request = 3.0 + number % 5 * 2.5
        yield h.line(
            labels("apiome_http_sql_statements_total", "rest", route=route, method=method),
            counter("rest", REST_PEAK_RPS * share * per_request, REST_PEAK_RPS * share * per_request * failing * 0.5),
            rest,
        )
    # Database connections REST holds, of the most it may hold.
    yield h.line(
        labels("apiome_db_pool_connections_in_use", "rest"),
        [round(min(40.0, max(0.0, 15 * day[i] + 3 * noise[2][i] + 22 * incident[i]))) for i in range(n)],
        rest,
    )
    yield h.line(labels("apiome_db_pool_connections_max", "rest"), [40] * n, rest)

    # Requests by client: REST's own, and the MCP server's agents.
    for client, share in REST_CLIENTS:
        yield h.line(
            labels("apiome_http_client_requests_total", "rest", client=client),
            counter("rest", REST_PEAK_RPS * share, 0.0),
            rest,
        )
    yield h.line(
        labels("apiome_http_client_requests_total", "mcp", client="mcp"),
        counter("mcp", OTHER_SERVICES["mcp"][0] * 0.85, 0.0),
        h.holes("mcp"),
    )
    # REST's request threads: about a fifth busy, nearly all in an incident.
    yield h.line(labels("apiome_request_threads_max", "rest"), [20] * n, rest)
    yield h.line(
        labels("apiome_request_threads_busy", "rest"),
        [round(min(20.0, max(0.0, 4.4 * day[i] * (1 + 0.4 * noise[7][i]) + 14 * incident[i]))) for i in range(n)],
        rest,
    )
    # Event loop delay: 20 readings a second from each of the four.
    for job, (median, hot_median) in LOOP_DELAYS.items():
        for upper in LOOP_BUCKETS + (math.inf,):
            at_calm = log_normal_cdf(upper, median, 0.6) if upper != math.inf else 1.0
            at_hot = log_normal_cdf(upper, hot_median, 0.6) if upper != math.inf else 1.0
            yield h.line(
                labels("apiome_event_loop_delay_seconds_bucket", job, le="+Inf" if upper == math.inf else f"{upper:g}"),
                counter(job, 20 * at_calm, 20 * (at_hot - at_calm)),
                h.holes(job),
            )
    for tool, per_minute in MCP_QUESTIONS:
        yield h.line(
            labels("apiome_mcp_questions_total", "mcp", tool=tool),
            counter("mcp", per_minute / 60, 0.0),
            h.holes("mcp"),
        )

    # Open streams and sign-ins.
    for server, sessions in (("catalog", 52.0), ("agent", 12.0)):
        yield h.line(
            labels("apiome_mcp_sessions_open", "mcp", server=server),
            [round(sessions * day[i] * (1 + 0.12 * noise[2][i]), 1) for i in range(n)],
            h.holes("mcp"),
        )
    yield h.line(
        labels("apiome_mock_streams_open", "mock"),
        [round(31 * day[i] * (1 + 0.2 * noise[3][i]), 1) for i in range(n)],
        h.holes("mock"),
    )
    yield h.line(
        labels("apiome_auth_sign_ins_total", "studio", outcome="succeeded"),
        counter("studio", 3.4 / 60, 0.0),
        h.holes("studio"),
    )
    yield h.line(
        labels("apiome_auth_sign_ins_total", "studio", outcome="failed"),
        counter("studio", 0.5 / 60, 0.9 / 60),
        h.holes("studio"),
    )

    # The job queue, published by the scheduler; slots and finished jobs by the worker.
    scheduler, worker = h.holes("apiome-scheduler"), h.holes("apiome-worker")
    yield h.line(labels("apiome_jobs_window_seconds", "apiome-scheduler"), [900] * n, scheduler)
    yield h.line(labels("apiome_job_queue_read_ok", "apiome-scheduler"), [1] * n, scheduler)
    for number, (kind, waiting, share) in enumerate(JOB_KINDS):
        wobble = noise[4 + number % 4]
        queue = [max(0.0, waiting * 0.22 * (1 + 0.6 * wobble[i]) + incident[i] * share * 150) for i in range(n)]
        yield h.line(labels("apiome_jobs_waiting", "apiome-scheduler", kind=kind), [round(v) for v in queue], scheduler)
        yield h.line(
            labels("apiome_jobs_queued", "apiome-scheduler", kind=kind), [round(v * 1.3) for v in queue], scheduler
        )
        yield h.line(
            labels("apiome_jobs_running", "apiome-scheduler", kind=kind),
            [round(1 + waiting * 0.2 * day[i] + incident[i] * share * 3) for i in range(n)],
            scheduler,
        )
        yield h.line(
            labels("apiome_jobs_oldest_waiting_seconds", "apiome-scheduler", kind=kind),
            [round(max(0.0, waiting * (1 + 0.5 * wobble[i]) + incident[i] * share * 820), 1) for i in range(n)],
            scheduler,
        )
        yield h.line(
            labels("apiome_jobs_lease_expiries_in_window", "apiome-scheduler", kind=kind),
            [round(incident[i] * share * 2.2) for i in range(n)],
            scheduler,
        )
        yield h.line(
            labels("apiome_jobs_retried_in_window", "apiome-scheduler", kind=kind),
            [round(1 + incident[i] * share * 5) for i in range(n)],
            scheduler,
        )
        for outcome, per_window in (("succeeded", 330 * waiting / 6), ("failed", 5.0), ("cancelled", 1.0)):
            yield h.line(
                labels("apiome_jobs_finished_in_window", "apiome-scheduler", kind=kind, outcome=outcome),
                [
                    round(per_window * day[i] * (1 + (incident[i] * share if outcome == "failed" else 0)))
                    for i in range(n)
                ],
                scheduler,
            )
        run_time = (11, 26, 31, 4, 9, 7)[number]
        for quantile, factor in (("0.5", 0.4), ("0.95", 1.0), ("0.99", 1.5), ("1", 2.4)):
            yield h.line(
                labels("apiome_jobs_run_time_seconds", "apiome-scheduler", kind=kind, quantile=quantile),
                [round(run_time * factor * (1 + 0.25 * wobble[i] + incident[i] * share * 2.2), 2) for i in range(n)],
                scheduler,
            )
    for name in SCHEDULES:
        yield h.line(
            labels("apiome_schedule_lag_seconds", "apiome-scheduler", schedule=name),
            [round(max(0.0, 2.2 + 1.6 * noise[5][i] + incident[i] * 17), 1) for i in range(n)],
            scheduler,
        )
    yield h.line(labels("apiome_scheduler_leader", "apiome-scheduler"), [1] * n, scheduler)
    for pool, slots, busy, hot_busy in JOB_POOLS:
        before, raised_before_end = POOL_RAISED.get(pool, (slots, 0))
        raised = h._span(raised_before_end, 0)[0]
        held = [before if i < raised else slots for i in range(n)]
        yield h.line(labels("apiome_job_pool_slots", "apiome-worker", pool=pool), held, worker)
        yield h.line(
            labels("apiome_job_pool_slots_busy", "apiome-worker", pool=pool),
            [
                round(held[i] * min(100.0, max(0.0, busy * day[i] + 9 * noise[6][i] + hot_busy * incident[i])) / 100, 2)
                for i in range(n)
            ],
            worker,
        )
    for outcome, k_calm, k_hot in RUNNER_OUTCOMES:
        yield h.line(
            labels("apiome_job_runner_jobs_total", "apiome-worker", outcome=outcome),
            counter("apiome-worker", k_calm, k_hot),
            worker,
        )
    for outcome, per_hour, more in IMPORTS:
        yield h.line(
            labels("apiome_imports_total", "apiome-worker", outcome=outcome),
            counter("apiome-worker", per_hour / HOUR, more / HOUR),
            worker,
        )
    for outcome, per_minute, more in WEBHOOKS:
        yield h.line(
            labels("apiome_webhook_deliveries_total", "apiome-worker", outcome=outcome),
            counter("apiome-worker", per_minute / MINUTE, more / MINUTE),
            worker,
        )
    for kind, _waiting, share in JOB_KINDS:
        yield h.line(
            labels("apiome_job_leases_expired_total", "apiome-worker", kind=kind),
            counter("apiome-worker", 0.05 / HOUR, 4.0 * share / HOUR),
            worker,
        )
    for kind, code, adapter, per_second in FAILURES:
        yield h.line(
            labels("apiome_import_export_failures_total", "apiome-worker", kind=kind, code=code, adapter=adapter),
            counter("apiome-worker", per_second, per_second * 30),
            worker,
        )
    for kind, fmt, stage, per_second in STAGE_FAILURES:
        yield h.line(
            labels("apiome_import_export_stage_failures_total", "apiome-worker", kind=kind, format=fmt, stage=stage),
            counter("apiome-worker", per_second, per_second * 30),
            worker,
        )
    yield from infrastructure(h)
    yield from watching(h)
    yield from outside_probe(h)
    yield from product_use(h)


def infrastructure(h: History) -> Iterator[bytes]:
    """What the collectors of OPS-1.4 (#8175) publish: PostgreSQL, the containers, the disks, the proxy."""
    n, noise, day, incident = h.count, h.noise, h.day, h.incident
    #: Days before the end, for what grows slowly.
    ago = [(n - 1 - i) * h.interval / DAY for i in range(n)]

    def line(metric: str, job: str, values: Sequence[float], /, **more: str) -> bytes:
        return h.line({"__name__": metric, "job": job, "instance": SERVICES[job], **more}, values, h.holes(job))

    def total(calm: float, hot: float, unit: float = 1.0) -> List[int]:
        """A running total of ``calm`` a second through the day and ``hot`` more in an incident."""
        return [int((a * calm + b * hot) * unit) for a, b in zip(h.calm_total, h.incident_total)]

    yield line("pg_up", "postgres", [1] * n)
    for application, (calm, hot) in PG_CONNECTIONS.items():
        values = [round(calm * (0.5 + 0.5 * day[i]) + hot * incident[i]) for i in range(n)]
        yield line("apiome_pg_connections_open", "postgres", values, application_name=application)
    yield line("apiome_pg_settings_max_connections", "postgres", [100] * n)
    yield line("apiome_pg_settings_vacuum_scale_factor", "postgres", [0.2] * n)
    yield line(
        "apiome_pg_sessions_waiting_on_lock",
        "postgres",
        [round(max(0.0, 0.3 + 0.6 * noise[3][i] + 13 * incident[i])) for i in range(n)],
    )
    yield line(
        "apiome_pg_sessions_longest_transaction_seconds",
        "postgres",
        [round(max(0.2, 3 + 3 * noise[4][i] + 150 * incident[i]), 1) for i in range(n)],
    )
    yield line("apiome_pg_cache_hit_blocks_total", "postgres", total(41000, 30000))
    yield line("apiome_pg_cache_read_blocks_total", "postgres", total(240, 3600))
    yield line("apiome_pg_wal_written_bytes_total", "postgres", total(1.9, 7.5, 1024**2))
    yield line("apiome_pg_transactions_committed_total", "postgres", total(REST_PEAK_RPS * 2.1, 0))
    yield line("apiome_pg_transactions_rolled_back_total", "postgres", total(REST_PEAK_RPS * 0.02, 6))
    yield line("apiome_pg_temp_files_written_bytes_total", "postgres", total(0.05, 3.2, 1024**2))
    # One every checkpoint_timeout (5 minutes), and more while much is written.
    yield line("apiome_pg_checkpoints_scheduled_total", "postgres", [i * h.interval // 300 for i in range(n)])
    yield line("apiome_pg_checkpoints_forced_total", "postgres", total(0, 9 / HOUR))
    yield line("apiome_pg_rows_read_by_index_total", "postgres", total(41000, 0))
    yield line("apiome_pg_rows_read_by_scan_total", "postgres", total(2600, 38000))
    for queryid, name, calm, hot, calls in PG_STATEMENTS:
        seconds = [round((a * calm + b * hot) / 1000, 3) for a, b in zip(h.calm_total, h.incident_total)]
        yield line("apiome_pg_statements_seconds_total", "postgres", seconds, queryid=queryid, name=name)
        yield line("apiome_pg_statements_calls_total", "postgres", total(calls, 0), queryid=queryid, name=name)
    for table, size, growth, rows, hours, worst in PG_TABLES:
        period = hours * HOUR
        dead = [round(rows * worst / 100 * ((h.start + i * h.interval) % period) / period) for i in range(n)]
        sizes = [round((size - growth * ago[i]) * GIB) for i in range(n)]
        yield line("apiome_pg_table_size_bytes", "postgres", sizes, table_name=table)
        yield line("apiome_pg_table_dead_rows", "postgres", dead, table_name=table)
        yield line("apiome_pg_table_live_rows", "postgres", [rows] * n, table_name=table)

    for number, (service, cores, hot_cores, mib, hot_mib, limits) in enumerate(CONTAINERS):
        common = {"project": "apiome", "service": service, "name": f"apiome-{service}-1"}
        cpu = [round(a * cores + b * hot_cores, 2) for a, b in zip(h.calm_total, h.incident_total)]
        wobble = noise[number % 8]
        memory = [round((mib * (1 + 0.06 * wobble[i]) + hot_mib * incident[i]) * 1024**2) for i in range(n)]
        yield line("container_cpu_usage_seconds_total", "cadvisor", cpu, cpu="total", **common)
        yield line("container_memory_working_set_bytes", "cadvisor", memory, **common)
        # As cAdvisor: a container without a limit has no processor quota, and a memory limit of 0.
        if limits:
            yield line("container_spec_cpu_quota", "cadvisor", [round(limits[0] * 100_000)] * n, **common)
            yield line("container_spec_cpu_period", "cadvisor", [100_000] * n, **common)
            # It wants the processor in half of the 10 periods of a second.
            calm, hot = (share / 100 * 5 for share in HELD_BACK[service])
            periods = [i * h.interval * 5 for i in range(n)]
            yield line("container_cpu_cfs_periods_total", "cadvisor", periods, **common)
            yield line("container_cpu_cfs_throttled_periods_total", "cadvisor", total(calm, hot), **common)
        limit = limits[1] * 1024**2 if limits else 0
        yield line("container_spec_memory_limit_bytes", "cadvisor", [limit] * n, **common)
        created, started, killed = lifetimes(h, service)
        version = {"version": IMAGE_VERSIONS[service]} if service in IMAGE_VERSIONS else {}
        yield line("container_creation_time_seconds", "cadvisor", created, **common, **version)
        yield line("container_start_time_seconds", "cadvisor", started, **common, **version)
        yield line("container_oom_events_total", "cadvisor", killed, **common)
        if service == "caddy":
            for way, calm, hot in (("transmit", 14.0, 9.0), ("receive", 3.0, 5.0)):
                sent = total(calm, hot, 1024**2)
                yield line(f"container_network_{way}_bytes_total", "cadvisor", sent, interface="eth0", **common)
    yield line("machine_cpu_cores", "cadvisor", [MACHINE_CORES] * n)
    yield line("machine_memory_bytes", "cadvisor", [MACHINE_MIB * 1024**2] * n)

    for mountpoint, device, gib, used, growth in DISKS:
        common = {"mountpoint": mountpoint, "device": device, "fstype": "ext4"}
        free = [round(gib * GIB * (1 - (used - growth * ago[i]) / 100)) for i in range(n)]
        yield line("node_filesystem_size_bytes", "node", [gib * GIB] * n, **common)
        yield line("node_filesystem_avail_bytes", "node", free, **common)

    def seconds(calm: float, hot: float) -> List[float]:
        return [round(a * calm + b * hot, 3) for a, b in zip(h.calm_total, h.incident_total)]

    for waited_for, (calm, hot) in PRESSURE.items():
        yield line(f"node_pressure_{waited_for}_waiting_seconds_total", "node", seconds(calm / 100, hot / 100))
    for requests, word, rate, each, more in DISK_REQUESTS:
        yield line(f"node_disk_{requests}_completed_total", "node", total(rate, 0), device="sda")
        took = seconds(rate * each / 1000, rate * more / 1000)
        yield line(f"node_disk_{word}_time_seconds_total", "node", took, device="sda")

    for job, release in SERVICE_VERSIONS.items():
        yield line("apiome_build_info", job, [1] * n, version=release)

    for code, calm, hot, refused, hot_refused in PROXY_ANSWERS:
        common = {"handler": "subroute", "code": code, "method": "GET", "server": "srv0"}
        every, own = total(calm, hot), total(refused, hot_refused)
        answered = [a - b for a, b in zip(every, own)]
        yield line("caddy_http_request_duration_seconds_count", "caddy", every, **common)
        yield line("caddy_http_response_duration_seconds_count", "caddy", answered, **common)

    for hostname, left in CERTIFICATES.items():
        ends = [h.end + left * DAY] * n
        yield line("apiome_certificate_expiry_timestamp_seconds", "certificates", ends, hostname=hostname)


#: The metrics database as it reads itself every 15 seconds (job ``victoria-metrics``, OPS-1.22 #8195): cores in
#: use when calm and more in an incident, MiB of memory, MiB of history on disk at the end and what a day
#: adds to it, and the readings it writes a second.
WATCHING_JOB = {"job": "victoria-metrics", "instance": "self"}
WATCHING_CORES = (0.006, 0.001)
WATCHING_MEMORY_MIB = 140
WATCHING_DISK_MIB, WATCHING_DISK_MIB_A_DAY = 410.0, 4.1
#: The parts of its files, and the share of the disk each takes.
WATCHING_DISK_PARTS = (("storage/big", 0.62), ("storage/small", 0.21), ("indexdb/file", 0.17))
WATCHING_READINGS = 120.0


def watching(h: History) -> Iterator[bytes]:
    """What the metrics database reads of itself: its processor time, its memory, its files and what it writes."""
    n = h.count
    ago = [(n - 1 - i) * h.interval / DAY for i in range(n)]
    calm, hot = WATCHING_CORES

    def line(metric: str, values: Sequence[float], /, **more: str) -> bytes:
        # While it was stopped it read nothing, itself included.
        return h.line({"__name__": metric, **WATCHING_JOB, **more}, values, h.holes(WATCHING_JOB["job"]))

    yield line("process_cpu_seconds_total", [round(a * calm + b * hot, 3) for a, b in zip(h.calm_total, h.incident_total)])
    memory = [int((WATCHING_MEMORY_MIB + 6 * h.noise[3][i]) * 1024**2) for i in range(n)]
    yield line("process_resident_memory_bytes", memory)
    for part, share in WATCHING_DISK_PARTS:
        size = [int(max(0.0, WATCHING_DISK_MIB - WATCHING_DISK_MIB_A_DAY * ago[i]) * share * 1024**2) for i in range(n)]
        yield line("vm_data_size_bytes", size, type=part)
    yield line("vm_rows_added_to_storage_total", [int(i * h.interval * WATCHING_READINGS) for i in range(n)])


#: App -> page views reported a second at its busiest: 1 in 10 of its pages (OPS-1.15, #8188).
BROWSER_REPORTS = {"ui": 1.15, "browse": 1.4}
#: Seconds before the end with no report: what the panels' percentile looks back over (``quarter_window`` in
#: ``app.monitor_panels``). The line still reaches the end, and a tester's few reports are not lost among
#: a thousand seeded ones.
BROWSER_QUIET = 900
#: (the metric, REST's bucket bounds (``app.browser_timings``), app -> its median in seconds when calm and at an
#: incident's worst). The 75th percentile is 1.4 times the median.
BROWSER_TIMINGS = (
    (
        "apiome_browser_page_load_seconds",
        (0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.25, 2.5, 3, 4, 5, 7.5, 10, 20, 60),
        {"ui": (1.04, 2.2), "browse": (0.77, 0.85)},
    ),
    (
        "apiome_browser_click_delay_seconds",
        (0.016, 0.025, 0.05, 0.075, 0.1, 0.125, 0.15, 0.175, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1, 2, 5, 60),
        {"ui": (0.08, 0.17), "browse": (0.049, 0.049)},
    ),
)


def browser_timings(
    h: History, labels: Callable[..., Dict[str, str]], counter: Callable[[str, float, float], List[int]]
) -> Iterator[bytes]:
    """What visitors' browsers measured, as REST counts it: two histograms for each app.

    Args:
        h: The history.
        labels: Makes a series' labels from its name, its job and more labels.
        counter: Makes a running total of a job, from its rate when calm and how much more in an incident.
    """
    holes = h.holes("rest")
    last = max(0, h.count - 1 - BROWSER_QUIET // h.interval)
    for name, bounds, medians in BROWSER_TIMINGS:
        for app, (calm, hot) in medians.items():
            reports = BROWSER_REPORTS[app]
            for upper in (*bounds, math.inf):
                at_calm = log_normal_cdf(upper, calm, 0.5) if upper != math.inf else 1.0
                at_hot = log_normal_cdf(upper, hot, 0.5) if upper != math.inf else 1.0
                le = "+Inf" if upper == math.inf else str(float(upper))
                totals = counter("rest", reports * at_calm, reports * (at_hot - at_calm))
                totals[last:] = [totals[last]] * (h.count - last)
                yield h.line(labels(f"{name}_bucket", "rest", app=app, le=le), totals, holes)


#: The public addresses the outside probe asks (OPS-1.14, #8187), as REST names them, and how much of the wait
#: for a first byte each takes of the API's.
PROBE_ADDRESSES = (("app", 1.6), ("browse", 1.3), ("api", 1.0), ("mcp", 0.9), ("mock", 0.5), ("docs", 0.4))
#: Step -> its milliseconds when calm, and how much more at an incident's worst.
PROBE_STEPS = (("lookup", 7.0, 0.0), ("connect", 2.0, 1.0), ("handshake", 4.0, 2.0), ("wait", 52.0, 900.0))
PROBE_INTERVAL = 60


def probe_level(h: History, address: str, i: int) -> int:
    """What the outside probe found at reading ``i``: 0 answered in time, 1 answered slowly, 2 failed.

    In an incident the app and the API fail at its worst and are slow around it, and MCP is slow. The mock did
    not answer while it was stopped. Browse failed for four minutes, 6 days before the end: its certificate.
    """
    incident = h.incident[i]
    first, last = h.mock_down
    if address == "mock":
        return 2 if first <= i < last else 0
    if address == "browse":
        first, last = h._span(6 * DAY + 3 * HOUR, 4 * MINUTE)
        return 2 if first <= i < last else 0
    if address in ("app", "api"):
        return 2 if incident > (0.92 if address == "app" else 0.8) else 1 if incident > 0.3 else 0
    if address == "mcp":
        return 1 if incident > 0.45 else 0
    return 0


def outside_probe(h: History) -> Iterator[bytes]:
    """What the outside probe reported: one reading a minute for each public address, as REST writes them.

    No ``job`` and no ``instance``: nothing collects these, the probe posts them. A minute the metrics database
    was stopped has none, as everything else. A failed request has no time to a first byte.
    """
    every = max(1, PROBE_INTERVAL // h.interval)
    dark_first, dark_last = h.dark
    minutes = [i for i in range(0, h.count, every) if not dark_first <= i < dark_last]

    def line(labels: Dict[str, str], points: List[Tuple[int, float]]) -> bytes:
        record = {
            "metric": labels,
            "values": [value for _, value in points],
            "timestamps": [(h.start + i * h.interval) * 1000 for i, _ in points],
        }
        return (json.dumps(record, separators=(",", ":")) + "\n").encode()

    for address, share in PROBE_ADDRESSES:
        levels = {i: probe_level(h, address, i) for i in minutes}
        yield line({"__name__": "apiome_outside_probe_level", "address": address}, sorted(levels.items()))
        answered = [i for i in minutes if levels[i] < 2]
        for step, calm, hot in PROBE_STEPS:
            wobble = h.noise[5 if step == "wait" else 6]
            factor = share if step == "wait" else 1.0
            points = [
                (i, round((calm * (1 + 0.15 * wobble[i]) + hot * h.incident[i]) * factor / 1000, 6)) for i in answered
            ]
            yield line({"__name__": "apiome_outside_probe_step_seconds", "address": address, "step": step}, points)


#: What the hourly job counted (OPS-1.16, #8189), as the worker writes it: a metric and its label -> its number
#: now and how much less it was 30 days before. The names and labels are those of app/product_use.py.
PRODUCT_COUNTS: Tuple[Tuple[str, Dict[str, str], float, float], ...] = (
    ("workspaces_left_out", {}, 1, 0),
    ("workspaces", {"plan": "all"}, 1120, 160),
    ("workspaces", {"plan": "free"}, 1012, 140),
    ("workspaces", {"plan": "paid"}, 86, 16),
    ("workspaces", {"plan": "sponsor"}, 22, 4),
    ("free_project_limit", {}, 5, 0),
    ("free_workspaces", {"projects": "0"}, 248, 40),
    ("free_workspaces", {"projects": "1"}, 334, 46),
    ("free_workspaces", {"projects": "2"}, 190, 24),
    ("free_workspaces", {"projects": "3"}, 112, 14),
    ("free_workspaces", {"projects": "4"}, 52, 6),
    ("free_workspaces", {"projects": "5"}, 76, 10),
    ("projects", {"format": "openapi"}, 5210, 620),
    ("projects", {"format": "graphql"}, 1180, 190),
    ("projects", {"format": "asyncapi"}, 940, 150),
    ("projects", {"format": "protobuf"}, 760, 90),
    ("projects", {"format": "json-schema"}, 610, 60),
    ("projects", {"format": "raml"}, 240, 8),
    ("projects", {"format": "none"}, 890, 110),
    ("projects", {"format": "other"}, 404, 32),
    ("all_projects", {}, 10234, 1260),
    ("all_versions", {}, 48120, 7400),
    ("quality_score", {"part": "median"}, 78, 3),
    ("quality_score", {"part": "lowest_tenth"}, 52, 5),
    ("versions_imported", {"order": "first"}, 318, 36),
    ("versions_imported", {"order": "second"}, 164, 28),
    ("sign_ups", {"step": "signed_up"}, 214, 22),
    ("sign_ups", {"step": "first_import"}, 138, 20),
    ("sign_ups", {"step": "quality_score"}, 121, 18),
    ("sign_ups", {"step": "second_version"}, 47, 9),
)
#: Workspaces that did something at the busiest hour of the day, in a day and in 7 days.
PRODUCT_ACTIVE = (("hour", 64, 6), ("day", 292, 34), ("week", 618, 70))

#: The Adoption counts of the same job (OPS-1.24, #8199), in the same form. The names and labels are those of
#: app/adoption.py. The three groups by last activity add up to every workspace.
ADOPTION_COUNTS: Tuple[Tuple[str, Dict[str, str], float, float], ...] = (
    ("adoption_workspaces_last_active", {"when": "week"}, 742, 106),
    ("adoption_workspaces_last_active", {"when": "four_weeks"}, 214, 30),
    ("adoption_workspaces_last_active", {"when": "longer"}, 164, 24),
    ("adoption_workspaces_changed", {"how": "new"}, 41, 6),
    ("adoption_workspaces_changed", {"how": "came_back"}, 17, 3),
    ("adoption_workspaces_changed", {"how": "went_quiet"}, 23, 2),
    ("adoption_versions_imported", {"order": "later"}, 2180, 310),
    ("adoption_versions_imported", {"order": "first"}, 496, 52),
    ("adoption_versions_per_project", {"part": "median"}, 4, 0),
    ("adoption_versions_per_project", {"part": "top_tenth"}, 19, 2),
    ("adoption_mcp_askers", {}, 282, 40),
    ("adoption_mcp_questions", {"part": "median"}, 23, 4),
    ("adoption_mcp_questions", {"part": "top_tenth"}, 140, 20),
    ("adoption_sign_ups", {}, 74, 9),
    # People got there faster over the month: these were higher before.
    ("adoption_seconds_to", {"step": "first_import"}, 540, -180),
    ("adoption_seconds_to", {"step": "quality_score"}, 690, -210),
)
#: Versions per project, on average: not a whole number.
ADOPTION_MEAN_VERSIONS = (4.7, 0.4)
#: Of the workspaces active this week, the share that did each thing in it.
ADOPTION_DID: Tuple[Tuple[str, float], ...] = (
    ("import", 0.84),
    ("quality_score", 0.71),
    ("library", 0.63),
    ("mcp_question", 0.38),
    ("export", 0.29),
    ("mock", 0.17),
    ("contract_test", 0.09),
)
#: How many workspaces first imported in week 0 (the last seven full days) to week 8, and how many fewer 30 days
#: before.
ADOPTION_COHORTS: Tuple[Tuple[int, int], ...] = (
    (44, 6),
    (41, 5),
    (39, 5),
    (43, 6),
    (37, 4),
    (35, 4),
    (38, 5),
    (33, 4),
    (31, 3),
)
#: The share of them active in the week of their first import, and in each week after it.
ADOPTION_STILL_ACTIVE = (0.88, 0.62, 0.51, 0.45, 0.41, 0.38, 0.36, 0.34, 0.33)


def product_use(h: History) -> Iterator[bytes]:
    """What the worker counted once an hour. No ``job`` and no ``instance``: nothing collects these.

    The runs of four hours, 3 days before the end, failed: they wrote that, and no count. Fewer than ten of the
    people who signed up connected an agent, so each run says only that there were too few.
    """
    every = max(1, HOUR // h.interval)
    dark_first, dark_last = h.dark
    runs = [i for i in range((h.count - 1) % every, h.count, every) if not dark_first <= i < dark_last]
    first, last = h._span(3 * DAY, 4 * HOUR)
    failed = [i for i in runs if first <= i < last]
    counted = [i for i in runs if not first <= i < last]

    def line(name: str, labels: Dict[str, str], at: List[int], value: Callable[[int], float]) -> bytes:
        record = {
            "metric": {"__name__": f"apiome_product_use_{name}", **labels},
            "values": [value(i) for i in at],
            "timestamps": [(h.start + i * h.interval) * 1000 for i in at],
        }
        return (json.dumps(record, separators=(",", ":")) + "\n").encode()

    def grown(now: float, less: float) -> Callable[[int], float]:
        """A number that grew by ``less`` in the 30 days before the end."""
        return lambda i: max(0, round(now - less * (h.count - 1 - i) * h.interval / (30 * DAY)))

    yield line("counted", {}, counted, lambda i: 1)
    if failed:
        yield line("failed", {}, failed, lambda i: 1)
    yield line("too_few", {"count": "sign_ups", "of": "agent"}, counted, lambda i: 1)
    for name, labels, now, less in PRODUCT_COUNTS:
        yield line(name, labels, counted, grown(now, less))
    for within, now, less in PRODUCT_ACTIVE:
        level = grown(now, less)
        busy = (lambda i: round(level(i) * max(0.15, h.day[i]))) if within == "hour" else level
        yield line("workspaces_active", {"within": within}, counted, busy)

    for name, labels, now, less in ADOPTION_COUNTS:
        yield line(name, labels, counted, grown(now, less))
    now, less = ADOPTION_MEAN_VERSIONS
    span = (h.count - 1) * h.interval or 1
    yield line(
        "adoption_versions_per_project",
        {"part": "mean"},
        counted,
        lambda i: round(now - less * (h.count - 1 - i) * h.interval / max(span, 30 * DAY), 2),
    )
    active = grown(*next((now, less) for name, labels, now, less in ADOPTION_COUNTS if labels == {"when": "week"}))
    for action, share in ADOPTION_DID:
        yield line("adoption_did", {"action": action}, counted, lambda i, share=share: round(active(i) * share))
    for cohort, (now, less) in enumerate(ADOPTION_COHORTS):
        size = grown(now, less)
        yield line("adoption_cohort", {"cohort": str(cohort)}, counted, size)
        for after, share in enumerate(ADOPTION_STILL_ACTIVE[: cohort + 1]):
            yield line(
                "adoption_cohort_active",
                {"cohort": str(cohort), "week": str(after)},
                counted,
                lambda i, size=size, share=share: round(size(i) * share),
            )


def lifetimes(h: History, service: str) -> Tuple[List[int], List[int], List[int]]:
    """When the container of ``service`` was made and started, in epoch seconds, and how often the kernel had
    killed it for memory: at each reading.

    A deploy makes a new container, so both times change; a restart changes the start only.
    """
    deploys = [h.end - before for before in DEPLOYS] if service in SERVICE_VERSIONS else []
    restarts = [h.end - before for before in RESTARTS.get(service, ())]
    kills = [h.end - before for before in OOM_KILLS.get(service, ())]
    made = [h.end - OLDEST_CONTAINER, *deploys]
    times = range(h.start, h.end + 1, h.interval)
    created = [max(at for at in made if at <= t) for t in times]
    started = [max(at for at in made + restarts if at <= t) for t in times]
    return created, started, [sum(1 for at in kills if at <= t) for t in times]


#: A slow route's requests in its one minute, and the bucket most of them fall in (seconds).
SLOW_ROUTE_REQUESTS = 40
SLOW_ROUTE_BUCKET = 10.24


def slow_route(route: str, end: int, interval: int = 15) -> Iterator[bytes]:
    """One minute of a REST route that answers slowly, ending at ``end``: one import line a series.

    It is for seeing a slow route arrive on the Operations page: 40 requests answered ``2xx``, 4 of
    them in 2.56 to 5.12 seconds and the rest in 5.12 to 10.24. The route must be one the history
    does not hold, or its running totals would go backwards.
    """
    times = [(end - 60 + step) * 1000 for step in range(0, 61, interval)]
    share = [i / (len(times) - 1) for i in range(len(times))]
    common = {"job": "rest", "instance": SERVICES["rest"], "route": route, "method": "GET", "status_class": "2xx"}
    name = "apiome_http_request_duration_seconds"

    def line(metric: Dict[str, str], total: float) -> bytes:
        values = [round(total * part, 3) for part in share]
        return (json.dumps({"metric": metric, "values": values, "timestamps": times}) + "\n").encode()

    for upper in DURATION_BUCKETS + (math.inf,):
        total = 0 if upper < SLOW_ROUTE_BUCKET / 2 else 4 if upper < SLOW_ROUTE_BUCKET else SLOW_ROUTE_REQUESTS
        le = "+Inf" if upper == math.inf else f"{upper:g}"
        yield line({"__name__": f"{name}_bucket", "le": le, **common}, total)
    yield line({"__name__": f"{name}_count", **common}, SLOW_ROUTE_REQUESTS)
    yield line({"__name__": f"{name}_sum", **common}, SLOW_ROUTE_REQUESTS * 7.0)


#: What is read of every container at once, and what an out-of-memory kill changes.
LIFETIME_METRICS = ("container_creation_time_seconds", "container_start_time_seconds", "container_oom_events_total")

#: Asks the metrics database: a query -> the labels and the value of each answer.
Ask = Callable[[str], List[Tuple[Dict[str, str], float]]]


def oom_kill(service: str, end: int, ask: Ask) -> Iterator[bytes]:
    """One reading of every container, at ``end``: the kernel killed ``service`` for memory and it started again.

    It is what cAdvisor publishes after that: the kill is counted, the container has a new start, and it was not
    made anew. The other containers are as they were.

    Args:
        service: The Compose service of the container.
        end: The time of the reading, in epoch seconds.
        ask: Reads the last values from the metrics database.

    Raises:
        ValueError: The database holds no container of that service.
    """
    last = {metric: ask(f'last_over_time({metric}{{job="cadvisor"}}[30d])') for metric in LIFETIME_METRICS}
    known = sorted({labels.get("service", "") for answers in last.values() for labels, _ in answers})
    if service not in known:
        raise ValueError(f"no container of the service {service!r}; there are: {', '.join(known) or 'none'}")
    for metric, answers in last.items():
        for labels, value in answers:
            if labels.get("service") == service and metric == "container_start_time_seconds":
                value = end
            if labels.get("service") == service and metric == "container_oom_events_total":
                value += 1
            line = {"metric": {"__name__": metric, **labels}, "values": [value], "timestamps": [end * 1000]}
            yield (json.dumps(line) + "\n").encode()


def chunks(lines: Iterable[bytes], size: int = 4 << 20) -> Iterator[bytes]:
    """Group the lines into pieces of about ``size`` bytes for a chunked upload."""
    held: List[bytes] = []
    weight = 0
    for line in lines:
        held.append(line)
        weight += len(line)
        if weight >= size:
            yield b"".join(held)
            held, weight = [], 0
    if held:
        yield b"".join(held)


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--url", required=True, help="the metrics database, e.g. http://127.0.0.1:8428")
    parser.add_argument("--days", type=float, default=35.0, help="days of history (default 35)")
    parser.add_argument("--interval", type=int, default=15, help="seconds between readings (default 15)")
    parser.add_argument("--end", type=int, default=None, help="the last reading, in epoch seconds (default now)")
    parser.add_argument(
        "--slow-route",
        default=None,
        metavar="ROUTE",
        help="write no history: only one minute, ending now, of a REST route that answers in 5 to 10 seconds",
    )
    parser.add_argument(
        "--oom-kill",
        default=None,
        metavar="SERVICE",
        help="write no history: only one reading, now, in which that service's container (rest, apiome-worker, …) "
        "was killed for memory and started again",
    )
    args = parser.parse_args(argv)
    if args.days <= 0 or args.interval <= 0:
        parser.error("--days and --interval must be more than 0")

    target = urllib.parse.urlsplit(args.url)
    if target.scheme != "http" or not target.hostname:
        parser.error("--url must be http://host:port")
    end = args.end if args.end is not None else int(time.time())
    history = None if args.slow_route or args.oom_kill else History(end, args.days, args.interval)
    began = time.monotonic()
    count = [0]

    connection = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=600)

    def ask(query: str) -> List[Tuple[Dict[str, str], float]]:
        connection.request("GET", "/api/v1/query?" + urllib.parse.urlencode({"query": query, "time": end}))
        response = connection.getresponse()
        text = response.read().decode(errors="replace")
        if response.status != 200:
            raise ValueError(f"the metrics database answered {response.status}: {text[:300]}")
        return [(one["metric"], float(one["value"][1])) for one in json.loads(text)["data"]["result"]]

    def written() -> Iterable[bytes]:
        if history:
            return series(history)
        if args.oom_kill:
            return list(oom_kill(args.oom_kill, end, ask))  # asked before the upload begins on the connection
        return slow_route(args.slow_route, end, args.interval)

    def counted(lines: Iterable[bytes]) -> Iterator[bytes]:
        for line in lines:
            count[0] += 1
            yield line

    try:
        lines = written()
        connection.request(
            "POST",
            "/api/v1/import",
            body=chunks(counted(lines)),
            headers={"Content-Type": "application/json"},
            encode_chunked=True,
        )
        response = connection.getresponse()
        text = response.read().decode(errors="replace")
        if response.status not in (200, 204):
            print(f"seed_metrics: the metrics database answered {response.status}: {text[:300]}", file=sys.stderr)
            return 1
        # Make what was written readable at once, instead of after the database's next flush.
        connection.request("POST", "/internal/force_flush", body=b"")
        flushed = connection.getresponse()
        flushed.read()
        if flushed.status not in (200, 204):
            print(f"seed_metrics: the flush was refused ({flushed.status}): wait a minute", file=sys.stderr)
    except OSError as exc:
        print(f"seed_metrics: cannot reach the metrics database at {args.url}: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"seed_metrics: {exc}", file=sys.stderr)
        return 1
    finally:
        connection.close()
    if args.oom_kill:
        print(f"seed_metrics: {args.oom_kill} was killed for memory and started again, now")
        return 0
    if history is None:
        print(f"seed_metrics: wrote one slow minute of {args.slow_route} ({count[0]} series), ending now")
        return 0
    print(
        f"seed_metrics: wrote {count[0]} series, {history.count} readings each "
        f"({args.days:g} days at {args.interval} s), in {time.monotonic() - began:.0f} s"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
