---
"@apiome/cli": patch
---

`apiome convert` follows a `202` (JOB-1.16): it waits for the conversion job, then reads `GET /v1/jobs/{id}/result`. Output and exit codes are unchanged; a refusal exits like a direct `4xx`.
