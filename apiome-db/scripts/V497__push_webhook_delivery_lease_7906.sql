-- A lease-expiry path for push webhook deliveries (JOB-1.8, #7906; fixes #7537).
--
-- A delivery claimed as `processing` by a worker that then stopped (restart, OOM kill, deploy)
-- stayed there forever: the claim only reads `pending` and `retrying`, and nothing else moved a row
-- out of `processing`. apiome-rest now applies the job contract's stuck-job rule to the table at the
-- start of every delivery tick (Database.reclaim_stale_push_webhook_deliveries): a row claimed
-- longer than APIOME_WEBHOOK_DELIVERY_LEASE_SECONDS ago counts the lost attempt and goes back to
-- `retrying`, or to `dead_letter` once it has used its attempts.
--
-- The claim stamps `updated_at`, so the lease is measured from it. This script adds the index that
-- scan reads: `processing` rows by `updated_at`, oldest first. `processing` rows are only the
-- deliveries in flight, so the index stays a handful of entries.
--
-- Lock impact: CREATE INDEX takes a SHARE lock on apiome.push_webhook_delivery_events for the
-- build, blocking writes to it (new deliveries, attempt results) for that time. The partial index
-- reads the table once and keeps only `processing` rows; on a large table build it ahead with
--   CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_push_webhook_delivery_events_processing
--     ON apiome.push_webhook_delivery_events (updated_at) WHERE status = 'processing';
-- and this script then finds it in place.
--
-- Rollback notes:
--   DROP INDEX IF EXISTS apiome.idx_push_webhook_delivery_events_processing;
--   The reclaim still works without it, by a scan of the table.

SET search_path TO apiome, public;

CREATE INDEX IF NOT EXISTS idx_push_webhook_delivery_events_processing
    ON apiome.push_webhook_delivery_events (updated_at)
    WHERE status = 'processing';

COMMENT ON INDEX apiome.idx_push_webhook_delivery_events_processing IS
    'Deliveries in flight by claim time: the lease-expiry scan of the webhook delivery tick (#7537, #7906)';
