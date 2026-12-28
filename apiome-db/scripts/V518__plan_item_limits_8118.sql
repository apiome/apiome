-- The plan's project and API Library limits, decided in one place (REL-24, #8118).
--
-- The project limit was checked by apiome-ui's own write paths only: POST /v1/projects/{tenant}, API
-- keys, the CLI and every import that runs in apiome-rest went past it. API Library items
-- (publishable = false, V138) had no limit at all.
--
-- This migration:
--
--   1. Adds the plan key `max_library_items`. Every plan allows as many library items as projects
--      (Free 5, Paid 10, Sponsor unlimited); an operator can change either.
--   2. Adds `user_entitlements.max_library_items`, the copy an account without a licence reads.
--   3. Adds `apiome.plan_item_room`, which both services call wherever a project or a library item is
--      added. With `p_claim` it is called inside the transaction that adds the row.
--
-- Nothing stored is removed or locked: an account over a limit keeps everything it has.
--
-- A `max_library_items` that is already there is left alone, so running this again changes nothing.
--
-- Lock impact: a column with a constant default (no table rewrite); the updates touch one row per
-- licence and one per account.
--
-- Rollback notes (roll both services back first; they call the function):
--   DROP FUNCTION IF EXISTS apiome.plan_item_room(uuid, uuid, boolean, boolean);
--   ALTER TABLE apiome.user_entitlements DROP COLUMN IF EXISTS max_library_items;
--   UPDATE apiome.licenses SET seats = seats - 'max_library_items';

SET search_path TO apiome, public;

-- ─── 1. The plans ────────────────────────────────────────────────────────────
-- Every plan with a project limit, an operator's own plans included, gets the same number.

UPDATE apiome.licenses
SET    seats = jsonb_set(seats, '{max_library_items}', seats -> 'max_projects'),
       updated_at = CURRENT_TIMESTAMP
WHERE  jsonb_typeof(seats) = 'object'
  AND  seats ? 'max_projects'
  AND  NOT seats ? 'max_library_items';

COMMENT ON COLUMN apiome.licenses.seats IS
  'Capacity limits JSON. Canonical keys: max_tenants (int), max_users_per_tenant (int), '
  'max_projects (int), max_library_items (int), max_versions (int, per project), max_ai_requests '
  '(int). For the quota keys (projects/library items/versions/ai) a negative value means unlimited '
  'and a missing key falls back to the Free-tier default (5 projects / unlimited versions / 0 AI '
  'requests); a missing max_library_items is the plan''s max_projects (#8118). Projects and API '
  'Library items are counted separately; sample projects count toward neither (#8116).';

-- ─── 2. The copy on user_entitlements ────────────────────────────────────────

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'apiome' AND table_name = 'user_entitlements' AND column_name = 'max_library_items'
  ) THEN
    ALTER TABLE apiome.user_entitlements ADD COLUMN max_library_items INTEGER NOT NULL DEFAULT 5;
    UPDATE apiome.user_entitlements
    SET    max_library_items = max_projects
    WHERE  max_library_items <> max_projects;
  END IF;
END
$$;

COMMENT ON COLUMN apiome.user_entitlements.max_library_items IS
  'API Library items the account may have (#8118); negative is unlimited. Mirrors the licence''s '
  'max_library_items, as max_projects mirrors its max_projects.';

-- ─── 3. The one decision ─────────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION apiome.plan_item_room(
  p_tenant_id    uuid,
  p_user_id      uuid,
  p_library_item boolean,
  p_claim        boolean DEFAULT false
)
RETURNS TABLE (plan_code text, used integer, allowed integer, has_room boolean)
LANGUAGE plpgsql
VOLATILE
AS $$
#variable_conflict use_column
DECLARE
  c_free_limit constant integer := 5;
  -- A whole number at the start of the text, as the services read these values.
  c_number     constant text := '^\s*([+-]?[0-9]+)';
  v_plan       text;
  v_projects   integer;
  v_items      integer;
  v_licence    uuid;
  v_live       uuid;
  v_seats      jsonb;
  v_allowed    integer;
  v_used       integer;
BEGIN
  -- The plan, by the rules of apiome-ui's getEntitlements (#7809).
  SELECT ue.plan_code, ue.max_projects, ue.max_library_items, ue.license_id, l.id, l.seats
  INTO   v_plan, v_projects, v_items, v_licence, v_live, v_seats
  FROM   apiome.user_entitlements ue
  LEFT   JOIN apiome.licenses l ON l.id = ue.license_id AND l.enabled
  WHERE  ue.user_id = p_user_id;

  IF NOT FOUND OR (v_licence IS NOT NULL AND v_live IS NULL) THEN
    -- No plan row, or a disabled licence: Free.
    v_plan    := 'free';
    v_allowed := c_free_limit;
  ELSIF v_live IS NOT NULL AND v_seats IS NOT NULL THEN
    -- COALESCE first: LEAST and GREATEST ignore a null, which would read a missing key as no limit.
    v_projects := GREATEST(-1, LEAST(2147483647,
      COALESCE(substring(v_seats ->> 'max_projects' FROM c_number)::numeric, c_free_limit)))::integer;
    v_items    := GREATEST(-1, LEAST(2147483647,
      COALESCE(substring(v_seats ->> 'max_library_items' FROM c_number)::numeric, v_projects)))::integer;
    v_allowed  := CASE WHEN p_library_item THEN v_items ELSE v_projects END;
  ELSE
    v_allowed  := CASE WHEN p_library_item THEN v_items ELSE v_projects END;
  END IF;

  IF v_allowed < 0 THEN
    RETURN QUERY SELECT v_plan, NULL::integer, -1, true;
    RETURN;
  END IF;

  -- One addition at a time in every workspace this count reads. The locks are taken in one order, so
  -- two callers cannot wait for each other, and end with the transaction that adds the row. Each
  -- statement of a VOLATILE function sees what was committed before it began, so the count below
  -- includes the row of whoever held the lock before.
  IF p_claim THEN
    PERFORM pg_advisory_xact_lock(k.key)
    FROM (
      SELECT DISTINCT hashtextextended('apiome.plan_item:' || t.tenant_id::text, 0) AS key
      FROM (
        SELECT tu.tenant_id FROM apiome.tenant_users tu WHERE tu.user_id = p_user_id
        UNION
        SELECT p_tenant_id WHERE p_tenant_id IS NOT NULL
      ) t
      ORDER BY 1
    ) k;
  END IF;

  -- Live rows of the kind in the person's workspaces and in the one they are adding to.
  SELECT count(*)::integer
  INTO   v_used
  FROM   apiome.projects p
  WHERE  p.deleted_at IS NULL
    AND  p.publishable = NOT p_library_item
    AND  NOT p.is_sample
    AND  (p.tenant_id = p_tenant_id
          OR p.tenant_id IN (SELECT tu.tenant_id FROM apiome.tenant_users tu WHERE tu.user_id = p_user_id));

  RETURN QUERY SELECT v_plan, v_used, v_allowed, v_used < v_allowed;
END;
$$;

COMMENT ON FUNCTION apiome.plan_item_room(uuid, uuid, boolean, boolean) IS
  'Whether a person''s plan has room for one more project (p_library_item false) or API Library item '
  '(true), added to workspace p_tenant_id (#8118). allowed is -1 for unlimited, and used is then null. '
  'Call it with p_claim inside the transaction that adds the row: it holds the count still until that '
  'transaction ends. Without p_claim it is a look, for refusing an import before it starts. Projects '
  'and library items are counted separately; samples and deleted rows are not counted.';
