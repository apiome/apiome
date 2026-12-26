---
"@apiome/cli": patch
---

The `get.apiome.dev` installer installs the newest `cli-vX.Y.Z` release by default instead of `main`,
verifies every dependency against the hashes in `uv.lock`, and runs only a pinned, checksummed uv
installer. It prints the tag and commit it resolved, and `apiome --version` shows the commit for
anything that is not a release. The wheel no longer contains each schema file twice, which newer uv
refuses to install.
