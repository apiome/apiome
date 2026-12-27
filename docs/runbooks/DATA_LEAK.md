# When somebody can see another customer's data

For a report, or a suspicion, that one workspace can read another's. It covers the first hour, before there is a fix.
**Closed is better than leaking:** everybody understands an outage, and nobody forgives a leak that was left open.

Not rehearsed yet. Practise steps 2 to 4 once on a test copy, and write down here what was wrong.

`dc` is `docker compose -f docker-compose.yml -f docker-compose.prod.yml`, as in
[PRODUCTION_DEPLOY.md](PRODUCTION_DEPLOY.md). If you started the containers in another way, use the same names there.

## The first hour

**1. Is it real? (10 minutes at most.)** Sign in to a workspace of your own and follow the reporter's steps against a *second* workspace
of your own. Never open the customer's data to check. If you can't tell within 10 minutes, treat it as real.

**2. Close the door.** Stop everything that the public can reach, and leave PostgreSQL running:

```bash
dc stop caddy rest mcp mock studio apiome-worker apiome-scheduler
```

- The web app reads the database itself, so stop it too, wherever it runs. Stopping the REST API alone isn't enough.
- If the leak is surely in one place, such as the mock runtime, stopping only that is enough. If you aren't sure, stop everything.
- The browse site keeps public pages in memory for up to 6 minutes, and reads the database itself. If what leaked is on a public page,
  stop it wherever it runs; starting it again empties its copies. Purge the CDN too, if there is one.
- If another web server is in front, have it answer `503` with one sentence: *Apiome is down for urgent maintenance.*

**3. Save the evidence before you change anything.** `stop` keeps a container's log. **A redeploy, `dc down` and `dc up` with a new
image delete it.**

```bash
mkdir -p ~/leak && chmod 700 ~/leak
dc logs --no-color --timestamps > ~/leak/containers-$(date -u +%Y%m%dT%H%M%SZ).log
dc --profile ops run --rm backup full
```

Copy the front web server's access log there as well. These files hold customer data: keep them off GitHub and out of any
chat.

**4. Answer the reporter,** in the private report: you have seen it, the service is closed, and they'll hear more. Ask them what they saw,
and to delete any copy. Thank them.

**5. Write down the times:** when it was reported, confirmed and closed.

## After the first hour

1. **Find when it started.** `git log` of the code at fault, and the day that it was deployed.
2. **Find whose data.** The REST API's log has the time, the path, the status and the client's address of each request. It
   has **no account and no workspace**, so it can't tell you who read what ([#8150](https://github.com/apiome/apiome/issues/8150), 1.1). Assume every workspace that could have been
   read was read, unless you can show otherwise.
3. **Fix it with a test** that signs in to one workspace and asks for another's data. Look for the same mistake elsewhere before you
   reopen.
4. **If keys, tokens or sessions were visible,** replace them before you reopen.
5. **Tell the customers who are affected,** in plain words: what was visible, from when to when, what you did, and what they should do. Tell them
   yourself, before somebody else does.
6. **Ask a lawyer the same day.** Some laws give you a few days at most to report a leak of personal data; the EU's GDPR
   gives 72 hours from when you know.
7. **Publish a security advisory** once the fix is out, and tell people who host Apiome themselves to upgrade.

## When you can't be reached

One person gets the reports. Before you travel, give somebody you trust the one command in step 2, and a way to run it.
They don't need to understand the problem to close the door.
