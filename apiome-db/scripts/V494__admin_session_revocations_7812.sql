-- Admin console sign-out revokes the session (RCU-8, #7812).
--
-- The /admin console signs in with one HMAC-signed `admin_session` token (apiome-ui
-- lib/auth/admin-session.ts), which apiome-rest also accepts as `X-Admin-Session`
-- (app/admin_session.py). Before this script the token had no id and no server-side state:
-- signing out only deleted the cookie, so a copied token stayed valid for the rest of its
-- 8 hours. Tokens now carry a `jti`; signing out writes that `jti` here, and both apiome-ui and
-- apiome-rest refuse a token whose `jti` has a row.
--
-- 1. apiome.admin_session_revocations — one row per signed-out session, kept until the token
--    would have expired anyway (`expires_at` = the token's `exp`). apiome-ui deletes rows past
--    `expires_at` each time it writes a new one, so the table stays as small as the number of
--    sessions signed out in the last 8 hours.
--
-- Cost: a new, empty table.
--
-- Rollback notes:
--   DROP TABLE IF EXISTS apiome.admin_session_revocations;
--   A previous apiome-ui / apiome-rest never reads the table; the new ones fail closed without it
--   (every admin session is refused), so roll the applications back first.

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS apiome.admin_session_revocations (
  jti        uuid        PRIMARY KEY,
  revoked_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);

-- The clean-up on each sign-out deletes by expiry.
CREATE INDEX IF NOT EXISTS idx_admin_session_revocations_expires_at
  ON apiome.admin_session_revocations (expires_at);

COMMENT ON TABLE apiome.admin_session_revocations IS
  'Signed-out admin console sessions (RCU-8, #7812): a token whose jti is here is refused by apiome-ui and apiome-rest';
COMMENT ON COLUMN apiome.admin_session_revocations.jti IS 'The token id (jti claim) of the signed-out admin_session';
COMMENT ON COLUMN apiome.admin_session_revocations.revoked_at IS 'When the session was signed out';
COMMENT ON COLUMN apiome.admin_session_revocations.expires_at IS
  'The token''s own expiry; the row can be deleted after this, the token is refused by expiry then';
