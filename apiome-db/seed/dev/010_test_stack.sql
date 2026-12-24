-- Dev seed: the data a pull request's *How to test* steps ask for (REL-6, #8088).
--
-- `scripts/test-stack.sh up` loads every dev seed file; this one adds what 001–009 did not have:
--
--   * Globex Inc (globex) — a second workspace where Ada is only a **Viewer**. Ada stays the Owner
--     of Acme Corp, so one sign-in shows both an editable and a read-only workspace. Globex holds
--     one project, "Inventory API", so the Viewer has something to look at and cannot change.
--   * Orders API (orders-api, in Acme Corp) — a project with several versions:
--       1.0.0  published, public
--       1.1.0  published, public (the latest; Browse shows it)
--       2.0.0  draft, private
--   * Legacy Billing (legacy-billing, in Acme Corp) — one item in a **beta** format: version 1.0.0
--     has source_format `raml`, which `apiome-rest` labels beta (FormatMaturity.BETA).
--   * The published project for Browse is the Pet Store sample (006_sample_project.sql), joined
--     here by Orders API.
--
-- Sign-in for all of it: ada@example.com / apiome-dev (001_user.sql). DEV ONLY.
--
-- Idempotent like every other seed file: fixed ids, ON CONFLICT DO NOTHING, and the project graphs
-- are only written when their project row does not exist yet.

SET search_path TO apiome, public;

-- ─── Globex Inc: Ada is a Viewer ─────────────────────────────────────────────

INSERT INTO apiome.tenants (id, name, slug, description, enabled)
VALUES (
  '00000000-0000-4000-8000-000000000020',
  'Globex Inc',
  'globex',
  'Test-stack fixture: Ada is only a viewer here.',
  true
)
ON CONFLICT (id) DO NOTHING;

-- The four built-in roles (owner/admin/editor/viewer) for the new tenant; idempotent.
SELECT apiome.seed_builtin_roles('00000000-0000-4000-8000-000000000020');

INSERT INTO apiome.tenant_users (tenant_id, user_id)
VALUES ('00000000-0000-4000-8000-000000000020', '00000000-0000-4000-8000-000000000001')
ON CONFLICT (tenant_id, user_id) DO NOTHING;

-- Viewer, and deliberately no tenant_administrators row (that row would make her an owner).
INSERT INTO apiome.tenant_user_roles (tenant_id, user_id, role_id)
SELECT r.tenant_id, '00000000-0000-4000-8000-000000000001', r.id
FROM apiome.roles r
WHERE r.tenant_id = '00000000-0000-4000-8000-000000000020' AND r.slug = 'viewer'
ON CONFLICT (tenant_id, user_id) DO NOTHING;

-- ─── Projects ────────────────────────────────────────────────────────────────

DO $$
DECLARE
  c_ada      CONSTANT uuid := '00000000-0000-4000-8000-000000000001';
  c_acme     CONSTANT uuid := '00000000-0000-4000-8000-000000000002';
  c_globex   CONSTANT uuid := '00000000-0000-4000-8000-000000000020';
  c_orders   CONSTANT uuid := '00000000-0000-4000-8000-000000000030';
  c_billing  CONSTANT uuid := '00000000-0000-4000-8000-000000000040';
  c_inventory CONSTANT uuid := '00000000-0000-4000-8000-000000000050';
  v_order    uuid;
  v_item     uuid;
  v_class    uuid;
