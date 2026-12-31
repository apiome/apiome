# 3. The metrics history is kept in VictoriaMetrics

**Status:** accepted, 2026-12-31 · **Decided by:** the owner chose a separate database (2026-12-24); the ticket recommended VictoriaMetrics ([#8172](https://github.com/apiome/apiome/issues/8172))

## Problem

The operations dashboard ([#8171](https://github.com/apiome/apiome/issues/8171)) draws graphs over time. Apiome's request metrics live in each process's memory: they reset on restart, and each replica has its own. Queue and backup numbers are readings of now. Nothing can be graphed over a month.

Something has to collect each service's numbers every 15 seconds and keep them for at least 60 days: the dashboard compares a 30-day range with the 30 days before it.

## Decision

**A single-node VictoriaMetrics, `victoriametrics` in `docker-compose.prod.yml`, collects and keeps the history.**

- **It pulls.** Every 15 seconds it reads each service's metrics in the Prometheus format (`deploy/metrics/scrape.yml`), and its own.
- **It is private.** No published port and no route in `deploy/Caddyfile`. Only services on the Compose network reach it; the browser never does (the monitor API, [#8177](https://github.com/apiome/apiome/issues/8177), asks it on the dashboard's behalf).
- **The product never needs it.** No service waits for it at start or calls it to serve a user. Stopped, it loses the history of the time it was stopped, and nothing else.
- **Retention is a setting,** `APIOME_METRICS_RETENTION`, `60d` by default.
- **It is not backed up.** Losing it loses graphs, not anyone's data.
- **It is limited:** 512 MB of memory and half a processor by default, and it stops writing before the disk it shares with PostgreSQL fills.

## Why

| | VictoriaMetrics (single node) | Prometheus |
| --- | --- | --- |
| Containers | One: collects, stores, answers queries | One: collects, stores, answers queries |
| Reads the Prometheus format, answers PromQL | Yes (MetricsQL is a superset) | Yes |
| Disk, measured | 1.11 bytes a sample (below) | About 1–2 bytes a sample, as its documentation gives |
| Memory | Lower for the same series; a cache limit relative to the container's | Grows with series and queries; no cache limit |
| Retention | By time (`-retentionPeriod`) | By time or by size |
| Stops before the disk is full | Yes (`-storage.minFreeDiskSpaceBytes`) | No: a full disk stops it with an error |
| Its own metrics | Scrapes itself (`-selfScrapeInterval`), so *Cost of watching* ([#8195](https://github.com/apiome/apiome/issues/8195)) has them | Scrapes itself through a scrape job |
| Licence | Apache 2.0 | Apache 2.0 |

Both would work. VictoriaMetrics needs less memory on a machine that also runs PostgreSQL and every service, keeps more on the same disk, and stops writing instead of filling the disk PostgreSQL needs. Prometheus's one advantage here, a retention by size, matters less once writing stops at a free-space floor.

The measurement: 1,000 series shaped like Apiome's planned metrics (histogram buckets and counters, many of them quiet, and noisy gauges), 7 days at 15 seconds, 40,320,000 samples, written into VictoriaMetrics 1.159.0 and merged: 44,706,712 bytes on disk. That is about 190 KB per series per month. The runbook (`PRODUCTION_DEPLOY.md` §4.10) turns it into an estimate and says how to measure a real installation.

## Options not chosen

- **Prometheus.** Above.
- **Keeping the history in PostgreSQL.** One database fewer, but the dashboard must keep working when PostgreSQL is down ([#8196](https://github.com/apiome/apiome/issues/8196)), and a metrics write every 15 seconds for each series would load the database the product needs.
- **A hosted service** (Grafana Cloud, Datadog). Sends the numbers out of the installation, and is a cost and an account per install.
- **VictoriaMetrics cluster, or Prometheus with remote storage.** For one machine, more containers and nothing gained.

## What it costs

- One more container to upgrade. The image is pinned (`victoriametrics/victoria-metrics:v1.159.0`); `deploy-proxy.yml` tests the same version.
- Disk: about 190 KB per series per month, 60 days kept by default.
- A history that starts on the day it is deployed. Nothing before that can be recovered.
- Queries are written in MetricsQL. Plain PromQL works too, so moving to Prometheus later keeps the queries.

## How hard it is to undo

Easy. The services publish the Prometheus format whatever collects it. Prometheus can read the same `deploy/metrics/scrape.yml`; only the history so far would be lost, or exported first (`/api/v1/export`).
