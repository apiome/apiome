"""Telling people and systems what a contract run found — SCT-7.3 (#7414).

Every run that finishes raises events in the ``contract_event`` outbox
(:mod:`app.contract_run_store`): ``contract.run.completed`` always, and ``contract.verdict.changed``
when the verdict differs from the previous run's for the same policy target. This module reads the
outbox on the contract automation tick:

* **Push webhooks** get both events on the workspace's existing subscriptions
  (:func:`app.push_webhook_fanout.enqueue_event`): signed, retried and dead-lettered like any other.
* **The owner team** hears about a *changed* verdict only: an inbox row per member, the team's chat
  post, and an email to each member when the server can send mail. A run whose verdict did not change
  notifies nobody.

**Who the owner is** (:func:`resolve_contract_owner`): the contract's own team; else the confirmed
owner of its consumer; else the confirmed owner of its project; else nobody, and the change goes to
the **Unowned findings** report under the contract (and to the workspace's catch-all team).
The person who started the run is not told about it.

The notification is an ``owner_verification_drift`` one, like a failed Pact verification, so the
preferences a person already set apply. It is not throttled: the outbox already holds only changes,
and dropping one would leave a team believing the previous verdict.

**Delivery is at least once.** An event is claimed for :data:`CLAIM_SECONDS` and marked handled at the
end, so one whose worker stopped is taken again, at most :data:`MAX_ATTEMPTS` times. A webhook receiver
can drop a repeat by the payload's ``eventId``.

Payloads carry names, ids, finding codes and counts — never a request, a response or a credential.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote

from . import mailer
from .catalog_drift_email import EmailMessage, absolute_link, user_emails
from .contract_case_schema import case_schema, schema_label
from .contract_run_store import VERDICT_CHANGED
from .contract_store import ContractNotFoundError, read_contract
from .owner_routing import (
    KIND_CONTRACT,
    TYPE_OWNER_VERIFICATION_DRIFT,
    OwnerFinding,
    OwnerRecipients,
    owner_recipients,
    route_contract_finding,
    team_recipients,
)
from .push_webhook_fanout import enqueue_event

__all__ = [
    "CLAIM_SECONDS",
    "MAX_ATTEMPTS",
    "MAX_FAILING_CASES",
    "SOURCE_CONSUMER",
    "SOURCE_CONTRACT",
    "SOURCE_PROJECT",
    "change_email",
    "change_summary",
    "event_payload",
    "handle_event",
    "process_contract_events",
    "resolve_contract_owner",
]

log = logging.getLogger(__name__)

#: How long a claimed event is left to its worker before another may take it.
CLAIM_SECONDS = 600
#: An event is given up after this many claims.
MAX_ATTEMPTS = 5
#: Failing cases named in a notification or payload; ``counts.failed`` always has them all.
MAX_FAILING_CASES = 10
#: Schemas named in the one-sentence summary.
MAX_SUMMARY_SCHEMAS = 3
#: Emails for one event stop after this many failed sends in a row (the mail provider is down).
_MAX_MAIL_FAILURES = 3

#: Where the owner was found (``ownerSource``).
SOURCE_CONTRACT = "contract"
SOURCE_CONSUMER = "consumer"
SOURCE_PROJECT = "project"

#: How each verdict reads in a sentence.
_NOW = {"passed": "passes", "failed": "fails", "unchecked": "could not be fully checked"}
_BEFORE = {"passed": "passed", "failed": "failed", "unchecked": "could not be fully checked"}

Json = Dict[str, Any]


# ------------------------------------------------------------------------------------ the owner


def resolve_contract_owner(
    db: Any, tenant_id: str, contract: Mapping[str, Any], *, exclude: Sequence[Optional[str]] = ()
) -> Tuple[Optional[str], Optional[OwnerRecipients]]:
    """Find the team that hears about a contract.

    Args:
        db: Database handle.
        tenant_id: The contract's tenant.
        contract: The contract (:func:`app.contract_store.read_contract`).
        exclude: User ids not to tell (the person who started the run).

    Returns:
        ``(source, team)``: the first of the contract's own team, its consumer's confirmed owner and
        its project's confirmed owner; ``(None, None)`` when nobody owns it. A deleted team, consumer
        or project is passed over.
    """
    team, consumer, project = contract.get("owner_team"), contract.get("consumer"), contract.get("project")
    if team and not team.get("deleted"):
        owner = team_recipients(db, tenant_id, team["id"], exclude=exclude)
        if owner is not None:
            return SOURCE_CONTRACT, owner
    for source, entity in ((SOURCE_CONSUMER, consumer), (SOURCE_PROJECT, project)):
        if entity and not entity.get("deleted"):
            owner = owner_recipients(db, tenant_id, source, entity["id"], exclude=exclude)
            if owner is not None:
                return source, owner
    return None, None


# ------------------------------------------------------------------------------------ content


def _run_link(slug: str, number: Any) -> str:
    """The run's page in the app, as a relative link."""
    return f"/ade/dashboard/contracts/runs/{quote(slug, safe='')}/{number}"