BEGIN
  -- Orders API: three versions, two of them published and public.
  IF NOT EXISTS (SELECT 1 FROM apiome.projects WHERE id = c_orders) THEN
    INSERT INTO apiome.projects (id, tenant_id, creator_id, name, description, slug, enabled)
    VALUES (c_orders, c_acme, c_ada, 'Orders API',
            'Test-stack fixture: a project with several versions (two published, one draft).',
            'orders-api', true);

    INSERT INTO apiome.properties (project_id, name, description, data, enabled)
    VALUES (c_orders, 'id', 'Unique identifier.', '{"type":"string","format":"uuid","description":"Unique identifier."}'::jsonb, true)
    RETURNING id INTO v_order;
    INSERT INTO apiome.properties (project_id, name, description, data, enabled)
    VALUES (c_orders, 'quantity', 'How many.', '{"type":"integer","minimum":1,"description":"How many."}'::jsonb, true)
    RETURNING id INTO v_item;

    INSERT INTO apiome.versions (id, project_id, creator_id, version_id, description, change_log,
                                 enabled, published, published_at, visibility, source_format, protocol)
    VALUES
      ('00000000-0000-4000-8000-000000000031', c_orders, c_ada, '1.0.0', 'First release.',
       'Orders.', true, true, CURRENT_TIMESTAMP - INTERVAL '30 days', 'public', 'openapi', 'rest'),
      ('00000000-0000-4000-8000-000000000032', c_orders, c_ada, '1.1.0', 'Adds line items.',
       'Line items.', true, true, CURRENT_TIMESTAMP - INTERVAL '7 days', 'public', 'openapi', 'rest'),
      ('00000000-0000-4000-8000-000000000033', c_orders, c_ada, '2.0.0', 'Draft of the next release.',
       'Work in progress.', true, false, NULL, 'private', 'openapi', 'rest');

    -- Every version has an Order; 1.1.0 and 2.0.0 add a LineItem.
    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000031', 'Order', 'A customer order.', '{"type":"object"}'::jsonb, true)
    RETURNING id INTO v_class;
    INSERT INTO apiome.class_properties (class_id, property_id, name, description, data)
    VALUES (v_class, v_order, 'id', 'Unique identifier.', '{"type":"string","format":"uuid","description":"Unique identifier.","required":true}'::jsonb);
    INSERT INTO apiome.class_schema (version_id, class_id, schema)
    VALUES ('00000000-0000-4000-8000-000000000031', v_class,
            '{"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","title":"Order","properties":{"id":{"type":"string","format":"uuid","description":"Unique identifier."}},"required":["id"]}'::jsonb);

    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000032', 'Order', 'A customer order.', '{"type":"object"}'::jsonb, true)
    RETURNING id INTO v_class;
    INSERT INTO apiome.class_properties (class_id, property_id, name, description, data)
    VALUES (v_class, v_order, 'id', 'Unique identifier.', '{"type":"string","format":"uuid","description":"Unique identifier.","required":true}'::jsonb);
    INSERT INTO apiome.class_schema (version_id, class_id, schema)
    VALUES ('00000000-0000-4000-8000-000000000032', v_class,
            '{"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","title":"Order","properties":{"id":{"type":"string","format":"uuid","description":"Unique identifier."}},"required":["id"]}'::jsonb);
    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000032', 'LineItem', 'One product in an order.', '{"type":"object"}'::jsonb, true)
    RETURNING id INTO v_class;
    INSERT INTO apiome.class_properties (class_id, property_id, name, description, data)
    VALUES (v_class, v_item, 'quantity', 'How many.', '{"type":"integer","minimum":1,"description":"How many.","required":true}'::jsonb);
    INSERT INTO apiome.class_schema (version_id, class_id, schema)
    VALUES ('00000000-0000-4000-8000-000000000032', v_class,
            '{"$schema":"https://json-schema.org/draft/2020-12/schema","type":"object","title":"LineItem","properties":{"quantity":{"type":"integer","minimum":1,"description":"How many."}},"required":["quantity"]}'::jsonb);

    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000033', 'Order', 'A customer order.', '{"type":"object"}'::jsonb, true)
    RETURNING id INTO v_class;
    INSERT INTO apiome.class_properties (class_id, property_id, name, description, data)
    VALUES (v_class, v_order, 'id', 'Unique identifier.', '{"type":"string","format":"uuid","description":"Unique identifier.","required":true}'::jsonb);
    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000033', 'LineItem', 'One product in an order.', '{"type":"object"}'::jsonb, true)
    RETURNING id INTO v_class;
    INSERT INTO apiome.class_properties (class_id, property_id, name, description, data)
    VALUES (v_class, v_item, 'quantity', 'How many.', '{"type":"integer","minimum":1,"description":"How many.","required":true}'::jsonb);
  END IF;

  -- Legacy Billing: one draft version in RAML, a beta format.
  IF NOT EXISTS (SELECT 1 FROM apiome.projects WHERE id = c_billing) THEN
    INSERT INTO apiome.projects (id, tenant_id, creator_id, name, description, slug, enabled)
    VALUES (c_billing, c_acme, c_ada, 'Legacy Billing',
            'Test-stack fixture: an item imported from RAML, a beta format.',
            'legacy-billing', true);
    INSERT INTO apiome.versions (id, project_id, creator_id, version_id, description, change_log,
                                 enabled, published, visibility, source_format, protocol)
    VALUES ('00000000-0000-4000-8000-000000000041', c_billing, c_ada, '1.0.0',
            'Imported from RAML 1.0.', 'Imported.', true, false, 'private', 'raml', 'rest');
    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000041', 'Invoice', 'A bill sent to a customer.', '{"type":"object"}'::jsonb, true);
  END IF;

  -- Inventory API in Globex, where Ada can look but not change.
  IF NOT EXISTS (SELECT 1 FROM apiome.projects WHERE id = c_inventory) THEN
    INSERT INTO apiome.projects (id, tenant_id, creator_id, name, description, slug, enabled)
    VALUES (c_inventory, c_globex, c_ada, 'Inventory API',
            'Test-stack fixture: Ada is a viewer of this workspace, so she cannot edit it.',
            'inventory-api', true);
    INSERT INTO apiome.versions (id, project_id, creator_id, version_id, description, change_log,
                                 enabled, published, visibility, source_format, protocol)
    VALUES ('00000000-0000-4000-8000-000000000051', c_inventory, c_ada, '1.0.0',
            'Stock levels.', 'First draft.', true, false, 'private', 'openapi', 'rest');
    INSERT INTO apiome.classes (version_id, name, description, schema, enabled)
    VALUES ('00000000-0000-4000-8000-000000000051', 'StockLevel', 'Units on hand for one product.', '{"type":"object"}'::jsonb, true);
  END IF;
END
$$;
