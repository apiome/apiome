"""CLI exit codes per clig.dev (success, error, usage) plus the quality-gate codes.

The first three codes are the CLI-wide contract every command honours. The gate codes
(3–5) are used **only** by the pre-flight surface (IXH-2.6): ``import preflight`` /
``export preflight`` and the ``--min-grade`` / ``--fail-on`` flags on the import and
export commands. They exist so a CI job can tell "the spec is not good enough" apart
from "the network was down" (:data:`EXIT_ERROR`) or "the credentials were wrong"
(:data:`EXIT_USAGE`, which every 4xx — including 401/403 — maps to), which is the whole
point of gating in a pipeline.

Failed import/export **jobs** reuse codes 1–3 via :mod:`apiome_cli.taxonomy_exit`
(IXH-6.4): taxonomy ``policy`` → 3, caller-fault categories → 2, transport/internal → 1.
"""

#: The command did what was asked.
EXIT_SUCCESS = 0

#: Transport failure, server error (5xx), or an unexpected client-side failure.
EXIT_ERROR = 1

#: Bad invocation, or a rejected request (any 4xx — including authentication).
EXIT_USAGE = 2

#: The tenant's import/export quality policy (IXH-2.3) **blocks** this payload. The
#: report was produced successfully; the answer is "policy refuses this". A waiver that
#: covers the shortfall downgrades the verdict server-side, so a waived payload does not
#: exit with this code — it is reported as waived and passes.
EXIT_POLICY_BLOCKED = 3

#: ``apiome lint --fix`` (GVM-3.3): every fix that could be applied was, but fixes **remain that
#: need a person** — a ``breaking`` fix (never applied, whatever the flags) or a ``conflict`` fix
#: (it becomes ready once the fix it conflicts with is in; run ``--fix`` again). ``--dry-run``
#: never exits with this code. Another per-command use of 3.
EXIT_FIXES_REMAIN = 3

#: A ``--min-grade`` or ``--fail-on`` threshold supplied on the command line was not met.
#: Distinct from :data:`EXIT_POLICY_BLOCKED`: the tenant policy allowed the payload and
#: the caller's own, stricter CI threshold rejected it.
EXIT_QUALITY_GATE = 4

#: ``apiome properties copy`` (CLI 6.6): ``--to <tenant>/<project>`` names **another tenant**;
#: properties are copied within one tenant only, so nothing was copied. Another per-command use
#: of 4.
EXIT_CROSS_TENANT = 4

#: The pre-flight completed but its subject is unusable: an import candidate that cannot
#: be parsed at all (``ok: false``), or an export whose every ranked target is blocked or
#: unavailable. Nothing the caller can grade — there is no artifact to gate.
EXIT_PREFLIGHT_UNUSABLE = 5

#: ``apiome schema test`` (IXH-5.5) ran its cases and at least one **failed**: a payload
#: expected to satisfy the schema did not (or vice versa), or a generated mutant did not
#: violate the constraint it was built to violate. Distinct from :data:`EXIT_ERROR`
#: (transport/5xx) and :data:`EXIT_USAGE` (auth or an unresolvable schema reference — any
#: 4xx) so CI can tell "the tests failed" apart from "the tests could not run".
EXIT_SCHEMA_TEST_FAILED = 6

#: ``apiome projects update`` (CLI 3.4): the project **changed since it was read** — the
#: ``updated_at`` in the ``--from-file`` dump (or the one read just before the write) no longer
#: matches the server's, so nothing was written. Re-fetch with ``apiome projects get <id> --json``
#: and apply again. Shares the value 6 with :data:`EXIT_SCHEMA_TEST_FAILED`: codes above 5 are
#: per-command, and the two commands never overlap.
EXIT_UPDATE_CONFLICT = 6

#: ``apiome projects delete`` (CLI 3.5): the project still has **published** versions —
#: specs consumers can fetch — and ``--force`` was not passed, so nothing was deleted or
#: archived. Unpublish them first, or pass ``--force``. Another per-command use of 6.
EXIT_PUBLISHED_VERSIONS = 6

#: ``apiome versions fork`` (CLI 4.4) / ``apiome versions create`` (CLI 4.3): the project
#: **already has** the ``--to`` / ``--version`` label, so nothing was created. Choose another
#: label. Another per-command use of 6.
EXIT_VERSION_EXISTS = 6

#: ``apiome classes create`` (CLI 7.3): the version is **published or frozen**, so no class can be
#: added to it; nothing was created. Create a draft version and add the class there. Another
#: per-command use of 6.
EXIT_VERSION_LOCKED = 6

#: ``apiome versions unpublish`` (CLI 4.6): the version is the project's **only** published
#: version, so unpublishing it would leave consumers nothing to fetch; nothing was unpublished.
#: Pass ``--force`` to unpublish it anyway. Another per-command use of 6.
EXIT_LAST_PUBLISHED_VERSION = 6

#: ``apiome versions freeze --unfreeze`` (CLI 4.7): the frozen snapshot has already been
#: **downloaded**, so a consumer may depend on its exact bytes; nothing was unfrozen. A tenant
#: administrator can pass ``--force-unfreeze``. Another per-command use of 6.
EXIT_SNAPSHOT_DOWNLOADED = 6

