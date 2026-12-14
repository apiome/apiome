---
"@apiome/cli": minor
---

Removed the COBOL copybook export target (#8015): Apiome covers APIs only, so `apiome export copybook` (and `cobol`, `cobol-copybook`) no longer resolve. Typing one now exits 2 with "COBOL copybook (`cobolcopybook`) export is no longer supported" instead of an unknown-format error. `apiome formats` and `apiome import --list` no longer list the six mainframe record-layout formats, because the REST registries they read no longer have them.
