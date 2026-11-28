"""Applying the standing CI recording policy — PFX-9.6 (#7324).

:func:`run_recording` takes one recorded pact (the pact ``apiome pact record`` generated from a
capture session) and the test result, reads the policy of the session's mocked version and
consumer, compares the pact with the consumer's previous one (the PFX-9.2 diff) and then:

* **skips** it — the tests failed and the policy publishes only when they pass;
* **holds** it — it got looser and the policy holds looser pacts: the document is stored as the
  exact text that would have been published, so :func:`approve_held` publishes the very same pact;
* **publishes** it — through the same path as ``POST …/contracts/publish`` (webhooks, commit
  statuses, bi-directional comparisons, the consumer's declared surface) and, when it got looser,
  tells the provider's and the consumer's owner teams (PFX-6.4 routing).

The run's outcome is kept on the setting for the page's *Last run* line. Every outcome comes with
a sentence saying why.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Sequence

from .bidirectional_store import compare_published_pacts
from .config import settings
from .consumer_contract_store import ConsumerActor
from .pact_broker_routes import _publish_result
from .pact_commit_status_store import post_publish_statuses
from .pact_consumer_sync import refresh_consumer_contracts
from .pact_contract_import import pact_provider_name
from .pact_generate_diff import diff_pacts
from .pact_generate_spec import SpecView
from .pact_generate_store import spec_document
from .pact_owner_routing import notify_looser_pact
from .pact_publication import PactPublicationError, PactToStore, prepare_pact
from .pact_publication_store import get_latest_pact, publish_pacts
from .pact_recording import (
    OUTCOME_HELD,
    OUTCOME_PUBLISHED,
    change_label,
    decide,
)
from .pact_recording_store import (
    claim_held,
    hold_pact,
    policy_of,
    read_held,
    read_setting,
    record_run,
    release_claim,
    session_mock,
)
from .pact_webhook_events import fire_publish_events
from .pacticipant import PacticipantValidationError

__all__ = [
    "CODE_PROVIDER_MISSING",
    "RecordingError",
    "approve_held",
    "held_detail",
    "pact_text",
    "publish_document",
    "run_recording",
]

#: The recorded pact names no provider.
CODE_PROVIDER_MISSING = "pact-record-provider-missing"


class RecordingError(ValueError):
    """A recorded pact that cannot be handled (422).

    Attributes:
        code: A stable error code.
        pointer: Where in the request body the problem is.
    """

    def __init__(self, code: str, message: str, pointer: Optional[str] = None) -> None:
        super().__init__(message)
        self.code = code
        self.pointer = pointer


def pact_text(document: Dict[str, Any]) -> str:
    """The document as it is published and held: indented JSON, as ``apiome pact record`` writes it.

    Args:
        document: The Pact document.

    Returns:
        UTF-8 JSON text ending in a newline.
    """
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def publish_document(
    db: Any,
    tenant_id: str,
    tenant_slug: str,
    base: str,
    *,
    consumer: str,
    consumer_version: str,
    pact: PactToStore,
    branch: Optional[str],
    tags: Sequence[str],
    build_url: Optional[str],
    actor: ConsumerActor,
) -> Dict[str, Any]:
    """Publish one pact exactly as ``POST …/contracts/publish`` does, follow-ups included.

    Returns:
        The publish result, shaped as the publish route answers it.

    Raises:
        PactPublicationError / PacticipantValidationError: the publish was refused (409 for a
            consumer version that already has a different pact, …).
    """
    outcome = publish_pacts(
        db,
        tenant_id,
        consumer_name=consumer,
        version_number=consumer_version,
        pacts=[pact],
        actor=actor,
        branch=branch,
        tags=list(tags) or None,
        build_url=build_url,
        allow_modification=settings.pact_allow_contract_modification,
    )
    fire_publish_events(db, tenant_id, base, outcome)
    post_publish_statuses(db, tenant_id, base, outcome)
    comparisons = compare_published_pacts(db, tenant_id, outcome, actor=actor, base=base)
    consumer_contracts = refresh_consumer_contracts(db, tenant_id, tenant_slug, outcome, actor=actor)
    return _publish_result(base, outcome, comparisons, consumer_contracts)


def _previous(db: Any, tenant_id: str, provider: str, consumer: str, pact: Dict[str, Any], version_id: str) -> Any:
    """The diff against the consumer's latest published pact, or ``(None, None)`` without one."""
    try:
        record = get_latest_pact(db, tenant_id, provider, consumer)
    except (PacticipantValidationError, PactPublicationError):
        return None, None
    document, _reason = spec_document(db, tenant_id, version_id)
    changes = diff_pacts(pact, record.content, SpecView(document))
    return changes, record.consumer_version


