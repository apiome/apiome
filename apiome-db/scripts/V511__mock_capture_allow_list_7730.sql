-- Who may record a consumer's mock calls without an API key — RMK-6 (#7730).
--
-- Anyone who could reach a public mock could tag a call `X-Mock-Capture: <consumer>@<version>` and
-- write into that consumer's capture session. The mock now records a tagged call only with an API
-- key of the mock's workspace, through a capture URL, or from an address on this list.
--
--   * `capture_allowed_cidrs` — networks whose calls may be recorded without a key. Empty, the
--     default for every workspace, means none.
--   * `notify_mock_capture_allow_list()` — the mock keeps the list in memory with the workspace's
--     limits. A change is sent on the channel it already listens to for published versions, as
--     `<tenant slug>/~capture/settings` (a project slug never starts with `~`), so it applies at once.
--
-- Online: a column with a constant default (no rewrite), a check that holds for that default, one
-- function and two small row triggers. Counting refused calls (the mock's own write to this table)
-- does not notify.
--
-- Rollback notes:
--   DROP TRIGGER IF EXISTS mock_capture_allow_list_insert_notify ON apiome.mock_consumer_capture_settings;
--   DROP TRIGGER IF EXISTS mock_capture_allow_list_update_notify ON apiome.mock_consumer_capture_settings;
--   DROP FUNCTION IF EXISTS apiome.notify_mock_capture_allow_list();
--   ALTER TABLE apiome.mock_consumer_capture_settings DROP COLUMN IF EXISTS capture_allowed_cidrs;

SET search_path TO apiome, public;

ALTER TABLE mock_consumer_capture_settings
    ADD COLUMN IF NOT EXISTS capture_allowed_cidrs CIDR[] NOT NULL DEFAULT '{}';

ALTER TABLE mock_consumer_capture_settings
    DROP CONSTRAINT IF EXISTS mock_consumer_capture_settings_allowed_cidrs_check;
ALTER TABLE mock_consumer_capture_settings
    ADD CONSTRAINT mock_consumer_capture_settings_allowed_cidrs_check
        CHECK (cardinality(capture_allowed_cidrs) <= 100 AND array_position(capture_allowed_cidrs, NULL) IS NULL);

COMMENT ON COLUMN mock_consumer_capture_settings.capture_allowed_cidrs IS
    'Networks whose tagged mock calls may be recorded without an API key (RMK-6, #7730); empty = none';

CREATE OR REPLACE FUNCTION apiome.notify_mock_capture_allow_list()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    v_tenant_slug text;
BEGIN
    SELECT t.slug INTO v_tenant_slug FROM apiome.tenants t WHERE t.id = NEW.tenant_id;
    IF v_tenant_slug IS NOT NULL THEN
        PERFORM pg_notify('apiome_mock_spec_published', v_tenant_slug || '/~capture/settings');
    END IF;
    RETURN NULL;
END;
$$;

COMMENT ON FUNCTION apiome.notify_mock_capture_allow_list() IS
    'Tell the mock runtime that a workspace''s capture allow-list changed (RMK-6, #7730).';

DROP TRIGGER IF EXISTS mock_capture_allow_list_insert_notify ON mock_consumer_capture_settings;
CREATE TRIGGER mock_capture_allow_list_insert_notify
    AFTER INSERT ON mock_consumer_capture_settings
    FOR EACH ROW
    WHEN (cardinality(NEW.capture_allowed_cidrs) > 0)
    EXECUTE FUNCTION apiome.notify_mock_capture_allow_list();

DROP TRIGGER IF EXISTS mock_capture_allow_list_update_notify ON mock_consumer_capture_settings;
CREATE TRIGGER mock_capture_allow_list_update_notify
    AFTER UPDATE OF capture_allowed_cidrs ON mock_consumer_capture_settings
    FOR EACH ROW
    WHEN (NEW.capture_allowed_cidrs IS DISTINCT FROM OLD.capture_allowed_cidrs)
    EXECUTE FUNCTION apiome.notify_mock_capture_allow_list();