def event_payload(
    event: Mapping[str, Any],
    contract: Mapping[str, Any],
    failing: Sequence[Mapping[str, Any]],
    *,
    base_url: Optional[str] = None,
) -> Json:
    """The body of a push webhook.

    Args:
        event: The outbox row (``id``, ``event_type``, ``created_at``, ``payload``).
        contract: The contract.
        failing: The first failing cases, ``{name, schema, code}``.
        base_url: The public app address; defaults to the setting.

    Returns:
        A JSON-serializable body. ``contract.verdict.changed`` adds ``previous``.
    """
    data = event["payload"]
    project = contract["project"]
    created = event.get("created_at")
    body: Json = {
        "event": event["event_type"],
        "eventId": str(event["id"]),
        "occurredAt": created.isoformat() if hasattr(created, "isoformat") else created,
        "contract": {"id": contract["id"], "slug": contract["slug"], "name": contract["name"]},
        "project": {"id": project["id"], "slug": project.get("slug"), "name": project.get("name")},
        "version": {"id": data.get("version_id"), "label": data.get("version_label")},
        "run": {
            "number": data.get("run"),
            "revision": data.get("revision"),
            "trigger": data.get("trigger"),
            "verdict": data.get("verdict"),
            "counts": data.get("counts") or {},
            "policyTarget": data.get("policy_target"),
            "specSha256": data.get("spec_sha256"),
        },
        "failingCases": [dict(case) for case in failing],
        "link": absolute_link(_run_link(contract["slug"], data.get("run")), base_url),
    }
    if event["event_type"] == VERDICT_CHANGED:
        body["previous"] = {
            "run": data.get("previous_run"),
            "verdict": data.get("previous_verdict"),
            "versionLabel": data.get("previous_version_label"),
        }
    return body


