#!/usr/bin/env python3
"""Write a history of metrics into the test stack's metrics database (OPS-1.6, #8177).

The monitor API answers the dashboard's panels from a VictoriaMetrics. A stack started a minute ago
has a minute of history, so a 30-day view would be empty and its speed could not be measured. This
writes ``--days`` of history (35 by default), one reading every ``--interval`` seconds (15, as
production collects), under the names and labels the services really publish
(``apiome-docs/docs/admin/operating-apiome.mdx`` › Metrics history):

* requests of REST by route, method and status class as a histogram, and of the UI, Browse, MCP
  and the mock; requests in flight; SQL statements per request; open streams; sign-ins;
* the job queue by kind, worker slots, jobs finished, schedule lag, import and export failures;
* ``up`` for each of the seven services.

It is the same history every time for a given end time (no randomness but a fixed seed), and it
has things to look at:

* an incident 2 h 40 min before the end: REST slow and failing, jobs queueing;
* an older incident 23 days before the end;
* the mock stopped for 3 hours, 14 hours before the end (``up`` 0, its other series absent);
* the metrics database itself stopped for 8 hours, 11 days before the end: **a gap in everything**,
  long enough to show in the 30-day view, whose step is 3 hours;
* REST restarted 5 days before the end: its counters start again from zero.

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
from typing import Dict, Iterable, Iterator, List, Sequence, Tuple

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
}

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

# kind -> jobs waiting when calm, share of the incident's queue
JOB_KINDS = (
    ("import", 2.0, 0.25),
    ("export", 3.1, 1.0),
    ("auto_export", 4.4, 0.55),
    ("lint", 1.1, 0.12),
    ("mcp_discovery", 6.6, 0.2),
    ("repository_poll", 5.3, 0.3),
)
JOB_POOLS = (("export", 4, 34.0, 78.0), ("import", 4, 24.0, 24.0), ("scheduled", 2, 18.0, 6.0))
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
        yield h.line(labels("apiome_job_pool_slots", "apiome-worker", pool=pool), [slots] * n, worker)
        yield h.line(
            labels("apiome_job_pool_slots_busy", "apiome-worker", pool=pool),
            [
                round(slots * min(100.0, max(0.0, busy * day[i] + 9 * noise[6][i] + hot_busy * incident[i])) / 100, 2)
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
    for kind, code, adapter, per_second in FAILURES:
        yield h.line(
            labels("apiome_import_export_failures_total", "apiome-worker", kind=kind, code=code, adapter=adapter),
            counter("apiome-worker", per_second, per_second * 30),
            worker,
        )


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
    args = parser.parse_args(argv)
    if args.days <= 0 or args.interval <= 0:
        parser.error("--days and --interval must be more than 0")

    target = urllib.parse.urlsplit(args.url)
    if target.scheme != "http" or not target.hostname:
        parser.error("--url must be http://host:port")
    end = args.end if args.end is not None else int(time.time())
    history = None if args.slow_route else History(end, args.days, args.interval)
    began = time.monotonic()
    count = [0]

    def counted() -> Iterator[bytes]:
        for line in series(history) if history else slow_route(args.slow_route, end, args.interval):
            count[0] += 1
            yield line

    connection = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=600)
    try:
        connection.request(
            "POST",
            "/api/v1/import",
            body=chunks(counted()),
            headers={"Content-Type": "application/json"},
            encode_chunked=True,
        )
        response = connection.getresponse()
        text = response.read().decode(errors="replace")
        if response.status not in (200, 204):
            print(f"seed_metrics: the metrics database answered {response.status}: {text[:300]}", file=sys.stderr)
            return 1
        # Make what was written readable at once, instead of after the database's next flush.
        connection.request("GET", "/internal/force_flush")
        connection.getresponse().read()
    except OSError as exc:
        print(f"seed_metrics: cannot reach the metrics database at {args.url}: {exc}", file=sys.stderr)
        return 1
    finally:
        connection.close()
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