def _counts(changes: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """How many interactions and fields the pact dropped (for the owners' sentence)."""
    if not changes:
        return {"interactions": 0, "fields": 0}
    fields = sum(len(item.get("fields_removed") or []) for item in changes.get("changed") or [])
    return {"interactions": len(changes.get("removed") or []), "fields": fields}


def run_recording(
    db: Any,
    tenant_id: str,
    tenant_slug: str,
    base: str,
    *,
    session_id: str,
    pact: Dict[str, Any],
    tests_passed: bool,
    test_exit_code: Optional[int],
    branch: Optional[str],
    tags: Sequence[str],
    build_url: Optional[str],
    actor: ConsumerActor,
) -> Dict[str, Any]:
    """Apply the policy of a capture session's mock and consumer to the pact recorded from it.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        tenant_slug: Its slug (the consumer-surface refresh needs it).
        base: The broker base URL, for links.
        session_id: The capture session the pact was generated from; it names the mock, the
            consumer and the consumer version.
        pact: The generated Pact document.
        tests_passed: Whether the wrapped tests passed.
        test_exit_code: Their exit code, for the sentence.
        branch: The consumer build's branch.
        tags: Tags for the consumer version.
        build_url: The CI build.
        actor: Who is recording (usually a CI key).

    Returns:
        ``outcome`` (published / held / skipped), ``reason``, ``looser``, ``change`` (first /
        unchanged / changed / looser), ``changes`` (the diff, or ``None`` without a previous pact),
        ``previous_consumer_version``, ``setting``, ``held`` (the held pact, or ``None``),
        ``publish`` (the publish result, or ``None``) and ``notified`` (owner-routing outcomes per
        role, or ``None``).

    Raises:
        CaptureNotFoundError: the session is unknown, another workspace's or expired.
        RecordingError: the pact names no provider.
        PactPublicationError / PacticipantValidationError: the pact is invalid, names another
            consumer, or its publish was refused.
    """
    session, mock = session_mock(db.execute_query, tenant_id, session_id)
    consumer = str(session["consumer"])
    consumer_version = str(session["consumer_version"])
    provider = pact_provider_name(pact)
    if not provider:
        raise RecordingError(
            CODE_PROVIDER_MISSING, "The pact names no provider (provider.name).", "/pact/provider/name"
        )
    content = pact_text(pact)
    prepared = prepare_pact(
        content.encode("utf-8"), consumer_name=consumer, provider_name=provider, max_bytes=settings.pact_max_bytes
    )
    setting = read_setting(db.execute_query, tenant_id, mock, consumer)
    changes, previous_version = _previous(db, tenant_id, provider, consumer, pact, mock.version_id)
    looser = bool(changes and changes.get("looser"))
    decision = decide(policy_of(setting), tests_passed=tests_passed, looser=looser, test_exit_code=test_exit_code)
    answer: Dict[str, Any] = {
        "outcome": decision.outcome,
        "reason": decision.reason,
        "looser": looser,
        "change": change_label(changes),
        "changes": changes,
        "previous_consumer_version": previous_version,
        "consumer": consumer,
        "consumer_version": consumer_version,
        "provider": provider,
        "sha": prepared.sha,
        "interactions": prepared.interaction_count,
        "setting": {key: setting[key] for key in ("publish_when", "if_looser", "saved")},
        "held": None,
        "publish": None,
        "notified": None,
    }
    if decision.outcome == OUTCOME_HELD:
        answer["held"] = hold_pact(
            db,
            tenant_id,
            mock,
            consumer=consumer,
            provider=provider,
            consumer_version=consumer_version,
            branch=branch,
            tags=tags,
            build_url=build_url,
            content=content,
            sha=prepared.sha,
            interaction_count=prepared.interaction_count,
            changes=changes or {},
            previous_consumer_version=previous_version,
            actor=actor,
        )
    elif decision.outcome == OUTCOME_PUBLISHED:
        answer["publish"] = publish_document(
            db,
            tenant_id,
            tenant_slug,
            base,
            consumer=consumer,
            consumer_version=consumer_version,
            pact=prepared,
            branch=branch,
            tags=tags,
            build_url=build_url,
            actor=actor,
        )
        if decision.notify:
            answer["notified"] = notify_looser_pact(
                db,
                tenant_id,
                consumer=consumer,
                provider=provider,
                consumer_version=consumer_version,
                previous_consumer_version=previous_version,
                dropped=_counts(changes),
                sha=prepared.sha,
            )
    record_run(
        db,
        tenant_id,
        mock,
        consumer,
        {
            "outcome": decision.outcome,
            "reason": decision.reason,
            "consumer_version": consumer_version,
            "branch": branch,
            "provider": provider,
            "interactions": prepared.interaction_count,
            "change": answer["change"],
            "tests_passed": tests_passed,
            "held_id": answer["held"]["id"] if answer["held"] else None,
        },
    )
    return answer


def approve_held(
    db: Any, tenant_id: str, tenant_slug: str, base: str, held_id: str, *, actor: ConsumerActor
) -> Dict[str, Any]:
    """Publish a held pact — exactly the document that was held — for its consumer version.

    The pact is marked published first, so a second approval is refused (409); when the publish is
    refused it goes back on hold, so it is never lost.

    Returns:
        ``held`` (as stored now, without content) and ``publish`` (the publish result).

    Raises:
        HeldPactError: unknown, or already decided.
        PactPublicationError / PacticipantValidationError: the publish was refused (the pact is held
            again).
    """
    held = claim_held(db, tenant_id, held_id, actor=actor)
    try:
        prepared = prepare_pact(
            held["content"].encode("utf-8"),
            consumer_name=held["consumer"],
            provider_name=held["provider"],
            max_bytes=settings.pact_max_bytes,
        )
        if prepared.sha != held["sha"]:  # pragma: no cover - the text is stored unchanged
            raise PactPublicationError("pact-invalid", "The held pact no longer matches what was held.")
        result = publish_document(
            db,
            tenant_id,
            tenant_slug,
            base,
            consumer=held["consumer"],
            consumer_version=held["consumer_version"],
            pact=prepared,
            branch=held["branch"],
            tags=held["tags"],
            build_url=held["build_url"],
            actor=actor,
        )
    except Exception:
        release_claim(db, tenant_id, held_id)
        raise
    stored = read_held(db.execute_query, tenant_id, held_id)
    stored.pop("content", None)
    return {"held": stored, "publish": result}


def held_detail(db: Any, tenant_id: str, held_id: str) -> Dict[str, Any]:
    """One held pact with its document parsed (``pact``) for the review dialog.

    Raises:
        HeldPactError: unknown.
    """
    held = read_held(db.execute_query, tenant_id, held_id)
    content = held.pop("content")
    held["pact"] = json.loads(content)
    return held
