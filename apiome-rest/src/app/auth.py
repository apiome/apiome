"""
Authentication module for JWT and API Key validation.

Supports both JWT tokens (from NextAuth) and API keys for authentication.
API keys may carry machine scopes (CTG-2.3 / #4473): ``*`` (full access),
``diff:read``, ``lint:read``, ``usage:ingest`` (RDG-1.2 / #5760), ``registry:read`` /
``registry:write`` (CDG-4.3 / #5975), ``pact:read`` / ``pact:publish`` / ``pact:verify``
(PFX-4.2 / #6939), ``contracts:check`` / ``contracts:read`` / ``contracts:write`` (SCT-1.4 /
#7377) and ``agreements:read`` / ``agreements:write`` (CAG-1.1 / #6975). Restricted keys are allowlisted by method+path.

A route may appear in the allowlist more than once, each entry naming a different acceptable
scope: the deploy gate (CTG-4.5 / #4502) is a read over lint grades *and* breaking classification,
so a CI key holding either read scope may call it rather than needing a third scope minted and
carried through the key-management surfaces of three packages.
"""

import base64
import binascii
import logging
import re
import uuid
import jwt
from typing import Any, Dict, List, Optional, Sequence

from fastapi import HTTPException, Header, Request

from .config import settings
from .database import db

logger = logging.getLogger(__name__)

# PyJWT exposes these on the main `jwt` package; avoid `import jwt.exceptions` (fails for some
# vendor/layout installs and for the obsolete PyPI `jwt` package which is not PyJWT).
_ExpiredSignatureError = getattr(jwt, "ExpiredSignatureError", None)
_InvalidTokenError = getattr(jwt, "InvalidTokenError", None)
if _ExpiredSignatureError is None or _InvalidTokenError is None:
    raise ImportError(
        'Install PyJWT for apiome-rest (e.g. pip install "PyJWT>=2.8"). '
        "If the unrelated `jwt` package is installed, remove it: pip uninstall jwt"
    )

#: Full-access token (default for existing keys).
API_KEY_SCOPE_FULL = "*"
API_KEY_SCOPE_DIFF_READ = "diff:read"
API_KEY_SCOPE_LINT_READ = "lint:read"
#: The only scope an AGX-3.1 agent key carries (V269). It is deliberately absent from the
#: allowlist below, so an agent key is refused on every REST route even if it ever reached
#: :func:`enforce_api_key_scopes` (``db.validate_api_key`` already only accepts workspace keys).
API_KEY_SCOPE_AGENT_INVOKE = "agent:invoke"
#: RDG-1.2 (#5760, V291): a usage source's key. It admits the usage ingest doors (the ingest batch,
#: the SDK beacon) and the HAR-source lookup of RDG-1.4 (which can only create a ``har`` source) and
#: nothing else, so a key copied out of a Collector's config cannot read or change anything else.
API_KEY_SCOPE_USAGE_INGEST = "usage:ingest"
#: CDG-4.3 (#5975, V295): the Confluent-compatible schema registry at ``/registry/schema/{tenant}``.
#: ``registry:read`` admits its GETs and its two read-only POSTs (subject lookup, compatibility
#: test) — what a deserializer needs; ``registry:write`` admits registering, config / mode changes
#: and deletes — what an auto-registering serializer adds. Neither admits any other route.
API_KEY_SCOPE_REGISTRY_READ = "registry:read"
API_KEY_SCOPE_REGISTRY_WRITE = "registry:write"

#: PFX-4.2 (#6939, V442): the Pact Broker at ``/v1/tenants/{tenant}/pact-broker`` and Apiome's
#: hosted verifier at ``/v1/tenants/{tenant}/pact-verifier``.
#:
#: * ``pact:read`` admits every GET of both mounts and their read-only POSTs (``for-verification``,
#:   the pre-publish ``pacts/check``, ``pacts/generate``, the provider-state check) — what ``can-i-deploy`` and a
#:   verifier fetching its pacts need — and the reads of the pacticipant registry at
#:   ``/v1/tenants/{tenant}/pacticipants``.
#: * ``pact:publish`` admits the consumer and deploy pipeline's writes: publishing pacts and provider
#:   contracts, tagging a version or recording it on a branch, recording a deployment or release.
#: * ``pact:verify`` admits the provider pipeline's writes: verification results, the hosted verifier
#:   run, registering provider states, and tagging / branching the provider version it verified.
#:
#: Deletes, webhooks, environments and cleanup are left to full-access keys. No pact scope admits
#: any other route; the route's RBAC check (``pacts:view`` / ``pacts:create``) still
#: applies to the key's user on top of the scope.
API_KEY_SCOPE_PACT_READ = "pact:read"
API_KEY_SCOPE_PACT_PUBLISH = "pact:publish"
API_KEY_SCOPE_PACT_VERIFY = "pact:verify"

