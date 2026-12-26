# Agent invocation audit & usage rollups (AGX-3.3)

**Ticket:** AGX-3.3 ([#4539](https://github.com/apiome/apiome/issues/4539)). Schema: apiome-db
`V271__agent_invocations_agx_3_3.sql`. Code: [`apiome_mcp.agent_invocations`](../src/apiome_mcp/agent_invocations.py)
(write path), [`apiome_mcp.agent_usage_sweep`](../src/apiome_mcp/agent_usage_sweep.py) (rollups + retention).

A tenant can answer *which agent called which tool, when, how fast, with what outcome*, while
Apiome keeps none of the request or response bodies by default.

## Tables

| Table | One row per | Holds |
|---|---|---|
| `agent_invocations` | agent `tools/call` | tenant, key, toolset, tool, target (`prod`/`mock`), `invoked_at` (+ UTC `invoked_day`), `latency_ms`, `outcome`, `error_code`, upstream `http_status`, `request_bytes`, `response_bytes`, `sampled` |
| `agent_invocation_samples` | sampled call (opt-in only) | request/response body text, each ≤ 16 KiB, truncation flags. No headers. |
| `agent_invocation_daily` | tenant × UTC day × key × toolset × tool × target | calls by outcome, `errors`, latency p50/p95/p99/max/sum, request/response bytes |
| `agent_invocation_rollup_days` | UTC day | when it was rolled up, and when it became final |

Outcomes: `success`, `upstream_error` (upstream answered with an error or was unreachable),
`validation_failure` (arguments refused before the upstream), `quota_rejected` (AGX-3.2 limit),
`internal_error`. Every non-success row carries a machine `error_code`
(`^[a-z][a-z0-9_.]{0,63}$`, e.g. `upstream_timeout`); a success row never does.

`key_id` and `toolset_id` have no foreign key, so revoking or deleting a key or toolset never rewrites
history. Deleting the tenant deletes everything. Rows are write-once.

## Writing rows (AGX-2.1 call path)

Wrap each `tools/call` in `audit_invocation`. It writes **exactly one** row when the block exits:

```python
access = current_agent_access()
policy = await load_body_capture_policy(pool, access.key.tenant_id, access.key.toolset_id)
async with audit_invocation(pool, access.key, tool_name=name, target=target,
                            request_bytes=len(raw_args.encode()), capture=policy) as audit:
    ...
    audit.attach_bodies(request_body=raw_args, response_body=text)   # kept only if sampled
    audit.succeeded(http_status=200, response_bytes=len(text.encode()))
    # or: audit.failed(InvocationOutcome.UPSTREAM_ERROR, "upstream_http_error", http_status=502)
```

| Block ends with | Recorded as |
|---|---|
| `succeeded(...)` | `success` |
| `failed(outcome, code, ...)` | that outcome and code |
| an exception, `classify(exc)` returns `(outcome, code)` | that outcome and code; the exception propagates |
| an exception, not classified | `internal_error` / `unhandled_exception`; the exception propagates |
| nothing reported, no exception | `internal_error` / `outcome_not_reported` |

**Batched (DBP-1.21).** Under the agent lifespan the row is not written while the agent waits: it
is queued on the pool's `AuditWriter` (`apiome_mcp.audit_writer`), which writes queued rows as one
multi-row INSERT per table every `APIOME_MCP_AUDIT_FLUSH_INTERVAL_MS` and everything left on a
graceful shutdown. The row's id is generated in-process so a body sample can reference it. The
queue is bounded (`APIOME_MCP_AUDIT_QUEUE_MAX_ROWS`); a row submitted to a full queue is dropped and
logged as `audit_rows_dropped`. Quota refusals are queued the same way, at most one row per key per
second, so a client retrying in a loop cannot fill the queue.

When the database cannot be reached, the rows stay queued and the writer tries again after 1 s, then
at doubling intervals up to 30 s (`audit_flush_deferred`). A shutdown waits at most
`APIOME_MCP_AUDIT_CLOSE_TIMEOUT_SECONDS` for the last rows and logs how many it could not write
(`audit_rows_unwritten_at_close`). The running counts are logged as `audit_writer_stats`, at most once
a minute and only when they changed.

Recording never breaks a call. If the INSERT fails, the error is logged
(`agent_invocation_record_failed`) and the call's own result or exception is unchanged.

Calls refused **before** the tool runs (missing/invalid key, unknown or non-permitted tool) are not
invocations. The key may be unknown and the tool name is chosen by the caller.
`apiome_mcp.agent_access` logs them.

## Sampled body capture (opt-in, bounded)

Bodies are captured only when a toolset opts in:

```sql
UPDATE apiome.agent_toolsets
SET body_capture_rate = 0.05, body_capture_until = now() + interval '2 days'
WHERE id = '<toolset>' AND tenant_id = '<tenant>';
```

- `body_capture_rate` is 0..1 and defaults to `0`, which captures nothing. While it is above 0,
  `body_capture_until` is required.
- When written, the window may end at most **7 days** ahead (trigger). Capture stops when the window
  closes.
- The sampling decision is made once per call. Each body is cut to 16 KiB on a character boundary.
- Samples are purged after **7 days**, whatever the tier. They are also deleted with their
  invocation.

There is no API or UI for this setting yet; setting it is an operator action.

## Rollups and retention

The sweep runs every `APIOME_MCP_AGENT_USAGE_SWEEP_INTERVAL_SECONDS` (default 1 h) inside the
server, or once via `apiome-mcp agent-usage sweep`. Each tick holds the session advisory lock
`pg_try_advisory_lock(hashtext('apiome.agent_usage_sweep'))`, so on a multi-instance deployment
only one instance works per tick. Since DBP-1.23 (#7206, migration V429) every step commits on its
own, so a long tick never holds one transaction open:

1. **Rollups, one day per transaction.** `agent_invocation_open_days(now)` lists the open UTC days:
   from the day after the newest final day, reaching back (by a loose scan of the distinct raw
   days, one index descent per day) to any raw day that is not final. For each,
   `rollup_agent_invocation_day(day, now, grace)` recomputes only the groups (tenant, key,
   toolset, tool, target) with a call since the day's previous rollup minus the grace period,
   each from all of its rows that day, so the percentiles are exact. A day becomes **final**
   once it ended more than `APIOME_MCP_AGENT_USAGE_FINALIZE_GRACE_HOURS` ago (default 6), and a
   final day is never recomputed. The grace period must exceed the longest call: the incremental
   rollup relies on it too (a row written after a rollup started after that rollup minus the
   grace).
2. **Purges, one batch per transaction**, each repeated until a batch deletes fewer than
   `APIOME_MCP_AGENT_USAGE_SWEEP_BATCH_SIZE` rows or `APIOME_MCP_AGENT_USAGE_SWEEP_TIME_BUDGET_SECONDS`
   (default 300) have passed. Every purge runs at least one batch; what is left goes on the next
   tick, and the CLI says so.
   - `purge_agent_invocations` deletes raw rows that are past the tenant's tier retention **and**
     on a final day, oldest first per tenant. Every pruned row was therefore already counted, and
     rollups are never touched.
   - `purge_agent_invocation_samples` deletes samples older than 7 days.
   - `purge_agent_invocation_rollups` deletes rollups past the tier's rollup retention.
   - `purge_upstream_credential_uses(APIOME_MCP_AGENT_UPSTREAM_USE_RETENTION_DAYS, …)` applies the
     AGX-2.2 ledger retention.
   - `purge_mcp_access_audit(APIOME_MCP_ACCESS_AUDIT_RETENTION_DAYS, …)` (default 365 days) and
     `purge_mcp_capability_denials(APIOME_MCP_CAPABILITY_DENIAL_RETENTION_DAYS, …)` (default 90
     days) apply the MCP audit retention.

Every purge reads its rows from one index range (`(tenant_id, invoked_at)`, the rollups' primary
key, or the `(used_at)` / `(at)` indexes V429 adds), so a tick with nothing to do reads a few index
pages whatever the table sizes. The tenant-tier purges find their tenants with a loose scan of the
tenants that have rows, not of every tenant.

### Keeping up (DBP-1.23)

Before V429 each purge deleted one batch per tick: at most 240,000 raw rows a day with the
defaults, against a top-tier key that may make 1,000,000 calls a day. Simulated on the scale
database (one tenant at 1,000,000 calls a day, a 2-day raw retention, hourly ticks with the
defaults), the raw table levelled off at 1,999,968 rows — 48 hours of calls — from hour 48 to
hour 120, each tick deleting the hour's 41,666 expired rows in about a second (two open days rolled
up). With V271's one batch per tick it would have grown by about 760,000 rows a day. A tick with
nothing to delete reads two index-only descents (the loose scan of tenants) and one empty index
range per tenant for the raw purge. The credential-use purge deletes about 590,000 rows a second
(10,000-row batches of 12–26 ms).

The simulation compresses 120 hours into minutes, so autovacuum fell behind (about 3 million dead
tuples) and late ticks slowed to a few seconds; in real time, check `n_dead_tup` on
`agent_invocations` and tune autovacuum for the table if it lags.

### Partitioning (evaluated, not adopted)

`agent_invocations` is retained per tenant tier (7, 30 or 90 days, or forever), so dropping a day
or month partition would only remove days past the longest retention of any tenant; the
per-tenant deletes would still be needed. A partitioned table's primary key must also include the
partition key, which the `agent_invocation_samples` foreign key to `agent_invocations (id)` does
not allow. `upstream_credential_uses` has one global retention, but it writes at most one row per
upstream call and the batched delete through `(used_at)` keeps up without partitions to create
ahead of time.

### Per-tier retention (`licenses.seats`)

| Tier | `agent_invocation_retention_days` (raw) | `agent_usage_rollup_retention_days` (rollups) |
|---|---|---|
| Free (and unlicensed tenants) | 7 | 90 |
| Paid | 30 | 395 |
| Sponsor | 90 | 730 |

V271 seeds these values fill-if-absent, so an operator's own value is kept. A negative value keeps
rows forever. Raw retention is at least 1 day. A missing or non-numeric key falls back to Free.

## For later tickets

- **AGX-2.1 (#4533)** wraps every `tools/call` in `audit_invocation`
  ([`agent_invocation_proxy`](../src/apiome_mcp/agent_invocation_proxy.py)): `success`,
  `validation_failure` (`invalid_arguments`), `upstream_error` (the reason, e.g. `upstream_timeout`)
  or `internal_error`. The body-capture opt-in is read with the toolset manifest, not a second query.
- **AGX-3.2 (#4538)** counts today's calls per key from `agent_invocations` with V272's
  `agent_key_call_count` (served by `idx_agent_invocations_key_time`). `AgentQuotaMiddleware` refuses calls over
  a limit before the tool runs and writes their `quota_rejected` rows itself, so the AGX-2.1 call
  path audits only the calls it was given. See [`AGENT_QUOTAS.md`](AGENT_QUOTAS.md).
- **AGX-3.4 (#4540)** charts read `agent_invocation_daily`. For today's partial day, the current
  day's rollup is refreshed every tick (incrementally since DBP-1.23).
- **AGX-3.5 (#4541)** anomaly detection reads rollups for baselines and raw rows for the recent
  window.
