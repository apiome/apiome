-- Dev seed: deploys of the last month, for the monitor site's timeline and track record (OPS-1.17, #8190).
--
-- scripts/test-stack.sh up --with metrics seeds 35 days of metrics history with two incidents in it, 23 days
-- and 2 h 40 min before it was written (scripts/test-stack/seed_metrics.py). The deploys here go with them: the
-- second and the last came shortly before an incident, so each of those "needed a fix"; the others did not.
-- The incidents themselves are not seeded: the alert rules find them in the metrics history.
--
-- The versions are made up and older than any real one, so that REST's own deploy follows them. DEV ONLY.
--
-- Idempotent like every other seed file: fixed ids, ON CONFLICT DO NOTHING.

INSERT INTO apiome.ops_event (id, occurred_at, kind, service, summary, version)
VALUES
  ('00000000-0000-4000-8000-000000000081', now() - interval '30 days', 'deploy', 'rest-api', 'rest-api 0.1.0 deployed', '0.1.0'),
  ('00000000-0000-4000-8000-000000000082', now() - interval '23 days 5 hours 20 minutes', 'deploy', 'rest-api', 'rest-api 0.2.0 deployed', '0.2.0'),
  ('00000000-0000-4000-8000-000000000083', now() - interval '12 days', 'deploy', 'rest-api', 'rest-api 0.3.0 deployed', '0.3.0'),
  ('00000000-0000-4000-8000-000000000084', now() - interval '26 hours', 'deploy', 'rest-api', 'rest-api 0.4.0 deployed', '0.4.0'),
  ('00000000-0000-4000-8000-000000000085', now() - interval '167 minutes', 'deploy', 'rest-api', 'rest-api 0.5.0 deployed', '0.5.0')
ON CONFLICT (id) DO NOTHING;
