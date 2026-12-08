---
"@apiome/cli": minor
---

Removed commands that did not exist or always failed (#7712, #7878): `repos add|scan|inspect|import|imports|verify`, `spec download-original` and `types publish|unpublish` are now "No such command" instead of exiting 2 with "not supported". Use `import git` or the web app to bring repository files in, and `versions original` for the original document. The never-registered `api-keys`, `tokens`, `integrations` and `workflows` modules and their README sections are gone; manage keys and tokens in the web app and use `arazzo` for workflows.
