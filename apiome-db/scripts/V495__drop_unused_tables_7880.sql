-- Drop eight tables no package reads or writes (RDC-3, #7880).
--
-- Dropped, children first:
--   apiome.group_classes, apiome.groups                      (V027, V069) canvas groups
--   apiome.class_template_dependencies, apiome.class_templates  (V029, V030, seeded by V040–V055)
--   apiome.canvas_layout_revisions                           (V066)
--   apiome.migration_plan_rules, apiome.migration_plans      (V065)
--   apiome.migration_rule_templates                          (V064)
-- plus apiome.update_groups_updated_at(), which only the trigger on `groups` used.
--
-- apiome.property_templates is NOT dropped: the admin console uses it.
--
-- Rows that somebody made are copied to apiome.retired_7880 first, one row each, as JSON:
--   * every row of groups, group_classes, canvas_layout_revisions, migration_plans and
--     migration_plan_rules;
--   * class_templates that are not as seeded (not a system template, owned by a workspace or a
--     user, or changed since it was inserted), and the dependencies of those templates;
--   * migration_rule_templates that are not as seeded (another name, or changed since).
-- The seeded rows are not copied; V029–V064 hold them. When there is nothing to copy (a new
-- installation), apiome.retired_7880 is not left behind.
--
-- apiome.retired_7880 has no foreign keys and nothing reads it. It outlives the workspaces and
-- users its rows name, so export what you want and then drop it:
--   \copy (SELECT source_table, row_data FROM apiome.retired_7880) TO 'retired_7880.tsv'
--   DROP TABLE apiome.retired_7880;
--
-- Lock impact: dropping a table with foreign keys takes a brief ACCESS EXCLUSIVE lock on each
-- table it referenced (tenants, users, projects, versions, classes, canvas_layouts). The tables
-- dropped here are small, so the copy is quick.
--
-- Rollback notes: re-create the tables from V027, V029, V030, V064, V065, V066 and V069 (which
-- also re-seeds them; re-run V040–V055 for the other system templates), then reload the archived
-- rows, parents first, with
--   INSERT INTO apiome.<table>
--   SELECT r.* FROM apiome.retired_7880 a,
--          LATERAL jsonb_populate_record(NULL::apiome.<table>, a.row_data) r
--    WHERE a.source_table = '<table>';
-- No released application reads these tables, so no application has to be rolled back with them.

SET search_path TO apiome, public;

CREATE TABLE apiome.retired_7880 (
  id           bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_table text        NOT NULL,
  row_data     jsonb       NOT NULL,
  archived_at  timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE apiome.retired_7880 IS
  'Rows of the tables dropped by V495 (RDC-3, #7880), kept as JSON. Nothing reads it; export and drop it.';
COMMENT ON COLUMN apiome.retired_7880.source_table IS 'The dropped table the row came from';
COMMENT ON COLUMN apiome.retired_7880.row_data IS 'The whole row, column name to value';

INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'groups', to_jsonb(t) FROM apiome.groups t;

INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'group_classes', to_jsonb(t) FROM apiome.group_classes t;

INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'canvas_layout_revisions', to_jsonb(t) FROM apiome.canvas_layout_revisions t;

INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'migration_plans', to_jsonb(t) FROM apiome.migration_plans t;

INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'migration_plan_rules', to_jsonb(t) FROM apiome.migration_plan_rules t;

INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'class_templates', to_jsonb(t)
  FROM apiome.class_templates t
 WHERE NOT t.is_system
    OR t.tenant_id IS NOT NULL
    OR t.created_by IS NOT NULL
    OR t.updated_at IS DISTINCT FROM t.created_at;

-- A dependency is somebody's when either end of it is a template copied above.
INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'class_template_dependencies', to_jsonb(d)
  FROM apiome.class_template_dependencies d
 WHERE EXISTS (
   SELECT 1
     FROM apiome.retired_7880 a
    WHERE a.source_table = 'class_templates'
      AND a.row_data ->> 'id' IN (d.template_id::text, d.depends_on_template_id::text)
 );

-- The names are V064's seed.
INSERT INTO apiome.retired_7880 (source_table, row_data)
SELECT 'migration_rule_templates', to_jsonb(t)
  FROM apiome.migration_rule_templates t
 WHERE t.name NOT IN (
         'Pass through', 'Split string', 'Concatenate', 'Default value', 'Trim whitespace',
         'Extract from JSON', 'URL lookup (script)', 'Combine first and last name',
         'Format as JSON', 'Lowercase', 'Uppercase'
       )
    OR t.updated_at IS DISTINCT FROM t.created_at;

-- No CASCADE: an object that still depends on one of these tables fails the migration.
DROP TABLE apiome.group_classes;
DROP TABLE apiome.groups;
DROP FUNCTION IF EXISTS apiome.update_groups_updated_at();
DROP TABLE apiome.class_template_dependencies;
DROP TABLE apiome.class_templates;
DROP TABLE apiome.canvas_layout_revisions;
DROP TABLE apiome.migration_plan_rules;
DROP TABLE apiome.migration_plans;
DROP TABLE apiome.migration_rule_templates;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM apiome.retired_7880) THEN
    DROP TABLE apiome.retired_7880;
  END IF;
END
$$;
