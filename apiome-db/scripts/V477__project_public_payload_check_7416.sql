-- Check a payload on published API pages: the per-project switch (SCT-7.5, #7416).
--
-- `projects.public_payload_check` says whether anonymous readers may check a payload against the
-- project's published, public versions (Browse's "Check a payload", and
-- `POST /v1/browse/tenants/{t}/projects/{p}/versions/{v}/check`). TRUE (the default) offers it;
-- FALSE hides the button and makes the route answer 403.
--
-- It is a column, not a `projects.metadata` key: the metadata object is replaced whole whenever a
-- project is edited or re-imported, which would silently switch the check back on.
--
-- Rollback:
--   ALTER TABLE apiome.projects DROP COLUMN IF EXISTS public_payload_check;
SET search_path TO apiome, public;

ALTER TABLE apiome.projects
    ADD COLUMN IF NOT EXISTS public_payload_check BOOLEAN NOT NULL DEFAULT TRUE;

COMMENT ON COLUMN apiome.projects.public_payload_check IS
    'Whether anonymous readers may check a payload against the project''s published, public versions (SCT-7.5, #7416).';