#: ``apiome versions compatibility`` (CLI 4.8): at least one **unsuppressed breaking change**
#: between ``--base`` and ``--head`` (``--ignore`` / ``--allow-removals`` suppress). The CI gate's
#: failure verdict. Another per-command use of 6.
EXIT_BREAKING_CHANGES = 6

#: ``apiome connectors shadow-report --fail-on`` (CDG-1.6): at least one report category named in
#: ``--fail-on`` (``shadow``, ``possible-matches``, ``undeployed``, ``drift``) has a row. Only the
#: named categories count; an unnamed one never fails the command. Another per-command use of 6.
EXIT_SHADOW_FOUND = 6

#: ``apiome versions delete`` (CLI 4.9): the version is **published or frozen** and ``--force``
#: was not passed, or version tags still point at it and neither ``--detach-tags`` nor
#: ``--force`` was passed; nothing was changed. Another per-command use of 6.
EXIT_DELETE_REFUSED = 6

#: ``apiome tags create`` (CLI 11.5): the project **already has** a version tag with that name
#: (checked first, and the server's ``409 TAG_NAME_CONFLICT``); nothing was created. Move the
#: existing tag with ``tags update`` instead. Another per-command use of 6.
EXIT_TAG_EXISTS = 6

#: ``apiome tags update`` / ``tags delete`` (CLI 11.6 / 11.7): the tag is **immutable** (checked
#: first, and the server's ``409 TAG_IMMUTABLE``), so it can never be moved or deleted; nothing was
#: changed. Another per-command use of 6.
EXIT_TAG_LOCKED = 6

#: ``apiome properties update --primitive`` (CLI 6.4): classes use the property as **required**,
#: so changing its primitive could break them; nothing was changed. The affected class attributes
#: are listed; pass ``--allow-breaking`` to change it anyway. Another per-command use of 6.
EXIT_PROPERTY_BREAKING = 6

#: ``apiome properties delete`` (CLI 6.5): the property is **in use** by class attributes (listed),
#: or a forced delete found uses in published versions; nothing was deleted. Pass ``--force --yes``
#: to remove the attributes and delete in one step. Another per-command use of 6.
EXIT_PROPERTY_IN_USE = 6

#: ``apiome schema arazzo`` / ``schema json`` ``--expect-sha256`` (CLI 9.6 / 9.7): the downloaded document's SHA-256 does not
#: match the expected digest; nothing was written. Another per-command use of 6.
EXIT_CHECKSUM_MISMATCH = 6

#: ``apiome schema diff --exit-code`` (CLI 9.8): git-like — the two versions **differ** (after
#: ``--scope`` and ``--ignore``). Deliberately the value of :data:`EXIT_ERROR`, like ``git diff --exit-code``;
#: under ``--exit-code`` the command remaps transport/5xx errors to :data:`EXIT_USAGE` so 1 is
#: unambiguous. Without ``--exit-code`` it is never used.
EXIT_DIFFERENCES = 1

#: ``apiome checks run`` / ``checks show`` (GNC-3.1): the API change check suite **failed** — a
#: required component judged the change unacceptable. Distinct from :data:`EXIT_ERROR` (the suite
#: could not be reached) and :data:`EXIT_USAGE` (a rejected reference or credential) so CI can
#: gate on the verdict itself.
EXIT_CHECK_FAILED = 7

#: ``apiome arazzo validate`` (COA-1.5, #7041): the Arazzo document fails structural validation,
#: or a stored revision has a step whose ``operationRef`` / ``operationId`` did not resolve or a
#: source description no tier found. Distinct from :data:`EXIT_USAGE` (bad flags, an unreadable
#: file, an unknown project) so CI can gate on the verdict itself. Another per-command use of 7.
EXIT_ARAZZO_INVALID = 7

#: ``apiome arazzo run`` (COA-1.7, #7043): the workflow ran and a step's success criteria failed
#: (or a step errored), or the run was refused for a reason other than mutation safety — an
#: unresolved step, a nested-workflow step, inputs the workflow's schema rejects. A run refused
#: because a mutating step lacked policy, opt-in or fixture exits :data:`EXIT_POLICY_BLOCKED`
#: instead. Another per-command use of 7.
EXIT_ARAZZO_RUN_FAILED = 7

#: ``apiome properties create`` (CLI 6.3): the new property is **invalid** — a field-level
#: problem such as an unknown primitive or an example its schema rejects; one line per field on
#: stderr, nothing was created. Another per-command use of 7.
EXIT_PROPERTY_INVALID = 7

#: ``apiome properties copy`` (CLI 6.6): a property to copy has a ``$ref`` to a **primitive the
#: tenant does not have**; each property and reference is listed and nothing was copied. Import the
#: primitives first. Another per-command use of 7.
EXIT_PRIMITIVE_MISSING = 7