def _failing_schemas(failing: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """The schemas of the failing schema cases, for the summary.

    Args:
        failing: The first failing cases.

    Returns:
        E.g. ``schema Order``, ``schemas Order, Pet``, or ``None`` when no schema case fails.
    """
    labels = [label for label in (schema_label(case.get("schema")) for case in failing) if label]
    names = list(dict.fromkeys(labels))
    if not names:
        return None
    shown, more = names[:MAX_SUMMARY_SCHEMAS], len(names) - MAX_SUMMARY_SCHEMAS
    return f"schema{'' if len(names) == 1 else 's'} {', '.join(shown)}{f' and {more} more' if more > 0 else ''}"


def change_summary(
    contract: Mapping[str, Any], data: Mapping[str, Any], failing: Sequence[Mapping[str, Any]] = ()
) -> str:
    """One sentence for the inbox, the chat post and the email subject.

    Args:
        contract: The contract.
        data: The outbox payload of a verdict change.
        failing: The first failing cases, ``{name, schema, code}``; the schemas they check are named.

    Returns:
        E.g. ``Mobile checkout now fails on Payments API 2.0.0 (2 failing cases; schema Order; it passed
        before)``.
    """
    project = contract["project"].get("name") or contract["project"].get("slug") or "its project"
    version = f" {data['version_label']}" if data.get("version_label") else ""
    verdict = str(data.get("verdict"))
    failed = int((data.get("counts") or {}).get("failed") or 0)
    details = [f"{failed} failing case{'' if failed == 1 else 's'}"] if verdict == "failed" else []
    schemas = _failing_schemas(failing)
    if schemas:
        details.append(schemas)
    previous = str(data.get("previous_verdict"))
    details.append(f"it {_BEFORE.get(previous, f'was {previous}')} before")
    return f"{contract['name']} now {_NOW.get(verdict, verdict)} on {project}{version} ({'; '.join(details)})"


def change_email(
    contract: Mapping[str, Any],
    data: Mapping[str, Any],
    failing: Sequence[Mapping[str, Any]],
    *,
    base_url: Optional[str] = None,
) -> EmailMessage:
    """The email about a changed verdict: the sentence, the version, the failing cases and the link.

    Args:
        contract: The contract.
        data: The outbox payload of the change.
        failing: The first failing cases, ``{name, schema, code}``.
        base_url: The public app address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body.
    """
    from html import escape

    summary = change_summary(contract, data, failing)
    link = absolute_link(_run_link(contract["slug"], data.get("run")), base_url)
    version = data.get("version_label") or "unknown"
    cases = []
    for case in failing:
        schema = schema_label(case.get("schema"))
        code = case.get("code")
        cases.append(f"{case['name']}{f' (schema {schema})' if schema else ''}{f' — {code}' if code else ''}")
    more = int((data.get("counts") or {}).get("failed") or 0) - len(cases)
    if cases and more > 0:
        cases.append(f"and {more} more")
    lines = [f"{summary}.", "", f"Version: {version}"]
    if cases:
        lines += ["", "Failing cases:", *(f"- {case}" for case in cases)]
    lines += ["", f"See the run: {link}"]
    items = "".join(f"<li>{escape(case)}</li>" for case in cases)
    html = (
        f"<p>{escape(summary)}.</p><p>Version: {escape(str(version))}</p>"
        + (f"<p>Failing cases:</p><ul>{items}</ul>" if items else "")
        + f'<p><a href="{escape(link)}">See the run</a></p>'
    )
    # A name never breaks the subject line.
    subject = " ".join(f"[Apiome] {summary}".split())
    return EmailMessage(subject=subject, text="\n".join(lines), html=html)


# ------------------------------------------------------------------------------------ handling


_FAILING_SQL = """
SELECT name, entry->'findings' AS findings,
       jsonb_build_object('kind', entry->'kind', 'target', entry->'target') AS about
FROM apiome.contract_run_case
WHERE tenant_id = %s::uuid AND run_id = %s::uuid AND verdict = 'failed'
ORDER BY position LIMIT %s
"""


def _failing_cases(db: Any, event: Mapping[str, Any]) -> List[Json]:
    """The run's first failing cases: ``{name, schema, code}``, the code of the first error that counts.

    ``schema`` is ``{name, pointer}`` for a schema case (SCT-9.11) and ``None`` for any other.
    """
    if not event.get("run_id"):
        return []
    out: List[Json] = []
    for row in db.execute_query(_FAILING_SQL, (event["tenant_id"], event["run_id"], MAX_FAILING_CASES)) or []:
        findings, about = (json.loads(v) if isinstance(v, str) else v for v in (row["findings"], row.get("about")))
        errors = [f for f in findings or [] if f.get("severity") == "error" and f.get("ignored") is None]
        code = errors[0].get("code") if errors else None
        out.append({"name": row["name"], "schema": case_schema(about), "code": code})
    return out


def _notify_owner(
    db: Any,
    event: Mapping[str, Any],
    contract: Mapping[str, Any],
    failing: Sequence[Mapping[str, Any]],
) -> Optional[OwnerRecipients]:
    """Route a verdict change to the contract's owner, or to Unowned findings; returns the owner."""
    tenant_id, data = event["tenant_id"], event["payload"]
    actor_id = event.get("actor_id")
    source, owner = resolve_contract_owner(db, tenant_id, contract, exclude=[actor_id])
    outcome = route_contract_finding(
        db,
        OwnerFinding(
            tenant_id=tenant_id,
            entity_kind=KIND_CONTRACT,
            entity_id=contract["id"],
            finding_type=TYPE_OWNER_VERIFICATION_DRIFT,
            summary=change_summary(contract, data, failing),
            link=_run_link(contract["slug"], data.get("run")),
            finding_id=event.get("run_id"),
            entity_name=contract["name"],
            details={
                "kind": "contract-verdict-changed",
                "contract": contract["slug"],
                "ownerSource": source,
                "run": data.get("run"),
                "verdict": data.get("verdict"),
                "previousVerdict": data.get("previous_verdict"),
                "versionLabel": data.get("version_label"),
                "policyTarget": data.get("policy_target"),
                "failingCases": [dict(case) for case in failing],
            },
            actor_id=actor_id,
            throttled=False,
        ),
        owner,
    )
    log.info("contract %s changed verdict: owner routing %s", contract["id"], outcome.status)
    return owner


def _email_owner(
    db: Any,
    owner: OwnerRecipients,
    message: EmailMessage,
    send: Optional[Callable[..., bool]],
) -> int:
    """Email the owner team's members; never raises. Returns how many were accepted."""
    if send is None:
        if not mailer.is_configured():
            return 0
        send = mailer.send_email
    sent = failures = 0
    try:
        for address in user_emails(db, owner.user_ids):
            if send(address, message.subject, message.text, message.html):
                sent, failures = sent + 1, 0
                continue
            failures += 1
            if failures >= _MAX_MAIL_FAILURES:
                break
    except Exception:  # noqa: BLE001 - email is the last channel and never repeats the others
        log.warning("contract events: could not email team %s", owner.team.id, exc_info=True)
    return sent


def handle_event(db: Any, event: Mapping[str, Any], *, send: Optional[Callable[..., bool]] = None) -> bool:
    """Tell the owner (a changed verdict only) and the push webhooks about one event.

    Args:
        db: Database handle.
        event: The outbox row: ``id``, ``tenant_id``, ``contract_id``, ``run_id``, ``actor_id``,
            ``event_type``, ``payload``, ``created_at``.
        send: The email sender (tests); defaults to the server's mailer.

    Returns:
        Whether anything was announced; a contract deleted since is not.

    Raises:
        Exception: When the event could not be read or routed; nothing was queued yet.
    """
    try:
        contract = read_contract(db.execute_query, event["tenant_id"], contract_id=event["contract_id"])
    except ContractNotFoundError:
        return False
    failing = _failing_cases(db, event)
    body = event_payload(event, contract, failing)
    changed = event["event_type"] == VERDICT_CHANGED
    owner = _notify_owner(db, event, contract, failing) if changed else None
    enqueue_event(
        db,
        tenant_id=event["tenant_id"],
        event_type=event["event_type"],
        payload=body,
        log_label="contract-event",
    )
    if owner is not None:
        _email_owner(db, owner, change_email(contract, event["payload"], failing), send)
    return True


# ------------------------------------------------------------------------------------ the outbox


_CLAIM_SQL = """
UPDATE apiome.contract_event e
SET claimed_at = CURRENT_TIMESTAMP, attempts = e.attempts + 1
WHERE e.id = (
    SELECT id FROM apiome.contract_event
    WHERE delivered_at IS NULL AND attempts < %s
      AND (claimed_at IS NULL OR claimed_at < CURRENT_TIMESTAMP - make_interval(secs => %s))
    ORDER BY created_at, (event_type = 'contract.run.completed') DESC, id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING e.id::text AS id, e.tenant_id::text AS tenant_id, e.contract_id::text AS contract_id,
          e.run_id::text AS run_id, e.event_type, e.payload, e.created_at,
          (SELECT r.actor_id::text FROM apiome.contract_run r
           WHERE r.id = e.run_id AND r.tenant_id = e.tenant_id) AS actor_id
"""

_DELIVERED_SQL = """
UPDATE apiome.contract_event SET delivered_at = CURRENT_TIMESTAMP WHERE id = %s::uuid AND tenant_id = %s::uuid
RETURNING id
"""


def process_contract_events(db: Any, *, limit: int = 100, send: Optional[Callable[..., bool]] = None) -> int:
    """Handle waiting events, oldest first, one at a time. Never raises.

    Args:
        db: The sweep's database handle.
        limit: Events taken per call (the rest wait for the next tick).
        send: The email sender (tests); defaults to the server's mailer.

    Returns:
        How many events were handled.
    """
    handled = 0
    for _ in range(max(1, int(limit))):
        try:
            rows = db.execute_query(_CLAIM_SQL, (MAX_ATTEMPTS, CLAIM_SECONDS))
        except Exception:  # noqa: BLE001 - the next tick retries
            log.exception("contract events: claim failed")
            break
        if not rows:
            break
        event = dict(rows[0])
        if isinstance(event["payload"], str):
            event["payload"] = json.loads(event["payload"])
        try:
            handle_event(db, event, send=send)
            db.execute_query(_DELIVERED_SQL, (event["id"], event["tenant_id"]))
            handled += 1
        except Exception:  # noqa: BLE001 - the claim runs out and the event is tried again
            log.exception("contract events: event %s was not handled", event["id"])
    return handled
