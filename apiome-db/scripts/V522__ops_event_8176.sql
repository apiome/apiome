-- The operations timeline: one row for each deploy, change and threshold crossing (#8176, OPS-1.5).
--
-- "What changed?" is the first question in an incident. Each REST process writes a `deploy` event
-- when it starts on a version it has not been seen on (`dedup_key`, so five replicas of one version
-- write one row). The monitor API (#8177) writes `threshold` events for the limits drawn on the
-- charts. A platform administrator may add a note to an event from the admin console; the monitor
-- site only reads.
--
-- Lock impact: CREATE TABLE / CREATE INDEX on a new, empty table take locks nothing else waits on.
--
-- Rollback:
--   DROP TABLE IF EXISTS apiome.ops_event;
--   The timeline recorded since the release is lost with the table. Roll apiome-rest back first:
--   it writes the table at start and reads it for GET /v1/ops/events.

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS apiome.ops_event (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    kind        text        NOT NULL,
    service     text        NOT NULL,
    summary     text        NOT NULL,
    version     text,
    dedup_key   text,
    note        text,
    noted_at    timestamptz,
    CONSTRAINT ops_event_kind_ck CHECK (kind IN ('deploy', 'change', 'threshold')),
    CONSTRAINT ops_event_summary_ck CHECK (length(summary) BETWEEN 1 AND 500),
    CONSTRAINT ops_event_note_ck CHECK (note IS NULL OR length(note) <= 2000)
);

-- One event for one key: replicas racing to record one version all hit this index.
CREATE UNIQUE INDEX IF NOT EXISTS ops_event_dedup_key_uq
    ON apiome.ops_event (dedup_key)
    WHERE dedup_key IS NOT NULL;

-- The timeline is read newest first, over a time range.
CREATE INDEX IF NOT EXISTS ops_event_occurred_at_idx
    ON apiome.ops_event (occurred_at DESC);

COMMENT ON TABLE apiome.ops_event IS
    'OPS-1.5 (#8176): the operations timeline. kind is deploy, change or threshold; dedup_key makes '
    'a recording idempotent (deploy:<service>:<version>:after:<previous event>). note is added by a platform admin only.';