#: ``apiome primitives import`` (CLI 5.6): at least one **row failed** — it is not a valid
#: primitive, or the server refused it; each failed row is listed. Without
#: ``--continue-on-error`` nothing was written when the failure was found before the import.
#: Another per-command use of 7.
EXIT_PRIMITIVE_IMPORT_FAILED = 7

#: ``apiome checks run`` / ``checks show`` (GNC-3.1): the API change check suite **failed** — a
#: required component judged the change unacceptable. Distinct from :data:`EXIT_ERROR` (the suite
#: could not be reached) and :data:`EXIT_USAGE` (a rejected reference or credential) so CI can
#: gate on the verdict itself.
EXIT_CHECK_FAILED = 7

#: ``apiome properties create`` (CLI 6.3): the new property is **invalid** — a field-level
#: problem such as an unknown primitive or an example its schema rejects; one line per field on
#: stderr, nothing was created. Another per-command use of 7.
EXIT_PROPERTY_INVALID = 7

#: ``apiome properties copy`` (CLI 6.6): a property to copy has a ``$ref`` to a **primitive the
#: tenant does not have**; each property and reference is listed and nothing was copied. Import the
#: primitives first. Another per-command use of 7.
EXIT_PRIMITIVE_MISSING = 7

#: ``apiome primitives import`` (CLI 5.6): at least one **row failed** — it is not a valid
#: primitive, or the server refused it; each failed row is listed. Without
#: ``--continue-on-error`` nothing was written when the failure was found before the import.
#: Another per-command use of 7.
EXIT_PRIMITIVE_IMPORT_FAILED = 7

#: ``apiome data create`` (CLI 10.3): the record does **not satisfy its class schema** — checked
#: locally against the class's frozen JSON Schema before anything is sent; one ``field: message``
#: line per problem on stderr, nothing was created. Another per-command use of 7.
EXIT_RECORD_INVALID = 7

#: ``apiome data import`` (CLI 10.7): at least one **row failed** — it could not be read, did not
#: satisfy the class schema, or the server refused it (after retries on 429 / 5xx). Without
#: ``--continue-on-error`` the import stops at the first failure; with it every row is tried and
#: the exit is ``0`` (the report's ``failed_count`` says how many failed). Another per-command use
#: of 7.
EXIT_IMPORT_FAILED = 7

#: ``apiome checks run`` / ``checks show`` (GNC-3.1): the suite has **no verdict yet** — a
#: required component is waiting on evidence (a contract run of this draft), or the commit is ahead
#: of the draft the suite judges. Neither a pass nor a failure, so neither ``0`` nor ``7``: a
#: pipeline decides whether "not yet" blocks it.
EXIT_CHECK_PENDING = 8

#: ``apiome versions compatibility`` (CLI 4.8): the server could not be reached, or failed
#: fetching either side of the comparison — no verdict, so neither ``0`` nor ``6``. Another
#: per-command use of 8.
EXIT_COMPAT_UNAVAILABLE = 8

#: ``apiome connectors sync --wait`` (CDG-1.7): the sync **ran and failed** — the provider refused
#: or the import broke; the run is printed with its error class. Distinct from :data:`EXIT_ERROR`
#: (Apiome could not be reached) and :data:`EXIT_USAGE` (a rejected request) so a pipeline can
#: gate on the run's outcome. Another per-command use of 7.
EXIT_SYNC_FAILED = 7

#: ``apiome catalog refresh check`` (MFI-31.1): the live check **ran and failed** — the endpoint
#: was unreachable or refused discovery; the item is unchanged and its next scheduled check backs
#: off. Distinct from :data:`EXIT_ERROR` (Apiome could not be reached) and :data:`EXIT_USAGE` (a
#: rejected request) so a pipeline can gate on the check itself. Another per-command use of 7.
EXIT_REFRESH_CHECK_FAILED = 7

#: ``apiome export <format> --items`` (E1-3): the batch export **ran and some items failed** — the
#: archive holds the completed ones and the outcome table names the failures. Distinct from
#: :data:`EXIT_ERROR` (every item failed, or Apiome could not be reached) so a pipeline can tell a
#: partial archive from none. Another per-command use of 7.
EXIT_EXPORT_PARTIAL = 7

#: ``apiome contract check`` / ``apiome contract test`` ``--fail-on-unchecked`` (SCT-5.1, #7396;
#: SCT-5.2, #7397): no exchange or case failed, but at least one was **unchecked** — it reached no
#: operation, or a part of it could not be read — so the check says nothing about it. Without
#: ``--fail-on-unchecked`` such a run exits ``0``. Another per-command use of 8.
EXIT_CONTRACT_UNCHECKED = 8

#: ``apiome contract check`` (SCT-5.1, #7396) and ``apiome contract test`` (SCT-5.2, #7397): the
#: check ran and at least one exchange (or case of a suite) **failed** its contract — an error finding, or a negative case (``expect: invalid``) the spec accepted.
#: Distinct from :data:`EXIT_ERROR` (the check could not run: transport, 5xx, a batch over the
#: time budget or the rate limit) and :data:`EXIT_USAGE` (bad flags, an unreadable input, an
#: unknown version, a rejected credential) so CI can gate on the verdict itself.
EXIT_CONTRACT_FAILED = 9
