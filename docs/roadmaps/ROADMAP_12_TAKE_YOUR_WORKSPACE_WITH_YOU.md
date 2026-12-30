# Roadmap 12: Take your workspace with you

Part of release **1.3** ([NEXT_ROADMAPS](../NEXT_ROADMAPS.md); 1.1 until 2026-12-30, when 1.1 became the dashboards alone). Written 2026-12-23. Its issues don't exist yet: create them with `/create-issues`. It is built once `/create-ooe` has put it in [`docs/OOE.md`](../OOE.md), which is refused while that file holds an open ticket.

## Description

> A customer can take their whole workspace out of Apiome and restore it into another Apiome, including one they host themselves with their own PostgreSQL. Not required for 1.0; a candidate for 1.1.

**You can leave at any time, with everything.** Someone deciding whether to trust Apiome with all of their APIs asks what happens if they want to go. Today the answer is one specification at a time, without its versions, scores or decisions.

## What exists today

| What | What it does | What it doesn't do |
| --- | --- | --- |
| Export of a version or library item | Writes one specification, in many formats | Versions, scores, decisions, people |
| `apiome-db backup create --tenant` | Exports data records ([#7780](https://github.com/apiome/apiome/issues/7780) renames it to say so) | Projects, versions, contracts, and restoring them |
| Full database backup | Everything, for whoever runs the installation | One workspace. It can't be given to a customer: it holds everyone's |
| [#7024](https://github.com/apiome/apiome/issues/7024) | Plans an export of contract agreements | Everything else. Agreements are switched off |

About 330 tables carry a workspace's id. Most are logs, queues, caches and settings of a single installation. The first ticket says which are the customer's work.

## MVP definition

An administrator asks for the workspace, downloads one file, and restores it into a new workspace of another Apiome. The projects, versions, scores and decisions are the same there.

**Rules**

1. **Readable without Apiome.** Every specification is in the archive in the form it was imported in, in folders a person can find their way through.
2. **No secrets, ever.** Keys, tokens and passwords are never in the archive. It lists the ones to set again.
3. **Into a new workspace only.** No merging into one that has work in it.
4. **Say what was left out.** The archive names what it doesn't hold, and the restore names what it couldn't resolve.
5. **Not through MCP.** It writes, and it hands out everything at once ([decision 2](../decisions/0002-mcp-is-read-only.md)). It goes through the UI, REST and the CLI.

```mermaid
flowchart LR
  W[Workspace] --> J[Export job] --> A[One archive]
  A --> R[Read it without Apiome]
  A --> C[Check it] --> N[New workspace in another Apiome]
```

**Not in this roadmap:** merging into an existing workspace, scheduled exports, exporting only a part, and moving what belongs to an installation (logs, usage, sign-in settings). Ideas for when somebody asks.

## Epics

| Epic | Title | Done when | MVP |
| --- | --- | --- | --- |
| 121 | Take it with you | an administrator downloads one file that holds the workspace's work and can be read without Apiome. | Y |
| 122 | Bring it back | that file becomes a new workspace in another Apiome, and a test proves that nothing was lost. | Y |

---

## Epic 121: Take it with you

| # | Title | Summary | Labels | Parallel | MVP | Complexity | Affected modules |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 121.1 | Say what a workspace is | Every table is the customer's work, or is left out for a stated reason | `database`, `rest`, `documentation` | N | Y | M | apiome-db, docs |
| 121.2 | The archive: projects and versions | A job writes projects, versions, original documents and scores to one file | `rest`, `database` | N | Y | M | apiome-rest, docs |
| 121.3 | The archive: the rest of the work | Library items, rules and decisions, contracts and pacts, teams and comments | `rest`, `database` | N | Y | M | apiome-rest, docs |
| 121.4 | Ask for it and download it | A button, a REST call and a command, for administrators | `ui`, `rest`, `cli`, `documentation` | N | Y | M | apiome-ui, apiome-rest, apiome-cli, docs |

### 121.1 `apiome: [121.1] Say what a workspace is`

**Problem Statement.** "Everything" has no definition. About 330 tables carry a workspace's id, and a new one arrives with most features. An export written from memory would miss some, and nobody would notice until a customer had left.

**Solution/Scope.** One checked-in list with every such table in one of four groups:

- **Work:** exported. Projects, versions, library items, rules, decisions, contracts.
- **People:** exported as e-mail addresses and roles.
- **Secrets:** never exported. Listed by name, to be set again.
- **Installation:** left out, with the reason. Logs, queues, caches, usage, deliveries.

Features that are switched off in the release are left out, and the list says so. The list also fixes the archive's layout and the version number of its format.

**Acceptance Criteria**

- [ ] Every table with a workspace's id, and every table that hangs off one, is in exactly one group
- [ ] A test fails when a migration adds a table that is in none
- [ ] No column that holds an encrypted value or a hash of a key is in the exported groups (a test)

**Parallelism/Dependencies.** Parallel: N. First: everything else reads this list.

**Technical Stack.** PostgreSQL, TypeScript.

**Documentation.** A page on the archive's format; `apiome-db/README.md`.

### 121.2 `apiome: [121.2] The archive: projects and versions`

**Problem Statement.** A project's versions and scores can't leave Apiome together.

**Solution/Scope.** A job kind, `workspace.export`, on the job system of 1.0. It reads from one snapshot of the database, so that work done meanwhile doesn't tear the export, and writes to the document store as it reads. It never holds the workspace in memory.

```text
workspace.zip
  README.txt           what this is, and how to read it without Apiome
  manifest.json        format, Apiome's version, counts, checksums, what was left out
  projects/<project>/<version>/original.yaml
  data/*.ndjson        the rows, one file per kind
```

**Acceptance Criteria**

- [ ] Every project and every version is in the archive, with its original document byte for byte where Apiome kept it, and the generated one where it didn't
- [ ] The recorded scores are in it, with the rules they were scored against
- [ ] Editing a project during the export doesn't change what is exported
- [ ] A large workspace exports within a fixed amount of memory (a test)
- [ ] The manifest's counts and checksums match the contents

**Parallelism/Dependencies.** Parallel: N. After 121.1, and [#7923](https://github.com/apiome/apiome/issues/7923) of 1.0, which keeps the score history on the server.

**Technical Stack.** Python, PostgreSQL, the document store.

**Documentation.** The format's page.

### 121.3 `apiome: [121.3] The archive: the rest of the work`

**Problem Statement.** The specifications are half of what a team has put in. The other half is what it decided about them.

**Solution/Scope.** Add library items with their revisions; style guides, lint decisions and waivers; saved contracts with their cases, and pacts with their verifications; tags, comments, reviews, teams and owners.

**Acceptance Criteria**

- [ ] Everything 121.1 calls *work* is in the archive, checked against the list and not by hand
- [ ] A reference to something that was left out is written as unresolved, with what it pointed to

**Parallelism/Dependencies.** Parallel: N. After 121.2.

**Technical Stack.** Python, PostgreSQL.

**Documentation.** The format's page.

### 121.4 `apiome: [121.4] Ask for it and download it`

**Problem Statement.** Leaving must not need a request to whoever runs Apiome.

**Solution/Scope.** **Export workspace** in the workspace's settings, one REST call to start it and one to fetch it, and `apiome workspace export`. Only a workspace administrator can use it, with a REST key that is allowed to. It shows progress, one export runs at a time for each workspace, and the download expires. Every request and every download is audited, because this is the most valuable file a thief could ask for. It works on every plan, and over a limit too.

**Acceptance Criteria**

- [ ] A member who isn't an administrator is refused, in the UI, REST and the CLI
- [ ] An expired download is refused, and its file is deleted
- [ ] The administrators are told when an export was made, and by whom
- [ ] A workspace over its plan's limits can still export

**Parallelism/Dependencies.** Parallel: N. After 121.2; it shows what 121.3 adds without change.

**Technical Stack.** TypeScript, Next.js, Python.

**Documentation.** A page, *Take your workspace with you*; the CLI and REST references; a release note.

**Checkpoint:** An administrator downloads one file. A person without Apiome opens it and finds every specification.

---

## Epic 122: Bring it back

| # | Title | Summary | Labels | Parallel | MVP | Complexity | Affected modules |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 122.1 | Check an archive first | Says what would be restored, and what can't be, without writing anything | `rest`, `cli` | N | Y | M | apiome-rest, apiome-cli, docs |
| 122.2 | Restore into a new workspace | The archive becomes a workspace, or nothing does | `rest`, `ui`, `cli`, `database` | N | Y | M | apiome-rest, apiome-ui, apiome-cli, docs |
| 122.3 | People and secrets | Members are invited again; a list of what to set again | `rest`, `ui` | Y | Y | S | apiome-rest, apiome-ui, docs |
| 122.4 | Prove that nothing was lost | A test takes a workspace from one Apiome to another and compares them | `ci`, `rest` | N | Y | M | scripts, ci |

### 122.1 `apiome: [122.1] Check an archive first`

**Problem Statement.** An archive comes from outside. It can be damaged, made by a newer Apiome, or made by someone who means harm.

**Solution/Scope.** `apiome workspace check <file>`, and the same step in front of every restore. It checks the format's version, the checksums and the plan's limits, and lists what would be restored and what stays unresolved. It writes nothing. It treats the file as hostile: limits on size, number of files and compression, and no path that leaves the archive.

**Acceptance Criteria**

- [ ] A damaged, too new or oversized archive is refused with a reason a person can act on
- [ ] An archive that tries to write outside its folder, or to unpack to a huge size, is refused (tests)
- [ ] Checking changes nothing in the database or the document store

**Parallelism/Dependencies.** Parallel: N. After 121.3.

**Technical Stack.** Python.

**Documentation.** *Take your workspace with you*; the CLI reference.

### 122.2 `apiome: [122.2] Restore into a new workspace`

**Problem Statement.** Without a way back in, an export is a souvenir.

**Solution/Scope.** A job, `workspace.restore`, makes a new workspace from a checked archive, all of it or none of it. Everything gets a new id, and references inside the archive follow. History keeps its dates and its scores, and nothing is scored again. An archive from an older version of Apiome is brought up to date on the way in. The plan's limits apply: over them, the restore says so before it starts.

**Acceptance Criteria**

- [ ] The new workspace has the same projects, versions, dates and scores
- [ ] A restore that fails half way leaves nothing behind
- [ ] The same archive can be restored twice, into two workspaces
- [ ] An archive made by the previous release restores (a test with a kept archive)

**Parallelism/Dependencies.** Parallel: N. After 122.1, and [#8118](https://github.com/apiome/apiome/issues/8118) of 1.0, which checks limits on the server.

**Technical Stack.** Python, PostgreSQL, TypeScript, the document store.

**Documentation.** *Take your workspace with you*; the CLI and REST references; a release note.

### 122.3 `apiome: [122.3] People and secrets`

**Problem Statement.** Two things can't simply be copied: people, who have no account in the other Apiome, and secrets, which are not in the archive.

**Solution/Scope.** After a restore, the administrator sees the members with their old roles and chooses whom to invite. Nobody is invited or given access without that. Work done by someone who has no account there keeps their name as text. A second list names every key, token and webhook secret to set again, and what doesn't work until then.

**Acceptance Criteria**

- [ ] A restore sends no e-mail by itself
- [ ] Nobody but the person who restored has access until invited
- [ ] Everything that needs a secret is on the list, and is off until it has one

**Parallelism/Dependencies.** Parallel: Y. After 122.2.

**Technical Stack.** TypeScript, Next.js, Python.

**Documentation.** *Take your workspace with you*.

### 122.4 `apiome: [122.4] Prove that nothing was lost`

**Problem Statement.** A promise to give everything back is only as good as the last time it was tried.

**Solution/Scope.** A nightly test starts two installations, fills one with a workspace that uses every group of 121.1, moves it to the other, exports it there as well, and compares the two archives. The release gate of 1.3 runs it on a clean deploy.

**Acceptance Criteria**

- [ ] The two archives are the same, apart from ids and the time they were made
- [ ] The test fails when a table that counts as *work* is empty in the test workspace, so that it can't pass by testing nothing

**Parallelism/Dependencies.** Parallel: N. Last.

**Technical Stack.** GitHub Actions, Docker Compose, Python.

**Documentation.** None: internal-only change.

**Checkpoint:** A workspace moves from the hosted Apiome to one on a laptop with its own PostgreSQL, and nothing is lost.

---

## Work in order

```mermaid
flowchart LR
  A[121.1 what a workspace is] --> B[121.2 projects and versions]
  B --> C[121.3 the rest]
  B --> D[121.4 download]
  C --> E[122.1 check] --> F[122.2 restore]
  F --> G[122.3 people and secrets]
  F --> H[122.4 prove it]
  D --> H
```

121.1, 121.2, 121.4, 121.3, 122.1, 122.2, 122.3, 122.4. After 121.4 the promise is half kept, and already useful: customers can leave with everything, readable. The rest lets them move in somewhere else.
