-- Agreement data sharing — CAG-2.1 (#6981): bind published Apiome schemas to an agreement.
--
-- A data-sharing agreement says *what data* one organization shares with another. Instead of saying
-- it in prose, the agreement names the schema classes it covers — frozen class schemas of published
-- (or frozen) project versions, `class_schema` — and, for each class, the properties included, the
-- access the receiving party gets and how the data must be handled. That list is a machine-readable
-- sharing spec a gateway or a review can enforce.
--
--   agreement_data_sharing      — new: one row per shared schema class of an agreement (an
--                                 "element"): which `class_schema` it is, the class's address as
--                                 it read when it was chosen (project slug, version label, class
--                                 name), the included properties, the access level
--                                 (`read` | `write` | `aggregate_only`) and the handling
--                                 requirements (`encryption_at_rest`, `no_export`,
--                                 `retention_days`). The rows are the agreement's live data-sharing
--                                 definition; apiome-rest replaces them as a whole.
--   agreement_version.data_sharing — new: the same elements in each write-once version snapshot
--                                 (NULL when the version shares no schema), so changing the
--                                 definition writes the agreement's next version like any edit does.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** The table carries `tenant_id` and names its agreement through
--      `(agreement_id, tenant_id)`; deleting the agreement (a draft) deletes its elements.
--   2. **A class is shared once per agreement** (`UNIQUE (agreement_id, class_schema_id)`), and the
--      elements keep their order (`UNIQUE (agreement_id, position)`).
--   3. **A deleted schema leaves the element readable.** When the project version behind a class
--      schema is deleted, `class_schema_id` → NULL and the element keeps its address, so the
--      agreement still says what it covered; apiome-rest answers it as `available: false`.
--
-- That only a draft's definition changes, that each change writes the next version and that the
-- referenced class schema belongs to the agreement's workspace is apiome-rest's
-- `app.agreement_data_sharing_store`.
--
-- Online: one new table, one new nullable column on `agreement_version`. No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; data-sharing definitions are lost):
--   DROP TABLE IF EXISTS apiome.agreement_data_sharing;
--   ALTER TABLE apiome.agreement_version DROP COLUMN IF EXISTS data_sharing;

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. agreement_version.data_sharing — the definition in each snapshot
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement_version ADD COLUMN IF NOT EXISTS data_sharing JSONB;
COMMENT ON COLUMN agreement_version.data_sharing IS
    'The shared schema elements of this version (CAG-2.1, #6981); NULL when the version shares no schema';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_data_sharing — the live definition
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_data_sharing (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    agreement_id UUID NOT NULL,
    -- Rule 2: the element's place in the definition, from 0.
    position INTEGER NOT NULL
        CONSTRAINT agreement_data_sharing_position_check CHECK (position >= 0),

    -- Rule 3: the frozen class schema; NULL once its project version is deleted.
    class_schema_id UUID REFERENCES class_schema(id) ON DELETE SET NULL,
    -- The class's address when it was chosen.
    project_slug TEXT NOT NULL
        CONSTRAINT agreement_data_sharing_project_slug_check CHECK (length(project_slug) BETWEEN 1 AND 255),
    version_label TEXT NOT NULL
        CONSTRAINT agreement_data_sharing_version_label_check CHECK (length(version_label) BETWEEN 1 AND 255),
    class_name TEXT NOT NULL
        CONSTRAINT agreement_data_sharing_class_name_check CHECK (length(class_name) BETWEEN 1 AND 255),

    -- The included property names: a JSON array of strings, at least one.
    included_properties JSONB NOT NULL
        CONSTRAINT agreement_data_sharing_properties_check
        CHECK (jsonb_typeof(included_properties) = 'array' AND jsonb_array_length(included_properties) > 0),
    access_level TEXT NOT NULL
        CONSTRAINT agreement_data_sharing_access_level_check
        CHECK (access_level IN ('read', 'write', 'aggregate_only')),
    -- {encryption_at_rest: bool, no_export: bool, retention_days: int | null}.
    handling_requirements JSONB NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT agreement_data_sharing_handling_check CHECK (jsonb_typeof(handling_requirements) = 'object'),

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT agreement_data_sharing_agreement_fk
        FOREIGN KEY (agreement_id, tenant_id)
        REFERENCES agreement (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT agreement_data_sharing_position_unique UNIQUE (agreement_id, position),
    CONSTRAINT agreement_data_sharing_class_unique UNIQUE (agreement_id, class_schema_id)
);

-- An agreement's elements in order; also the referential check of the tenant + agreement key.
CREATE INDEX IF NOT EXISTS idx_agreement_data_sharing_agreement
    ON agreement_data_sharing (tenant_id, agreement_id, position);
-- The referential check of the class schema key (rule 3), and "which agreements share this class".
CREATE INDEX IF NOT EXISTS idx_agreement_data_sharing_class_schema
    ON agreement_data_sharing (class_schema_id) WHERE class_schema_id IS NOT NULL;

COMMENT ON TABLE agreement_data_sharing IS
    'One shared schema class of an agreement: included properties, access level, handling requirements (CAG-2.1, #6981)';
COMMENT ON COLUMN agreement_data_sharing.position IS 'The element''s place in the definition, from 0';
COMMENT ON COLUMN agreement_data_sharing.class_schema_id IS
    'The frozen class schema; NULL once the project version behind it is deleted';
COMMENT ON COLUMN agreement_data_sharing.project_slug IS 'The class''s project slug when it was chosen';
COMMENT ON COLUMN agreement_data_sharing.version_label IS 'The class''s version label when it was chosen';
COMMENT ON COLUMN agreement_data_sharing.class_name IS 'The class''s name when it was chosen';
COMMENT ON COLUMN agreement_data_sharing.included_properties IS 'The shared property names (JSON array of strings)';
COMMENT ON COLUMN agreement_data_sharing.access_level IS 'read | write | aggregate_only';
COMMENT ON COLUMN agreement_data_sharing.handling_requirements IS
    '{encryption_at_rest, no_export, retention_days}: how the receiving party must handle the data';
