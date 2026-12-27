# Production Deployment Runbook

**Status:** RC1 baseline (ticket RC1-3.3 / #3618) · **Owner:** Platform / on-call · **Scope:** the
Apiome spine (Postgres · migrations · `apiome-rest` · `apiome-mcp`) behind TLS.

This runbook promotes the local `docker-compose` stack to a **documented, reproducible production
deploy**: TLS via Let's Encrypt, fail-closed secrets, a **gated** migration step, the RC1-1.3
backups wired in, and a documented rollback. Following it on a clean host produces a working,
HTTPS-served stack.

It builds on two existing runbooks — read them alongside this one:
[`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) (backups / restore / DR drills) and
[`../security/RC1_HARDENING_CHECKLIST.md`](../security/RC1_HARDENING_CHECKLIST.md) (auth/secret bar).

---

## 1. What gets deployed

The production stack is the base [`docker-compose.yml`](../../docker-compose.yml) with the
[`docker-compose.prod.yml`](../../docker-compose.prod.yml) overlay applied on top:

```
                         Internet
                            │  :80 (ACME + redirect) · :443 (HTTPS / HTTP-3)
                     ┌──────▼──────┐
                     │    caddy    │  automatic Let's Encrypt TLS
                     └──┬───┬───┬──┘
            api.<domain>│   │   │studio.<domain>
                  ┌─────▼─┐ │ ┌─▼──────┐
                  │ rest  │ │ │ studio │      (designer — NOT published on host)
                  └─────┬─┘ │ └────────┘
        mcp.<domain>    │   │
                  ┌─────▼─┐ │
                  │  mcp  │ │
                  └─────┬─┘ │
                        └───┬───┘
                      ┌─────▼─────┐
                      │ postgres  │
                      └───────────┘
   migrate (gated, `migrate` profile)   backup (scheduled, `ops` profile)   seed (`dev-only`, never in prod)
   apiome-worker · apiome-scheduler (rest image, no ports; talk to postgres + object storage only)
```

`rest` runs as role `api`: it answers requests and starts no background sweep. The same image runs
twice more without a published port — `apiome-worker` (`python -m app worker`) drains the work
queues and runs the scheduled jobs, and `apiome-scheduler` (`python -m app scheduler`) decides which
scheduled jobs are due and queues them (JOB-1.3, #7901; JOB-1.4, #7902). Run all three; with `rest`
alone nothing delivers webhooks or refreshes repositories, and a scheduler without a worker queues
jobs that nobody runs. Schedules live in `apiome.job_schedule` (created on the scheduler's first
start); the nineteen daily retention purges first run a day after that — see **Operating Apiome →
Retention jobs** before upgrading if those tables must keep more than the defaults. One of them
permanently deletes tenants that were deleted more than `APIOME_TENANT_PURGE_GRACE_DAYS` ago. For one
container, set `APIOME_REST_ROLE=all` and leave the other two stopped.

Only **80** and **443** are exposed to the network. `rest` (:8000) and `mcp` (:8765) are reached by
Caddy over the internal compose network; Postgres is internal-only. The overlay's header comment
enumerates every change versus the dev base.

### 1.1 What the proxy blocks, and why

`deploy/Caddyfile` is the only public door. The rules below are tested in CI
(`.github/workflows/deploy-proxy.yml`) on the Caddy version this stack runs.

| Rule | Why |
|------|-----|
| `404` for `/v1/internal/*` and `/v1/tenants/*/sso/providers/*/provision` on the API hostname | Service-to-service routes that rest on one shared token. The services call them at `http://rest:8000`, inside the network. |
| `404` for `/__sandbox__` and `/__preview__` on the mock hostname | The same; REST calls them at `http://mock:8775`. |
| `/v1/ops/*` stays **public** | Every route checks for a platform administrator, who opens `/v1/ops/dashboard` in a browser. The Caddyfile shows how to limit it to an address. |
| `413` for a body over 48 MiB (API, Studio), 4 MiB (MCP), 2 MiB (mock), 1 MiB (customers' domains) | A large request stops at the proxy. The largest import, a 32 MiB archive, is about 43 MiB sent as base64. If you raise `APIOME_ARCHIVE_MAX_TOTAL_BYTES`, raise `max_size` too. |
| 10 s for a request's headers, 5 min for its body | A slow sender cannot hold a connection. Responses have no limit, so event streams and MCP sessions stay open. |
| `Strict-Transport-Security: max-age=86400` on customers' domains, without `includeSubDomains` or `preload` | It must bind only the hostname the customer attached, not their other subdomains. |

A new internal route goes in the `(rest_internal)` or `(mock_internal)` list at the top of the file;
CI fails until it does. `deploy/Caddyfile.pact-broker` carries the same REST list.

> **Before upgrading to this version:** a service outside this Compose network, such as a separately
> hosted **apiome-ui**, must reach REST at a private address (`REST_API_BASE_URL`), not at
> `https://$DEPLOY_API_DOMAIN`. Through the public hostname its internal calls now get `404`: provider
> buttons saved on the admin screen disappear, single sign-on stops adding members, and sign-in
> events are not recorded.

**A host that runs nginx** (in front of the UI and Browse, or of everything): `deploy/nginx/apiome.conf`
has the same rules. Replace the hostnames, certificate paths and upstream addresses, delete the sites
that host does not serve. Remove the stock default site (`/etc/nginx/sites-enabled/default` or
`/etc/nginx/conf.d/default.conf`), because the file has its own default server. Then:

```bash
sudo mkdir -p /etc/nginx/snippets
sudo cp deploy/nginx/apiome-proxy.conf /etc/nginx/snippets/
sudo cp deploy/nginx/apiome.conf /etc/nginx/conf.d/
sudo nginx -t && sudo systemctl reload nginx
```

It replaces `X-Forwarded-For` rather than appending to it. The web app and Browse limit requests by the
address counted from the right of that header, one place for each proxy (`APIOME_TRUSTED_PROXY_HOPS`, default
`1`). With a CDN in front of nginx, append (`$proxy_add_x_forwarded_for`) and set `2` on both. Customers' own domains stay on Caddy, which issues their certificates on demand.

---

## 2. Prerequisites (fresh host)

| Requirement | Notes |
|-------------|-------|
| Linux host with **Docker Engine** + **Docker Compose v2.24+** | v2.24 is required for the `!override` / `!reset` merge tags used by the overlay. Check: `docker compose version`. |
| Public **DNS** records | `A`/`AAAA` for `DEPLOY_API_DOMAIN`, `DEPLOY_MCP_DOMAIN`, and `DEPLOY_STUDIO_DOMAIN` pointing at this host **before** first boot — Caddy needs them resolvable to pass the ACME challenge. |
| Inbound **firewall** | Allow **80/tcp** and **443/tcp** (+ **443/udp** for HTTP/3). Block everything else; the app and DB ports are intentionally not published. |
| Outbound 443 | For Let's Encrypt + pulling images. |
| A **secret manager** | To hold the values in §3 and especially the backup encryption key. |

---

## 3. One-time setup

```bash
# 1. Get the code on the host.
git clone https://github.com/objectified-project/objectified.git /opt/apiome
cd /opt/apiome

# 2. Create the production .env (next to docker-compose.yml) from the template and fill it in.
cp docker-compose.prod.env.example .env
$EDITOR .env
```

Generate each secret with the commands documented inline in
[`docker-compose.prod.env.example`](../../docker-compose.prod.env.example):

```bash
openssl rand -base64 24   # POSTGRES_PASSWORD, APIOME_MCP_INTERNAL_SECRET
openssl rand -base64 32   # BETTER_AUTH_SECRET  (must match apiome-ui)
openssl rand -hex 32      # APIOME_BACKUP_KEY → store in the secret manager, NOT on this host
# APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS (must match apiome-ui) — the base64 key inside {"1": "…"}:
python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
```

`APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS` seals the OAuth tokens and personal access tokens
of linked accounts (#4960). apiome-ui encrypts them and apiome-rest decrypts them, so both must
hold the **same** value. Without it nothing breaks loudly: sign-in works, but no provider token is
stored, so private-repository scans and imports report a missing token and saving a personal
access token is refused. Keep the key in your secret manager — if it is lost the stored tokens
cannot be read and every user has to re-link their account.

`APIOME_MOCK_CLIENT_ADDRESS_SECRET` (`openssl rand -base64 32`) lets apiome-rest and Browse tell the mock
whose request they relay (#7736). Compose gives it to rest and mock; set the **same** value on Browse.
Without it the mock still works, but everybody who uses Try It shares one rate limit. The mock reads
the caller's address from Caddy's `X-Forwarded-For` because Compose sets `APIOME_MOCK_TRUSTED_PROXIES`
to Docker's private ranges; when another proxy stands in front of the mock, set its address there.

Browse needs `NEXT_PUBLIC_REST_API_BASE_URL=https://<DEPLOY_API_DOMAIN>/v1`, the REST API as browsers reach it, in
its container's environment. It does not start without it (#7608). Leave `PORT` out of that environment, or set it to
`3003`: since apiome-browse 0.74.9 the image listens on the port it names (#7623).

On Browse, also set `APIOME_MOCK_PUBLIC_BASE_URL=https://<DEPLOY_MOCK_DOMAIN>`. Without it, Browse shows no mock
and Try It refuses requests to it (#7585).

`DEPLOY_MOCK_DOMAIN` is best a domain of its own, such as `mock.example.net` (#7735). The mock serves
content that publishers write, and the session cookie covers every host under
`BETTER_AUTH_COOKIE_DOMAIN`, so browsers send it to `mock.example.com` too. The mock's `nosniff` and
sandbox headers stop that content from running script; do not remove or replace them in a proxy.

### 3.1 Sign-in providers configured from the admin screen (optional)

Skip this if your OAuth apps are configured from environment variables (`GITHUB_ID` /
`GITHUB_SECRET`, …). If you intend to configure them from the admin screen instead, three more
values are needed — and **none of them fails loudly when it is missing**. The provider path is
built to degrade to env config so a misconfiguration can never take down sign-in, which means an
incomplete setup always looks the same: the admin screen saves, and sign-in ignores it.

| Variable | Set on | Without it |
|---|---|---|
| `ADMIN_SESSION_SECRET` (or a matching `ADMIN_PASSWORD`) | apiome-rest **and** apiome-ui | REST cannot verify the admin session and rejects every provider-config write |
| `AUTH_CONFIG_ENC_KEY` | apiome-rest | Saving a client **secret** returns 503; the client id is stored without it |
| `INTERNAL_SERVICE_TOKEN` | apiome-rest **and** apiome-ui (identical) | The login page never reads the DB config and runs on env vars — silently, with no log line when the *UI* side is the one missing it |

```bash
openssl rand -base64 48   # ADMIN_SESSION_SECRET, INTERNAL_SERVICE_TOKEN
python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"  # AUTH_CONFIG_ENC_KEY
```

apiome-ui and Studio must also be able to reach REST **server-side**: the login-time resolver
calls it from inside the container, where `localhost` is the container itself. Set
`REST_API_BASE_URL` to the REST service (e.g. `http://rest:8000/v1`) in the container's runtime
environment — the resolver prefers it. `NEXT_PUBLIC_REST_API_BASE_URL` is only the fallback, and
it is inlined into the server bundle when the image is **built**, so setting it on a running
container does not change an image that was built without it.

> The `.env` file holds live secrets and is git-ignored — never commit it. Only the
> `*.env.example` templates are tracked.

Validate that compose can interpolate everything before going further (a missing required value
errors here, not mid-deploy):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml config >/dev/null && echo OK
```

A convenience alias for the rest of this runbook:

```bash
alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'
```

---

## 4. First deploy (staged, with the gated migration)

Migrations are **not** applied automatically — the `migrate` service is behind a profile and the
app services no longer depend on it. Apply schema as a deliberate, reviewed, backed-up step.

```bash
# 4.1 Bring up just the database and wait for it to be healthy.
dc up -d postgres

# 4.2 GATE — preview the pending migrations before touching the schema.
dc --profile migrate run --rm migrate migrate status     # what is applied vs pending
dc --profile migrate run --rm migrate migrate --dry-run   # the exact scripts that would run

# 4.3 Take a baseline backup BEFORE the first migration (your rollback point — see §7/§8).
#     (Skip only on a truly empty first install; harmless to run regardless.)
dc --profile ops run --rm backup full

# 4.4 Apply the migrations (the gate). CMD defaults to `migrate`.
dc --profile migrate run --rm migrate

# 4.5 Bring up the app + TLS proxy. They wait only for Postgres to be healthy.
dc up -d

# 4.6 Confirm everything is healthy.
dc ps
```

### 4.7 Verify

```bash
# Internal health (from the host, via the compose network):
dc exec rest python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/readyz',timeout=4).status)"
# Worker and scheduler: health and the background tasks each started, on their unpublished port.
dc exec apiome-worker python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/metrics',timeout=4).read().decode())"
dc exec apiome-scheduler python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/metrics',timeout=4).read().decode())"

# Public TLS endpoints (certificates may take a few seconds on first request):
curl -fsS https://$DEPLOY_API_DOMAIN/livez && echo               # process liveness
curl -fsS https://$DEPLOY_API_DOMAIN/readyz && echo              # DB-checked readiness
curl -fsS https://$DEPLOY_MCP_DOMAIN/health && echo              # MCP health
curl -fsS -o /dev/null -w "%{http_code}\n" https://$DEPLOY_STUDIO_DOMAIN/  # Studio (expect 307/200)

# Browse, on the host that runs its container:
curl -fsS http://127.0.0.1:3003/livez && echo                    # process liveness, never the database
curl -fsS http://127.0.0.1:3003/readyz && echo                   # 503 while Browse refuses pages
docker inspect --format '{{.State.Health.Status}}' apiome-browse # the image's own check (expect healthy)
```

Point no liveness probe at a Browse page: pages answer 503 while the database is away (#7623).

`/readyz` returns 200 only once REST can reach a **migrated** database; a 503 means migrations
have not been applied (re-check §4.4). The deploy is "working" when REST, MCP, and Studio respond over HTTPS.

The internal paths must answer `404` from outside, token or not (§1.1):

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://$DEPLOY_API_DOMAIN/v1/internal/auth-providers/resolved
curl -s -o /dev/null -w "%{http_code}\n" https://$DEPLOY_MOCK_DOMAIN/__preview__
```

If you configured sign-in providers from the admin screen (§3.1), verify that path explicitly —
it is the one part of the stack whose failure mode is silence:

```bash
# The variables actually reached the container (empty output = they did not):
dc exec rest env | grep -E 'INTERNAL_SERVICE_TOKEN|AUTH_CONFIG_ENC_KEY|ADMIN_SESSION_SECRET'

# The login-time read path answers. 200 = working; 503 = REST has no INTERNAL_SERVICE_TOKEN;
# 403 = the two sides' tokens differ; 401 = the header did not arrive.
dc exec rest python -c "import os,urllib.request;r=urllib.request.Request('http://127.0.0.1:8000/v1/internal/auth-providers/resolved',headers={'X-Internal-Service-Token':os.environ.get('INTERNAL_SERVICE_TOKEN','')});print(urllib.request.urlopen(r,timeout=4).status)"
```

Then load the sign-in page and confirm the provider button appears. If it does not, check the
apiome-ui (or Studio) logs for `[provider-config-resolver] resolved endpoint returned …` (REST
answered with an error status) or `resolved endpoint fetch to <url> failed (TypeError:
ECONNREFUSED)` (REST was never reached — the line names the address tried, so a `localhost` URL
there means `REST_API_BASE_URL` is unset in that container). A one-time `INTERNAL_SERVICE_TOKEN
is not set` line means that container has no token.

Set `APIOME_CORS_ALLOWED_ORIGINS` to include both the main app and Studio origins (e.g.
`https://app.apiome.dev,https://studio.apiome.dev`). The default regex also allows
`https://*.apiome.dev` when `APIOME_CORS_ALLOWED_ORIGIN_REGEX` is unset. Credentials are
enabled (`allow_credentials=True`) for session cookies from Studio.

### 4.8 The Browse database role

Browse is public and only reads. Migration V510 creates the role `apiome_browse_ro` for it, with no
password and no right to sign in. Once per database server, after the migrations have run:

```bash
dc exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
ALTER ROLE apiome_browse_ro LOGIN;
\password apiome_browse_ro
```

`\password` asks for the password twice and sends only its hash, so it reaches no log or history.
Generate it with `openssl rand -hex 24` (hex needs no escaping in a URL) and keep it in the secret
manager. Then set Browse's connection and restart it:

```env
DATABASE_URL=postgresql://apiome_browse_ro:<password>@<host>:5432/apiome
```

Remove any `POSTGRES_USER` / `POSTGRES_PASSWORD` or `PGUSER` / `PGPASSWORD` of the owner from Browse's
environment.

**Check it.** As the role, the first statement answers and the second is refused with
`permission denied for table api_keys`:

```bash
psql "postgresql://apiome_browse_ro@<host>:5432/apiome" -c 'SELECT count(*) FROM apiome.browse_public_projects'
psql "postgresql://apiome_browse_ro@<host>:5432/apiome" -c 'SELECT count(*) FROM apiome.api_keys'
```

Browse's log has no `The database role "…" can write` line after the restart. To go back, restore the
previous `DATABASE_URL`; the role can stay.

A pooler in front of PostgreSQL (PgBouncer) needs the role in its own user list too.

### 4.9 The Browse public address

Set `BROWSE_PUBLIC_URL` in Browse's environment to the address visitors open, origin plus base path, and
restart it. Use the same value as `APIOME_PUBLIC_BROWSE_URL` on apiome-rest:

```env
BROWSE_PUBLIC_URL=https://browse.example.com
```

Without it Browse refuses portal sign-in, sign-out and feedback with `403`, and its feeds have no absolute
links. It never uses the request's `Host` in production (#7588).

**Check it.** The links name the public address, whatever `Host` is sent, and Browse's log has no
`BROWSE_PUBLIC_URL` line after the restart:

```bash
curl -s -H 'Host: evil.example' http://127.0.0.1:3003/tenant/<organization>/llms.txt
```

---

## 5. Bootstrap the first tenant & admin

Production never loads the dev seed, so create real accounts with the `apiome-db` admin CLI
(run through the `migrate` service image, which carries the full CLI):

```bash
# A platform user on the Free plan (--random-password generates and prints one once; it is
# the password Ada signs in with).
dc --profile migrate run --rm migrate users create \
  --name "Ada Lovelace" --email ada@example.com --random-password

# A tenant, with the user as owner (member + administrator), provisioning the sample project.
dc --profile migrate run --rm migrate tenants create \
  --name "Acme Corp" --slug acme-corp --sample-creator ada@example.com

# A tenant-scoped API key (the secret is printed ONCE — capture it now). Without --scopes the key
# has full access (*); give a CI job only what it needs, for example --scopes diff:read,lint:read.
dc --profile migrate run --rm migrate api-keys create \
  --tenant acme-corp --name "ci" --created-by ada@example.com
```

See [`../../apiome-db/README.md`](../../apiome-db/README.md) for the full admin command
reference (users / tenants / api-keys / backup).

---

## 6. Backups wired in

The overlay ships a profile-gated `backup` service (the RC1-1.3 tooling) that writes
AES-256-GCM-encrypted, off-site-mirrored backups to a volume REST reads, so the ops dashboard
(`/v1/ops/backups`, RC1-3.2) reports their freshness. Schedule it from the host — e.g. in
`/etc/cron.d/apiome`:

```cron
# Daily full pg_dump at 02:00 (the whole database), retained 30 days.
0 2 * * *  root  cd /opt/apiome && APIOME_BACKUP_KEEP_DAYS=30 docker compose -f docker-compose.yml -f docker-compose.prod.yml --profile ops run --rm backup full       >> /var/log/apiome-backup.log 2>&1
```

Each run prunes after it backs up. Retention is applied per kind and scope (the full backups, and
each tenant's data-record exports), and the newest full backup that still verifies is never deleted.
A daily backup can lose a day of work: for less, set up WAL archiving or your provider's
point-in-time recovery ([`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §3.5). `backup tenant <slug>` exports
data records only and is no substitute. The off-site mirror is **not** pruned until you set `APIOME_BACKUP_OFFSITE_KEEP_DAYS` and / or
`APIOME_BACKUP_OFFSITE_KEEP_LAST` in `.env` ([`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §3.3–§3.4).

`APIOME_BACKUP_KEY` (from `.env`) is mandatory — the wrapper refuses to run, and never writes
plaintext, without it. Validate restores monthly with the DR drill and confirm RPO/RTO, exactly as
in [`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §5. `--full` restores the newest full backup into a
scratch database, checks it against its manifest, and drops it:

```bash
dc --profile ops run --rm --entrypoint node backup dist/cli.js backup drill --full --rto-target-minutes 30 --rpo-target-minutes 60
```

> Replace the `apiome_backups_offsite` named volume with a bind mount to genuine off-host
> storage (NFS / object-store gateway) so losing the host does not lose the off-site copy.

---

## 7. Upgrades (redeploy a new version)

```bash
cd /opt/apiome
git pull                      # or check out the target release tag

dc build                      # rebuild images at the new code — including `studio`, which builds
                              # from private-suite/designer/Dockerfile and needs private-suite/
                              # checked out beside apiome-ui/ at the paired release (BAA-2.1, #6564)
dc --profile ops  run --rm backup full          # rollback point BEFORE migrating
dc --profile migrate run --rm migrate migrate --dry-run   # GATE: review pending schema
dc --profile migrate run --rm migrate           # apply
dc up -d                      # recreate rest/mcp/caddy at the new images
dc ps                         # verify healthy
```

The first upgrade that applies V510 needs one more step, once: give Browse its read-only role (§4.8).

Before the first upgrade to apiome-browse 0.74.8 or later, check that Browse's environment file sets
`NEXT_PUBLIC_REST_API_BASE_URL`: Browse exits at start without it (#7608). A host that runs
`scripts/start-browse.sh` picks up the new image by itself, so check it before the image is published. For 0.74.9 or
later, check in the same file that `PORT` is absent or `3003` (#7623).

From `apiome-browse` 0.75.0, set `BROWSE_PUBLIC_URL` on Browse before you upgrade it (§4.9).

Because the migration is a separate gated step, schema and code roll forward together but are
reviewed independently. Always take the pre-migration backup — it is the §8 rollback point.

Only one `migrate` runs at a time: a second one (another replica's init container, a manual run)
waits for the first and then finds nothing pending; it prints that it is waiting. Each script gives
up on a table lock after 5 s and is tried again 3 times, so a busy table fails the migration with
"could not get its locks" instead of stalling traffic. Then find the long query or open transaction
in `pg_stat_activity`, let it finish, and run the step again (or pass `--lock-timeout <seconds>` /
`--lock-retries <n>` to `migrate`). If `migrate` reports a version recorded as applied more than
once, run `dc --profile migrate run --rm migrate repair` first (#7777).

`migrate` and `migrate --dry-run` also stop when an `apiome` index is invalid (a concurrent build
that failed). Run the `REINDEX` or `DROP` statement they print, then run the step again (#7799).

If the dry run lists any script between V400 and V490, don't upgrade under traffic: follow §7.2.

### 7.1 Upgrading across the linked-account token encryption change (#4960, migration V275)

Before V275, linked-account OAuth tokens and personal access tokens were stored in plaintext.
Releases from V275 on encrypt every token they write, and still read the plaintext rows an older
release left behind — but those rows stay plaintext until you seal them. Once, on the first upgrade
past V275:

1. Set `APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS` in `.env` **and** in apiome-ui's environment —
   the same value in both (§3).
2. Run the upgrade above, and redeploy apiome-ui at the same release.
3. When no older apiome-ui instance is still serving traffic, seal the existing rows:

   ```bash
   dc exec rest python -m app.seal_linked_account_tokens --dry-run   # counts only
   dc exec rest python -m app.seal_linked_account_tokens
   ```

   The command prints counts and never a token, and is safe to re-run. `tokens_unreadable` above
   zero (exit status 1) means some rows were sealed under a key that is no longer configured;
   restore that key-version to the map, or have those users re-link.

V275 itself clears the provider tokens Better Auth kept in `apiome.account` (nothing reads them;
they are rewritten, encrypted, at each account's next OAuth sign-in) and the plaintext tokens of
any OAuth sign-up still in flight — that sign-up completes, without a stored provider token.

**Rotating the key:** add a higher version to the map in both services
(`{"1": "<old>", "2": "<new>"}`), redeploy, and run the same command — it re-seals every row under
the newest version. Remove the old version only once it reports `tokens_resealed: 0`.

### 7.2 Upgrading across V400–V490 (#7799): a maintenance window

These scripts rewrite `versions` and other large tables and hold them locked until each script ends,
so requests stall for that long. Apiome's own production has already run them; this is for an
installation that has not. Why, how long, and the disk space to keep free:
`apiome-docs/docs/admin/upgrade-to-rc10-database.mdx`.

```bash
cd /opt/apiome
# check out the target release and `dc build` first, as in §7: neither needs the window
dc --profile migrate run --rm migrate migrate --dry-run   # GATE: lists V400–V490 as pending

# The window starts. Stop everything that uses the database; leave postgres up. Stop the UI,
# browse site and mock too where they run outside this stack.
dc stop rest apiome-worker apiome-scheduler mcp studio caddy
dc --profile ops run --rm backup full                     # rollback point (§8)
dc --profile migrate run --rm migrate                     # apply; if it fails, fix and run it again
dc exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "VACUUM (ANALYZE) apiome.versions"'
dc up -d
dc ps                                                     # verify healthy; the window ends
```

A failed script is rolled back and the ones before it stay applied, so running `migrate` again
continues from it. Don't start the old release on a half-upgraded database: finish, or restore (§8).

**Afterwards, once, also where V400–V490 ran long ago:** V424 and V428 each updated every published
revision, which can leave `versions` and its indexes larger than they need to be. Run the queries of
*Check for bloat afterwards* on that page; they say when a `VACUUM` or `REINDEX INDEX CONCURRENTLY` is due.

---

## 8. Rollback

Pick the smallest rollback that fixes the failure.

| Situation | Rollback |
|-----------|----------|
| **App is bad, schema unchanged** (no migration in this release) | Check out the previous tag and recreate the app: `git checkout <prev-tag> && dc build && dc up -d rest apiome-worker apiome-scheduler mcp`. No DB action needed. |
| **App is bad, schema migrated** | Flyway migrations are **forward-only** (there are no down-scripts). Roll back by restoring the **pre-migration backup** taken in §4.3/§7, then redeploy the previous code: see below. |
| **TLS / proxy only** | `dc restart caddy`; inspect `dc logs caddy` (ACME rate-limits, DNS). Certificates persist in the `caddy_data` volume across restarts. |

Schema-level rollback (restore the pre-migration state into a new database, verify, then promote — never
restore blindly over live data):

```bash
# 1. Stop the app so nothing writes during the restore (leave Postgres up). The worker and the
#    scheduler write too, so stop them with the API.
dc stop rest apiome-worker apiome-scheduler mcp caddy

# 2. Prove the pre-migration full backup restores, then restore it into a new database and switch
#    to it: BACKUP_AND_DR.md §4.3 (`backup decrypt` → createdb → pg_restore → switch over).
dc --profile ops run --rm --entrypoint node backup dist/cli.js backup list
dc --profile ops run --rm --entrypoint node backup dist/cli.js backup drill --backup-id <full-backup-id>

# 3. Check out the previous code, rebuild, and bring the app back up.
git checkout <prev-tag>
dc build && dc up -d
```

Record every rollback (trigger, backup id used, measured RTO) in the DR log.

---

## 9. Managed Postgres (variant)

To use a managed database (RDS / Cloud SQL / …) instead of the bundled Postgres container, add a
small `docker-compose.managed.yml` that removes the `postgres` service and repoints the app at the
managed host, then deploy with all three files:

```yaml
# docker-compose.managed.yml
services:
  postgres: !reset null          # drop the bundled DB container
  rest:
    environment:
      POSTGRES_HOST: your-db.example.com
    depends_on: !override []      # no local DB to wait on
  apiome-worker:                  # same for both background roles
    environment:
      POSTGRES_HOST: your-db.example.com
    depends_on: !override []
  apiome-scheduler:
    environment:
      POSTGRES_HOST: your-db.example.com
    depends_on: !override []
  mcp:
    environment:
      APIOME_MCP_DATABASE_URL: postgresql://USER:PASS@your-db.example.com:5432/apiome
    depends_on: !override []
```

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.managed.yml up -d
```

Run the gated migration (§4.4) and backups (§6) against the managed host the same way — the
`migrate` / `backup` services read the same `POSTGRES_*` connection settings. Use the provider's
point-in-time recovery in addition to the full backups ([`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §3.5).

---

## 10. Quick reference

| Action | Command (with `alias dc='docker compose -f docker-compose.yml -f docker-compose.prod.yml'`) |
|--------|---------------------------------------------------------------------------------------------|
| Validate config / secrets | `dc config >/dev/null` |
| Preview pending migrations (gate) | `dc --profile migrate run --rm migrate migrate status` |
| Apply migrations | `dc --profile migrate run --rm migrate` |
| Bring up the stack | `dc up -d` |
| Status / health | `dc ps` · `curl https://$DEPLOY_API_DOMAIN/readyz` |
| Manual backup | `dc --profile ops run --rm backup full` |
| Bootstrap tenant/user/key | `dc --profile migrate run --rm migrate tenants create …` |
| Tail logs | `dc logs -f rest` |
| Tear down (keep data) | `dc down` |

---

*Last updated: 2026-06-24 · Ticket: RC1-3.3 (#3618) · Target tag: `v1.0.0-rc.1`*
