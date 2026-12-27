-- One function deletes a user and releases every identity the row holds — RDB-7 (#7776).
--
-- V319 released a deleted account's email address and sign-ins, but in two places only: its own
-- backfill and apiome-ui's `deleteUser`. So two things still blocked signing up again:
--
--   * V396 added `"phoneNumber"` with a unique index, and nothing cleared it on deletion.
--   * `apiome-db users delete` only stamped `deleted_at`: the row kept its email address, accounts,
--     provider identities and sessions, and those sessions stayed valid until they expired.
--
-- `apiome.soft_delete_user(uuid)` now does every step. apiome-ui and the CLI both call it. The
-- backfill does the same for users deleted before this script, whichever way they were deleted. A
-- column added to `users` that identifies a person must be released in this function too.
--
-- A disabled user (`enabled = false`, `deleted_at` NULL) keeps everything: the account can be
-- reinstated (owner decision, 2026-12-05).
--
-- Lock impact: no table is locked against reads or writes. The backfill reads `users` once and takes
-- row locks only on rows of deleted users, in `users`, `session`, `account`,
-- `external_auth_providers` and `email_verification_token`, until the script commits. Nothing is
-- rewritten.
--
-- Rollback: roll back apiome-ui and the apiome-db CLI first (they call the function), then
--   DROP FUNCTION IF EXISTS apiome.soft_delete_user(uuid);
--   The released phone numbers, sessions and sign-ins are not kept anywhere, so they cannot be put
--   back. The email address stays in `users.deleted_email` (V319 says how to restore it).

SET search_path TO apiome, public;

CREATE OR REPLACE FUNCTION apiome.soft_delete_user(p_user_id uuid)
RETURNS boolean
LANGUAGE plpgsql
AS $$
BEGIN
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
    RETURN true;
END;
$$;

COMMENT ON FUNCTION apiome.soft_delete_user(uuid) IS
    'Delete a user (deleted_at) and release its email address, phone number, sessions, accounts, provider identities and verification links (RDB-7, #7776). False when there is no such live user.';

-- Users deleted before this script: by the CLI (nothing released) or by apiome-ui (all but the phone).
UPDATE apiome.users
   SET deleted_email = CASE
           WHEN email = 'deleted+' || id::text || '@deleted.invalid' THEN deleted_email
           ELSE email
       END,
       email = 'deleted+' || id::text || '@deleted.invalid',
       "phoneNumber" = NULL,
       "phoneNumberVerified" = false,
       two_factor_otp_channel = 'email',
       updated_at = CURRENT_TIMESTAMP
 WHERE deleted_at IS NOT NULL
   AND (email <> 'deleted+' || id::text || '@deleted.invalid' OR "phoneNumber" IS NOT NULL);

DELETE FROM apiome.session
 WHERE "userId" IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);

DELETE FROM apiome.account
 WHERE "userId" IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);

DELETE FROM apiome.external_auth_providers
 WHERE user_id IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);

DELETE FROM apiome.email_verification_token
 WHERE user_id IN (SELECT id FROM apiome.users WHERE deleted_at IS NOT NULL);
