# Production Deployment Runbook

**Status:** RC1 baseline (ticket RC1-3.3 / #3618) · **Owner:** Platform / on-call · **Scope:** the
Apiome spine (Postgres · migrations · `apiome-rest` · `apiome-mcp`) and Browse, behind TLS.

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

**Browse**, the public site, is not in the picture: it runs in this stack behind the `browse` profile, or as a
container of its own next to another proxy. Both are in §4.8.

**`victoriametrics`**, the metrics database, is not in the picture either: it reads every service's metrics each
15 seconds and keeps the history for the operations dashboard. Four small collectors stand beside it and read what
no service publishes: **`postgres-exporter`** (PostgreSQL), **`cadvisor`** (the containers), **`node-exporter`** (the
machine and its disks) and **`certificate-exporter`** (when each certificate expires). None of the five has a port and
nothing depends on them (§4.10).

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
| `/v1/ops/*` stays **public** | Every route that answers with data checks for a platform administrator. The one that does not, `/v1/ops/dashboard`, only redirects to the monitor site's `/monitor`, which has its own password. The Caddyfile shows how to limit the routes to an address. |
| `413` for a body over 48 MiB (API, Studio), 4 MiB (MCP), 2 MiB (mock, Browse), 1 MiB (customers' domains) | A large request stops at the proxy. The largest import, a 32 MiB archive, is about 43 MiB sent as base64. If you raise `APIOME_ARCHIVE_MAX_TOTAL_BYTES`, raise `max_size` too. |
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
| Public **DNS** records | `A`/`AAAA` for `DEPLOY_API_DOMAIN`, `DEPLOY_MCP_DOMAIN`, and `DEPLOY_STUDIO_DOMAIN` (and `DEPLOY_BROWSE_DOMAIN` with the `browse` profile) pointing at this host **before** first boot — Caddy needs them resolvable to pass the ACME challenge. |
| Inbound **firewall** | Allow **80/tcp** and **443/tcp** (+ **443/udp** for HTTP/3). Block everything else; the app and DB ports are intentionally not published. |
| Outbound 443 | For Let's Encrypt + pulling images. |
| A **secret manager** | To hold the values in §3: the backup encryption key and every key that encrypts what is in the database (§3.2). |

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

Every setting of Browse is in §4.8.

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

### 3.2 Save the keys

Do this **before the first start**. `.env` is the only place these keys exist, and no backup contains
them. If the host is lost and they were not saved, a restored database cannot read its stored
credentials, and nothing can bring them back.

1. **Copy each of these from `.env` into the secret manager**, in an entry named after the setting.
   Skip those you did not set:
   - `APIOME_BACKUP_KEY`
   - `BETTER_AUTH_SECRET`, `BETTER_AUTH_SECRETS`
   - `AUTH_CONFIG_ENC_KEY`, `AUTH_CONFIG_ENC_ACTIVE_KEY_ID`
   - `APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS`
   - `APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS`
   - `APIOME_UPSTREAM_CREDENTIAL_ENCRYPTION_KEYS`
   - `APIOME_SDK_REGISTRY_CREDENTIAL_ENCRYPTION_KEYS`
   - `APIOME_SLATE_CDN_CREDENTIAL_ENCRYPTION_KEYS`
   - `APIOME_BROKER_CREDENTIAL_ENCRYPTION_KEYS`
   - `APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY`
   - `APIOME_SLATE_DOMAIN_VERIFICATION_SECRET`, `APIOME_LINT_ATTESTATION_SIGNING_SECRET`,
     `APIOME_MOCK_BUNDLE_SIGNING_SECRET`
2. **Keep them away from the backups**: whoever has both can read every credential.
3. **Check that a second person can open the entries**, and that they do not depend on this host.
4. **Do it again whenever you add or rotate a key.** Keep the old versions.

What each key protects is in [`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §3.6. Once the stack runs,
`backup keys` lists the keys the database needs and whether `.env` holds them (§6).

If documents go to a bucket or a directory (`APIOME_DOCUMENT_STORE`), set up their backup now too:
[`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §3.7.

### 3.3 Check the settings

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

### 3.4 The contact address and the legal pages

People who use a public service must be able to read its terms and its privacy policy, and to report a problem. Apiome
ships none of these pages, so write them first. Then set, in the environment of **apiome-ui** (`apiome-ui/.env`):

```env
APIOME_TERMS_URL=https://example.com/terms
APIOME_PRIVACY_URL=https://example.com/privacy
APIOME_CONTACT_EMAIL=security@example.com
```

Give **Browse** the same `APIOME_CONTACT_EMAIL`: in the root `.env` with the `browse` profile, or in its own environment
file (§4.8). Restart both after a change; no new image is needed.

| Setting | What it does | Without it |
|---|---|---|
| `APIOME_TERMS_URL`, `APIOME_PRIVACY_URL` | The links under the sign-in and sign-up forms | The link is left out, and nothing says so |
| `APIOME_CONTACT_EMAIL` | `/.well-known/security.txt` on both sites, and **Report this API** on Browse's project and version pages | `security.txt` answers `404`, and there is no link |

- **The contact address is public.** Use a shared mailbox that somebody reads every day.
- **The privacy policy says how to ask for erasure:** by e-mail to that address, from the address of the account.

`deploy/check_ui.py` (§4.7) and `deploy/check_browse.py` (§4.8) fail when one of these is missing. What to do with a
report or a request for erasure: `apiome-docs/docs/admin/reports-and-erasure.mdx`.

### 3.5 The monitor site (optional)

`/monitor` on the app shows the Operations and Adoption dashboards, read-only, behind a password of its own (OPS-1.26,
#8383). It shares nothing with `/admin`: its password never opens the admin console, and the admin password never opens
it. Give it to the people who watch production, not to everyone who has the admin password. Set, in the root `.env`
(passed to `rest`) **and** in the environment of **apiome-ui**, the same two values:

```bash
openssl rand -base64 24   # MONITOR_PASSWORD
openssl rand -base64 48   # MONITOR_SESSION_SECRET
```

| Setting | Where | Without it |
|---|---|---|
| `MONITOR_PASSWORD` | apiome-rest **and** apiome-ui (identical) | The site is off: `/monitor`, `/api/monitor/*` and `/v1/monitor/*` answer `404`. It never falls back to `ADMIN_PASSWORD` |
| `MONITOR_SESSION_SECRET` | apiome-rest **and** apiome-ui (identical) | The session key is derived from `MONITOR_PASSWORD`, so changing the password signs everyone out |

- **The same value as the admin console's is refused.** With `MONITOR_PASSWORD` equal to `ADMIN_PASSWORD`, or
  `MONITOR_SESSION_SECRET` equal to `ADMIN_SESSION_SECRET`, apiome-ui and apiome-rest stop at start-up with
  `Refusing to start: MONITOR_… is the same as ADMIN_…`.
- **Change the password** by setting a new `MONITOR_PASSWORD` on both sides and restarting both. With no
  `MONITOR_SESSION_SECRET`, every monitor session ends; with one, change it too to end them.
- **Signing in needs no database.** Sign-out puts the session on a list kept in each process's memory and in
  PostgreSQL (`apiome.monitor_session_revocations`, migration V521), so with PostgreSQL stopped a new sign-in works and a
  signed-out cookie is still refused. A process restarted while PostgreSQL is down refuses every session older than
  itself until it can read the list: sign in again.

Check it, with the site on: `curl -s -o /dev/null -w '%{http_code}\n' https://$DEPLOY_APP_DOMAIN/monitor` prints `200`
(the password screen); with it off, `404`. More: `apiome-docs/docs/admin/monitor-site.mdx`.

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
dc exec apiome-worker python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/status',timeout=4).read().decode())"
dc exec apiome-scheduler python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/status',timeout=4).read().decode())"
# REST's metrics for the metrics database (Prometheus format; the proxy answers 404 for this path):
dc exec rest python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/v1/internal/metrics',timeout=4).read().decode()[:400])"
# MCP, mock, Studio and Browse: their metrics port, 9464, unpublished and never proxied (#8174):
dc exec mcp python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:9464/metrics',timeout=4).read().decode()[:400])"
dc exec mock python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:9464/metrics',timeout=4).read().decode()[:400])"
dc exec studio node -e "fetch('http://127.0.0.1:9464/metrics').then((r)=>r.text()).then((t)=>console.log(t.slice(0,400)))"

# Public TLS endpoints (certificates may take a few seconds on first request):
curl -fsS https://$DEPLOY_API_DOMAIN/livez && echo               # process liveness
curl -fsS https://$DEPLOY_API_DOMAIN/readyz && echo              # DB-checked readiness
curl -fsS https://$DEPLOY_MCP_DOMAIN/health && echo              # MCP health
curl -fsS -o /dev/null -w "%{http_code}\n" https://$DEPLOY_STUDIO_DOMAIN/  # Studio (expect 307/200)
```

The web app, from any machine with Python 3 and this repository, at the address people sign in at:

```bash
python3 deploy/check_ui.py https://app.example.com
```

It exits `0` when the sign-in page links to the terms and the privacy policy and `security.txt` names an address, and `1`
when one is missing. A `FAILED` line names the setting to look at (§3.4). It changes nothing.

Browse has a check of its own: §4.8.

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

Set `APIOME_CORS_ALLOWED_ORIGINS` to the origins of the main app, Studio and Browse (e.g.
`https://app.apiome.dev,https://studio.apiome.dev,https://browse.apiome.dev`). The default regex also allows
`https://*.apiome.app` when `APIOME_CORS_ALLOWED_ORIGIN_REGEX` is unset. Credentials are
enabled (`allow_credentials=True`) for session cookies from Studio.

### 4.8 Browse, the public site

Browse (`apiome-browse`) shows published APIs to people who are not signed in. It is one container that reads the
database and calls REST; it stores nothing. Run it in one of two ways:

- **In this stack:** the `browse` profile of `docker-compose.prod.yml`, behind the same Caddy.
- **On its own:** the published image, behind nginx or another proxy. Apiome's own Browse,
  `https://browse.apiome.dev`, runs this way and signs in to the database as the read-only role.

| | |
|---|---|
| Image | `registry.apiome.dev/apiome-browse`, tagged with the version in `apiome-browse/package.json`, the commit and `latest`. CI pushes it on every change to Browse on `main`. The profile builds it from the checkout instead. |
| Port | `3003`, plain HTTP. Only the proxy may reach it. |
| Health | `/livez`: the process is up. The image's own health check asks it. `/readyz`: `503` while Browse refuses pages. Point no liveness probe at a page: pages answer `503` while the database is away (#7623). |

Do the parts in this order: database role, settings, start, proxy, check.

#### The database role

Browse only reads. Migration V510 creates the role `apiome_browse_ro` for it, with no password and no right to sign
in. Once per database server, after the migrations have run:

```bash
dc exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
ALTER ROLE apiome_browse_ro LOGIN;
\password apiome_browse_ro
```

`\password` asks for the password twice and sends only its hash, so it reaches no log or history. Generate it with
`openssl rand -hex 24` (hex needs no escaping in a URL) and keep it in the secret manager.

**Check it.** As the role, the first statement answers and the second is refused with
`permission denied for table api_keys`:

```bash
psql "postgresql://apiome_browse_ro@<host>:5432/apiome" -c 'SELECT count(*) FROM apiome.browse_public_projects'
psql "postgresql://apiome_browse_ro@<host>:5432/apiome" -c 'SELECT count(*) FROM apiome.api_keys'
```

With the bundled Postgres, which has no published port, run them as `dc exec postgres psql …` with `127.0.0.1` as the
host. A pooler in front of PostgreSQL (PgBouncer) needs the role in its own user list too.

#### The settings

All are read when the container starts, so a change needs a restart and no new image. The one exception is the base
path. "Profile" says what the Compose service does; on its own, Browse gets them from its environment file.

| Setting | Needed | What it is | Profile |
|---|---|---|---|
| `NEXT_PUBLIC_REST_API_BASE_URL` | **Yes** | REST as visitors' browsers reach it, with `/v1`: `https://api.example.com/v1`. Browse exits at start without it. | From `DEPLOY_API_DOMAIN` |
| `BROWSE_PUBLIC_URL` | **Yes** | The address visitors open, origin plus base path: `https://browse.example.com`. Without it, portal sign-in, sign-out and feedback answer `403`, and feeds have no absolute links. | From `DEPLOY_BROWSE_DOMAIN` |
| `DATABASE_URL` | **Yes** | `postgresql://apiome_browse_ro:<password>@<host>:5432/apiome`. Add no `options` parameter: it would turn off the read-only session. | From `APIOME_BROWSE_DB_PASSWORD` |
| `APIOME_CONTACT_EMAIL` | **Yes** | Where visitors report a problem (§3.4). Without it, project and version pages have no **Report this API** link, and `security.txt` answers `404`. | From `.env` |
| `APIOME_MOCK_PUBLIC_BASE_URL` | With a mock | The mock as visitors reach it. Without it, Browse shows no mock and Try It refuses requests to it. | From `DEPLOY_MOCK_DOMAIN` |
| `APIOME_MOCK_CLIENT_ADDRESS_SECRET` | With a mock | The same value as on REST and the mock (§3). Without it, all Try It visitors share one limit. | From `.env` |
| `APIOME_REST_INTERNAL_BASE_URL` | No | REST as Browse's own server reaches it. Unset: the public address. | `http://rest:8000/v1` |
| `BROWSE_TRY_IT_TOKEN_SECRET` | With two or more instances | Signs the Try It page tokens, at least 32 characters, the same on each instance. Unset: a new key at each start, so a page opened before a restart must be reloaded. | From `.env` |
| `APIOME_TRUSTED_PROXY_HOPS` | With two proxies | How many proxies append to `X-Forwarded-For`. Default `1`. | From `.env` |
| `BROWSE_CSP_CONNECT_SRC` | No | More origins that pages may connect to. | From `.env` |
| `BROWSE_SUGGEST_PER_MINUTE`, `BROWSE_SEARCH_PER_MINUTE`, `BROWSE_HIT_VERSIONS_PER_MINUTE`, `BROWSE_TRY_IT_SAMPLE_PER_MINUTE` | No | Requests a minute from one address: `300`, `120`, `120`, `60`. | From `.env` |
| `BROWSE_TRY_IT_CLIENT_PER_MINUTE`, `BROWSE_TRY_IT_VERSION_PER_MINUTE`, `BROWSE_TRY_IT_MAX_CONCURRENT` | No | Try It: a minute from one address (`30`), a minute to one version (`300`), at once (`16`). | From `.env` |
| `BROWSE_TRY_IT_CUSTOM_HOSTS` | No | `on` lets visitors send Try It requests to any public host. Leave it off. | From `.env` |
| `DB_POOL_MAX`, `DB_STATEMENT_TIMEOUT_MS`, `BROWSE_CACHE_TTL_SECONDS` | No | Connections (`10`), a statement's limit (`30000`), seconds the home page's lists are reused (`120`). | From `.env` |
| `MCP_REGISTRY_SEARCH_URL` | No | The registry MCP search also asks. Empty turns it off. | From `.env` |
| `APIOME_METRICS_PORT` | No | A port of its own for request metrics, which nothing publishes or proxies (§4.10). Unset: they are not served. | `9464` |
| `APIOME_BROWSER_TIMINGS_SAMPLE_RATE` | No | The share of page views whose browser reports page load and click delay (`0.1`); `0` turns it off. Counted only when `APIOME_REST_INTERNAL_BASE_URL` is a private address (§4.10). | From `.env` |
| `NEXT_PUBLIC_BASE_PATH` | Never on the container | A sub-path such as `/browse` is fixed when the image is built (`--build-arg`). The published image and the profile serve the root. | Not set |
| `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Leave out | The parts of `DATABASE_URL`, for development. Remove the owner's from Browse's environment, and `PGUSER` / `PGPASSWORD` too. | Not set |

Leave `PORT` out as well, or set it to `3003`: the image listens on the port it names.

**Two settings on REST:** add Browse's origin to `APIOME_CORS_ALLOWED_ORIGINS`, because a version page loads its
specification from REST in the visitor's browser. Set `APIOME_PUBLIC_BROWSE_URL` to the same value as
`BROWSE_PUBLIC_URL`, because portal sign-in e-mails link to it; with the profile, Compose does that.

#### Start it: in this stack

Point a DNS record for the hostname at this host. Then in `.env`:

```env
COMPOSE_PROFILES=browse
DEPLOY_BROWSE_DOMAIN=browse.example.com
APIOME_BROWSE_DB_PASSWORD=<the role's password>
```

Add `https://browse.example.com` to `APIOME_CORS_ALLOWED_ORIGINS` in the same file, and:

```bash
dc build browse
dc up -d            # starts Browse; recreates rest and caddy with the new settings
dc ps browse        # expect "healthy"
```

With `COMPOSE_PROFILES` set, the commands of §7 and §8 include Browse. A `--profile` on the command line replaces it
for that command.

#### Start it: on its own

Put the settings in `/root/.env.browse` on its host, readable by root only, one `NAME=value` a line and no quotes:

```env
NEXT_PUBLIC_REST_API_BASE_URL=https://api.example.com/v1
BROWSE_PUBLIC_URL=https://browse.example.com
APIOME_CONTACT_EMAIL=security@example.com
APIOME_MOCK_PUBLIC_BASE_URL=https://mock.example.com
APIOME_MOCK_CLIENT_ADDRESS_SECRET=<the same as on REST and the mock>
DATABASE_URL=postgresql://apiome_browse_ro:<password>@<host>:5432/apiome
```

From a checkout, as root, with the registry's `DOCKER_USERNAME` and `DOCKER_PASSWORD` in the environment:

```bash
scripts/start-browse.sh --background
```

It pulls `latest`, starts the container `apiome-browse` on the host's network, and every five minutes replaces it
when `latest` has changed. Its log is `scripts/apiome-browse.log`. It does not come back after a reboot: run it again.

On the host's network, port `3003` is open on every interface. Block it in the firewall: a visitor who reaches it goes
around the proxy, and can then choose the address the limits count.

#### The proxy in front

`deploy/Caddyfile` (this stack) and `deploy/nginx/apiome.conf` (§1.1) do all of this. Another proxy must:

- **End TLS**, redirect HTTP to HTTPS, and pass every path on, `/monaco-editor/` included.
- **Replace `X-Forwarded-For`** with the address it sees, and never append to what the caller sent. Browse counts
  its limits by that address. Only behind a second proxy, such as a CDN, append and set `APIOME_TRUSTED_PROXY_HOPS=2`.
- **Set `X-Forwarded-Host` and `X-Forwarded-Proto`** to the public host and `https`, replacing the caller's. Try It
  compares the first with the page's origin when a browser does not say where a request comes from. Links never use
  either: they come from `BROWSE_PUBLIC_URL`.
- **Add no security headers.** Browse sends its own, HSTS included, and a second copy goes out next to them.
- **Limit a request's body** to 2 MiB.

#### Check it

After every deploy, from any machine with Python 3 and this repository. Name a published version whose mock is on:

```bash
python3 deploy/check_browse.py https://browse.example.com <organization>/<project>/<version>
```

It prints one line each for the health routes, the home page, a version page, search, Try It, the changelog feed,
`llms.txt`, the portal, `security.txt` and the report link, and exits `0` when none failed. It changes nothing. A `FAILED` line names the setting to look at:

| Line | Usual cause |
|---|---|
| `Health` … `404` | An image older than 0.74.9: the new one was not pulled, or did not start. Read `docker logs apiome-browse`. |
| `Home page` … `500` or `503` | The database refuses Browse: the role cannot sign in, or its password in `DATABASE_URL` is wrong. |
| `Version page` | `NEXT_PUBLIC_REST_API_BASE_URL` is wrong, or REST does not allow Browse's origin. |
| `Try It` | The mock's address is wrong, or two instances have different `BROWSE_TRY_IT_TOKEN_SECRET` values. |
| `Changelog feed`, `llms.txt`, `Portal` | `BROWSE_PUBLIC_URL` is not exactly the address visitors open. |
| `security.txt`, `Report link` | `APIOME_CONTACT_EMAIL` is not set, or is not one plain e-mail address (§3.4). |

Then look at Browse's log since the start. It must have no `The database role "…" can write` line and no
`BROWSE_PUBLIC_URL` line.

#### Upgrade and roll back

**The order of a joint upgrade: migrate, REST, then the UI and Browse.** Browse reads the database directly, so a new
Browse on an old schema can fail.

- **In this stack,** §7 does it in that order. Then run the check.
- **On its own,** Browse replaces itself within five minutes of a new image. When the release has a migration, stop
  that first, and start it again after REST is up:

  ```bash
  kill "$(cat scripts/apiome-browse.pid)"     # the running container stays up
  # migrate and upgrade REST (§7), then:
  scripts/start-browse.sh --background
  ```

**Roll back** Browse alone when only Browse is bad. It stores nothing, so the database needs no action. In this stack,
check out the previous tag, then `dc build browse && dc up -d --no-deps browse`. On its own, stop the script as above,
because it would bring `latest` back, and start the version you want:

```bash
docker rm -f apiome-browse
docker run -d --network host --restart unless-stopped --env-file /root/.env.browse \
  --name apiome-browse registry.apiome.dev/apiome-browse:<previous version>
```

Run the check. When a fixed image is out, run `scripts/start-browse.sh --background` again: it replaces that container.

### 4.9 The database roles of MCP and the mock

MCP and the mock answer calls from the internet. Migration V517 creates a role for each, `apiome_mcp` and
`apiome_mock`, that can do only what the service needs. Both read API descriptions and write their own audit, usage
and session rows, so neither can use Browse's read-only role. Until you give a role its password, its service signs in
as `POSTGRES_USER`, the owner of every table, and logs `database_role_is_owner` once at each start.

Do this once per database server, after the migrations have run. The order matters: a password in `.env` that the role
does not have yet keeps the service from signing in.

**1. Give each role a password.** Generate two with `openssl rand -hex 24` (hex needs no escaping in a URL) and keep
them in the secret manager. `\password` asks twice and sends only the hash.

```bash
dc exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
ALTER ROLE apiome_mcp LOGIN;
\password apiome_mcp
ALTER ROLE apiome_mock LOGIN;
\password apiome_mock
```

**2. Set them in `.env`** and recreate the two services:

```env
APIOME_MCP_DB_PASSWORD=<the password of apiome_mcp>
APIOME_MOCK_DB_PASSWORD=<the password of apiome_mock>
```

```bash
dc up -d mcp mock
```

A service that runs outside this stack takes the role in its database URL instead:
`APIOME_MCP_DATABASE_URL=postgresql://apiome_mcp:<password>@<host>:5432/apiome`, and
`APIOME_MOCK_DATABASE_URL=postgresql://apiome_mock:<password>@<host>:5432/apiome`. A pooler in front of PostgreSQL
(PgBouncer) needs both roles in its own user list too.

**3. Check it.** In `psql`, opened as above, this lists only `apiome_mcp` and `apiome_mock`:

```sql
SELECT DISTINCT usename FROM pg_stat_activity WHERE application_name LIKE 'apiome-m%';
```

And this prints nothing:

```bash
dc logs --since 5m mcp mock | grep -E 'database_role_is_owner|permission denied'
```

**To go back,** remove the two lines from `.env` and run `dc up -d mcp mock` again.

`permission denied for table …` in a log means that a grant is missing: check that every migration has run. After a
restore without grants, see [`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §4.3.

### 4.10 The metrics database

`victoriametrics` keeps a history of every service's metrics for the operations dashboard (OPS-1.1, #8172). It starts
with `dc up -d`, like the rest of the stack. Why VictoriaMetrics: [`../decisions/0003-metrics-history-in-victoriametrics.md`](../decisions/0003-metrics-history-in-victoriametrics.md).

- **What it collects.** Every 15 seconds it reads each service named in
  [`deploy/metrics/scrape.yml`](../../deploy/metrics/scrape.yml) (`rest`, `apiome-worker`, `apiome-scheduler`, `mcp`,
  `mock`, `studio` and `browse`), and its own numbers. For each service it also stores `up`: 1 when the service
  answered with metrics, 0 when not. REST (`/v1/internal/metrics`), the worker and the scheduler (`/metrics` on
  `8001`) publish theirs since #8173; MCP, mock, Studio and Browse since #8174, on their metrics port `9464`
  (`APIOME_MCP_METRICS_PORT`, `APIOME_MOCK_METRICS_PORT`, `APIOME_METRICS_PORT`), which is never published and no
  proxy routes to. `browse` without its profile is `up` 0. What each metric means: `operating-apiome.mdx`,
  *What REST, the worker and the scheduler publish* and *What MCP, the mock, Studio and Browse publish*.
- **What visitors' browsers measured** (OPS-1.15, #8188). The web app and Browse pass it to REST at
  `/v1/internal/browser-timings`, which the proxy answers `404` for, so each must reach REST at a private address:
  `REST_API_BASE_URL` on a separately hosted apiome-ui, `APIOME_REST_INTERNAL_BASE_URL` on Browse when it runs on its
  own. Set `APIOME_BROWSER_TIMINGS_SAMPLE_RATE` (default `0.1`, `0` is off) in the environment of each. What is sent and
  what is not: `operating-apiome.mdx`, *Browser timings*.
- **What people do with Apiome** (OPS-1.16, #8189). Once an hour the worker counts projects, workspaces, quality scores
  and sign-up steps in PostgreSQL, as the role `apiome_product_use`, which migration V525 creates: it cannot sign in, has
  no password, and may read only the columns the counts need. List your own, test and example workspaces in
  `APIOME_PRODUCT_USE_EXCLUDED_WORKSPACES` (slugs, with commas; default `apiome`): they are in no count. A number that
  covers fewer than `APIOME_PRODUCT_USE_MIN_GROUP` workspaces (default `10`) is reported as too few to say. When
  `migrate` warns that *the worker cannot read the product-use counts*, or `DATABASE_URL` of the worker names another
  role than the one that migrates, run as the database's administrator:
  `GRANT apiome_product_use TO <the role in the worker's DATABASE_URL>;`. Until then the job `product_use` fails each
  hour; nothing else changes. What each count is: `operating-apiome.mdx`, *Product use*.
- **Who comes back** (OPS-1.24, #8199). The same hourly job counts retention, depth of use and sign-ups. Migration
  V526 creates the table `apiome.workspace_activity_day`, where REST and MCP write how many times each workspace opened
  a quality report, listed the library or asked over MCP on each day; it lets `apiome_mcp` write it and
  `apiome_product_use` read it. Apply it before the new REST and MCP start. Until then each logs a warning every 15
  seconds and keeps its counts in memory; nothing else changes. Nothing to set. What each count is:
  `operating-apiome.mdx`, *Adoption*.
- **What it costs to run** (OPS-1.25, #8200). The Adoption dashboard, at `/monitor/adoption`, can show the hosting
  bill for each active workspace a month. Set `APIOME_HOSTING_BILL_MONTHLY_USD` in the root `.env` to what the
  machines, storage and network cost a month, in US dollars, and start `rest` again. Unset or `0`, the panel is not
  on the page. Whoever has the monitor password can work the bill out from the panel. How to read the page:
  `adoption-dashboard.mdx`.
- **Who can reach it.** Only the services on the Compose network: it publishes no port, and Caddy has no route to it.
- **Who reads it.** REST, for the monitor site only (OPS-1.6, #8177): `APIOME_METRICS_URL` in `docker-compose.prod.yml`
  names it, and `/v1/monitor` answers the dashboard's named panels from it for a monitor session (§3.5). The browser
  never reaches it, and no route takes a query. While it is stopped each panel says `unavailable`; nothing else changes.
  One query may take `APIOME_MONITOR_QUERY_TIMEOUT_SECONDS` (`4`). The panels, the ranges and what to check when one is
  unavailable: `operating-apiome.mdx`, *The monitor API*.
- **What it keeps.** `APIOME_METRICS_RETENTION` of history, `60d` by default, on the volume `apiome_metrics_data`. A
  restart of any service, or of the database, loses nothing. Keep at least `60d`: the dashboard compares a 30-day range
  with the 30 days before it. Lowering it deletes the older history at the next start.
- **What it may use.** `APIOME_METRICS_MEMORY_LIMIT` (`512m`) and `APIOME_METRICS_CPUS` (`0.5`). It stops writing when
  less than `APIOME_METRICS_MIN_FREE_DISK` (`5GB`) is free on the disk, which it shares with PostgreSQL; it starts again
  once there is room.
- **What it is expected to use** (OPS-1.22, #8195). Three budgets, which limit nothing: the Operations page draws
  each as a line on what the metrics database really uses, in its last section, **Cost of watching**, and says when
  one is passed. Set them in the root `.env` and start `rest` again; `0` is no budget.

  | Setting | Default | What it is |
  | --- | --- | --- |
  | `APIOME_MONITOR_BUDGET_PROCESSOR_PERCENT` | `2` | Percent of one core |
  | `APIOME_MONITOR_BUDGET_MEMORY_MB` | `256` | MB of memory |
  | `APIOME_MONITOR_BUDGET_DISK_MB` | `2048` | MB of history on disk |

  Keep the memory budget under `APIOME_METRICS_MEMORY_LIMIT`, and the processor budget under `APIOME_METRICS_CPUS`
  (`0.5` is 50% of one core): a budget is where you want to hear of it, the limit is where the container is held.
  What was measured is below, under *What watching costs*.
- **Not backed up.** The backups hold the database only. Losing the volume loses the graphs before that day, never
  product data. To keep a copy anyway, see VictoriaMetrics's `/snapshot/create`.
- **Stopped, it costs nothing.** No service waits for it or calls it to serve a user: sign-in, import, export and MCP
  work as before. The graphs have a gap for the time it was stopped.

**Disk use per month.** Measured with VictoriaMetrics 1.159.0, the pinned version: 1,000 series shaped like Apiome's
metrics, 7 days of samples every 15 seconds (40,320,000 samples), took 44,706,712 bytes, 1.11 bytes a sample. One series
for 30 days is 172,800 samples, so:

| Series | Per month | At the default retention (60 days) |
| --- | --- | --- |
| 1 | 190 KB | 380 KB |
| About 1,050: the database itself and `up` for each service (this release, before #8173) | 200 MB | 400 MB |
| 10,000: an estimate once every service publishes its metrics (one REST replica that has answered 300 routes publishes about 5,000) | 1.9 GB | 3.8 GB |
| At most about 600: PostgreSQL, 16 containers, the machine, the proxy and the certificates, an estimate from what is kept of each (#8175, #8186). PostgreSQL's are collected every 30 seconds, so they take half | 114 MB | 228 MB |

The index adds about 1%. Measure your own after a day of running:

```bash
# The series it holds now, and the disk the history takes.
dc exec victoriametrics wget -qO- http://127.0.0.1:8428/api/v1/series/count && echo
dc exec victoriametrics du -sh /storage
```

Multiply the series by 190 KB for a month.

**What watching costs** (OPS-1.22, #8195). The section reads the metrics database's own counters, which it collects
of itself every 15 seconds: nothing was added to collect them. Measured with VictoriaMetrics 1.159.0 on a development
machine, holding the test stack's history (1,536 series, 35 days at 15 seconds) and collecting only itself:

| What | Measured | Budget (default) |
| --- | --- | --- |
| Numbers it keeps of itself | 1,160 | none |
| Readings written a minute | 4,400 | none |
| Processor, settled | 0.54% of one core | 2% |
| Processor, while 35 days of history were written in 39 seconds | 113% of one core | 2% |
| Memory, settled | 139 MB | 256 MB |
| Memory, at its peak while that history was written | 669 MB | 256 MB |
| History on disk: 1,536 series, 35 days | 58 MB | 2,048 MB |

The history of that stack is generated, and packs smaller than real readings: for the disk, count with the 190 KB a
series a month of the table above, not with this row. At 10,000 series the default retention takes 3.8 GB, which is
over the default budget of 2 GB: raise `APIOME_MONITOR_BUDGET_DISK_MB` to what the disk can give, or keep less. These
are not production's figures. Read your own from the page after a day of running, and write them here.

What each other source adds to the machine is in the table of the section itself, and was not measured apart: the
services keep their counters in memory; PostgreSQL's views are read by one session every 30 seconds;
`pg_stat_statements` makes PostgreSQL time every statement, the one cost that every request pays.

The page also times itself: under **This page** it says how many of its panels the browser drew and how long that
took. Measured in Chromium against the same history: 11 of 66 panels at opening, drawn in 66 ms, in four requests;
20 of 66 after a jump to the last section, 94 ms in all. A panel off screen is neither asked for nor drawn.

**Check it.** The seven services, the metrics database itself and five collections of §4.10's second half (`postgres`,
`cadvisor`, `node`, `caddy`, `certificates`) are listed, with `up` 1 for each that answers, and the last error for each
that does not. `browse` is 0 without its profile:

```bash
dc ps victoriametrics                                   # healthy
dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=up' && echo
dc exec victoriametrics wget -qO- http://127.0.0.1:8428/targets
```

From outside the host, nothing answers: there is no port to connect to, and
`curl -s -o /dev/null -w "%{http_code}\n" https://$DEPLOY_API_DOMAIN/api/v1/query` prints `404`, REST's answer.

**Change a setting.** Set it in `.env` and run `dc up -d victoriametrics`. After an edit of `deploy/metrics/scrape.yml`,
run `dc restart victoriametrics`. To check the file first, run
`docker run --rm -v "$PWD/deploy/metrics:/m:ro" victoriametrics/victoria-metrics:v1.159.0 -promscrape.config=/m/scrape.yml -promscrape.config.dryRun`.

**Upgrade.** Change the image tag in `docker-compose.prod.yml` and `VICTORIA_METRICS_VERSION` with its checksum in
`.github/workflows/deploy-proxy.yml`, then `dc up -d victoriametrics`. The data on the volume is kept.

**Start again from nothing.** `dc stop victoriametrics`, `dc rm -f victoriametrics`, then
`docker volume rm <project>_apiome_metrics_data` (`docker volume ls` names it) and `dc up -d victoriametrics`.

#### What the metrics database reads from PostgreSQL and the machine

The **Database** and **Machines and storage** panels, and two of the **Safety net**, are fed by these (OPS-1.4, #8175;
OPS-1.13, #8186):

| Collection | Read from | What it gives |
| --- | --- | --- |
| `postgres`, every 30 s | `postgres-exporter`, with the queries of [`deploy/metrics/postgres-queries.yml`](../../deploy/metrics/postgres-queries.yml) | Connections by service against `max_connections`, lock waits, the longest open transaction, the cache hit ratio, the write-ahead log, transactions, checkpoints, temporary files, rows read by index and by scan, size and dead rows of the largest tables, and the 50 costliest statements |
| `cadvisor` | `cadvisor` | Processor and memory of each container with its limit, the time it was held back at it, when it was made and started, its out-of-memory kills, the size of the machine, and network traffic |
| `node` | `node-exporter` | Size, free space and response time of each disk, and the time work stood waiting for a processor, memory or the disk |
| `caddy` | Caddy itself, on port `9180`, which is not published | Requests by status: what the proxy refused with `404`, `413` and `429` |
| `certificates` | `certificate-exporter`, from Caddy's volume | When the certificate of each hostname expires, customers' domains included |

All but PostgreSQL's start working with `dc up -d`. PostgreSQL's need a role, once per database server.

**1. Give the role its password.** Migration V523 creates `apiome_metrics`. It is a member of `pg_monitor`, so it reads
PostgreSQL's statistics, and it has no right on the `apiome` schema, so it can read no row of any table. It is
read-only and holds at most 3 connections. Generate the password with `openssl rand -hex 24`, keep it in the secret
manager, and open `psql` as the owner:

```bash
dc exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
ALTER ROLE apiome_metrics LOGIN;
\password apiome_metrics
-- The costliest statements. Without it, only that panel stays empty.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
```

**2. Set it in `.env`** and recreate the collector:

```env
APIOME_METRICS_DB_PASSWORD=<the password of apiome_metrics>
```

```bash
dc up -d postgres-exporter
```

Without the password the collector runs, cannot sign in, and the Database panels say there are no readings. It never
signs in as the owner instead.

**3. Check it.** After a minute, the first prints `1`; the second, in `psql`, is refused with `permission denied for
schema apiome`:

```bash
dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=pg_up' && echo
```

```sql
SET ROLE apiome_metrics;
SELECT count(*) FROM apiome.users;
RESET ROLE;
```

What to know about them:

- **`pg_monitor` shows the text of running statements**, which can hold a value somebody typed. No query of the
  collector reads that text. From `pg_stat_statements` it takes the statement's number and a short name, its verb and
  first table, such as `SELECT versions`; never a parameter. Keep the password as you keep the others.
- **`cadvisor` holds the Docker socket**, which is as good as root on the machine. It needs it to tell which service a
  container belongs to. `node-exporter` sees the machine's files read-only, and `certificate-exporter` the volume with
  Caddy's private keys, of which it opens the certificates only. So these three are on a network of their own,
  `apiome-metrics`, which has no way out and which only the metrics database shares. Don't add a service to it, and
  don't publish a port.
- **`cadvisor` also reads the kernel's log** (`/dev/kmsg`, read-only, with the capability `SYSLOG`): the kernel writes
  there which container it killed because memory ran out. That log can name programs and devices of the machine, and
  nothing of a customer. Without it, as in a Docker that refuses the device, set `devices: !reset []` and
  `cap_add: !reset []` for `cadvisor` in an override file: out-of-memory kills then stay at 0 and the rest works.
- **Time spent waiting needs a kernel that counts it.** When `cat /proc/pressure/cpu` says there is no such file or
  *Operation not supported*, start Linux with `psi=1`. Until then that panel is empty.
- **PostgreSQL 16.** PostgreSQL 17 keeps its checkpoints in another view. On a managed 17, change the query
  `apiome_pg_checkpoints` as its comment says; until then only that panel is empty.
- **Not wanted on your machine?** `dc stop cadvisor` (or any of the four) leaves a gap in its own panels and nothing
  else.
- **Docker's data somewhere else?** When `docker info -f '{{.DockerRootDir}}'` is not `/var/lib/docker`, mount that
  directory in `cadvisor` in place of it, at the same path.
- **Which limit.** A container with `mem_limit` or `cpus` is drawn against it. One without is drawn against the whole
  machine, and its name says `(of the machine)`.
- **Only Caddy's certificates.** Those of a host that runs nginx, or of a CDN, are not listed. A hostname that left
  stays until Caddy deletes its certificate from the volume.

**Upgrading to OPS-1.13 (#8186).** Nothing to set. The two collectors start anew with more to read, and the two that
read files of this repository need a restart to see the new ones:

```bash
dc up -d cadvisor node-exporter
dc restart postgres-exporter victoriametrics
```

After two minutes each of these prints a number, not an empty `result`:

```bash
dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=count(container_oom_events_total)' && echo
dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=count(node_pressure_cpu_waiting_seconds_total)' && echo
dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=count(apiome_pg_rows_read_by_index_total)' && echo
```

`dc logs cadvisor | grep -i 'oom events'` is empty when it can read the kernel's log. *disabling OOM events* there says
that it cannot.

**Change what is read.** A new number from PostgreSQL goes into `postgres-queries.yml`, then
`dc restart postgres-exporter`. From the others, `deploy/metrics/scrape.yml` stores only the metrics it names: add it
there, then `dc restart victoriametrics`.

### 4.11 The timeline: deploys and notes

The operations dashboard marks every deploy on its time charts (OPS-1.5, #8176). Nothing to set up.

- **A deploy is recorded by the service.** When a REST process starts (`rest-api`, `rest-worker`, `rest-scheduler`
  or `rest-all`, by `APIOME_ROLE`), it writes one `deploy` event with its version into `apiome.ops_event`. The table
  holds one row for each service and version, so five replicas of one version write one event, and a restart on the
  same version writes none. Recording is best effort: if the database refuses, a `ops_event.record_failed`
  warning is logged and the process starts anyway. The migration is `V522__ops_event_8176.sql`; run it before the new REST
  starts (section 7), or the first start logs that warning and the deploy has no mark.
- **Read it.** `GET /v1/ops/events` (a platform administrator; `since`, `until`, `kind`, `limit`) returns the timeline
  newest first. Kinds: `deploy`, `change`, `threshold`. A `threshold` event is a mark where a limit drawn on a chart
  was crossed; it sends no alert.
- **Add a note.** `PUT /v1/ops/events/{id}/note` with `{"note": "..."}` (2000 characters; an empty text clears it)
  needs an admin session, the one the admin console holds (the console has no screen for it yet). The monitor site at `/monitor` only reads: it has no notes
  and no write access.
- **Alert rules and incidents** (OPS-1.17, #8190). The worker works out the alert rules every minute and records the
  incidents (migration `V524__ops_incidents_8190.sql`). Nothing to set up: it takes `APIOME_METRICS_URL` and the backup
  volume (read-only) from `docker-compose.prod.yml`. After an incident, write what people saw, the cause and what changed on
  the admin console's **Incidents** page. No message is sent when a rule fires. Each rule and its limit: *The alert rules*
  in `apiome-docs/docs/admin/operating-apiome.mdx`.
- **Other services.** The UI, Browse, MCP and the mock do not connect to PostgreSQL, so they write no event of their own;
  the deploy of the stack is the REST event.

### 4.12 The outside probe

Every other number of the operations dashboard is measured inside the stack. When the proxy, a certificate or the
network is the problem, the inside looks healthy while nobody reaches Apiome. The outside probe (OPS-1.14, #8187) is a
small script, `deploy/probe/outside_probe.py`, that runs on **another machine**. Once a minute it makes one request to
each public address and reports whether it answered, and how long the name lookup, the connection, the secure
handshake and the wait for the first byte took. The dashboard draws *Seen from outside* from it.

The probe never reaches the metrics database, which has no published port (§4.10). It posts to
`POST /v1/admin/probe-readings` on the API's public address with a token of its own, and REST writes the readings.

**1. Make the token, on the production machine.** At least 32 characters, used for nothing else:

```bash
echo "APIOME_PROBE_TOKEN=$(openssl rand -hex 32)" >> .env
dc up -d rest
```

REST will not start with a token under 32 characters, or with one that is also `INTERNAL_SERVICE_TOKEN`,
`ADMIN_PASSWORD` or `MONITOR_PASSWORD`. Without the token the route answers `503` and records nothing.

**2. Choose what to ask.** One URL for each public address you run, by its name. Ask for what a visitor gets:

| Name | Ask for | Why this path |
|------|---------|---------------|
| `app` | `https://<studio>/login` | The sign-in page, as `deploy/check_ui.py` reads it |
| `browse` | `https://<browse>/` | A page: it answers `503` while Browse refuses pages, which is what a visitor sees |
| `api` | `https://<api>/readyz` | Answers `200` only while REST reaches the database |
| `mcp` | `https://<mcp>/health` | |
| `mock` | `https://<mock>/health` | |
| `docs` | `https://<docs>/` | |

Leave out an address you do not run: it shows as *no reading*. A `2xx` or a `3xx` is an answer; anything else, or no
answer within 10 seconds, is *failed*. An answer that took more than a second in all is *answered slowly*
(`APIOME_PROBE_SLOW_SECONDS` on REST). A redirect is an answer and is not followed.

**3. Run it somewhere else.** Never on the production machine: there it would say *reachable* while the network in
front of the machine is down. Run it in **one** place only, or each address is asked twice a minute.

- **On GitHub's runners** (nothing to keep running). The workflow `.github/workflows/outside-probe.yml` is off until
  its settings exist. In a fork or copy of this repository on GitHub:

  ```bash
  gh variable set OUTSIDE_PROBE_REPORT_URL --body "https://<api>/v1/admin/probe-readings"
  gh variable set OUTSIDE_PROBE_ADDRESSES --body "app=https://<studio>/login api=https://<api>/readyz mcp=https://<mcp>/health"
  gh secret set OUTSIDE_PROBE_TOKEN        # paste the value of APIOME_PROBE_TOKEN
  gh workflow run outside-probe.yml
  ```

  A run asks for 5 hours 40 minutes and the next takes over; a run that waited while a newer one arrived is shown as
  cancelled, which is expected. GitHub starts scheduled runs late when it is busy, so a few minutes without a reading
  can happen between two runs. To stop it: `gh variable delete OUTSIDE_PROBE_REPORT_URL`, then cancel the run in progress.

- **On a machine of your own** with Python 3.9 or newer and systemd. Nothing else to install:

  ```bash
  sudo install -D -m 755 deploy/probe/outside_probe.py /opt/apiome-probe/outside_probe.py
  sudo install -m 644 deploy/probe/apiome-outside-probe.service /etc/systemd/system/
  sudo install -m 600 /dev/null /etc/apiome-outside-probe.env
  sudoedit /etc/apiome-outside-probe.env     # the three settings named at the top of the service file
  sudo systemctl enable --now apiome-outside-probe
  journalctl -u apiome-outside-probe -f      # one line a minute
  ```

  Without systemd, run one round a minute from cron, with a spool so that nothing is lost between rounds:
  `* * * * * . /etc/apiome-outside-probe.env; export APIOME_PROBE_TOKEN APIOME_PROBE_REPORT_URL APIOME_PROBE_ADDRESSES; python3 /opt/apiome-probe/outside_probe.py --spool /var/lib/apiome-outside-probe/spool.jsonl`

**4. Check it.** The probe prints one line for each round:

```
app=200 in 84 ms api=200 in 61 ms mcp=200 in 58 ms; sent 3
```

and after two minutes the metrics database has a level for each address (0 in time, 1 slowly, 2 failed):

```bash
dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=apiome_outside_probe_level' && echo
```

**What you see when something is wrong.**

| The probe prints | It means |
|------------------|----------|
| `app=failed at lookup` | The name has no address: DNS |
| `app=failed at connect` | Nothing accepts a connection: the machine, a firewall, or the proxy is stopped |
| `app=failed at handshake` | The certificate is expired, is for another name, or TLS is refused |
| `app=failed at wait` | Connected, and no answer within 10 seconds, or the connection was closed |
| `app=502 in 12 ms` | The proxy answers and the service behind it does not |
| `kept for later (the report was answered 403)` | The probe's token is not the one REST has |
| `kept for later (the report was answered 503)` | REST has no `APIOME_PROBE_TOKEN`, or the metrics database is stopped |
| `kept for later (the report was answered by nobody)` | The API's address cannot be reached; see below |

**When the proxy itself is down** the probe cannot report either: its report goes through the same proxy. The dashboard
then shows *no reading*, never *reachable*. The probe keeps what it could not send, at most a day of it, and sends it
with its own times when the API answers again, so the outage is then drawn as *failed* for the minutes it lasted. A
probe that is stopped leaves *no reading* after two minutes.

**Rotate the token.** Set the new `APIOME_PROBE_TOKEN` in `.env`, `dc up -d rest`, then give it to the probe (the
secret, or the environment file and `systemctl restart apiome-outside-probe`). In between, the probe keeps its readings.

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
AES-256-GCM-encrypted, off-site-mirrored backups to a volume REST reads, so the monitor site's
Safety net and `/v1/ops/backups` (RC1-3.2) report their freshness. Schedule it from the host — e.g. in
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

The drill also fails when `.env` lacks a key that the restored rows need, and names the setting and the key
version. To check only the keys, at any time and without a restore:

```bash
dc --profile ops run --rm --entrypoint node backup dist/cli.js backup keys
```

A backup contains neither the keys (§3.2) nor documents kept in a bucket or a directory
([`BACKUP_AND_DR.md`](BACKUP_AND_DR.md) §3.7).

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

**Browse goes last,** after the migration and REST (§4.8, *Upgrade and roll back*). Where it runs outside this stack,
stop its automatic update before you migrate. Run its check when everything is up.

The first upgrade that applies V510 needs one more step, once: give Browse its read-only role (§4.8). So does the first
that applies V517: give the roles of MCP and the mock their passwords (§4.9). Until then both work as before, with a
warning in their log at each start. And the first that applies V523: give `apiome_metrics` its password (§4.10). Until
then the dashboard has no PostgreSQL numbers. That upgrade also changes `deploy/Caddyfile` and `deploy/metrics/scrape.yml`,
which running containers do not pick up by themselves: run `dc restart caddy victoriametrics` after `dc up -d`.

Before the first upgrade to apiome-browse 0.74.8 or later, check that Browse's environment file sets
`NEXT_PUBLIC_REST_API_BASE_URL`: Browse exits at start without it (#7608). A host that runs
`scripts/start-browse.sh` picks up the new image by itself, so check it before the image is published. For 0.74.9 or
later, check in the same file that `PORT` is absent or `3003` (#7623).

From `apiome-browse` 0.75.0, set `BROWSE_PUBLIC_URL` on Browse before you upgrade it (§4.8).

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
`apiome-docs/docs/admin/upgrade-to-1-0-database.mdx`.

```bash
cd /opt/apiome
# check out the target release and `dc build` first, as in §7: neither needs the window
dc --profile migrate run --rm migrate migrate --dry-run   # GATE: lists V400–V490 as pending

# The window starts. Stop everything that uses the database; leave postgres up. Stop the UI,
# browse site and mock too where they run outside this stack.
dc stop rest apiome-worker apiome-scheduler mcp studio caddy    # and browse, with its profile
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
| **Only Browse is bad** | Roll back Browse alone: §4.8, *Upgrade and roll back*. |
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
      APIOME_MCP_DATABASE_URL: postgresql://apiome_mcp:PASS@your-db.example.com:5432/apiome     # §4.9
    depends_on: !override []
  mock:
    environment:
      APIOME_MOCK_DATABASE_URL: postgresql://apiome_mock:PASS@your-db.example.com:5432/apiome   # §4.9
    depends_on: !override []
  browse:                         # only with the `browse` profile
    environment:
      DATABASE_URL: postgresql://apiome_browse_ro:PASS@your-db.example.com:5432/apiome
    depends_on: !override []
  postgres-exporter:              # §4.10; the password stays in .env
    environment:
      DATA_SOURCE_URI: your-db.example.com:5432/apiome?sslmode=require&application_name=apiome-metrics
```

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.managed.yml up -d
```

When `migrate` warns that `apiome_metrics is not in pg_monitor`, run the `GRANT` it prints as the provider's administrator.
For the costliest statements, turn on `pg_stat_statements` in the provider's settings.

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
| Check the web app | `python3 deploy/check_ui.py https://app.example.com` |
| Check Browse | `python3 deploy/check_browse.py https://browse.example.com <organization>/<project>/<version>` |
| Manual backup | `dc --profile ops run --rm backup full` |
| Check the encryption keys | `dc --profile ops run --rm --entrypoint node backup dist/cli.js backup keys` |
| Bootstrap tenant/user/key | `dc --profile migrate run --rm migrate tenants create …` |
| Metrics database: what it reads | `dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=up'` |
| Metrics database: PostgreSQL's numbers arrive (`1`) | `dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=pg_up'` |
| Outside probe: the last level of each address (0, 1 or 2) | `dc exec victoriametrics wget -qO- 'http://127.0.0.1:8428/api/v1/query?query=apiome_outside_probe_level'` |
| Tail logs | `dc logs -f rest` |
| Tear down (keep data) | `dc down` |

---

*Last updated: 2026-06-24 · Ticket: RC1-3.3 (#3618) · Target tag: `v1.0.0-rc.1`*
