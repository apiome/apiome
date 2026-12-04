-- Agreement terms get one shape — CAG-1.2 (#6976), the SLA Definition Editor.
--
-- CAG-1.1 (V480) stored each term type with its own fields (`target_percent`, `percentile` +
-- `threshold_ms`, `requests` + `per`, `max_days`). From CAG-1.2 every term has the same fields, which
-- the terms editor reads and writes, and a new type, `error_rate`:
--
--   { "type", "metric", "target", "window", "breach_consequence", id?, title?, description?,
--     exclusions?, scope?, delete_on_termination? (data_retention only) }
--
--   uptime          metric uptime_percent                               target = target_percent
--   latency         metric p50 | p90 | p95 | p99                         target = threshold_ms
--   error_rate      metric error_percent | server_error_percent         (new)
--   rate_limit      metric requests_per_second | _minute | _hour | _day target = requests
--   data_retention  metric retention_days                               target = max_days
--
--   window              rolling_24h | monthly | quarterly | yearly
--   breach_consequence  {"type": "notification"} | {"type": "credit", "credit_percent"} | {"type": "termination"}
--
-- apiome-rest's `app.agreement_model` checks the shape before writing, as before.
--
-- This script rewrites the live `agreement.terms` of any agreement still holding a term in the
-- CAG-1.1 shape (a term without `metric`): the fields are renamed as above, `window` is kept for
-- uptime and is `monthly` for the other types (CAG-1.1 measured them over no window), and the breach
-- consequence is `notification` (CAG-1.1 had none). Nothing else changes: the version number, the
-- status and the dates stay, no event is written, and `agreement_version` snapshots are write-once,
-- so they keep the shape they were written in (apiome-rest reads a snapshot's terms as stored).
--
-- Online: one UPDATE over the agreements holding an old-shape term (none once it has run once).
--
-- Rollback notes: the rewrite is not undone (the old fields are derivable from the new ones). Restore
-- the V480 comment with
--   COMMENT ON COLUMN apiome.agreement.terms IS
--     'Array of typed terms, discriminated by type: uptime | latency | rate_limit | data_retention';
--   COMMENT ON COLUMN apiome.agreement_version.terms IS NULL;

SET search_path TO apiome, public;

-- Each term in the CAG-1.2 shape, in its place; a term that already has `metric` is kept as it is.
UPDATE agreement AS a
SET terms = (
    SELECT coalesce(
        jsonb_agg(
            CASE
                WHEN t.term ? 'metric' THEN t.term
                ELSE jsonb_strip_nulls(
                    jsonb_build_object(
                        'type', t.term->>'type',
                        'id', t.term->'id',
                        'description', t.term->'description',
                        'breach_consequence', jsonb_build_object('type', 'notification'),
                        'window', CASE
                            WHEN t.term->>'type' = 'uptime' THEN coalesce(t.term->>'window', 'monthly')
                            ELSE 'monthly'
                        END
                    )
                    || CASE t.term->>'type'
                        WHEN 'uptime' THEN
                            jsonb_build_object('metric', 'uptime_percent', 'target', t.term->'target_percent')
                        WHEN 'latency' THEN
                            jsonb_build_object('metric', t.term->'percentile', 'target', t.term->'threshold_ms')
                        WHEN 'rate_limit' THEN
                            jsonb_build_object('metric', 'requests_per_' || (t.term->>'per'), 'target', t.term->'requests')
                        WHEN 'data_retention' THEN
                            jsonb_build_object(
                                'metric', 'retention_days',
                                'target', t.term->'max_days',
                                'delete_on_termination', coalesce(t.term->'delete_on_termination', 'true'::jsonb)
                            )
                        ELSE '{}'::jsonb
                    END
                )
            END
            ORDER BY t.position
        ),
        '[]'::jsonb
    )
    FROM jsonb_array_elements(a.terms) WITH ORDINALITY AS t(term, position)
)
WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(a.terms) AS t(term) WHERE NOT (t.term ? 'metric'));

COMMENT ON COLUMN agreement.terms IS
    'Array of SLA clauses, each {type, metric, target, window, breach_consequence, …}; type: uptime | latency | error_rate | rate_limit | data_retention (CAG-1.2, #6976)';
COMMENT ON COLUMN agreement_version.terms IS
    'The terms as they were at this version, in the shape of their time (CAG-1.1 per-type fields before V481)';
