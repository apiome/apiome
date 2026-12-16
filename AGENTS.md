# apiome project guidelines

- Bump OpenAPI version in apiome-rest when any changes are made.
- Bump package.json version when changes are made to the appropriate project.
- Mark items complete in their respective ROADMAP files in private-suite where applicable.
- Every change updates the Docusaurus site in `apiome-docs/` in the same PR: the affected pages, regenerated screenshots (`yarn docs:screenshots`), regenerated REST / CLI / MCP reference where relevant, and a release-notes entry. Each issue's **Documentation (Docusaurus)** section (marker `<!-- apiome-docs-tasks:v1 -->`) lists what the PR owes, and the PR body lists the docs pages and screenshot ids touched. `yarn docs:check` must pass — CI runs it on every PR that touches the docs or their sources (pages, generated-reference sources, release notes, app screens) and fails on bad front matter, orphan pages, broken internal links, screenshots missing a theme or an image, stale screenshots and a stale REST reference (see `apiome-docs/docs/admin/contribute-to-the-docs.mdx`). Until `apiome-docs/` is on `main`, write the same content under `docs/guide/` and list it in the PR.
- Keep parallel processes to a minimum and cap memory allocations to local machine limits.
- Order of work: build only tickets in `docs/OOE.md` (one release at a time; Ouroboros reads it). What comes next is in `docs/NEXT_ROADMAPS.md`; a new idea goes there or in an issue, not into the code. A new OOE is written with `/create-ooe` only once every row of the current one is ✅.