#: SCT-1.4 (#7377, V467): Contracts — spec payload contract testing at ``/v1/tenants/{tenant}/contracts``.
#: Every route of the area is tabled in ``docs/contracts-permission-matrix.json`` with the scope that
#: admits it; ``tests/test_contracts_permission_matrix.py`` proves the allowlist below matches it.
#:
#: * ``contracts:check`` admits the stateless checks (``POST …/contracts/check`` and
#:   ``…/check-trace``) and nothing else — not even reading a saved contract, whose cases may hold
#:   real payloads. The route still needs read access to the project it checks against.
#: * ``contracts:read`` admits the reads of saved contracts: list, contract, cases, revisions, runs,
#:   status, schedule, the contract file and the area's settings.
#: * ``contracts:write`` admits creating and editing contracts and their cases, importing a contract
#:   file, starting a run and setting or removing a contract's run schedule (SCT-3.4).
#:
#: Deleting or restoring a contract and saving the Contracts settings are left to full-access keys.
#: No contracts scope admits any other route (nor the older ECA check-suite routes under
#: ``…/contracts/{version_ref}/suite|run|verify-provider``); the route's RBAC check
#: (``contracts:*``, or the project's ``versions:view`` for a check) still applies to the key's user.
API_KEY_SCOPE_CONTRACTS_CHECK = "contracts:check"
API_KEY_SCOPE_CONTRACTS_READ = "contracts:read"
API_KEY_SCOPE_CONTRACTS_WRITE = "contracts:write"
#: CAG-1.1 (#6975, V480): SLA agreements at ``/v1/tenants/{tenant}/agreements``. Every route is tabled
#: in ``docs/agreements-permission-matrix.json``; ``tests/test_agreements_permission_matrix.py`` proves
#: the allowlist below matches it. ``agreements:read`` admits the list, an agreement, its versions and
#: events; ``agreements:write`` creating and editing drafts and the submit / activate / terminate
#: moves. Deleting a draft takes a full-access key. CAG-1.3 (#6977): the agreement templates at
#: ``/v1/tenants/{tenant}/agreement-templates`` — ``agreements:read`` lists and reads them,
#: ``agreements:write`` saves a custom one and creates a draft from one.
#: CAG-1.4 (#6978): negotiating an agreement in review — ``agreements:read`` reads its comments and
#: approval state, ``agreements:write`` comments, proposes a revision and records an approval.
#: CAG-1.5 (#6979): signing — ``agreements:read`` reads the signatures and the signed PDF; no API key
#: signs (``POST …/sign`` is for a signed-in person).
API_KEY_SCOPE_AGREEMENTS_READ = "agreements:read"
API_KEY_SCOPE_AGREEMENTS_WRITE = "agreements:write"

#: Every route of the Confluent-compatible registry mount (CDG-4.3).
_REGISTRY_SCHEMA_PATH = r"^/registry/schema/[^/]+"
#: The Pact Broker mount and the hosted verifier mount (PFX-4.2).
_PACT_BROKER_PATH = r"^/v1/tenants/[^/]+/pact-broker"
_PACT_VERIFIER_PATH = r"^/v1/tenants/[^/]+/pact-verifier"
#: ``…/pacts/provider/{p}/consumer/{c}/pact-version/{sha}`` — one pact content version.
_PACT_VERSION_PATH = _PACT_BROKER_PATH + r"/pacts/provider/[^/]+/consumer/[^/]+/pact-version/[^/]+"
#: Tagging a version and recording it on a branch: a consumer does it when it publishes, a provider
#: verifier when it publishes results (``providerVersionTags`` / ``providerVersionBranch``).
_PACT_VERSION_TAG_PATH = _PACT_BROKER_PATH + r"/pacticipants/[^/]+/versions/[^/]+/tags/[^/]+/?$"
_PACT_VERSION_BRANCH_PATH = _PACT_BROKER_PATH + r"/pacticipants/[^/]+/branches/.+/versions/[^/]+/?$"
#: The Contracts collection (SCT-1.4) and one saved contract under it, addressed by its slug.
_CONTRACTS_PATH = r"^/v1/tenants/[^/]+/contracts"
_CONTRACT_PATH = _CONTRACTS_PATH + r"/[^/]+"
#: The agreements collection (CAG-1.1) and one agreement under it, addressed by its id.
_AGREEMENTS_PATH = r"^/v1/tenants/[^/]+/agreements"
_AGREEMENT_PATH = _AGREEMENTS_PATH + r"/[^/]+"
#: The agreement templates (CAG-1.3) and one template, addressed by its id.
_AGREEMENT_TEMPLATES_PATH = r"^/v1/tenants/[^/]+/agreement-templates"
_AGREEMENT_TEMPLATE_PATH = _AGREEMENT_TEMPLATES_PATH + r"/[^/]+"

