-- The monitor site's sign-out list (OPS-1.26, #8383).
--
-- The monitor site (`/monitor` in apiome-ui) signs in with one HMAC-signed `monitor_session` token
-- (apiome-ui lib/auth/monitor-session.ts), which apiome-rest also accepts as `X-Monitor-Session`
-- (app/monitor_session.py). Each token carries a `jti`; signing out puts that `jti` on a list, and
-- both apiome-ui and apiome-rest refuse a token whose `jti` is on it.
--
-- The list is NOT kept only here: the monitor site matters most on the day PostgreSQL is down, so
-- each process also keeps the list in its own memory and checks there first. This table is the copy
-- that survives a restart, and the one through which apiome-rest learns of sign-outs it was not told
-- of directly. A sign-out made while PostgreSQL is down is written here once it answers again.
--
-- 1. apiome.monitor_session_revocations — one row per signed-out monitor session, kept until the
--    token would have expired anyway (`expires_at` = the token's `exp`). Each sign-out deletes the
--    rows past `expires_at`, so the table only holds the sessions signed out in the last 8 hours.
--
-- Separate from apiome.admin_session_revocations (V494): the two sessions share nothing.
--
-- Lock impact: none on existing tables; a new, empty table and its index.
--
-- Rollback notes:
--   DROP TABLE IF EXISTS apiome.monitor_session_revocations;
--   A previous apiome-ui / apiome-rest never reads the table; the new ones without it keep the list
--   in memory only and refuse every session older than the process (they cannot read the list), so
--   roll the applications back first.

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS apiome.monitor_session_revocations (
  jti        uuid        PRIMARY KEY,
  revoked_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);

-- The clean-up on each sign-out, and the list's load at start-up, select by expiry.
CREATE INDEX IF NOT EXISTS idx_monitor_session_revocations_expires_at
  ON apiome.monitor_session_revocations (expires_at);

COMMENT ON TABLE apiome.monitor_session_revocations IS
  'Signed-out monitor site sessions (OPS-1.26, #8383): a token whose jti is here is refused by apiome-ui and apiome-rest';
COMMENT ON COLUMN apiome.monitor_session_revocations.jti IS 'The token id (jti claim) of the signed-out monitor_session';
COMMENT ON COLUMN apiome.monitor_session_revocations.revoked_at IS 'When the session was signed out';
COMMENT ON COLUMN apiome.monitor_session_revocations.expires_at IS
  'The token''s own expiry; the row can be deleted after this, the token is refused by expiry then';
