---
"@apiome/cli": patch
---

Valid schema content is no longer refused or misreported by the CLI's local checks. A `pattern` is read as ECMAScript: `primitives import`, `import json-schema` and `import json-schema-type` accept patterns such as `^\p{L}+$` and `(?<year>\d{4})`, and `import openapi` no longer warns about them. A pattern that backtracks no longer hangs a command. A document with a `NaN` or infinite number is refused with the place of the number (exit 2) instead of being uploaded as invalid JSON.