#: (HTTP method, path regex) → an acceptable scope for restricted machine keys. A route may have
#: several entries; holding **any** of the matched scopes admits the call.
_API_KEY_SCOPE_ALLOWLIST: Sequence[tuple[str, re.Pattern[str], str]] = (
    (
        "POST",
        re.compile(r"^/v1/diff/[^/]+/classified/?$"),
        API_KEY_SCOPE_DIFF_READ,
    ),
    # XPC-4.5 (#5749): the compatibility rule catalogue is static reference data that explains a
    # classified diff's rule ids (CI gate) and a registry verdict's (CDG-4), so either read scope
    # may fetch it.
    ("GET", re.compile(r"^/v1/compatibility/rules/?$"), API_KEY_SCOPE_DIFF_READ),
    ("GET", re.compile(r"^/v1/compatibility/rules/?$"), API_KEY_SCOPE_REGISTRY_READ),
    (
        "GET",
        re.compile(r"^/v1/versions/[^/]+/[^/]+/[^/]+/lint/?$"),
        API_KEY_SCOPE_LINT_READ,
    ),
    (
        "GET",
        re.compile(r"^/v1/versions/[^/]+/[^/]+/[^/]+/lint/gate/?$"),
        API_KEY_SCOPE_LINT_READ,
    ),
    (
        "GET",
        re.compile(
            r"^/v1/mcp/[^/]+/endpoints/[^/]+/versions/[^/]+/lint/?$"
        ),
        API_KEY_SCOPE_LINT_READ,
    ),
    (
        "GET",
        re.compile(
            r"^/v1/mcp/[^/]+/endpoints/[^/]+/versions/[^/]+/lint/gate/?$"
        ),
        API_KEY_SCOPE_LINT_READ,
    ),
    # CTG-4.5 (#4502): the deploy gate and the policy it was judged under. Deliberately readable
    # with *either* CI read scope — the aggregate is composed of a lint grade and a breaking
    # classification, so a key trusted with either input is trusted with the summary. Both scopes
    # are listed rather than a new `gate:read` because a third scope would have to be minted,
    # picked in the Control Panel, and carried through apiome-db's key CLI for no extra safety.
    (
        "GET",
        re.compile(r"^/v1/projects/[^/]+/[^/]+/gate/?$"),
        API_KEY_SCOPE_DIFF_READ,
    ),
    (
        "GET",
        re.compile(r"^/v1/projects/[^/]+/[^/]+/gate/?$"),
        API_KEY_SCOPE_LINT_READ,
    ),
    (
        "GET",
        re.compile(r"^/v1/projects/[^/]+/[^/]+/gate/policy/?$"),
        API_KEY_SCOPE_DIFF_READ,
    ),
    (
        "GET",
        re.compile(r"^/v1/projects/[^/]+/[^/]+/gate/policy/?$"),
        API_KEY_SCOPE_LINT_READ,
    ),
    # GNC-3.1 (#4740): the latest API change check suite evaluation of a version. Readable with
    # either CI read scope for the deploy gate's reason — the aggregate is composed of a lint
    # grade and a diff classification. Running the suite writes, so it stays full-access only.
    (
        "GET",
        re.compile(r"^/v1/tenants/[^/]+/projects/[^/]+/versions/[^/]+/check-suite/?$"),
        API_KEY_SCOPE_DIFF_READ,
    ),
    (
        "GET",
        re.compile(r"^/v1/tenants/[^/]+/projects/[^/]+/versions/[^/]+/check-suite/?$"),
        API_KEY_SCOPE_LINT_READ,
    ),
    # RDG-1.2 (#5760): the usage ingest door. Write-only by design — the scope admits posting a
    # batch of usage events and no read of anything the batch was matched against.
    (
        "POST",
        re.compile(r"^/v1/tenants/[^/]+/usage/ingest/?$"),
        API_KEY_SCOPE_USAGE_INGEST,
    ),
    # RDG-1.4 (#5762): the HAR source a `apiome usage upload` posts to — found, checked or created
    # (kind `har` only), so the key a developer uploads with needs nothing else.
    (
        "POST",
        re.compile(r"^/v1/tenants/[^/]+/usage/sources/har/?$"),
        API_KEY_SCOPE_USAGE_INGEST,
    ),
    # RDG-1.7 (#4736): the SDK compatibility beacon door, write-only like the ingest door. An
    # opted-in generated SDK carries a usage:ingest key, so it can report counts and nothing else.
    (
        "POST",
        re.compile(r"^/v1/tenants/[^/]+/usage/sdk-beacon/?$"),
        API_KEY_SCOPE_USAGE_INGEST,
    ),
    # CDG-4.3 (#5975): the Confluent-compatible schema registry. Reads (every GET, the subject
    # lookup ``POST /subjects/{s}`` and ``POST /compatibility/…``) take ``registry:read``; writes
    # (register, config, mode, delete) take ``registry:write``.
    ("GET", re.compile(_REGISTRY_SCHEMA_PATH + r"(/.*)?$"), API_KEY_SCOPE_REGISTRY_READ),
    ("POST", re.compile(_REGISTRY_SCHEMA_PATH + r"/subjects/[^/]+/?$"), API_KEY_SCOPE_REGISTRY_READ),
    ("POST", re.compile(_REGISTRY_SCHEMA_PATH + r"/compatibility/.*$"), API_KEY_SCOPE_REGISTRY_READ),
    ("POST", re.compile(_REGISTRY_SCHEMA_PATH + r"/subjects/[^/]+/versions/?$"), API_KEY_SCOPE_REGISTRY_WRITE),
    ("PUT", re.compile(_REGISTRY_SCHEMA_PATH + r"/(config|mode)(/[^/]+)?/?$"), API_KEY_SCOPE_REGISTRY_WRITE),
    ("DELETE", re.compile(_REGISTRY_SCHEMA_PATH + r"/subjects/[^/]+/?$"), API_KEY_SCOPE_REGISTRY_WRITE),
    # PFX-4.2 (#6939): the Pact Broker and the hosted verifier. Reads take ``pact:read``.
    ("GET", re.compile(_PACT_BROKER_PATH + r"(/.*)?$"), API_KEY_SCOPE_PACT_READ),
    ("POST", re.compile(_PACT_BROKER_PATH + r"/pacts/provider/[^/]+/for-verification/?$"), API_KEY_SCOPE_PACT_READ),
    # PFX-8.4 (#7301): the pre-publish check compares and stores nothing, so it is a read.
    ("POST", re.compile(_PACT_BROKER_PATH + r"/pacts/check/?$"), API_KEY_SCOPE_PACT_READ),
    # PFX-9.2 (#7320): generating a pact from a mock capture stores nothing either (publishing it is
    # `pacts/record`, a `pact:publish` write).
    ("POST", re.compile(_PACT_BROKER_PATH + r"/pacts/generate/?$"), API_KEY_SCOPE_PACT_READ),
    # PFX-8.6 (#7303): so is the provider-contract check.
    (
        "POST",
        re.compile(_PACT_BROKER_PATH + r"/contracts/provider/[^/]+/version/[^/]+/check/?$"),
        API_KEY_SCOPE_PACT_READ,
    ),
    ("GET", re.compile(_PACT_VERIFIER_PATH + r"(/.*)?$"), API_KEY_SCOPE_PACT_READ),
    # The pacticipant registry's reads (PFX-1.1), which `apiome pact list-pacticipants` and
    # `describe-version --latest` call. Its writes stay full-access.
    ("GET", re.compile(r"^/v1/tenants/[^/]+/(pacticipants|pacticipant-labels)(/.*)?$"), API_KEY_SCOPE_PACT_READ),
    (
        "POST",
        re.compile(_PACT_VERIFIER_PATH + r"/providers/[^/]+/provider-states/check/?$"),
        API_KEY_SCOPE_PACT_READ,
    ),
    # PFX-8.8 (#7305): previewing a hosted verification stores nothing and sends nothing.
    ("POST", re.compile(_PACT_VERIFIER_PATH + r"/pacts/provider/[^/]+/verify/preview/?$"), API_KEY_SCOPE_PACT_READ),
    # The consumer / deploy pipeline's writes take ``pact:publish``.
    ("POST", re.compile(_PACT_BROKER_PATH + r"/contracts/publish/?$"), API_KEY_SCOPE_PACT_PUBLISH),
    # PFX-9.6 (#7324): `apiome pact record --publish` publishes (or holds) through the mock's policy.
    ("POST", re.compile(_PACT_BROKER_PATH + r"/pacts/record/?$"), API_KEY_SCOPE_PACT_PUBLISH),
    (
        "PUT",
        re.compile(_PACT_BROKER_PATH + r"/pacts/provider/[^/]+/consumer/[^/]+/version/[^/]+/?$"),
        API_KEY_SCOPE_PACT_PUBLISH,
    ),
    (
        "PUT",
        re.compile(_PACT_BROKER_PATH + r"/contracts/provider/[^/]+/version/[^/]+/?$"),
        API_KEY_SCOPE_PACT_PUBLISH,
    ),
    ("PUT", re.compile(_PACT_VERSION_TAG_PATH), API_KEY_SCOPE_PACT_PUBLISH),
    ("PUT", re.compile(_PACT_VERSION_BRANCH_PATH), API_KEY_SCOPE_PACT_PUBLISH),
    (
        "POST",
        re.compile(
            _PACT_BROKER_PATH
            + r"/pacticipants/[^/]+/versions/[^/]+/(deployed|released)-versions/environment/[^/]+/?$"
        ),
        API_KEY_SCOPE_PACT_PUBLISH,
    ),
    ("PATCH", re.compile(_PACT_BROKER_PATH + r"/(deployed|released)-versions/[^/]+/?$"), API_KEY_SCOPE_PACT_PUBLISH),
    # The provider pipeline's writes take ``pact:verify``.
    (
        "POST",
        re.compile(_PACT_VERSION_PATH + r"(/metadata/[^/]+)?/verification-results/?$"),
        API_KEY_SCOPE_PACT_VERIFY,
    ),
    ("POST", re.compile(_PACT_VERSION_PATH + r"/external-verification-results/?$"), API_KEY_SCOPE_PACT_VERIFY),
    ("PUT", re.compile(_PACT_VERSION_TAG_PATH), API_KEY_SCOPE_PACT_VERIFY),
    ("PUT", re.compile(_PACT_VERSION_BRANCH_PATH), API_KEY_SCOPE_PACT_VERIFY),
    ("POST", re.compile(_PACT_VERIFIER_PATH + r"/pacts/provider/[^/]+/verify/?$"), API_KEY_SCOPE_PACT_VERIFY),
    # PFX-5.5 (#6949): the console's re-run and verify-all-stale are hosted verifier runs too.
    (
        "POST",
        re.compile(_PACT_VERIFIER_PATH + r"/pacts/provider/[^/]+/consumer/[^/]+/pact-version/[^/]+/reverify/?$"),
        API_KEY_SCOPE_PACT_VERIFY,
    ),
    ("POST", re.compile(_PACT_VERIFIER_PATH + r"/pacts/provider/[^/]+/verify-stale/?$"), API_KEY_SCOPE_PACT_VERIFY),
    # PFX-8.9 (#7306): a live run, its stop and a single-interaction re-run are hosted verifier runs too.
    ("POST", re.compile(_PACT_VERIFIER_PATH + r"/pacts/provider/[^/]+/verify/runs/?$"), API_KEY_SCOPE_PACT_VERIFY),
    ("POST", re.compile(_PACT_VERIFIER_PATH + r"/runs/[^/]+/(stop|rerun)/?$"), API_KEY_SCOPE_PACT_VERIFY),
    ("POST", re.compile(_PACT_VERIFIER_PATH + r"/providers/[^/]+/provider-states/?$"), API_KEY_SCOPE_PACT_VERIFY),
    (
        "PUT",
        re.compile(_PACT_VERIFIER_PATH + r"/providers/[^/]+/provider-states/[^/]+/?$"),
        API_KEY_SCOPE_PACT_VERIFY,
    ),
    # SCT-1.4 (#7377): Contracts. contracts:check — the stateless checks only.
    ("POST", re.compile(_CONTRACTS_PATH + r"/check/?$"), API_KEY_SCOPE_CONTRACTS_CHECK),
    ("POST", re.compile(_CONTRACTS_PATH + r"/check-trace/?$"), API_KEY_SCOPE_CONTRACTS_CHECK),
    # contracts:read — saved contracts and what hangs off them, and the area's settings.
    ("GET", re.compile(_CONTRACTS_PATH + r"/?$"), API_KEY_SCOPE_CONTRACTS_READ),
    ("GET", re.compile(_CONTRACT_PATH + r"/?$"), API_KEY_SCOPE_CONTRACTS_READ),
    (
        "GET",
        re.compile(_CONTRACT_PATH + r"/(cases|revisions|runs|status|schedule|file|badge)/?$"),
        API_KEY_SCOPE_CONTRACTS_READ,
    ),
    ("GET", re.compile(_CONTRACTS_PATH + r"/runs/by-version/?$"), API_KEY_SCOPE_CONTRACTS_READ),
    ("GET", re.compile(_CONTRACTS_PATH + r"/settings/?$"), API_KEY_SCOPE_CONTRACTS_READ),
    ("GET", re.compile(_CONTRACT_PATH + r"/(revisions|runs)/[^/]+/?$"), API_KEY_SCOPE_CONTRACTS_READ),
    ("GET", re.compile(_CONTRACT_PATH + r"/runs/[^/]+/cases/[^/]+/?$"), API_KEY_SCOPE_CONTRACTS_READ),
    # contracts:write — create and edit contracts and cases, import a contract file, start a run.
    ("POST", re.compile(_CONTRACTS_PATH + r"/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("PATCH", re.compile(_CONTRACT_PATH + r"/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("POST", re.compile(_CONTRACT_PATH + r"/cases(/reorder|/from)?/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("PATCH", re.compile(_CONTRACT_PATH + r"/cases/[^/]+/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("DELETE", re.compile(_CONTRACT_PATH + r"/cases/[^/]+/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("POST", re.compile(_CONTRACT_PATH + r"/runs/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("PUT", re.compile(_CONTRACT_PATH + r"/file/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("PUT", re.compile(_CONTRACT_PATH + r"/schedule/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    ("DELETE", re.compile(_CONTRACT_PATH + r"/schedule/?$"), API_KEY_SCOPE_CONTRACTS_WRITE),
    # CAG-1.1 (#6975): agreements. agreements:read — the list, an agreement, its versions and events.
    ("GET", re.compile(_AGREEMENTS_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("GET", re.compile(_AGREEMENT_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("GET", re.compile(_AGREEMENT_PATH + r"/(versions|events)/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("GET", re.compile(_AGREEMENT_PATH + r"/versions/[^/]+/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    # agreements:write — create and edit drafts, and the status moves.
    ("POST", re.compile(_AGREEMENTS_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("PUT", re.compile(_AGREEMENT_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-1.2 (#6976): PATCH changes some fields of a draft — the terms editor sends the terms alone.
    ("PATCH", re.compile(_AGREEMENT_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("POST", re.compile(_AGREEMENT_PATH + r"/(submit|activate|terminate)/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-1.4 (#6978): negotiation. Reads with agreements:read; commenting, proposing a revision and
    # recording a party's approval with agreements:write.
    ("GET", re.compile(_AGREEMENT_PATH + r"/(comments|approvals)/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_PATH + r"/(comments|propose|approve)/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-1.5 (#6979): signing. agreements:read reads the signatures and downloads the signed PDF.
    # POST …/sign is admitted by no restricted scope, and the route refuses every API key: a signature
    # is a person's.
    ("GET", re.compile(_AGREEMENT_PATH + r"/(signatures|signed-document)/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    # CAG-1.6 (#6980): the dashboard counts (GET …/agreements/dashboard is admitted by the agreement
    # read above) and reported breaches — agreements:read lists them, agreements:write reports and
    # resolves one (a monitoring tool's key).
    ("GET", re.compile(_AGREEMENT_PATH + r"/breaches/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_PATH + r"/breaches/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("POST", re.compile(_AGREEMENT_PATH + r"/breaches/[^/]+/resolve/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-2.1 (#6981): schema-based data sharing. GET …/agreements/shareable-schemas is admitted by the
    # agreement read above; agreements:read reads a definition and exports its spec, agreements:write
    # defines and replaces it.
    ("GET", re.compile(_AGREEMENT_PATH + r"/data-sharing(/spec)?/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_PATH + r"/data-sharing/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("PUT", re.compile(_AGREEMENT_PATH + r"/data-sharing/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-2.2 (#6982): consent tracking. agreements:read lists grants, reads one, the status and the export;
    # agreements:write records and revokes.
    ("GET", re.compile(_AGREEMENT_PATH + r"/consent(/[^/]+)?/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_PATH + r"/consent/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("POST", re.compile(_AGREEMENT_PATH + r"/consent/[^/]+/revoke/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-2.3 (#6983): expiration and renewal. agreements:read reads the settings and the history;
    # agreements:write saves the settings, renews manually and opts out.
    ("GET", re.compile(_AGREEMENT_PATH + r"/(renewal-config|renewals)/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("PUT", re.compile(_AGREEMENT_PATH + r"/renewal-config/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("POST", re.compile(_AGREEMENT_PATH + r"/(renew|opt-out-renewal)/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-2.4 (#6984): data usage monitoring. agreements:read reads the usage, the log, the compliance and the
    # retention; agreements:write reports access events (a gateway's key) and sets the retention.
    ("GET", re.compile(_AGREEMENT_PATH + r"/usage(/(logs|compliance|settings))?/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_PATH + r"/usage/events/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("PUT", re.compile(_AGREEMENT_PATH + r"/usage/settings/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-2.5 (#6985): consent revocation and data recall (the revoke route is CAG-2.2's above).
    # agreements:read lists and reads recall notices; agreements:write acknowledges one and confirms a deletion.
    ("GET", re.compile(_AGREEMENT_PATH + r"/recall-notices(/[^/]+)?/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_PATH + r"/recall-notices/[^/]+/acknowledge/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("POST", re.compile(_AGREEMENT_PATH + r"/consent/[^/]+/confirm-deletion/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    # CAG-1.3 (#6977): agreement templates. Reads with agreements:read; saving a custom template and
    # creating a draft from one with agreements:write.
    ("GET", re.compile(_AGREEMENT_TEMPLATES_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("GET", re.compile(_AGREEMENT_TEMPLATE_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_READ),
    ("POST", re.compile(_AGREEMENT_TEMPLATES_PATH + r"/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
    ("POST", re.compile(_AGREEMENT_TEMPLATE_PATH + r"/instantiate/?$"), API_KEY_SCOPE_AGREEMENTS_WRITE),
)


def normalize_api_key_scopes(raw: Any) -> List[str]:
    """
    Normalize scopes from a DB row into a list of strings.

    Missing / empty values default to full access (``['*']``) for back-compat.
    """
    if raw is None:
        return [API_KEY_SCOPE_FULL]
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.strip("{}").split(",") if p.strip()]
        return parts or [API_KEY_SCOPE_FULL]
    if isinstance(raw, (list, tuple)):
        parts = [str(p).strip() for p in raw if str(p).strip()]
        return parts or [API_KEY_SCOPE_FULL]
    return [API_KEY_SCOPE_FULL]


def is_full_access_key(scopes: Sequence[str]) -> bool:
    """True when the key carries the full-access ``*`` scope (or is empty → treated as full)."""
    if not scopes:
        return True
    return API_KEY_SCOPE_FULL in scopes


def acceptable_scopes_for_request(method: str, path: str) -> List[str]:
    """
    Return every CI scope that admits ``method`` + ``path``, in allowlist order.

    A route with more than one entry (the CTG-4.5 deploy gate) is callable by a key holding any
    one of them; an empty list means the route is not allowlisted at all and only a full-access
    key may call it.
    """
    method_u = (method or "").upper()
    # Strip query string if a caller passed a full URL path.
    path_only = (path or "").split("?", 1)[0]
    scopes: List[str] = []
    for allow_method, pattern, scope in _API_KEY_SCOPE_ALLOWLIST:
        if allow_method == method_u and pattern.match(path_only) and scope not in scopes:
            scopes.append(scope)
    return scopes


def required_scope_for_request(method: str, path: str) -> Optional[str]:
    """
    Return the first CI scope that admits ``method`` + ``path``, or None if not allowlisted.

    Kept for callers that want a single scope to name in a message; enforcement uses
    :func:`acceptable_scopes_for_request`, because a route may accept more than one.
    """
    scopes = acceptable_scopes_for_request(method, path)
    return scopes[0] if scopes else None


def enforce_api_key_scopes(auth_data: Dict[str, Any], request: Request) -> None:
    """
    Deny restricted machine keys on non-allowlisted routes (CTG-2.3 / #4473).

    JWT auth is unaffected. Full-access keys (``*``) pass. Restricted keys must
    hold the scope required by the current method+path allowlist entry.
    """
    if auth_data.get("auth_method") != "api_key":
        return
    scopes = normalize_api_key_scopes(auth_data.get("scopes"))
    if is_full_access_key(scopes):
        return
    acceptable = acceptable_scopes_for_request(request.method, request.url.path)
    if any(scope in scopes for scope in acceptable):
        return
    raise HTTPException(
        status_code=403,
        detail=(
            "API key scope does not allow this operation. "
            f"Key scopes={list(scopes)}; "
            f"required={' or '.join(acceptable) if acceptable else 'full access (*)'}"
        ),
    )


def enforce_api_key_row_scopes(api_key_data: Dict[str, Any], request: Request) -> None:
    """
    Apply the machine-key scope allowlist to a key a route validated itself (RCH-4, #7527).

    :func:`validate_authentication` and :func:`validate_session_credentials` build ``auth_data`` and
    call :func:`enforce_api_key_scopes`. The optional-auth helpers below (Browse member slice, MCP
    registry, the public private-version document routes) validate the key row directly, so they
    call this instead: a restricted key (for example ``usage:ingest``) is admitted only where the
    allowlist names one of its scopes — none of these routes is allowlisted, so they take a
    full-access key.

    Args:
        api_key_data: The row :meth:`Database.validate_api_key` returned.
        request: The incoming request (method and path are matched against the allowlist).

    Raises:
        HTTPException: 403 when the key is restricted and no scope of it admits the route.
    """
    enforce_api_key_scopes(
        {
            "auth_method": "api_key",
            "scopes": normalize_api_key_scopes(api_key_data.get("scopes")),
        },
        request,
    )


def api_key_from_basic(authorization: str) -> Optional[str]:
    """Return the password of an HTTP basic ``Authorization`` value — the API key — or ``None``.

    Clients that only speak basic auth (Confluent serializers, CDG-4.3; the ``pact-broker`` CLI's
    ``--broker-username`` / ``--broker-password``, PFX-4.2) send ``<name>:<secret>``; the name is
    ignored and the secret is the workspace API key.

    Args:
        authorization: The full header value (``Basic <base64>``).

    Returns:
        The API key, or ``None`` when the value is not well-formed basic auth or has no password.
    """
    scheme, _, encoded = authorization.strip().partition(" ")
    if scheme.lower() != "basic" or not encoded.strip():
        return None
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    _, sep, password = decoded.partition(":")
    return password if sep and password else None


def decode_jwt(token: str) -> Optional[Dict[str, Any]]:
    """
    Decode and validate a JWT token.

    Args:
        token: The JWT token to decode

    Returns:
        Decoded token payload if valid, None otherwise
    """
    try:
        # Remove 'Bearer ' prefix if present
        if token.startswith('Bearer '):
            token = token[7:]

        # Decode the JWT
        payload = jwt.decode(
            token,
            settings.effective_jwt_secret,
            algorithms=[settings.jwt_algorithm]
        )

        return payload
    except _ExpiredSignatureError:
        logger.warning("decode_jwt: Token expired")
        return None
    except _InvalidTokenError as e:
        logger.warning(f"decode_jwt: Invalid token - {e}")
        return None
    except Exception as e:
        logger.error(f"decode_jwt: Exception - {e}", exc_info=True)
        return None


def normalize_user_id(value: Any) -> Optional[str]:
    """Return canonical UUID string for DB lookups, or None when invalid."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return None


def get_user_tenants(user_id: str) -> list[Dict[str, Any]]:
    """
    Get all tenants that a user belongs to (member or administrator).

    Args:
        user_id: The user's ID

    Returns:
        List of tenant dictionaries with id, slug, and name
    """
    uid = normalize_user_id(user_id)
    if not uid:
        return []
    query = """
        SELECT DISTINCT t.id, t.slug, t.name
        FROM apiome.tenants t
        INNER JOIN (
            SELECT tenant_id FROM apiome.tenant_users WHERE user_id = %s::uuid
            UNION
            SELECT tenant_id FROM apiome.tenant_administrators WHERE user_id = %s::uuid
        ) access ON access.tenant_id = t.id
        WHERE t.deleted_at IS NULL
        ORDER BY t.slug ASC
    """
    return db.execute_query(query, (uid, uid))


def validate_user_tenant_access(user_id: str, tenant_slug: str) -> Optional[Dict[str, Any]]:
    """
    Validate that a user has access to a specific tenant.

    Access is granted for ``tenant_users`` membership or ``tenant_administrators`` role.

    Args:
        user_id: The user's ID from JWT
        tenant_slug: The tenant slug from the URL

    Returns:
        Tenant information if user has access, None if tenant missing or access denied
    """
    uid = normalize_user_id(user_id)
    if not uid:
        logger.warning("validate_user_tenant_access: invalid user_id=%r", user_id)
        return None

    ctx = db.get_authorization_context(uid, tenant_slug=tenant_slug)
    if not ctx:
        logger.warning("Tenant not found: %s", tenant_slug)
        return None

    if not ctx.has_tenant_access:
        logger.warning("User %s does not have access to tenant %s", uid, ctx.tenant_id)
        return None

    logger.debug(
        "validate_user_tenant_access called with user_id=%s, tenant_slug=%s - Authorized",
        uid,
        tenant_slug,
    )
    return ctx.tenant_row()


#: The ``detail.code`` of the 403 a session past a workspace's two-factor deadline gets (RCU-21, #7825).
TWO_FACTOR_REQUIRED_CODE = "two-factor-required"
#: The ``detail.message`` of that 403.
TWO_FACTOR_REQUIRED_MESSAGE = (
    "Two-factor authentication is required. Turn it on to keep using this workspace."
)


def resolve_jwt_tenant_access(user_id: Any, tenant_slug: str) -> Dict[str, Any]:
    """Resolve a signed-in user's access to ``tenant_slug``, or raise the matching HTTP error.

    One authorization statement on a cold cache and none on a warm one (DBP-1.3, #7186): the
    tenant row, membership, administrator flag and permissions come back together and are reused
    by the request's permission checks (:meth:`app.database.Database.get_authorization_context`).

    Args:
        user_id: The JWT's ``user_id`` / ``sub`` claim.
        tenant_slug: The tenant slug from the URL.

    Returns:
        The tenant dict (``tenant_id``, ``tenant_slug``, ``tenant_name``).

    **Two-factor requirement (RCU-21, #7825).** A signed-in user past their two-factor deadline in
    any workspace they belong to is refused with 403 ``two-factor-required`` until they turn it on
    — the same rule apiome-ui's blocking screen applies, enforced here so the web app's API routes
    cannot route around it. API keys do not come through here and are unaffected, as the policy
    says (:mod:`app.two_factor_policy`).

    Raises:
        HTTPException: 404 when no active tenant has the slug; 403 when the user is neither an
            active member nor an administrator of it (or the claim is not a user id); 403
            ``two-factor-required`` when the user is past a two-factor deadline.
    """
    uid = normalize_user_id(user_id)
    ctx = db.get_authorization_context(uid, tenant_slug=tenant_slug) if uid else None
    if ctx is None and (uid is not None or not db.get_active_tenant_auth_row(tenant_slug)):
        raise HTTPException(status_code=404, detail=f"Tenant not found: {tenant_slug}")
    if ctx is None or not ctx.has_tenant_access:
        logger.warning("User %s does not have access to tenant %s", uid or user_id, tenant_slug)
        raise HTTPException(
            status_code=403,
            detail=f"User does not have access to tenant: {tenant_slug}",
        )
    if ctx.two_factor_overdue():
        logger.warning("User %s is past a two-factor deadline; refusing tenant %s", uid, tenant_slug)
        raise HTTPException(
            status_code=403,
            detail={"code": TWO_FACTOR_REQUIRED_CODE, "message": TWO_FACTOR_REQUIRED_MESSAGE},
        )
    return ctx.tenant_row()


def validate_authentication(
    request: Request,
    tenant_slug: str,
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key")
) -> Dict[str, Any]:
    """
    Validate authentication using either JWT token or API key.

    Supports two authentication methods:
    1. JWT token in Authorization header (from NextAuth)
    2. API key in X-API-Key header

    Restricted API keys (scopes without ``*``) are allowlisted by method+path
    (CTG-2.3 / #4473).

    Args:
        request: Incoming request (used for API key scope allowlisting).
        tenant_slug: The requested tenant slug
        authorization: Authorization header (Bearer token)
        x_api_key: API key header

    Returns:
        Dict with tenant information and authentication details

    Raises:
        HTTPException: If authentication fails or user doesn't have access to tenant
    """
    # Try JWT authentication first
    if authorization:
        jwt_payload = decode_jwt(authorization)

        if jwt_payload:
            # Extract user_id from JWT
            # NextAuth stores this in the 'sub' claim or 'user_id' custom claim
            user_id = jwt_payload.get('user_id') or jwt_payload.get('sub')

            if not user_id:
                raise HTTPException(
                    status_code=401,
                    detail="Invalid JWT token: missing user identifier"
                )

            tenant_data = resolve_jwt_tenant_access(user_id, tenant_slug)

            # Return tenant data with user information
            return {
                **tenant_data,
                'auth_method': 'jwt',
                'user_id': user_id,
                'user_email': jwt_payload.get('email'),
                'user_name': jwt_payload.get('name')
            }

    # Try API key authentication
    if x_api_key:
        api_key_data = db.validate_api_key(x_api_key)

        if not api_key_data:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired API key",
                headers={"WWW-Authenticate": "API-Key"}
            )

        # Check if the API key's tenant matches the requested tenant
        if api_key_data['tenant_slug'] != tenant_slug:
            raise HTTPException(
                status_code=403,
                detail="API key does not have access to this tenant"
            )

        uid = api_key_data.get("created_by_user_id")
        auth_data = {
            **api_key_data,
            "auth_method": "api_key",
            "user_id": uid,
            "scopes": normalize_api_key_scopes(api_key_data.get("scopes")),
        }
        enforce_api_key_scopes(auth_data, request)
        return auth_data

    # No authentication provided
    raise HTTPException(
        status_code=401,
        detail="Authentication required. Provide either JWT token (Authorization: Bearer <token>) or API key (X-API-Key: <key>)",
        headers={"WWW-Authenticate": "Bearer, API-Key"}
    )


def get_authenticated_user_id(auth_data: Dict[str, Any]) -> Optional[str]:
    """
    Extract user ID for attributing creates/updates (project creator_id, version creator_id, …).

    JWT: ``user_id`` from the token.
    API key: ``user_id`` from ``api_keys.created_by_user_id`` when set; otherwise the first tenant
    administrator, else the first tenant member (legacy keys without ``created_by_user_id``).
    """
    raw = auth_data.get("user_id")
    if raw is not None and str(raw).strip() != "":
        return str(raw)
    if auth_data.get("auth_method") == "api_key":
        tid = auth_data.get("tenant_id")
        if tid is not None and str(tid).strip() != "":
            return db.get_fallback_creator_user_id_for_tenant(str(tid))
    return None


def require_tenant_admin_session(
    db_handle: Any,
    auth_data: Dict[str, Any],
    *,
    detail: str = "Only tenant administrators can perform this action",
) -> str:
    """Require a signed-in tenant administrator; reject API-key auth (MTG-3.4, #4778).

    Governance mutations (MCP policy, MCP keys, style guides) are the
    buyer-admin persona's surface. An ``X-API-Key`` / publish key must not
    escalate by resolving ``created_by`` (or the tenant fallback admin) into
    ``is_user_tenant_admin``. Callers pass their module-level ``db`` so unit
    tests that patch route ``db`` exercise the same object.

    Args:
        db_handle: Database handle with ``is_user_tenant_admin``.
        auth_data: Dict from ``validate_authentication`` (tenant_id, user_id, auth_method).
        detail: 403 message when the caller is a non-admin user session.

    Returns:
        The authenticated tenant id.

    Raises:
        HTTPException: 403 when auth is an API key, no user session, or the user
            is not a tenant administrator; 500 when tenant context is missing.
    """
    if auth_data.get("auth_method") == "api_key":
        raise HTTPException(
            status_code=403,
            detail=(
                "API keys cannot mutate governance; "
                "sign in as a tenant administrator"
            ),
        )
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=500, detail="Missing tenant context")
    tenant_id = str(tenant_id)
    user_id = get_authenticated_user_id(auth_data)
    if not user_id or not db_handle.is_user_tenant_admin(tenant_id, user_id):
        raise HTTPException(status_code=403, detail=detail)
    return tenant_id


def validate_session_credentials(
    request: Request,
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> Dict[str, Any]:
    """
    Validate JWT or API key without requiring a tenant path segment.

    Used by ``GET /v1/tenants/me``, ``HEAD /v1/tenants/{slug}``, and similar session-scoped endpoints.
    Restricted API keys are allowlisted by method+path (CTG-2.3 / #4473).
    """
    if authorization:
        jwt_payload = decode_jwt(authorization)
        if jwt_payload:
            user_id = jwt_payload.get('user_id') or jwt_payload.get('sub')
            if not user_id:
                raise HTTPException(
                    status_code=401,
                    detail="Invalid JWT token: missing user identifier",
                )
            return {
                'auth_method': 'jwt',
                'user_id': user_id,
                'user_email': jwt_payload.get('email'),
                'user_name': jwt_payload.get('name'),
            }

    if x_api_key:
        api_key_data = db.validate_api_key(x_api_key)
        if not api_key_data:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired API key",
                headers={"WWW-Authenticate": "API-Key"},
            )
        uid = api_key_data.get("created_by_user_id")
        auth_data = {
            **api_key_data,
            "auth_method": "api_key",
            "user_id": uid,
            "scopes": normalize_api_key_scopes(api_key_data.get("scopes")),
        }
        enforce_api_key_scopes(auth_data, request)
        return auth_data

    raise HTTPException(
        status_code=401,
        detail=(
            "Authentication required. Provide either JWT token "
            "(Authorization: Bearer <token>) or API key (X-API-Key: <key>)"
        ),
        headers={"WWW-Authenticate": "Bearer, API-Key"},
    )


def is_reader_authorization(authorization: Optional[str]) -> bool:
    """Whether an ``Authorization`` header uses the Browse reader scheme (PCX-1.1, #5889).

    Args:
        authorization: The raw header value.

    Returns:
        True for ``Reader <anything>``, regardless of whether the token is valid.
    """
    from .portal_auth import READER_SCHEME

    scheme = (authorization or "").strip().partition(" ")[0]
    return scheme.lower() == READER_SCHEME.lower()


def resolve_reader_session_header(authorization: Optional[str]) -> Any:
    """Authenticate ``Authorization: Reader <token>`` for the ``browse`` routes (PCX-1.1, #5889).

    Only the browse-tag routes and the portal-feedback routes (COL-4.4) use this.
    ``validate_authentication`` and ``validate_session_credentials`` deliberately never do, which
    is what keeps a reader session from being a REST credential anywhere else.

    Args:
        authorization: The raw header value.

    Returns:
        The live :class:`app.portal_auth_store.ReaderSession`.

    Raises:
        HTTPException: 401 ``portal-session-invalid`` for a malformed, unknown, expired or
            revoked session.
    """
    from . import portal_auth_store
    from .portal_auth import CODE_SESSION_INVALID, READER_SCHEME, PortalAuthError, reader_token_from_header

    try:
        return portal_auth_store.resolve_session(
            portal_auth_store.default_repository(), reader_token_from_header(authorization)
        )
    except PortalAuthError as exc:
        raise HTTPException(
            status_code=401,
            detail={"code": CODE_SESSION_INVALID, "message": str(exc)},
            headers={"WWW-Authenticate": READER_SCHEME},
        ) from exc


def resolve_optional_tenant_member_auth(
    tenant_slug: str,
    *,
    authorization: Optional[str],
    x_api_key: Optional[str],
    request: Request,
) -> bool:
    """
    Return True when JWT or API key proves membership in ``tenant_slug``.

    When no credentials are supplied, returns False so callers can serve the public directory slice.

    When credentials are supplied but invalid or not authorized for this tenant, raises
    ``HTTPException`` (401/403). An API key must also pass the machine-key scope allowlist for
    ``request`` (RCH-4, #7527): a restricted key such as ``usage:ingest`` is refused with 403.
    """
    auth_header = (authorization or "").strip()
    key_header = (x_api_key or "").strip()
    if not auth_header and not key_header:
        return False

    if is_reader_authorization(auth_header):
        # PCX-1.1 (#5889): a Browse reader session. It is checked — so a revoked or expired session
        # is refused from the next request — but it never proves *membership*: a reader is not a
        # workspace member, so the caller gets the public slice. PCX-1.3 widens this to the
        # private versions a reader's grants cover.
        resolve_reader_session_header(auth_header)
        return False

    if auth_header:
        jwt_payload = decode_jwt(auth_header)
        if not jwt_payload:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired JWT token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        user_id = jwt_payload.get("user_id") or jwt_payload.get("sub")
        if not user_id:
            raise HTTPException(
                status_code=401,
                detail="Invalid JWT token: missing user identifier",
                headers={"WWW-Authenticate": "Bearer"},
            )
        resolve_jwt_tenant_access(user_id, tenant_slug)
        return True

    api_key_data = db.validate_api_key(key_header)
    if not api_key_data:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired API key",
            headers={"WWW-Authenticate": "API-Key"},
        )
    if api_key_data.get("tenant_slug") != tenant_slug:
        raise HTTPException(
            status_code=403,
            detail="API key does not have access to this tenant",
        )
    enforce_api_key_row_scopes(api_key_data, request)
    return True
