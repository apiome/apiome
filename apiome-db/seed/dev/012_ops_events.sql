-- Dev seed: the monitor site's timeline and track record (OPS-1.17, #8190; OPS-1.11, #8182): the deploys of
-- the last month, and the record of the design's incident and of an older one.
--
-- scripts/test-stack.sh up --with metrics seeds 35 days of metrics history with two incidents in it, 23 days
-- and 2 h 40 min before it was written (scripts/test-stack/seed_metrics.py). The deploys here go with them: the
-- second and the last came shortly before an incident, so each of those "needed a fix"; the others did not.
-- The last incident is the one of the design (docs/mockups/ops-dashboard/index.html): an export pool too small
-- for one bulk export. It starts 2 h 40 min before, just after a deploy; an alert is marked on the timeline
-- while the queue grows, and the change that ended it (the export pool raised from 2 to 4) after it.
--
-- The alert rules find both incidents in the metrics history. What they cannot find is seeded here: the three
-- lines a platform administrator writes. The job that records incidents keeps a row, and its lines, when it
-- finds the same times in the history, and sets the times and the rules to what it found. Without --with
-- metrics the two rows stay as written.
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

INSERT INTO apiome.ops_event (id, occurred_at, kind, service, summary)
VALUES
  ('00000000-0000-4000-8000-000000000086', now() - interval '153 minutes', 'threshold', 'apiome-worker',
   'Oldest export waiting over 10 min'),
  ('00000000-0000-4000-8000-000000000087', now() - interval '102 minutes', 'change', 'apiome-worker',
   'Export pool raised from 2 to 4')
ON CONFLICT (id) DO NOTHING;

INSERT INTO apiome.ops_incident (id, started_at, noticed_at, ended_at, rules, saw, cause, changed, lines_updated_at)
VALUES
  ('00000000-0000-4000-8000-000000000091',
   now() - interval '23 days 4 hours 57 minutes', now() - interval '23 days 4 hours 54 minutes',
   now() - interval '23 days 4 hours 42 minutes', ARRAY['slow_requests'],
   'Sign-in failed for some people', 'A deploy carried a wrong setting',
   'Rolled back; the setting is now checked at start', now() - interval '23 days'),
  ('00000000-0000-4000-8000-000000000092',
   now() - interval '155 minutes', now() - interval '147 minutes', now() - interval '116 minutes',
   ARRAY['slow_requests'],
   'Exports queued and REST slow', 'Export pool too small for one bulk export',
   'Pool raised from 2 to 4', now() - interval '100 minutes')
ON CONFLICT (id) DO NOTHING;
