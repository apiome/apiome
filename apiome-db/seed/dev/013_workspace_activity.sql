-- Dev seed: what the seeded workspaces did in the last three weeks, for the Adoption counts (OPS-1.24, #8199).
--
-- The hourly job product_use calls a workspace active in a week when it did something on at least two
-- different days of it. A week is seven full UTC days: week 0 ended at the last midnight. These rows make the
-- seeded stack's counts ones you can check by hand (apiome-docs/docs/admin/test-a-change.mdx):
--
--   * Acme Corp: active in weeks 0, 1 and 2. In week 0 it browsed the library on two days, opened a quality
--     report once, and asked 5 questions over MCP, on two days.
--   * Globex Inc: the library on one day of week 0, which is not active; active in week 1. It went quiet.
--   * Aurora Labs: active in week 2 only: in the last 4 weeks.
--   * Borealis Studio and Cascade Foundation did nothing: quiet for longer.
--
-- So: 1 workspace active this week, 2 in the last 4 weeks, 2 quiet for longer; 1 went quiet; of the 1 active,
-- 1 browsed the library, 1 looked at a quality score and 1 asked over MCP; 1 workspace asks, 5 questions.
--
-- Days are counted back from today (UTC), so the rows are only written into an empty table: seeding again on
-- another day adds nothing. DEV ONLY.

INSERT INTO apiome.workspace_activity_day (tenant_id, day, action, times)
SELECT s.tenant_id::uuid, (now() AT TIME ZONE 'UTC')::date - s.days_ago, s.action, s.times
FROM (
  VALUES
    -- Acme Corp
    ('00000000-0000-4000-8000-000000000002',  1, 'library',       4),
    ('00000000-0000-4000-8000-000000000002',  2, 'library',       2),
    ('00000000-0000-4000-8000-000000000002',  2, 'quality_score', 1),
    ('00000000-0000-4000-8000-000000000002',  1, 'mcp_question',  3),
    ('00000000-0000-4000-8000-000000000002',  3, 'mcp_question',  2),
    ('00000000-0000-4000-8000-000000000002',  9, 'library',       1),
    ('00000000-0000-4000-8000-000000000002', 10, 'library',       3),
    ('00000000-0000-4000-8000-000000000002', 16, 'mcp_question',  6),
    ('00000000-0000-4000-8000-000000000002', 17, 'library',       1),
    -- Globex Inc
    ('00000000-0000-4000-8000-000000000020',  3, 'library',       7),
    ('00000000-0000-4000-8000-000000000020',  8, 'library',       2),
    ('00000000-0000-4000-8000-000000000020', 10, 'quality_score', 1),
    -- Aurora Labs
    ('00000000-0000-4000-8000-000000000011', 19, 'mcp_question',  4),
    ('00000000-0000-4000-8000-000000000011', 20, 'mcp_question',  9)
) AS s(tenant_id, days_ago, action, times)
JOIN apiome.tenants t ON t.id = s.tenant_id::uuid
WHERE NOT EXISTS (SELECT 1 FROM apiome.workspace_activity_day)
ON CONFLICT (tenant_id, day, action) DO NOTHING;
