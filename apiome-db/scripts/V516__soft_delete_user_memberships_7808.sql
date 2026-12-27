-- Deleting a user removes their memberships and license, and never the last administrator —
-- RCU-4 (#7808).
--
-- The admin console's delete dialog says the user loses every tenant membership and any license.
-- `apiome.soft_delete_user` (V512) released only what signs a person in, so a deleted user stayed in
-- member lists and counts, and a tenant whose only administrator was deleted had nobody to
-- administer it. This script replaces the function. It now also:
--
--   * deletes the user's `tenant_user_roles`, `tenant_administrators`, `tenant_users` and
--     `user_entitlements` rows (V284's trigger then takes the user out of the tenants' teams);
--   * refuses, with SQLSTATE 55000 and the tenants' names, when the user is the only administrator of
--     a tenant that is not deleted. Someone else must be made an administrator first, or the tenant
--     deleted. A disabled tenant counts, since it can be enabled again. A deleted co-administrator
--     does not count; a disabled one does, as in apiome-rest's rule (#7807).
--
-- The tenants are locked before the check, as apiome-rest does, so two administrators deleted at
-- the same time cannot both go. A disabled user keeps every row.
--
-- The backfill removes the same rows of users who are already deleted. It refuses nothing: a tenant
-- whose only administrator was deleted before this script shows 0 administrators in the admin
-- console, where another one can be added.
--
-- Lock impact: no table is locked against reads or writes. The backfill takes row locks only on
-- rows of deleted users, in the four tables above and `team_members`, until the script commits.
-- Nothing is rewritten.
--
-- Rollback: run the CREATE OR REPLACE FUNCTION and COMMENT statements of V512 again. No application
--   has to be rolled back: the signature is unchanged. The deleted memberships are not kept anywhere,
--   so they cannot be put back.

SET search_path TO apiome, public;

CREATE OR REPLACE FUNCTION apiome.soft_delete_user(p_user_id uuid)
RETURNS boolean
LANGUAGE plpgsql
AS $$
DECLARE
    v_orphaned text;
BEGIN
    -- In id order, so that two deletes that share tenants cannot deadlock.
    PERFORM 1
       FROM apiome.tenants t
      WHERE t.deleted_at IS NULL
        AND t.id IN (SELECT ta.tenant_id FROM apiome.tenant_administrators ta WHERE ta.user_id = p_user_id)
      ORDER BY t.id
        FOR UPDATE;

    SELECT string_agg(t.name || ' (' || t.slug || ')', ', ' ORDER BY t.name, t.slug)
      INTO v_orphaned
      FROM apiome.tenant_administrators mine
      JOIN apiome.tenants t ON t.id = mine.tenant_id AND t.deleted_at IS NULL
      JOIN apiome.users me ON me.id = mine.user_id AND me.deleted_at IS NULL
     WHERE mine.user_id = p_user_id
       AND NOT EXISTS (
           SELECT 1
             FROM apiome.tenant_administrators other
             JOIN apiome.users u ON u.id = other.user_id AND u.deleted_at IS NULL
            WHERE other.tenant_id = mine.tenant_id AND other.user_id <> p_user_id);
    IF v_orphaned IS NOT NULL THEN
        RAISE EXCEPTION 'This user is the only administrator of %. Make someone else an administrator there, or delete the tenant, first.', v_orphaned
            USING ERRCODE = 'object_not_in_prerequisite_state';
    END IF;

    UPDATE apiome.users
       SET deleted_at = CURRENT_TIMESTAMP,
           enabled = false,
           deleted_email = email,
           email = 'deleted+' || id::text || '@deleted.invalid',
           "phoneNumber" = NULL,
           "phoneNumberVerified" = false,
           two_factor_otp_channel = 'email',
           updated_at = CURRENT_TIMESTAMP
     WHERE id = p_user_id
       AND deleted_at IS NULL;
    IF NOT FOUND THEN
        RETURN false;
    END IF;

    DELETE FROM apiome.session WHERE "userId" = p_user_id;
    DELETE FROM apiome.account WHERE "userId" = p_user_id;
    DELETE FROM apiome.external_auth_providers WHERE user_id = p_user_id;
    DELETE FROM apiome.email_verification_token WHERE user_id = p_user_id;

    DELETE FROM apiome.tenant_user_roles WHERE user_id = p_user_id;
    DELETE FROM apiome.tenant_administrators WHERE user_id = p_user_id;
    DELETE FROM apiome.tenant_users WHERE user_id = p_user_id;
    DELETE FROM apiome.user_entitlements WHERE user_id = p_user_id;
    RETURN true;
END;
$$;

COMMENT ON FUNCTION apiome.soft_delete_user(uuid) IS
    'Delete a user (deleted_at), release its email address, phone number, sessions, accounts, provider identities and verification links (RDB-7, #7776), and remove its tenant memberships, administrator and role rows and license (RCU-4, #7808). False when there is no such live user. Raises 55000 when the user is the only administrator of a tenant that is not deleted.';

-- Users deleted before this script.
DELETE FROM apiome.tenant_user_roles
 WHERE user_id IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);

DELETE FROM apiome.tenant_administrators
 WHERE user_id IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);

DELETE FROM apiome.tenant_users
 WHERE user_id IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);

DELETE FROM apiome.user_entitlements
 WHERE user_id IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);
