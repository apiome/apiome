-- The role the metrics exporter reads PostgreSQL with (OPS-1.4, #8175).
--
-- The operations dashboard graphs connections, locks, the cache, the write-ahead log and table sizes.
-- `postgres-exporter` in docker-compose.prod.yml reads them from PostgreSQL's own statistics views, with
-- the queries in deploy/metrics/postgres-queries.yml. This script creates the role it signs in as,
-- apiome_metrics, which may read statistics and no customer's row.
--
-- * It is a member of pg_monitor: every session, statement and setting in the statistics views.
-- * It has no right in the schema apiome, not even USAGE, so no table, view, sequence or function
--   there can be read or called. Sizes and row counts need no right on the table.
-- * pg_monitor shows the text of running statements (pg_stat_activity.query), which can hold a value.
--   The queries never read that column. Keep the role's password as carefully as the others'.
-- * The role has no password and cannot sign in (NOLOGIN) until an operator turns that on. See
--   "What the metrics database reads from PostgreSQL and the machine" in
--   docs/runbooks/PRODUCTION_DEPLOY.md (section 4.10). Until then the dashboard has no PostgreSQL numbers.
-- * A query waits 1 second for a lock and runs for 5: a table locked by a migration costs one reading,
--   never a queue behind the exporter. Its transactions are read-only. At most 3 connections.
--
-- Running it again, or on a server where the role exists (roles belong to the server, not to one
-- database), takes back every grant it has in this schema and sets the limits again. Its password and
-- LOGIN are left as they are.
--
-- Needs CREATEROLE (or a superuser) when the role does not exist yet. A migrating role that may not
-- grant pg_monitor gets a warning with the statement to run as an administrator: numbers for a graph
-- must not stop a migration.
--
-- Lock impact: catalog changes only; no table is locked or rewritten.
--
-- Rollback notes (stop postgres-exporter first; DROP ROLE needs every database rolled back):
--   DROP OWNED BY apiome_metrics; DROP ROLE apiome_metrics;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'apiome_metrics') THEN
    BEGIN
      CREATE ROLE apiome_metrics NOLOGIN;
    EXCEPTION WHEN duplicate_object OR unique_violation THEN
      NULL; -- Another database of this server was migrated at the same moment.
    END;
  END IF;

  BEGIN
    GRANT pg_monitor TO apiome_metrics;
  EXCEPTION WHEN insufficient_privilege THEN
    RAISE WARNING 'apiome_metrics is not in pg_monitor. As an administrator of the server, run: GRANT pg_monitor TO apiome_metrics;';
  END;
END
$$;

ALTER ROLE apiome_metrics CONNECTION LIMIT 3;
ALTER ROLE apiome_metrics SET default_transaction_read_only = on;
ALTER ROLE apiome_metrics SET lock_timeout = '1s';
ALTER ROLE apiome_metrics SET statement_timeout = '5s';

REVOKE ALL ON SCHEMA apiome FROM apiome_metrics;
REVOKE ALL ON ALL TABLES IN SCHEMA apiome FROM apiome_metrics;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA apiome FROM apiome_metrics;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA apiome FROM apiome_metrics;
