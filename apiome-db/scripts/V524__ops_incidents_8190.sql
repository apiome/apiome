-- The alert rules over time, and the incidents they show (#8190, OPS-1.17).
--
-- A scheduled job (`alert_rules`, every minute) works out each rule for the minutes since its last
-- run, from the metrics history, and records them here. Because it reads the history, the minutes
-- PostgreSQL or the worker was down are filled in by the first run after.
--
--   ops_rule_period      one row for each time a rule was off target or could not be read. A rule
--                        with no row at a time was quiet then.
--   ops_rule_evaluation  one row: from when and up to when the rules were worked out.
--   ops_incident         one row for each period off target in which a rule fired, and three short
--                        lines a platform administrator writes in the admin console. The monitor
--                        site only reads.
--
-- Nothing here sends an alert.
--
-- Lock impact: CREATE TABLE / CREATE INDEX on new, empty tables take locks nothing else waits on.
--
-- Rollback:
--   DROP TABLE IF EXISTS apiome.ops_incident, apiome.ops_rule_period, apiome.ops_rule_evaluation;
--   DELETE FROM apiome.job_schedule WHERE name = 'alert_rules';
--   The lines written on incidents are lost with the table; the rest is worked out again from the
--   metrics history, as far back as that is kept. Roll apiome-rest back first.

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS apiome.ops_rule_period (
    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rule       text        NOT NULL,
    state      text        NOT NULL,
    started_at timestamptz NOT NULL,
    fired_at   timestamptz,
    ended_at   timestamptz,
    CONSTRAINT ops_rule_period_rule_ck CHECK (length(rule) BETWEEN 1 AND 64),
    CONSTRAINT ops_rule_period_state_ck CHECK (state IN ('off_target', 'not_read')),
    CONSTRAINT ops_rule_period_fired_ck CHECK (fired_at IS NULL OR (state = 'off_target' AND fired_at >= started_at)),
    CONSTRAINT ops_rule_period_ended_ck CHECK (ended_at IS NULL OR ended_at > started_at)
);

-- A rule is in one state at a time: it has at most one period that is still open.
CREATE UNIQUE INDEX IF NOT EXISTS ops_rule_period_open_uq
    ON apiome.ops_rule_period (rule)
    WHERE ended_at IS NULL;

-- The periods that reach into a time range.
CREATE INDEX IF NOT EXISTS ops_rule_period_ended_at_idx
    ON apiome.ops_rule_period (ended_at);

CREATE TABLE IF NOT EXISTS apiome.ops_rule_evaluation (
    singleton       boolean     PRIMARY KEY DEFAULT true,
    evaluated_from  timestamptz NOT NULL,
    evaluated_until timestamptz NOT NULL,
    CONSTRAINT ops_rule_evaluation_singleton_ck CHECK (singleton),
    CONSTRAINT ops_rule_evaluation_order_ck CHECK (evaluated_until >= evaluated_from)
);

CREATE TABLE IF NOT EXISTS apiome.ops_incident (
    id               uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    started_at       timestamptz NOT NULL,
    noticed_at       timestamptz NOT NULL,
    ended_at         timestamptz,
    rules            text[]      NOT NULL,
    saw              text,
    cause            text,
    changed          text,
    lines_updated_at timestamptz,
    CONSTRAINT ops_incident_noticed_ck CHECK (noticed_at >= started_at),
    CONSTRAINT ops_incident_ended_ck CHECK (ended_at IS NULL OR ended_at > started_at),
    CONSTRAINT ops_incident_rules_ck CHECK (cardinality(rules) >= 1),
    CONSTRAINT ops_incident_lines_ck CHECK (
        COALESCE(length(saw), 0) <= 200 AND COALESCE(length(cause), 0) <= 200 AND COALESCE(length(changed), 0) <= 200
    )
);

-- Incidents are listed newest first, over a time range.
CREATE INDEX IF NOT EXISTS ops_incident_started_at_idx
    ON apiome.ops_incident (started_at DESC);

COMMENT ON TABLE apiome.ops_rule_period IS
    'OPS-1.17 (#8190): when each alert rule was off target (fired_at: when it fired, NULL when it never '
    'did) or could not be read (not_read). No row at a time: quiet.';
COMMENT ON TABLE apiome.ops_rule_evaluation IS
    'OPS-1.17 (#8190): one row. The first and the last minute the alert rules were worked out for.';
COMMENT ON TABLE apiome.ops_incident IS
    'OPS-1.17 (#8190): a period off target in which a rule fired. saw, cause and changed are written by a '
    'platform admin only.';
