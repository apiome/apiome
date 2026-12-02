"""Deploy-gating verdict — CTG-4.5 (#4502).

A CD pipeline asks one question — *can I promote this API version?* — and until now the answer
lived in five places: the GOV lint grade on the revision, the CTG-3.1 breaking classification of
the publish, the CTG-4.2 per-consumer verdicts, and the CTG-4.4 freshness of the last provider
verification. GVM-1.3 (#5856) adds a fifth, ``maturity``: the revision's ladder level against
``minMaturityLevel``; PFX-7.2 adds ``pacts`` and SCT-7.2 (#7413) ``contract-tests``, the saved
contracts' latest runs. Every team that wanted a gate wrote its own multi-call script, and every one of them
decided the combination rules differently.

This module is those rules, as a pure function. It knows nothing about the database, HTTP, or where
a signal came from: it takes facts that have already been read and turns them into a status.

Three decisions shape the whole thing.

**Partial inputs are the normal case, not an error.** The four signals land at different times, in
different tenants, for different projects. A signal with nothing behind it reports
:data:`STATUS_NOT_CONFIGURED` and is *excluded* from the verdict rather than failing it — otherwise
the endpoint could not ship before all four sources existed everywhere, which is exactly what the
ticket asks for. A signal that exists but could not be read reports :data:`STATUS_UNKNOWN`, which is
also excluded but counted separately, because "nobody set this up" and "this is set up and I could
not read it" are different facts and a strict pipeline may want to treat them differently.

**Thresholds are two-rung, not an on/off switch.** Each signal carries a *warn* threshold and a
*fail* threshold, either of which may be ``None`` to disable that rung. That is what lets one
vocabulary (``pass``/``warn``/``fail``) come out of four very different measurements without a
per-signal "action" dial, and it is what makes a tenant's configuration legible: "warn below B, fail
below D" says the whole policy in five words.

**The default policy has teeth.** Every other policy surface in the platform defaults to advisory,
because those gates hang off flows that already existed (publish, import) and a blocking default
would break people who never asked for one. Nothing hangs off this one: the endpoint is only reached
by a caller who chose to ask, it always answers ``200``, and it refuses nothing. So the default
fails on a breaking change and on a broken consumer, warns on a mediocre lint grade and on stale
verification, and a tenant that disagrees moves the bar.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from .consumer_impact import ConsumerImpactReport
from .contract_tests_state import (
    STATE_CHECKING,
    STATE_FAILED,
    STATE_NOT_RUN,
    STATE_PASSED,
    STATE_UNCHECKED,
    STATES,
    BoundContracts,
)
from .maturity_gate import MaturityJudgement, is_level_key
from .pact_matrix import Verdict as PactVerdict

__all__ = [
    "BREAKING_SEVERITIES",
    "DEFAULT_THRESHOLDS",
    "DEPLOY_GATE_POLICY_SCHEMA_VERSION",
    "DEPLOY_GATE_SCHEMA_VERSION",
    "GATE_SIGNALS",
    "GATE_STATUSES",
    "LINT_GRADES",
    "POLICY_SOURCES",
    "POLICY_SOURCE_DEFAULT",
    "POLICY_SOURCE_PROJECT",
    "POLICY_SOURCE_TENANT",
    "SIGNAL_BREAKING",
    "SIGNAL_CONSUMERS",
    "SIGNAL_CONTRACT_TESTS",
    "DEPRECATED_SIGNAL_ALIASES",
    "SIGNAL_CONTRACTS_DEPRECATED",
    "SIGNAL_LINT",
    "SIGNAL_MATURITY",
    "SIGNAL_PACTS",
    "SIGNAL_VERIFICATION",
    "STATUS_FAIL",
    "STATUS_NOT_CONFIGURED",
    "STATUS_PASS",
    "STATUS_UNKNOWN",
    "STATUS_WARN",
    "BreakingThresholds",
    "ConsumerThresholds",
    "PactThresholds",
    "DeployGatePolicyOut",
    "DeployGateReport",
    "DeployGateThresholds",
    "GateSignal",
    "GateThresholdError",
    "LintThresholds",
    "MaturityThresholds",
    "VerificationThresholds",
    "build_gate_report",
    "canonical_thresholds_body",
    "contract_tests_message",
    "evaluate_breaking",
    "evaluate_consumers",
    "evaluate_contract_tests",
    "deprecated_signal_aliases",
    "evaluate_pacts",
    "threshold_deprecations",
    "evaluate_lint",
    "evaluate_maturity",
    "evaluate_verification",
    "gate_summary",
    "overall_status",
    "status_counts",
    "thresholds_content_fingerprint",
    "thresholds_from_body",
    "unavailable_signal",
]

#: Stable identity of the gate response body.
DEPLOY_GATE_SCHEMA_VERSION = "ctg.gate.v1"

#: Stable identity of the stored threshold body.
DEPLOY_GATE_POLICY_SCHEMA_VERSION = "ctg.gate-policy.v1"

# -------------------------------------------------------------------------------------------
# Vocabulary
# -------------------------------------------------------------------------------------------

SIGNAL_LINT = "lint"
SIGNAL_BREAKING = "breaking"
SIGNAL_CONSUMERS = "consumers"
SIGNAL_VERIFICATION = "verification"
SIGNAL_MATURITY = "maturity"
#: The Pact ``can-i-deploy`` verdict (PFX-7.2). Called ``contracts`` until SCT-1.1 (#7374).
SIGNAL_PACTS = "pacts"
#: The old name of :data:`SIGNAL_PACTS`. Still reported (as a deprecated copy) and still accepted
#: as a threshold key for one release, then removed. "Contracts" now names the spec payload
#: contract-testing feature, so the Pact signal may not keep the name.
SIGNAL_CONTRACTS_DEPRECATED = "contracts"
#: The saved contracts bound to the version (SCT-7.2, #7413). Neither the Pact verdict above nor the
#: check suite's ``contract`` component, which is the ECA runner's suite against a live deployment.
SIGNAL_CONTRACT_TESTS = "contract-tests"

#: The signals, in the order they are reported. Fixed so a diff of two gate responses lines up;
#: ``maturity`` (GVM-1.3), ``pacts`` (PFX-7.2) and ``contract-tests`` (SCT-7.2) are appended so
#: existing positions do not move.
GATE_SIGNALS: Tuple[str, ...] = (
    SIGNAL_LINT,
    SIGNAL_BREAKING,
    SIGNAL_CONSUMERS,
    SIGNAL_VERIFICATION,
    SIGNAL_MATURITY,
    SIGNAL_PACTS,
    SIGNAL_CONTRACT_TESTS,
)

#: Deprecated signal name → the signal that replaced it. Each one is reported as a copy of its
#: replacement (marked ``deprecated``, never part of the verdict) for one release.
DEPRECATED_SIGNAL_ALIASES: Dict[str, str] = {SIGNAL_CONTRACTS_DEPRECATED: SIGNAL_PACTS}

STATUS_PASS = "pass"
STATUS_WARN = "warn"
STATUS_FAIL = "fail"
#: Nothing has produced this signal for this project yet — excluded from the verdict.
STATUS_NOT_CONFIGURED = "not_configured"
#: The signal exists but could not be read or judged — excluded from the verdict, counted apart.
STATUS_UNKNOWN = "unknown"

GATE_STATUSES: Tuple[str, ...] = (
    STATUS_PASS,
    STATUS_WARN,
    STATUS_FAIL,
    STATUS_NOT_CONFIGURED,
    STATUS_UNKNOWN,
)

#: Only these three take part in the overall verdict; the other two are reported and skipped.
_VERDICT_RANK: Dict[str, int] = {STATUS_PASS: 0, STATUS_WARN: 1, STATUS_FAIL: 2}

#: Letter grades from :mod:`app.schema_lint`, best first.
LINT_GRADES: Tuple[str, ...] = ("A", "B", "C", "D", "F")
_GRADE_RANK: Dict[str, int] = {grade: index for index, grade in enumerate(reversed(LINT_GRADES))}

#: Change severities from :mod:`app.change_taxonomy`, least severe first.
BREAKING_SEVERITIES: Tuple[str, ...] = ("docs-only", "non-breaking", "breaking")
_SEVERITY_RANK: Dict[str, int] = {
    severity: index for index, severity in enumerate(BREAKING_SEVERITIES)
}

POLICY_SOURCE_DEFAULT = "default"
POLICY_SOURCE_TENANT = "tenant"
POLICY_SOURCE_PROJECT = "project"
POLICY_SOURCES: Tuple[str, ...] = (
    POLICY_SOURCE_DEFAULT,
    POLICY_SOURCE_TENANT,
    POLICY_SOURCE_PROJECT,
)

# Stable machine-readable reasons. A caller branches on these; the human `detail` may be reworded.
REASON_LINT_NOT_CAPTURED = "lint-not-captured"
REASON_LINT_GRADE_UNRECOGNISED = "lint-grade-unrecognised"
REASON_LINT_BELOW_FAIL = "lint-grade-below-fail-threshold"
REASON_LINT_BELOW_WARN = "lint-grade-below-warn-threshold"
REASON_LINT_OK = "lint-grade-meets-thresholds"

REASON_BREAKING_NOT_CLASSIFIED = "breaking-not-classified"
REASON_BREAKING_CLASSIFICATION_FAILED = "breaking-classification-failed"
REASON_BREAKING_INITIAL_PUBLICATION = "breaking-initial-publication"
REASON_BREAKING_PRESENT = "breaking-changes-present"
REASON_BREAKING_WARN = "breaking-changes-warn-threshold"
REASON_BREAKING_NONE = "breaking-none"

REASON_CONSUMERS_NONE_REGISTERED = "consumers-none-registered"
REASON_CONSUMERS_NO_CHANGELOG = "consumers-no-changelog"
REASON_CONSUMERS_FORBIDDEN = "consumers-forbidden"
REASON_CONSUMERS_BREAKING = "consumers-breaking"
REASON_CONSUMERS_AFFECTED = "consumers-affected"
REASON_CONSUMERS_UNAFFECTED = "consumers-unaffected"

REASON_VERIFICATION_NEVER_RUN = "verification-never-run"
REASON_VERIFICATION_NEVER_SUCCEEDED = "verification-never-succeeded"
REASON_VERIFICATION_UNHEALTHY = "verification-last-run-unhealthy"
REASON_VERIFICATION_STALE_FAIL = "verification-stale-fail-threshold"
REASON_VERIFICATION_STALE_WARN = "verification-stale-warn-threshold"
REASON_VERIFICATION_FRESH = "verification-fresh"
#: The verification would pass, but its suite left operations out by design (a streaming gRPC
#: method, a GraphQL subscription): the evidence is partial, so the signal warns (XPC-3.2).
REASON_VERIFICATION_PARTIAL = "verification-partial"

REASON_PACTS_NOT_BOUND = "pacts-no-pacticipant"
REASON_PACTS_VERSION_NOT_RECORDED = "pacts-version-not-recorded"
REASON_PACTS_NO_INTEGRATIONS = "pacts-no-integrations"
REASON_PACTS_FORBIDDEN = "pacts-forbidden"
REASON_PACTS_DEPLOYABLE = "pacts-deployable"
REASON_PACTS_UNVERIFIED_PROVIDER = "pacts-provider-contract-unverified"
REASON_PACTS_NOT_DEPLOYABLE = "pacts-not-deployable"
REASON_PACTS_PENDING_RESULTS = "pacts-verification-pending"

REASON_CONTRACT_TESTS_NONE_BOUND = "contract-tests-none-bound"
REASON_CONTRACT_TESTS_FORBIDDEN = "contract-tests-forbidden"
#: The version's document cannot be checked, so no run can answer for it.
REASON_CONTRACT_TESTS_UNREADABLE = "contract-tests-version-unreadable"
REASON_CONTRACT_TESTS_FAILED = "contract-tests-failed"
REASON_CONTRACT_TESTS_PENDING = "contract-tests-pending"
REASON_CONTRACT_TESTS_NOT_RUN = "contract-tests-not-run"
#: No contract fails, and at least one run ended ``unchecked``.
REASON_CONTRACT_TESTS_UNCHECKED = "contract-tests-unchecked"
REASON_CONTRACT_TESTS_PASSED = "contract-tests-passed"

#: How many contracts a ``contract-tests`` detail line names; the data lists more.
_MAX_NAMED_CONTRACTS = 5

#: The ``pacts-*`` reasons under the names they had before SCT-1.1 (#7374). The deprecated
#: ``contracts`` signal entry carries these, so a pipeline that branches on the old signal *and*
#: its old reasons keeps working for the one release the alias lives.
_LEGACY_PACTS_PREFIX = "pacts-"
_LEGACY_CONTRACTS_PREFIX = "contracts-"

#: Appended to every "could not read this signal" detail by the service.
REASON_SIGNAL_UNAVAILABLE = "signal-unavailable"

#: Verification outcomes that mean the deployment did not agree with its contract.
_UNHEALTHY_RUN_STATUSES: Tuple[str, ...] = ("failed", "errored")


class GateThresholdError(ValueError):
    """A submitted threshold body is not valid.

    Attributes:
        errors: One message per problem, so a caller fixes everything in one round trip rather
            than discovering the next mistake after correcting the first.
    """

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


class _CamelModel(BaseModel):
    """Base for every wire model here: camelCase out, either spelling in."""

    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, extra="forbid"
    )


# -------------------------------------------------------------------------------------------
# Thresholds
# -------------------------------------------------------------------------------------------


class LintThresholds(_CamelModel):
    """Where the bar sits for the GOV lint grade stored on the revision.

    Attributes:
        warn_below_grade: Warn when the grade is worse than this letter; ``None`` disables the rung.
        fail_below_grade: Fail when the grade is worse than this letter; ``None`` disables the rung.
    """

    warn_below_grade: Optional[str] = Field(
        default="B", description="Warn below this letter grade (`null` disables the rung)."
    )
    fail_below_grade: Optional[str] = Field(
        default="D", description="Fail below this letter grade (`null` disables the rung)."
    )


class BreakingThresholds(_CamelModel):
    """Where the bar sits for the CTG-3.1 breaking classification of the publish.

    Attributes:
        warn_at_severity: Warn when the worst change is at least this severe; ``None`` disables it.
        fail_at_severity: Fail when the worst change is at least this severe; ``None`` disables it.
    """

    warn_at_severity: Optional[str] = Field(
        default=None,
        description=(
            "Warn when the worst classified change is at least this severe "
            "(`docs-only` | `non-breaking` | `breaking`; `null` disables the rung)."
        ),
    )
    fail_at_severity: Optional[str] = Field(
        default="breaking",
        description=(
            "Fail when the worst classified change is at least this severe "
            "(`null` disables the rung — useful when the consumer signal is the gate instead)."
        ),
    )


class ConsumerThresholds(_CamelModel):
    """Where the bar sits for the CTG-4.2 per-consumer verdicts.

    Both are *tolerances*: the count may be this high without tripping the rung.

    Attributes:
        warn_above_affected: Warn when more than this many consumers are touched at all.
        fail_above_breaking: Fail when more than this many consumers are broken.
    """

    warn_above_affected: Optional[int] = Field(
        default=0,
        ge=0,
        description="Warn when more consumers than this are affected (`null` disables the rung).",
    )
    fail_above_breaking: Optional[int] = Field(
        default=0,
        ge=0,
        description="Fail when more consumers than this are broken (`null` disables the rung).",
    )


class VerificationThresholds(_CamelModel):
    """Where the bar sits for CTG-4.4 verification freshness.

    Attributes:
        warn_after_seconds: Warn once the last clean verification is older than this.
        fail_after_seconds: Fail once the last clean verification is older than this.
        fail_on_unhealthy_run: Fail when the most recent run failed or could not run, whatever its
            age. A recent *failure* is worse news than an old success, so it is judged first.
    """

    warn_after_seconds: Optional[int] = Field(
        default=86_400,
        ge=0,
        description="Warn when the last clean verification is older than this many seconds.",
    )
    fail_after_seconds: Optional[int] = Field(
        default=604_800,
        ge=0,
        description="Fail when the last clean verification is older than this many seconds.",
    )
    fail_on_unhealthy_run: bool = Field(
        default=True,
        description="Fail when the most recent verification failed or errored, whatever its age.",
    )


class MaturityThresholds(_CamelModel):
    """Where the bar sits for the GVM-1.3 maturity level of the revision.

    Attributes:
        min_maturity_level: The ladder level key the revision must have reached; ``None`` uses
            the style guide's ``requiredPublishLevel`` (and with neither the signal is
            ``not_configured``). A key the revision's ladder does not have is ``unknown``.
    """

    min_maturity_level: Optional[str] = Field(
        default=None,
        description=(
            "Ladder level key the revision must have reached (e.g. `silver`); `null` uses the "
            "style guide's requiredPublishLevel."
        ),
    )


class PactThresholds(_CamelModel):
    """Where the Pact ``can-i-deploy`` question (PFX-7.2) is asked — the ``pacts`` group.

    The verdict itself has no rungs: it is the shared :func:`app.pact_matrix.deployment_verdict`.
    Only the destination is configurable.

    Attributes:
        environment: The Pact environment to check against (every version deployed to or
            released in it); ``None`` checks against the latest version of each counterpart.
    """

    environment: Optional[str] = Field(
        default=None,
        max_length=200,
        description=(
            "Pact environment can-i-deploy is asked against; `null` checks the latest version "
            "of each counterpart."
        ),
    )
    publish_policy: str = Field(
        default="warn",
        description=(
            "PFX-7.3: what a failing pact does to a version publish — `off` (never "
            "surfaces), `warn` (the publish dialog warns; publish proceeds) or `block` "
            "(refused unless force-published with a reason). Does not change the gate verdict."
        ),
    )

    @field_validator("publish_policy", mode="before")
    @classmethod
    def _normalize_publish_policy(cls, value: Any) -> str:
        """Coerce to the closed off/warn/block vocabulary; unknown values never escalate."""
        from .breaking_publish_policy import normalize_breaking_publish_policy

        return normalize_breaking_publish_policy(value)


class DeployGateThresholds(_CamelModel):
    """The complete ``ctg.gate-policy.v1`` body: one threshold group per signal."""

    lint: LintThresholds = Field(default_factory=LintThresholds)
    breaking: BreakingThresholds = Field(default_factory=BreakingThresholds)
    consumers: ConsumerThresholds = Field(default_factory=ConsumerThresholds)
    verification: VerificationThresholds = Field(default_factory=VerificationThresholds)
    maturity: MaturityThresholds = Field(default_factory=MaturityThresholds)
    pacts: PactThresholds = Field(
        default_factory=PactThresholds,
        description=(
            "The Pact can-i-deploy signal. `contracts` is accepted as a deprecated spelling of "
            "this key for one release (SCT-1.1)."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _accept_deprecated_contracts_key(cls, data: Any) -> Any:
        """Read the deprecated ``contracts`` group as ``pacts`` (SCT-1.1, one release).

        Stored policies written before the rename carry ``contracts``; so do pipelines that have
        not moved yet. Sending both is refused when they disagree, because either choice would
        silently drop half of what the caller asked for.

        Args:
            data: The raw body, before field validation.

        Returns:
            The body with ``contracts`` moved to ``pacts``.

        Raises:
            ValueError: When ``contracts`` and ``pacts`` are both present and differ.
        """
        if not isinstance(data, Mapping) or SIGNAL_CONTRACTS_DEPRECATED not in data:
            return data
        body = dict(data)
        legacy = body.pop(SIGNAL_CONTRACTS_DEPRECATED)
        if SIGNAL_PACTS in body and body[SIGNAL_PACTS] != legacy:
            raise ValueError(
                "Send the Pact thresholds once, as `pacts`: `contracts` is its deprecated name "
                "and the two groups disagree."
            )
        body.setdefault(SIGNAL_PACTS, legacy)
        return body


#: What a tenant that has configured nothing is judged against.
DEFAULT_THRESHOLDS = DeployGateThresholds()


def canonical_thresholds_body(thresholds: DeployGateThresholds) -> Dict[str, Any]:
    """Render thresholds as the stable dict that is stored and fingerprinted.

    Always the full body with every key present, even the defaulted ones: a stored policy must
    keep meaning the same thing after a later release changes a default.

    Args:
        thresholds: The thresholds to render.

    Returns:
        A JSON-ready dict with camelCase keys and a ``schemaVersion``.
    """
    body = thresholds.model_dump(by_alias=True, mode="json")
    body["schemaVersion"] = DEPLOY_GATE_POLICY_SCHEMA_VERSION
    return body


def thresholds_content_fingerprint(thresholds: DeployGateThresholds) -> str:
    """Return a stable ``sha256:`` digest of a threshold body.

    Echoed on every gate response so a pipeline can tell "the verdict changed because the API
    changed" from "because somebody moved the bar". The ``maturity`` group (GVM-1.3) enters the
    digest only when ``minMaturityLevel`` is set, so a policy that does not use it keeps the
    fingerprint it had before the group existed — and the check-suite evaluations keyed on it
    stay current.

    Args:
        thresholds: The thresholds to digest.

    Returns:
        ``"sha256:<hex>"``.
    """
    body = canonical_thresholds_body(thresholds)
    if not thresholds.maturity.min_maturity_level:
        body.pop("maturity", None)
    # PFX-7.3: the publish policy decides what a verdict does to a publish, not the verdict, so
    # it stays out of the digest the check-suite evaluations are keyed on.
    pacts = body.pop(SIGNAL_PACTS, {})
    pacts.pop("publishPolicy", None)
    # SCT-1.1: the group is digested under its pre-rename key, so renaming `contracts` to `pacts`
    # does not change a single stored fingerprint (nor stale the evaluations keyed on them).
    body[SIGNAL_CONTRACTS_DEPRECATED] = pacts
    blob = json.dumps(
        body,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return f"sha256:{hashlib.sha256(blob.encode('utf-8')).hexdigest()}"


def threshold_deprecations(body: Optional[Mapping[str, Any]]) -> List[str]:
    """Name every deprecated spelling a submitted threshold body used (SCT-1.1).

    The body is still accepted; the policy response echoes these lines in ``deprecations`` so
    the caller learns about the rename from the answer rather than from a later release.

    Args:
        body: The submitted ``ctg.gate-policy.v1`` body (anything; non-objects yield nothing).

    Returns:
        One human sentence per deprecated key; empty when the body is current.
    """
    if not isinstance(body, Mapping) or SIGNAL_CONTRACTS_DEPRECATED not in body:
        return []
    return [
        "The `contracts` threshold group is deprecated and was read as `pacts`; send `pacts` "
        "instead. `contracts` stops being accepted after the next release."
    ]


def _validate_thresholds(thresholds: DeployGateThresholds) -> List[str]:
    """Return every semantic problem with a threshold set (empty when it is coherent).

    Pydantic has already checked types and ranges; this checks the things only a human would
    notice — an unknown grade letter, or a warn rung that can never fire because the fail rung
    sits above it.

    Args:
        thresholds: The parsed thresholds.

    Returns:
        Human-readable problems, one per line.
    """
    errors: List[str] = []

    lint = thresholds.lint
    for field_name, value in (
        ("lint.warnBelowGrade", lint.warn_below_grade),
        ("lint.failBelowGrade", lint.fail_below_grade),
    ):
        if value is not None and value not in _GRADE_RANK:
            errors.append(f"{field_name} must be one of {', '.join(LINT_GRADES)} (got {value!r}).")
    if (
        lint.warn_below_grade in _GRADE_RANK
        and lint.fail_below_grade in _GRADE_RANK
        and _GRADE_RANK[lint.warn_below_grade] < _GRADE_RANK[lint.fail_below_grade]
    ):
        errors.append(
            "lint.warnBelowGrade must not be stricter than lint.failBelowGrade — a warn rung "
            "below the fail rung can never fire."
        )

    breaking = thresholds.breaking
    for field_name, value in (
        ("breaking.warnAtSeverity", breaking.warn_at_severity),
        ("breaking.failAtSeverity", breaking.fail_at_severity),
    ):
        if value is not None and value not in _SEVERITY_RANK:
            errors.append(
                f"{field_name} must be one of {', '.join(BREAKING_SEVERITIES)} (got {value!r})."
            )
    if (
        breaking.warn_at_severity in _SEVERITY_RANK
        and breaking.fail_at_severity in _SEVERITY_RANK
        and _SEVERITY_RANK[breaking.warn_at_severity] > _SEVERITY_RANK[breaking.fail_at_severity]
    ):
        errors.append(
            "breaking.warnAtSeverity must not be more severe than breaking.failAtSeverity — a "
            "warn rung above the fail rung can never fire."
        )

    verification = thresholds.verification
    warn_after = verification.warn_after_seconds
    fail_after = verification.fail_after_seconds
    if warn_after is not None and fail_after is not None and warn_after > fail_after:
        errors.append(
            "verification.warnAfterSeconds must not exceed verification.failAfterSeconds — a "
            "warn rung beyond the fail rung can never fire."
        )

    level = thresholds.maturity.min_maturity_level
    if level is not None and not is_level_key(level):
        errors.append(
            "maturity.minMaturityLevel must be a ladder level key — lowercase letters, digits, "
            f"`-` or `_` (got {level!r})."
        )

    # The two consumer tolerances are deliberately not cross-checked: they count different things
    # (touched at all, versus broken), so `warnAboveAffected: 5` beside `failAboveBreaking: 0` is
    # a coherent policy, not a rung that can never fire.
    return errors


def thresholds_from_body(body: Optional[Mapping[str, Any]]) -> DeployGateThresholds:
    """Parse and validate a submitted or stored threshold body.

    Args:
        body: The ``ctg.gate-policy.v1`` object, or ``None``/empty for the documented default.

    Returns:
        The thresholds. Absent groups and absent keys take their documented defaults, so a body
        naming one threshold configures exactly that one.

    Raises:
        GateThresholdError: When the body is not an object, names an unknown key, or sets a rung
            that could never fire.
    """
    if body is None:
        return DEFAULT_THRESHOLDS
    if not isinstance(body, Mapping):
        raise GateThresholdError(["The policy body must be a JSON object."])

    payload = {key: value for key, value in body.items() if key != "schemaVersion"}
    try:
        thresholds = DeployGateThresholds.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - pydantic's message is the useful part
        raise GateThresholdError([str(exc)]) from exc

    errors = _validate_thresholds(thresholds)
    if errors:
        raise GateThresholdError(errors)
    return thresholds


# -------------------------------------------------------------------------------------------
# Wire models
# -------------------------------------------------------------------------------------------


class GateSignal(_CamelModel):
    """One of the four inputs, judged.

    Attributes:
        signal: One of :data:`GATE_SIGNALS`.
        status: One of :data:`GATE_STATUSES`.
        satisfied: Whether the signal met its thresholds; ``None`` when it was not judged at all.
        reason: Stable machine-readable code — branch on this, not on ``detail``.
        detail: One human sentence saying what was observed and what the policy makes of it.
        link: API path a reader follows for the underlying evidence.
        data: The facts the judgment was made from, so the verdict is checkable without a
            second request.
    """

    signal: str = Field(
        description=(
            "`lint` | `breaking` | `consumers` | `verification` | `maturity` | `pacts` | "
            "`contract-tests`; also `contracts`, the deprecated copy of `pacts` (see `deprecated`)."
        )
    )
    status: str = Field(description="`pass` | `warn` | `fail` | `not_configured` | `unknown`.")
    satisfied: Optional[bool] = Field(
        default=None, description="Whether thresholds were met; null when not judged."
    )
    reason: str = Field(description="Stable reason code.")
    detail: str = Field(description="One human sentence.")
    link: Optional[str] = Field(default=None, description="Where to read the evidence.")
    data: Dict[str, Any] = Field(
        default_factory=dict, description="The facts behind the judgment."
    )
    deprecated: bool = Field(
        default=False,
        description=(
            "True on a deprecated alias entry: a copy of `replacedBy`, reported for one release "
            "under its old name and old reason codes. It never counts toward the verdict."
        ),
    )
    replaced_by: Optional[str] = Field(
        default=None, description="On a deprecated entry, the signal to read instead."
    )


class DeployGatePolicyOut(_CamelModel):
    """The threshold policy a gate response was judged under.

    Attributes:
        source: ``default`` (nothing saved), ``tenant``, or ``project``.
        policy_id: Stored row id; ``None`` for the documented default.
        content_fingerprint: Digest of the threshold body.
        thresholds: The thresholds themselves.
        updated_at: When the stored policy last changed.
        updated_by: Who changed it.
        degraded: True when a saved policy could not be read and the default stood in. A gate has
            to answer, so an unreadable policy row falls back rather than failing — but a caller
            must be able to tell "nothing is configured" from "I could not read what is".
    """

    schema_version: str = Field(default=DEPLOY_GATE_POLICY_SCHEMA_VERSION)
    source: str = Field(description="`default` | `tenant` | `project`.")
    policy_id: Optional[str] = Field(default=None)
    content_fingerprint: str = Field(default="")
    thresholds: DeployGateThresholds = Field(default_factory=DeployGateThresholds)
    updated_at: Optional[datetime] = Field(default=None)
    updated_by: Optional[str] = Field(default=None)
    degraded: bool = Field(
        default=False,
        description="True when a saved policy could not be read and the default stood in.",
    )
    deprecations: List[str] = Field(
        default_factory=list,
        description=(
            "Deprecated spellings the request used and that were accepted anyway (for example "
            "the `contracts` threshold group, now `pacts`). Empty on a current request."
        ),
    )


class DeployGateReport(_CamelModel):
    """The single aggregate verdict a CD pipeline reads.

    Attributes:
        schema_version: :data:`DEPLOY_GATE_SCHEMA_VERSION`.
        status: ``pass`` / ``warn`` / ``fail`` — the worst *evaluated* signal.
        summary: One line a pipeline can print.
        project_id / project_slug: The gated project.
        revision_id / version_label / version_ref / published_at: The gated published revision.
        evaluated_at: When the verdict was computed.
        evaluated_signals: How many of the signals took part. ``0`` means nothing could be judged and
            ``status`` is ``pass`` by the partial-inputs rule — branch on this, not on the status,
            if an unconfigured project must not read as a green light.
        counts: Signals per status.
        signals: All of them, always, in :data:`GATE_SIGNALS` order, followed by the deprecated
            alias copies (``deprecated: true``) that are still reported for one release.
        policy: The thresholds this verdict was judged under.
    """

    schema_version: str = Field(default=DEPLOY_GATE_SCHEMA_VERSION)
    status: str = Field(description="`pass` | `warn` | `fail`.")
    summary: str = Field(description="One line for a pipeline log.")
    project_id: str
    project_slug: Optional[str] = None
    revision_id: str
    version_label: Optional[str] = None
    version_ref: Optional[str] = Field(
        default=None,
        description="`project/{slug}/{version}` — the reference the other CTG APIs address.",
    )
    published_at: Optional[datetime] = None
    evaluated_at: datetime
    evaluated_signals: int = Field(description="How many signals took part in the verdict.")
    counts: Dict[str, int] = Field(default_factory=dict)
    signals: List[GateSignal] = Field(default_factory=list)
    policy: DeployGatePolicyOut


# -------------------------------------------------------------------------------------------
# Signal evaluation
# -------------------------------------------------------------------------------------------


def unavailable_signal(
    signal: str,
    *,
    status: str,
    reason: str,
    detail: str,
    link: Optional[str] = None,
    data: Optional[Mapping[str, Any]] = None,
) -> GateSignal:
    """Build a signal that was not judged.

    Used for every "there is nothing here" and "I could not read this" case, so those two never
    get mistaken for a ``pass``.

    Args:
        signal: One of :data:`GATE_SIGNALS`.
        status: :data:`STATUS_NOT_CONFIGURED` or :data:`STATUS_UNKNOWN`.
        reason: Stable reason code.
        detail: One human sentence.
        link: Where a reader would go to configure or inspect it.
        data: Any facts worth carrying.

    Returns:
        The signal, with ``satisfied`` left ``None``.
    """
    return GateSignal(
        signal=signal,
        status=status,
        satisfied=None,
        reason=reason,
        detail=detail,
        link=link,
        data=dict(data or {}),
    )


def evaluate_lint(
    *,
    grade: Optional[str],
    score: Optional[int],
    thresholds: LintThresholds,
    link: Optional[str] = None,
) -> GateSignal:
    """Judge the stored GOV lint grade for the gated revision.

    The grade is read from the revision record, never recomputed: since #5259 a lint report is
    captured when a revision changes, and a deploy gate that re-linted would make the cheapest
    call in a pipeline the most expensive one.

    Args:
        grade: The stored letter grade, or ``None`` when the revision has never been linted.
        score: The stored 0-100 score, for the detail line.
        thresholds: The lint rungs in force.
        link: Path to the full lint report.

    Returns:
        The judged signal.
    """
    data: Dict[str, Any] = {
        "grade": grade,
        "score": score,
        "warnBelowGrade": thresholds.warn_below_grade,
        "failBelowGrade": thresholds.fail_below_grade,
    }
    if not grade:
        return unavailable_signal(
            SIGNAL_LINT,
            status=STATUS_NOT_CONFIGURED,
            reason=REASON_LINT_NOT_CAPTURED,
            detail=(
                "This revision has no stored lint report, so its grade cannot be part of the "
                "verdict. Open the revision's lint report once to capture one."
            ),
            link=link,
            data=data,
        )
    if grade not in _GRADE_RANK:
        return unavailable_signal(
            SIGNAL_LINT,
            status=STATUS_UNKNOWN,
            reason=REASON_LINT_GRADE_UNRECOGNISED,
            detail=(
                f"The stored lint grade {grade!r} is not one of "
                f"{', '.join(LINT_GRADES)}, so it cannot be compared with the threshold."
            ),
            link=link,
            data=data,
        )

    scored = f"grade {grade}" + (f" (score {score})" if score is not None else "")
    rank = _GRADE_RANK[grade]

    fail_below = thresholds.fail_below_grade
    if fail_below in _GRADE_RANK and rank < _GRADE_RANK[fail_below]:
        return GateSignal(
            signal=SIGNAL_LINT,
            status=STATUS_FAIL,
            satisfied=False,
            reason=REASON_LINT_BELOW_FAIL,
            detail=f"Lint {scored} is below the failing threshold of {fail_below}.",
            link=link,
            data=data,
        )

    warn_below = thresholds.warn_below_grade
    if warn_below in _GRADE_RANK and rank < _GRADE_RANK[warn_below]:
        return GateSignal(
            signal=SIGNAL_LINT,
            status=STATUS_WARN,
            satisfied=False,
            reason=REASON_LINT_BELOW_WARN,
            detail=f"Lint {scored} is below the warning threshold of {warn_below}.",
            link=link,
            data=data,
        )

    return GateSignal(
        signal=SIGNAL_LINT,
        status=STATUS_PASS,
        satisfied=True,
        reason=REASON_LINT_OK,
        detail=f"Lint {scored} meets the configured thresholds.",
        link=link,
        data=data,
    )


def evaluate_breaking(
    *,
    status: Optional[str],
    max_severity: Optional[str],
    counts: Optional[Mapping[str, int]] = None,
    baseline_version_label: Optional[str] = None,
    thresholds: BreakingThresholds,
    link: Optional[str] = None,
) -> GateSignal:
    """Judge the CTG-3.1 breaking classification stored for the gated revision.

    Args:
        status: The stored classification status (``ready`` / ``initial`` / ``failed``), or
            ``None`` when no classification row exists for this revision.
        max_severity: The worst severity across the classified changes; ``None`` when there were
            no changes at all.
        counts: The per-severity tallies, for the detail line and the payload.
        baseline_version_label: The previously published revision this was compared against.
        thresholds: The breaking rungs in force.
        link: Path to the stored changelog.

    Returns:
        The judged signal.
    """
    tallies = {str(key): int(value) for key, value in (counts or {}).items()}
    data: Dict[str, Any] = {
        "classificationStatus": status,
        "maxSeverity": max_severity,
        "counts": tallies,
        "baselineVersionLabel": baseline_version_label,
        "warnAtSeverity": thresholds.warn_at_severity,
        "failAtSeverity": thresholds.fail_at_severity,
    }

    if not status:
        return unavailable_signal(
            SIGNAL_BREAKING,
            status=STATUS_NOT_CONFIGURED,
            reason=REASON_BREAKING_NOT_CLASSIFIED,
            detail=(
                "No breaking-change classification is stored for this revision yet, so the "
                "publish cannot be part of the verdict."
            ),
            link=link,
            data=data,
        )
    if status == "failed":
        return unavailable_signal(
            SIGNAL_BREAKING,
            status=STATUS_UNKNOWN,
            reason=REASON_BREAKING_CLASSIFICATION_FAILED,
            detail=(
                "Classifying this publish failed, so whether it is breaking is unknown — this is "
                "not the same as knowing it is safe."
            ),
            link=link,
            data=data,
        )
    if status == "initial":
        return GateSignal(
            signal=SIGNAL_BREAKING,
            status=STATUS_PASS,
            satisfied=True,
            reason=REASON_BREAKING_INITIAL_PUBLICATION,
            detail="First publication on this line: there is no earlier contract to break.",
            link=link,
            data=data,
        )

    if max_severity is None:
        return GateSignal(
            signal=SIGNAL_BREAKING,
            status=STATUS_PASS,
            satisfied=True,
            reason=REASON_BREAKING_NONE,
            detail=(
                "No classified changes against "
                f"{baseline_version_label or 'the previous published revision'}."
            ),
            link=link,
            data=data,
        )
    if max_severity not in _SEVERITY_RANK:
        return unavailable_signal(
            SIGNAL_BREAKING,
            status=STATUS_UNKNOWN,
            reason=REASON_BREAKING_CLASSIFICATION_FAILED,
            detail=(
                f"The stored worst severity {max_severity!r} is not one of "
                f"{', '.join(BREAKING_SEVERITIES)}, so it cannot be compared with the threshold."
            ),
            link=link,
            data=data,
        )

    rank = _SEVERITY_RANK[max_severity]
    breaking_count = tallies.get("breaking", 0)
    against = f" against {baseline_version_label}" if baseline_version_label else ""
    observed = f"The worst change{against} is {max_severity}"
    if breaking_count:
        observed += f" ({breaking_count} breaking)"

    fail_at = thresholds.fail_at_severity
    if fail_at in _SEVERITY_RANK and rank >= _SEVERITY_RANK[fail_at]:
        return GateSignal(
            signal=SIGNAL_BREAKING,
            status=STATUS_FAIL,
            satisfied=False,
            reason=REASON_BREAKING_PRESENT,
            detail=f"{observed}; the gate fails at {fail_at}.",
            link=link,
            data=data,
        )

    warn_at = thresholds.warn_at_severity
    if warn_at in _SEVERITY_RANK and rank >= _SEVERITY_RANK[warn_at]:
        return GateSignal(
            signal=SIGNAL_BREAKING,
            status=STATUS_WARN,
            satisfied=False,
            reason=REASON_BREAKING_WARN,
            detail=f"{observed}; the gate warns at {warn_at}.",
            link=link,
            data=data,
        )

    return GateSignal(
        signal=SIGNAL_BREAKING,
        status=STATUS_PASS,
        satisfied=True,
        reason=REASON_BREAKING_NONE,
        detail=f"{observed}, which is within the configured thresholds.",
        link=link,
        data=data,
    )


def evaluate_consumers(
    *,
    report: ConsumerImpactReport,
    thresholds: ConsumerThresholds,
    link: Optional[str] = None,
) -> GateSignal:
    """Judge the CTG-4.2 per-consumer verdicts for the gated publish.

    Args:
        report: The consumer-impact report for this revision's classified changes.
        thresholds: The consumer rungs in force.
        link: Path to the project's consumer registry.

    Returns:
        The judged signal.
    """
    counts = {str(key): int(value) for key, value in report.counts.items()}
    total = counts.get("consumers_total", 0)
    breaking = counts.get("consumers_breaking", 0)
    affected = counts.get("consumers_affected", 0)
    undeclared = counts.get("consumers_undeclared", 0)
    data: Dict[str, Any] = {
        "summary": report.summary,
        "counts": counts,
        "breakingConsumers": list(report.breaking_consumers),
        "warnAboveAffected": thresholds.warn_above_affected,
        "failAboveBreaking": thresholds.fail_above_breaking,
    }

    if total == 0:
        return unavailable_signal(
            SIGNAL_CONSUMERS,
            status=STATUS_NOT_CONFIGURED,
            reason=REASON_CONSUMERS_NONE_REGISTERED,
            detail=(
                "No consumers are registered for this project, so a per-consumer verdict cannot "
                "be part of the gate."
            ),
            link=link,
            data=data,
        )

    # The undeclared count is reported beside the verdict, never folded into it: a consumer that
    # has declared no surface has not been shown to be safe (CTG-4.2's denominator rule).
    caveat = (
        f" {undeclared} registered consumer{'s' if undeclared != 1 else ''} "
        f"{'have' if undeclared != 1 else 'has'} declared no surface."
        if undeclared
        else ""
    )

    fail_above = thresholds.fail_above_breaking
    if fail_above is not None and breaking > fail_above:
        return GateSignal(
            signal=SIGNAL_CONSUMERS,
            status=STATUS_FAIL,
            satisfied=False,
            reason=REASON_CONSUMERS_BREAKING,
            detail=f"{report.summary}.{caveat}",
            link=link,
            data=data,
        )

    warn_above = thresholds.warn_above_affected
    if warn_above is not None and affected > warn_above:
        return GateSignal(
            signal=SIGNAL_CONSUMERS,
            status=STATUS_WARN,
            satisfied=False,
            reason=REASON_CONSUMERS_AFFECTED,
            detail=(
                f"{affected} of {total} registered consumers are affected without being broken."
                f"{caveat}"
            ),
            link=link,
            data=data,
        )

    return GateSignal(
        signal=SIGNAL_CONSUMERS,
        status=STATUS_PASS,
        satisfied=True,
        reason=REASON_CONSUMERS_UNAFFECTED,
        detail=f"{report.summary}.{caveat}",
        link=link,
        data=data,
    )


def evaluate_verification(
    *,
    source: Optional[str],
    freshness_seconds: Optional[int],
    last_status: Optional[str],
    last_success_at: Optional[datetime] = None,
    thresholds: VerificationThresholds,
    link: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
    unsupported_operations: int = 0,
) -> GateSignal:
    """Judge how recently, how well, and how completely this version's deployment was verified.

    ``freshness_seconds`` of ``None`` means *unknown*, never *fresh* — CTG-4.4's rule, kept here
    because a gate is exactly where the difference matters.

    **Partial evidence is never a pass (XPC-3.2).** When the verified suite listed operations as
    ``unsupported`` — a streaming gRPC method, a GraphQL subscription — the evidence covers only
    part of the contract. A signal that would otherwise ``pass`` is reported ``warn`` with reason
    :data:`REASON_VERIFICATION_PARTIAL`, and ``data.partial`` / ``data.unsupportedOperations``
    say so on every verdict.

    Args:
        source: ``schedule`` when CTG-4.4 is watching this version, ``report`` when the only
            evidence is a manual CTG-4.3 run, ``None`` when there is neither.
        freshness_seconds: Seconds since the last *clean* verification; ``None`` when there has
            never been one.
        last_status: The most recent run's outcome (``passed`` / ``failed`` / ``errored``).
        last_success_at: When it last verified clean, for the payload.
        thresholds: The verification rungs in force.
        link: Path to the schedules or reports behind this.
        extra: Signal-specific facts (which schedules matched, which report was read).
        unsupported_operations: How many operations the verified suite left out by design.

    Returns:
        The judged signal.
    """
    unsupported = max(0, int(unsupported_operations or 0))
    facts: Dict[str, Any] = dict(extra or {})
    if source:
        facts["partial"] = unsupported > 0
        facts["unsupportedOperations"] = unsupported
    signal = _evaluate_verification_freshness(
        source=source,
        freshness_seconds=freshness_seconds,
        last_status=last_status,
        last_success_at=last_success_at,
        thresholds=thresholds,
        link=link,
        extra=facts,
    )
    if signal.status != STATUS_PASS or not source or unsupported == 0:
        return signal
    noun = "operation" if unsupported == 1 else "operations"
    return signal.model_copy(
        update={
            "status": STATUS_WARN,
            "satisfied": False,
            "reason": REASON_VERIFICATION_PARTIAL,
            "detail": (
                f"{signal.detail} The verified suite left {unsupported} {noun} out by design "
                "(a streaming method or a subscription), so the evidence is partial."
            ),
        }
    )


def _evaluate_verification_freshness(
    *,
    source: Optional[str],
    freshness_seconds: Optional[int],
    last_status: Optional[str],
    last_success_at: Optional[datetime] = None,
    thresholds: VerificationThresholds,
    link: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> GateSignal:
    """Judge how recently, and how well, this version's deployment was verified.

    ``freshness_seconds`` of ``None`` means *unknown*, never *fresh* — CTG-4.4's rule, kept here
    because a gate is exactly where the difference matters.

    Args:
        source: ``schedule`` when CTG-4.4 is watching this version, ``report`` when the only
            evidence is a manual CTG-4.3 run, ``None`` when there is neither.
        freshness_seconds: Seconds since the last *clean* verification; ``None`` when there has
            never been one.
        last_status: The most recent run's outcome (``passed`` / ``failed`` / ``errored``).
        last_success_at: When it last verified clean, for the payload.
        thresholds: The verification rungs in force.
        link: Path to the schedules or reports behind this.
        extra: Signal-specific facts (which schedules matched, which report was read).

    Returns:
        The judged signal.
    """
    data: Dict[str, Any] = {
        "source": source,
        "freshnessSeconds": freshness_seconds,
        "lastStatus": last_status,
        "lastSuccessAt": last_success_at.isoformat() if last_success_at else None,
        "warnAfterSeconds": thresholds.warn_after_seconds,
        "failAfterSeconds": thresholds.fail_after_seconds,
        "failOnUnhealthyRun": thresholds.fail_on_unhealthy_run,
    }
    data.update(dict(extra or {}))

    if not source:
        return unavailable_signal(
            SIGNAL_VERIFICATION,
            status=STATUS_NOT_CONFIGURED,
            reason=REASON_VERIFICATION_NEVER_RUN,
            detail=(
                "This version's deployment has never been verified, so freshness cannot be part "
                "of the verdict. Register a verification target and schedule to add this signal."
            ),
            link=link,
            data=data,
        )

    if last_status in _UNHEALTHY_RUN_STATUSES and thresholds.fail_on_unhealthy_run:
        return GateSignal(
            signal=SIGNAL_VERIFICATION,
            status=STATUS_FAIL,
            satisfied=False,
            reason=REASON_VERIFICATION_UNHEALTHY,
            detail=(
                f"The most recent verification {last_status}: the deployment does not currently "
                "match this contract."
            ),
            link=link,
            data=data,
        )

    if freshness_seconds is None:
        gated = (
            thresholds.warn_after_seconds is not None
            or thresholds.fail_after_seconds is not None
        )
        if gated:
            return GateSignal(
                signal=SIGNAL_VERIFICATION,
                status=STATUS_WARN,
                satisfied=False,
                reason=REASON_VERIFICATION_NEVER_SUCCEEDED,
                detail=(
                    "Verification is set up for this version but has never completed cleanly, so "
                    "its freshness is unknown — which is not the same as fresh."
                ),
                link=link,
                data=data,
            )
        return GateSignal(
            signal=SIGNAL_VERIFICATION,
            status=STATUS_PASS,
            satisfied=True,
            reason=REASON_VERIFICATION_NEVER_SUCCEEDED,
            detail=(
                "Verification has never completed cleanly, but this policy does not gate on "
                "freshness."
            ),
            link=link,
            data=data,
        )

    age = _humanize_seconds(freshness_seconds)
    fail_after = thresholds.fail_after_seconds
    if fail_after is not None and freshness_seconds > fail_after:
        return GateSignal(
            signal=SIGNAL_VERIFICATION,
            status=STATUS_FAIL,
            satisfied=False,
            reason=REASON_VERIFICATION_STALE_FAIL,
            detail=(
                f"Last verified clean {age} ago, past the failing staleness limit of "
                f"{_humanize_seconds(fail_after)}."
            ),
            link=link,
            data=data,
        )

    warn_after = thresholds.warn_after_seconds
    if warn_after is not None and freshness_seconds > warn_after:
        return GateSignal(
            signal=SIGNAL_VERIFICATION,
            status=STATUS_WARN,
            satisfied=False,
            reason=REASON_VERIFICATION_STALE_WARN,
            detail=(
                f"Last verified clean {age} ago, past the warning staleness limit of "
                f"{_humanize_seconds(warn_after)}."
            ),
            link=link,
            data=data,
        )

    return GateSignal(
        signal=SIGNAL_VERIFICATION,
        status=STATUS_PASS,
        satisfied=True,
        reason=REASON_VERIFICATION_FRESH,
        detail=f"Last verified clean {age} ago, within the configured freshness window.",
        link=link,
        data=data,
    )


def evaluate_maturity(
    *,
    judgement: MaturityJudgement,
    link: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> GateSignal:
    """Turn a GVM-1.3 level judgement into the deploy gate's ``maturity`` signal.

    The judgement comes from :func:`app.maturity_gate.judge_maturity` — the same evaluator the
    publish gate and the check suite's ``maturity`` component use — so this is a translation,
    not a second opinion: ``pass`` / ``fail`` as judged, ``not_configured`` without a ladder or
    a required level, ``unknown`` when the level or the required key could not be judged. There
    is no ``warn`` rung: a level is met or it is not.

    Args:
        judgement: The level judgement.
        link: Path to the revision's level read.
        extra: Facts to carry beside the judgement (the pack and evaluation ids).

    Returns:
        The judged signal.
    """
    payload = judgement.as_payload()
    data: Dict[str, Any] = {
        key: payload[key]
        for key in (
            "ladderName",
            "level",
            "levelLabel",
            "levelIndex",
            "requiredLevel",
            "requiredLevelLabel",
            "requiredLevelIndex",
            "blockers",
        )
    }
    data.update(dict(extra or {}))
    if judgement.status in (STATUS_NOT_CONFIGURED, STATUS_UNKNOWN):
        return unavailable_signal(
            SIGNAL_MATURITY,
            status=judgement.status,
            reason=judgement.reason,
            detail=judgement.message(),
            link=link,
            data=data,
        )
    return GateSignal(
        signal=SIGNAL_MATURITY,
        status=judgement.status,
        satisfied=judgement.status == STATUS_PASS,
        reason=judgement.reason,
        detail=judgement.message(),
        link=link,
        data=data,
    )


def evaluate_pacts(
    *,
    verdict: PactVerdict,
    pacticipant: str,
    version: str,
    environment: Optional[str],
    link: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> GateSignal:
    """Turn the shared can-i-deploy verdict into the gate's ``pacts`` signal (PFX-7.2).

    The verdict comes from :func:`app.pact_matrix.deployment_verdict` — the function behind
    ``GET /can-i-deploy`` — so the gate and the broker route cannot disagree:

    * ``deployable`` ``True`` → ``pass`` (``warn`` when it leans on an unverified provider
      contract, i.e. the verdict carries warnings);
    * ``deployable`` ``False`` → ``fail``;
    * ``deployable`` ``None`` (a verification result is missing) → ``unknown``: excluded from the
      verdict but counted, because "not verified yet" is not "verified".

    Args:
        verdict: The shared verdict.
        pacticipant: The pacticipant gated.
        version: The pacticipant version asked about.
        environment: The destination environment, or ``None`` for the latest counterparts.
        link: Path to the can-i-deploy read.
        extra: Facts to carry beside the verdict.

    Returns:
        The judged signal.
    """
    warnings = [r for r in verdict.reasons if r.type == "warning"]
    data: Dict[str, Any] = {
        "pacticipant": pacticipant,
        "version": version,
        "environment": environment,
        "deployable": verdict.deployable,
        "counts": dict(verdict.counts),
        "reasons": [
            {"type": r.type, "code": r.code, "text": r.text} for r in verdict.reasons
        ],
    }
    data.update(dict(extra or {}))
    detail = verdict.reason or "No verification rows."
    if verdict.deployable is None:
        return unavailable_signal(
            SIGNAL_PACTS,
            status=STATUS_UNKNOWN,
            reason=REASON_PACTS_PENDING_RESULTS,
            detail=detail,
            link=link,
            data=data,
        )
    if verdict.deployable is False:
        return GateSignal(
            signal=SIGNAL_PACTS,
            status=STATUS_FAIL,
            satisfied=False,
            reason=REASON_PACTS_NOT_DEPLOYABLE,
            detail=detail,
            link=link,
            data=data,
        )
    if warnings:
        return GateSignal(
            signal=SIGNAL_PACTS,
            status=STATUS_WARN,
            satisfied=False,
            reason=REASON_PACTS_UNVERIFIED_PROVIDER,
            detail=detail,
            link=link,
            data=data,
        )
    return GateSignal(
        signal=SIGNAL_PACTS,
        status=STATUS_PASS,
        satisfied=True,
        reason=REASON_PACTS_DEPLOYABLE,
        detail=detail,
        link=link,
        data=data,
    )


def contract_tests_message(counts: Mapping[str, int]) -> str:
    """Say how the bound contracts stand, in one sentence that names none of them.

    Args:
        counts: How many contracts are in each state, as :class:`BoundContracts` counts them.

    Returns:
        The sentence for the state that decides the signal.
    """
    total = sum(counts.values())
    if not total:
        return "No saved contract is bound to this version."
    noun = "contract" if total == 1 else "contracts"
    for state, one, many in (
        (STATE_FAILED, "fails on this version", "fail on this version"),
        (STATE_CHECKING, "is still being checked", "are still being checked"),
        (STATE_NOT_RUN, "has no run of this version as it is now", "have no run of this version as it is now"),
        (STATE_UNCHECKED, "could not be checked against this version", "could not be checked against this version"),
    ):
        count = int(counts.get(state, 0) or 0)
        if count:
            return f"{count} of {total} bound {noun} {one if count == 1 else many}."
    return f"{total} bound {noun} {'passes' if total == 1 else 'pass'} on this version."


#: A contract's state → the signal it makes: ``(state, status, satisfied, reason)``, worst first.
_CONTRACT_TESTS_VERDICTS: Tuple[Tuple[str, str, Optional[bool], str], ...] = (
    (STATE_FAILED, STATUS_FAIL, False, REASON_CONTRACT_TESTS_FAILED),
    (STATE_CHECKING, STATUS_UNKNOWN, None, REASON_CONTRACT_TESTS_PENDING),
    (STATE_NOT_RUN, STATUS_UNKNOWN, None, REASON_CONTRACT_TESTS_NOT_RUN),
    (STATE_UNCHECKED, STATUS_WARN, False, REASON_CONTRACT_TESTS_UNCHECKED),
    (STATE_PASSED, STATUS_PASS, True, REASON_CONTRACT_TESTS_PASSED),
)


def evaluate_contract_tests(*, bound: BoundContracts, link: Optional[str] = None) -> GateSignal:
    """Judge the saved contracts bound to a version — the ``contract-tests`` signal (SCT-7.2, #7413).

    The worst contract decides: one that fails is a ``fail``; otherwise a run that is queued, running
    or missing is ``unknown`` (the check suite reads that as ``pending``); otherwise a run that ended
    ``unchecked`` is a ``warn``, because it did not pass either; otherwise ``pass``. No bound contract
    is ``not_configured`` (the check suite: ``skipped``).

    Args:
        bound: How the contracts stand (:func:`app.contract_tests_publish_gate.read_contract_tests`).
        link: Path to the saved contracts.

    Returns:
        The judged signal. ``data.failingContracts`` lists the failing contracts with their owner, run
        and first finding; ``waitingContracts`` and ``uncheckedContracts`` list slugs. At most 50
        contracts are listed, failing ones first; ``counts`` covers all of them.
    """
    counts = bound.counts
    if not counts:
        return unavailable_signal(
            SIGNAL_CONTRACT_TESTS,
            status=STATUS_NOT_CONFIGURED,
            reason=REASON_CONTRACT_TESTS_NONE_BOUND,
            detail=contract_tests_message(counts),
            link=link,
        )

    def in_state(*states: str) -> List[str]:
        return [str(contract["slug"]) for contract in bound.contracts if contract["state"] in states]

    total = sum(counts.values())
    data: Dict[str, Any] = {
        "total": total,
        "counts": {name: int(counts.get(name, 0) or 0) for name in STATES},
        "failingContracts": [
            {key: contract.get(key) for key in ("slug", "name", "owner", "run", "finding")}
            for contract in bound.contracts
            if contract["state"] == STATE_FAILED
        ],
        "waitingContracts": in_state(STATE_CHECKING, STATE_NOT_RUN),
        "uncheckedContracts": in_state(STATE_UNCHECKED),
        "truncated": total > len(bound.contracts),
    }
    state, status, satisfied, reason = next(row for row in _CONTRACT_TESTS_VERDICTS if counts.get(row[0]))
    detail = contract_tests_message(counts)
    named = in_state(state)[:_MAX_NAMED_CONTRACTS]
    if state != STATE_PASSED and named:
        more = int(counts[state]) - len(named)
        detail = f"{detail[:-1]}: {', '.join(named)}{f' and {more} more' if more > 0 else ''}."
    return GateSignal(
        signal=SIGNAL_CONTRACT_TESTS,
        status=status,
        satisfied=satisfied,
        reason=reason,
        detail=detail,
        link=link,
        data=data,
    )


def _humanize_seconds(seconds: int) -> str:
    """Render a duration the way a pipeline log should read it.

    Args:
        seconds: A non-negative duration.

    Returns:
        The largest sensible unit, e.g. ``"3 days"`` or ``"42 minutes"``.
    """
    value = max(0, int(seconds))
    for limit, unit, divisor in (
        (60, "second", 1),
        (3600, "minute", 60),
        (86_400, "hour", 3600),
        (None, "day", 86_400),
    ):
        if limit is None or value < limit:
            count = value // divisor
            return f"{count} {unit}{'s' if count != 1 else ''}"
    return f"{value} seconds"  # pragma: no cover - the loop above always returns


# -------------------------------------------------------------------------------------------
# Aggregation
# -------------------------------------------------------------------------------------------


def status_counts(signals: Sequence[GateSignal]) -> Dict[str, int]:
    """Tally signals per status, with every status key present.

    Args:
        signals: The judged signals.

    Returns:
        A dict keyed by :data:`GATE_STATUSES`; a status nothing landed on reads ``0`` rather
        than being absent, so a caller never has to guard a lookup.
    """
    counts = {status: 0 for status in GATE_STATUSES}
    for signal in signals:
        if signal.status in counts:
            counts[signal.status] += 1
    return counts


def overall_status(signals: Sequence[GateSignal]) -> str:
    """Return the worst *evaluated* status.

    ``not_configured`` and ``unknown`` take no part: the endpoint has to ship before every
    source exists everywhere, so a signal with nothing behind it must not fail the gate. When no
    signal was evaluated at all the verdict is ``pass`` — read ``evaluated_signals`` rather than
    the status if that must not be a green light.

    Args:
        signals: The judged signals.

    Returns:
        ``pass``, ``warn`` or ``fail``.
    """
    worst = STATUS_PASS
    for signal in signals:
        rank = _VERDICT_RANK.get(signal.status)
        if rank is not None and rank > _VERDICT_RANK[worst]:
            worst = signal.status
    return worst


def gate_summary(
    status: str, signals: Sequence[GateSignal], *, version_label: Optional[str] = None
) -> str:
    """Build the one line a pipeline prints.

    Args:
        status: The overall verdict.
        signals: The judged signals.
        version_label: The gated version, when known.

    Returns:
        A sentence naming the verdict and what drove it.
    """
    subject = f"{version_label} " if version_label else ""
    evaluated = [s for s in signals if s.status in _VERDICT_RANK]
    if not evaluated:
        skipped = ", ".join(s.signal for s in signals) or "no signals"
        return (
            f"{subject}has no gate signal to judge ({skipped} unavailable); "
            "nothing blocks promotion, and nothing vouches for it."
        )

    drivers = [s.signal for s in evaluated if s.status == status]
    if status == STATUS_PASS:
        return (
            f"{subject}passes the deploy gate on "
            f"{len(evaluated)} of {len(signals)} signals."
        )
    verb = "fails" if status == STATUS_FAIL else "warns on"
    return (
        f"{subject}{verb} the deploy gate: {', '.join(drivers)} "
        f"({len(evaluated)} of {len(signals)} signals evaluated)."
    )


def build_gate_report(
    *,
    project_id: str,
    project_slug: Optional[str],
    revision_id: str,
    version_label: Optional[str],
    version_ref: Optional[str],
    published_at: Optional[datetime],
    signals: Sequence[GateSignal],
    policy: DeployGatePolicyOut,
    evaluated_at: Optional[datetime] = None,
) -> DeployGateReport:
    """Assemble the response from already-judged signals.

    Args:
        project_id: The gated project.
        project_slug: Its handle.
        revision_id: The gated published revision.
        version_label: Its version label.
        version_ref: The ``project/{slug}/{version}`` reference the other CTG APIs address.
        published_at: When the revision was published.
        signals: The judged signals, in :data:`GATE_SIGNALS` order.
        policy: The thresholds the verdict was judged under.
        evaluated_at: Override for the timestamp (tests).

    Returns:
        The complete :class:`DeployGateReport`.
    """
    ordered = sorted(
        (s for s in signals if not s.deprecated),
        key=lambda s: GATE_SIGNALS.index(s.signal) if s.signal in GATE_SIGNALS else len(
            GATE_SIGNALS
        ),
    )
    status = overall_status(ordered)
    counts = status_counts(ordered)
    reported = list(ordered) + deprecated_signal_aliases(ordered)
    return DeployGateReport(
        status=status,
        summary=gate_summary(status, ordered, version_label=version_label),
        project_id=project_id,
        project_slug=project_slug,
        revision_id=revision_id,
        version_label=version_label,
        version_ref=version_ref,
        published_at=published_at,
        evaluated_at=evaluated_at or datetime.now(timezone.utc),
        evaluated_signals=counts[STATUS_PASS] + counts[STATUS_WARN] + counts[STATUS_FAIL],
        counts=counts,
        signals=reported,
        policy=policy,
    )


def deprecated_signal_aliases(signals: Sequence[GateSignal]) -> List[GateSignal]:
    """Copy each renamed signal under its deprecated name (SCT-1.1, one release).

    The copy keeps the status, detail, link and data, takes the old ``contracts-*`` reason code,
    and is marked ``deprecated`` with ``replacedBy`` naming the new signal. It is appended after
    the real signals and is never counted, so the verdict, ``counts`` and ``evaluatedSignals``
    are exactly what they would be without it.

    Args:
        signals: The judged (current-name) signals.

    Returns:
        One deprecated copy per signal that has an old name; empty when none does.
    """
    replaced = {new: old for old, new in DEPRECATED_SIGNAL_ALIASES.items()}
    aliases: List[GateSignal] = []
    for signal in signals:
        old_name = replaced.get(signal.signal)
        if old_name is None:
            continue
        reason = signal.reason
        if reason.startswith(_LEGACY_PACTS_PREFIX):
            reason = _LEGACY_CONTRACTS_PREFIX + reason[len(_LEGACY_PACTS_PREFIX):]
        aliases.append(
            signal.model_copy(
                update={
                    "signal": old_name,
                    "reason": reason,
                    "deprecated": True,
                    "replaced_by": signal.signal,
                    "data": dict(signal.data),
                }
            )
        )
    return aliases
