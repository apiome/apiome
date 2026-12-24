-- A new person on the Free plan can import (REL-23, #8116).
--
-- Free allowed one project (V195), and setting up the first workspace adds the Pet Store sample
-- (V122), which is a project: the only project was gone before the first import. Versions were
-- also capped at 3 on Free and 50 on Paid, counted over all of a person's projects together.
--
-- This migration:
--
--   1. Marks the sample firmly: `projects.is_sample`, set by `provision_sample_project` and
--      back-filled on the samples it already made (slug `petstore-sample`). People can rename a
--      project and change its slug; the flag stays. Plan limits leave sample projects out.
--   2. Raises Free to 5 projects (one specification is one project).
--   3. Makes versions unlimited (`-1`) on every seeded plan.
--   4. Brings the limits copied onto `user_entitlements` (and that table's column defaults) in line.
--
-- A limit an operator changed is left alone: every UPDATE below only replaces the value the
-- catalog seeded (Free 1 project / 3 versions, Paid 50 versions). Accounts already over the new
-- limit keep their projects.
--
-- Rollback notes:
--   ALTER TABLE apiome.projects DROP COLUMN IF EXISTS is_sample;
--   re-run V122 to restore the previous provision_sample_project; set the limits back by hand.

SET search_path TO apiome, public;

-- ─── 1. The sample project, recognised by a flag ─────────────────────────────

ALTER TABLE apiome.projects
  ADD COLUMN IF NOT EXISTS is_sample BOOLEAN NOT NULL DEFAULT false;

COMMENT ON COLUMN apiome.projects.is_sample IS
  'True for the curated Pet Store sample that provision_sample_project adds to a new workspace '
  '(#8116). Plan limits do not count a sample project or its versions.';

UPDATE apiome.projects
SET    is_sample = true
WHERE  slug = 'petstore-sample' AND is_sample = false;

CREATE OR REPLACE FUNCTION apiome.provision_sample_project(p_tenant_id uuid, p_creator_id uuid)
RETURNS uuid
LANGUAGE plpgsql
AS $$
DECLARE
  v_project_id  uuid;
  v_version_id  uuid;
  v_cat_id      uuid;
  v_tag_id      uuid;
  v_pet_id      uuid;
  v_prop_id     uuid;
  v_prop_name   uuid;
  v_prop_status uuid;
BEGIN
  -- Idempotent: skip when the tenant already has the sample, even one renamed since.
  IF EXISTS (
    SELECT 1 FROM apiome.projects
    WHERE tenant_id = p_tenant_id AND (slug = 'petstore-sample' OR is_sample)
  ) THEN
    RETURN NULL;
  END IF;

  -- Project
  INSERT INTO apiome.projects (tenant_id, creator_id, name, description, slug, enabled, is_sample)
  VALUES (
    p_tenant_id, p_creator_id, 'Pet Store (sample)',
    'A curated sample API to explore Apiome: classes, a published version, and a browsable spec.',
    'petstore-sample', true, true
  )
  RETURNING id INTO v_project_id;

  -- Published, PUBLIC version (visibility = public is required for Browse to surface it).
  INSERT INTO apiome.versions (
    project_id, creator_id, version_id, description, change_log,
    enabled, published, published_at, visibility
  )
  VALUES (
    v_project_id, p_creator_id, '1.0.0',
    'Initial sample version.', 'Seeded sample project for onboarding.',
    true, true, CURRENT_TIMESTAMP, 'public'
  )
  RETURNING id INTO v_version_id;

  -- Classes (base schema is a plain object; fields come from class_properties below).
  INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
  VALUES (v_version_id, 'Category', 'A grouping for pets (e.g. Dogs, Cats).', '{"type":"object"}'::jsonb, true)
  RETURNING id INTO v_cat_id;

  INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
  VALUES (v_version_id, 'Tag', 'A label that can be applied to a pet.', '{"type":"object"}'::jsonb, true)
  RETURNING id INTO v_tag_id;

  INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
  VALUES (v_version_id, 'Pet', 'A pet available in the store.', '{"type":"object"}'::jsonb, true)
  RETURNING id INTO v_pet_id;

  -- Project-level reusable property definitions (unique per project name).
  INSERT INTO apiome.properties (project_id, name, description, data, enabled)
  VALUES (v_project_id, 'id', 'Unique identifier.', '{"type":"integer","format":"int64","description":"Unique identifier."}'::jsonb, true)
  RETURNING id INTO v_prop_id;

  INSERT INTO apiome.properties (project_id, name, description, data, enabled)
  VALUES (v_project_id, 'name', 'Display name.', '{"type":"string","description":"Display name."}'::jsonb, true)
  RETURNING id INTO v_prop_name;

  INSERT INTO apiome.properties (project_id, name, description, data, enabled)
  VALUES (v_project_id, 'status', 'Pet availability status.', '{"type":"string","enum":["available","pending","sold"],"description":"Pet availability status."}'::jsonb, true)
  RETURNING id INTO v_prop_status;

  -- class_properties: the per-class fields the spec generator reads from cp.data
  -- ("required": true promotes a field into the class-level required array).
  INSERT INTO apiome.class_properties (class_id, property_id, name, description, data) VALUES
    (v_cat_id, v_prop_id,   'id',   'Unique identifier.', '{"type":"integer","format":"int64","description":"Unique identifier.","required":true}'::jsonb),
    (v_cat_id, v_prop_name, 'name', 'Display name.',      '{"type":"string","description":"Display name.","required":true}'::jsonb);

  INSERT INTO apiome.class_properties (class_id, property_id, name, description, data) VALUES
    (v_tag_id, v_prop_id,   'id',   'Unique identifier.', '{"type":"integer","format":"int64","description":"Unique identifier.","required":true}'::jsonb),
    (v_tag_id, v_prop_name, 'name', 'Display name.',      '{"type":"string","description":"Display name.","required":true}'::jsonb);

  INSERT INTO apiome.class_properties (class_id, property_id, name, description, data) VALUES
    (v_pet_id, v_prop_id,     'id',     'Unique identifier.',      '{"type":"integer","format":"int64","description":"Unique identifier.","required":true}'::jsonb),
    (v_pet_id, v_prop_name,   'name',   'Display name.',           '{"type":"string","description":"Display name.","required":true}'::jsonb),
    (v_pet_id, v_prop_status, 'status', 'Pet availability status.', '{"type":"string","enum":["available","pending","sold"],"description":"Pet availability status."}'::jsonb);

  -- Frozen published schemas (mirror publish_version so data-records work; valid JSON Schema 2020-12).
  INSERT INTO apiome.class_schema (version_id, class_id, schema) VALUES
    (v_version_id, v_cat_id, '{"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","title":"Category","properties":{"id":{"type":"integer","format":"int64","description":"Unique identifier."},"name":{"type":"string","description":"Display name."}},"required":["id","name"]}'::jsonb),
    (v_version_id, v_tag_id, '{"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","title":"Tag","properties":{"id":{"type":"integer","format":"int64","description":"Unique identifier."},"name":{"type":"string","description":"Display name."}},"required":["id","name"]}'::jsonb),
    (v_version_id, v_pet_id, '{"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","title":"Pet","properties":{"id":{"type":"integer","format":"int64","description":"Unique identifier."},"name":{"type":"string","description":"Display name."},"status":{"type":"string","enum":["available","pending","sold"],"description":"Pet availability status."}},"required":["id","name"]}'::jsonb);

  RETURN v_project_id;
END;
$$;

COMMENT ON FUNCTION apiome.provision_sample_project(uuid, uuid) IS
  'Idempotently provision the curated "Pet Store" sample project (published + public, is_sample = true) for a tenant, owned by the given creator. Returns the new project id, or NULL if the tenant already has the sample. Shared by the dev seed, OAuth signup, admin tenant-create, and the apiome-db CLI.';

-- ─── 2 and 3. The seeded plans: Free 5 projects, versions unlimited ──────────
-- Only the value the catalog seeded is replaced; an operator's own value stays.

UPDATE apiome.licenses
SET    seats = jsonb_set(seats, '{max_projects}', '5'::jsonb),
       updated_at = CURRENT_TIMESTAMP
WHERE  name = 'Free' AND license_type = 'free'
  AND  seats ->> 'max_projects' = '1';

UPDATE apiome.licenses
SET    seats = jsonb_set(seats, '{max_versions}', '-1'::jsonb),
       updated_at = CURRENT_TIMESTAMP
WHERE  name = 'Free' AND license_type = 'free'
  AND  seats ->> 'max_versions' = '3';

UPDATE apiome.licenses
SET    seats = jsonb_set(seats, '{max_versions}', '-1'::jsonb),
       updated_at = CURRENT_TIMESTAMP
WHERE  name = 'Paid' AND license_type = 'paid'
  AND  seats ->> 'max_versions' = '50';

-- ─── 4. The limits copied onto user_entitlements ─────────────────────────────
-- Free accounts (on the Free license, or with no license since #7809 reset them to Free) still on
-- the old defaults move to the new ones; Paid accounts drop the old 50-version mirror.

UPDATE apiome.user_entitlements
SET    max_projects = 5
WHERE  plan_code = 'free' AND max_projects = 1;

UPDATE apiome.user_entitlements
SET    max_versions = -1
WHERE  plan_code = 'free' AND max_versions = 3;

UPDATE apiome.user_entitlements
SET    max_versions = -1
WHERE  plan_code = 'paid' AND max_versions = 50;

ALTER TABLE apiome.user_entitlements ALTER COLUMN max_projects SET DEFAULT 5;
ALTER TABLE apiome.user_entitlements ALTER COLUMN max_versions SET DEFAULT -1;

COMMENT ON COLUMN apiome.licenses.seats IS
  'Capacity limits JSON. Canonical keys: max_tenants (int), max_users_per_tenant (int), '
  'max_projects (int), max_versions (int, per project), max_ai_requests (int). For the quota keys '
  '(projects/versions/ai) a negative value means unlimited and a missing key falls back '
  'to the Free-tier default (5 projects / unlimited versions / 0 AI requests). '
  'Sample projects and API Library items count toward no project limit (#8116).';
