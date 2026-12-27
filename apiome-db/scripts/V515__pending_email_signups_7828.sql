-- An e-mail sign-up creates no account until its link is opened — RCU-24 (#7828).
--
-- Before: the sign-up form inserted an unverified `users` row at once. Anyone could therefore submit
-- somebody else's address, and that person's Google or GitHub sign-in was then refused with
-- `account-not-verified`, because the address already had an account.
--
-- After: an unconfirmed sign-up is only a row in `email_verification_token`: `user_id` is NULL and
-- `pending_email` holds the address, next to the password hash and name V318 added. Opening the link
-- creates the account. Unconfirmed sign-ups expire with their link: the daily job of
-- `purge_email_verification_tokens` (V502) deletes them. A link with a `user_id` still confirms an
-- account that exists already (one an administrator marked unverified).
--
-- No account is changed here. An unverified account left by an earlier sign-up no longer blocks its
-- address: apiome-ui hands it to the person who signs in with a provider that proves the address, without
-- the password, and a new e-mail sign-up confirms it as before.
--
-- Lock impact: ACCESS EXCLUSIVE on `email_verification_token` (a few rows per sign-up) until the script
-- commits: sign-ups wait.
--
-- Rollback: roll back apiome-ui first, then
--   DELETE FROM apiome.email_verification_token WHERE user_id IS NULL;
--   ALTER TABLE apiome.email_verification_token DROP CONSTRAINT IF EXISTS email_verification_token_owner_ck;
--   DROP INDEX IF EXISTS apiome.idx_email_verification_token_pending_email;
--   ALTER TABLE apiome.email_verification_token DROP COLUMN IF EXISTS pending_email;
--   ALTER TABLE apiome.email_verification_token ALTER COLUMN user_id SET NOT NULL;
--   The people whose unconfirmed sign-up is deleted sign up again.

SET search_path TO apiome, public;

ALTER TABLE apiome.email_verification_token
  ADD COLUMN IF NOT EXISTS pending_email TEXT,
  ALTER COLUMN user_id DROP NOT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'email_verification_token_owner_ck'
  ) THEN
    ALTER TABLE apiome.email_verification_token
      ADD CONSTRAINT email_verification_token_owner_ck
      CHECK (user_id IS NOT NULL OR (pending_email IS NOT NULL AND pending_password_hash IS NOT NULL));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_email_verification_token_pending_email
  ON apiome.email_verification_token (pending_email)
  WHERE user_id IS NULL;

COMMENT ON COLUMN apiome.email_verification_token.user_id IS
  'The account the link confirms. NULL while the sign-up is unconfirmed: no account exists yet (#7828).';
COMMENT ON COLUMN apiome.email_verification_token.pending_email IS
  'Canonical (trimmed, lowercase) address of an unconfirmed sign-up; the account is created with it when the link is opened (#7828).';
